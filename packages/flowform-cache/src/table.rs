//! Direct-mapped bounded table. Collisions evict; full identifier digests match.

use std::fs::File;
use std::io;
use std::path::PathBuf;
use std::ptr;
use std::sync::atomic::{AtomicU64, Ordering, fence};
use std::sync::{Mutex, MutexGuard, TryLockError};

use crate::entry::{self, COMMITTED, FLAG_SIZE, ID, Identifier, Key, PAYLOAD_SIZE, SLOT_SIZE};
use crate::memory::{self, HEADER_SIZE, Mapping};
use crate::sync::FileLock;

pub struct Store {
    mapping: Mapping,
    file: File,
    slots: Vec<Mutex<()>>,
    pid: libc::pid_t,
}

/// Both slot locks. Fields drop in declaration order: the OS lock is released
/// before the process-local mutex.
struct SlotGuard<'a> {
    _file: FileLock<'a>,
    _local: MutexGuard<'a, ()>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WriteStage {
    Locked,
    Invalidated,
    HalfCopied,
    Published,
}

impl Store {
    pub fn open(name: &str, capacity: usize, directory: Option<PathBuf>) -> io::Result<Self> {
        let (mapping, file) = memory::open(name, capacity, directory)?;
        Ok(Self {
            mapping,
            file,
            slots: (0..capacity).map(|_| Mutex::new(())).collect(),
            // SAFETY: getpid has no preconditions and cannot fail.
            pid: unsafe { libc::getpid() },
        })
    }

    fn check_process(&self) -> io::Result<()> {
        // SAFETY: getpid has no preconditions and cannot fail.
        if self.pid != unsafe { libc::getpid() } {
            return Err(memory::invalid(
                "open a new SharedKeyCache in each worker after fork",
            ));
        }
        Ok(())
    }

    fn index(&self, id: &Identifier) -> usize {
        let prefix = id.first_chunk::<8>().expect("32-byte digest");
        (u64::from_le_bytes(*prefix) % self.slots.len() as u64) as usize
    }

    /// Acquire the local mutex and the OFD byte lock for a slot, or `None` if
    /// either is busy. The mutex guards no data, so a poisoned mutex (left by a
    /// panicking writer) is still usable: that writer had already invalidated
    /// the shared flag, and its OS lock was released while unwinding.
    fn lock_slot(&self, index: usize, write: bool) -> io::Result<Option<SlotGuard<'_>>> {
        let local = match self.slots[index].try_lock() {
            Ok(guard) => guard,
            Err(TryLockError::Poisoned(poisoned)) => poisoned.into_inner(),
            Err(TryLockError::WouldBlock) => return Ok(None),
        };
        Ok(
            FileLock::try_acquire(&self.file, index as i64 + 1, write)?.map(|file| SlotGuard {
                _file: file,
                _local: local,
            }),
        )
    }

    /// Return the slot's payload pointer and its publication flag. Payload bytes
    /// may be accessed only while holding the slot's locks.
    fn slot(&self, index: usize) -> (*mut u8, &AtomicU64) {
        debug_assert!(index < self.slots.len());
        // SAFETY: index < capacity, so HEADER_SIZE + index * SLOT_SIZE + SLOT_SIZE
        // is within the mapping, whose length was validated in memory::open.
        let flag = unsafe {
            self.mapping
                .pointer
                .as_ptr()
                .add(HEADER_SIZE + index * SLOT_SIZE)
        };
        // SAFETY: the mapping is page-aligned and HEADER_SIZE/SLOT_SIZE are
        // multiples of 8, so the flag is aligned. It lives as long as the mapping
        // (owned by self) and every process accesses it only atomically.
        let state = unsafe { AtomicU64::from_ptr(flag.cast()) };
        // SAFETY: FLAG_SIZE + PAYLOAD_SIZE <= SLOT_SIZE (checked at compile time).
        (unsafe { flag.add(FLAG_SIZE) }, state)
    }

    pub fn get(&self, id: &Identifier) -> io::Result<Option<Key>> {
        self.check_process()?;
        let index = self.index(id);
        // Copy under the locks; hashing and the clock read happen after release
        // so the slot is held for as short a time as possible.
        let payload = {
            let Some(_guard) = self.lock_slot(index, false)? else {
                return Ok(None);
            };
            let (source, state) = self.slot(index);
            if state.load(Ordering::Acquire) != COMMITTED {
                return Ok(None);
            }
            let mut payload = [0; PAYLOAD_SIZE];
            // SAFETY: source is valid for PAYLOAD_SIZE bytes, and the shared lock
            // excludes every writer, including other objects in this process
            // (which own separate open file descriptions).
            unsafe { ptr::copy_nonoverlapping(source, payload.as_mut_ptr(), PAYLOAD_SIZE) };
            payload
        };
        Ok(entry::decode(&payload, id, memory::now()?))
    }

    pub fn set(&self, id: &Identifier, key: &Key, ttl: f64) -> io::Result<bool> {
        self.check_process()?;
        if !ttl.is_finite() || ttl <= 0.0 || ttl > 31_536_000.0 {
            return Err(memory::invalid(
                "ttl must be finite, positive and at most 31536000 seconds",
            ));
        }
        let expires = memory::now()?
            .checked_add((ttl * 1_000_000_000.0) as u64)
            .ok_or_else(|| memory::invalid("ttl exceeds clock range"))?;
        let payload = entry::encode(id, key, expires);
        self.write(id, Some(&payload))
    }

    pub fn delete(&self, id: &Identifier) -> io::Result<bool> {
        self.check_process()?;
        self.write(id, None)
    }

    fn write(&self, id: &Identifier, payload: Option<&[u8; PAYLOAD_SIZE]>) -> io::Result<bool> {
        self.write_staged(id, payload, |_| {})
    }

    // A no-op callback compiles away in the normal path. Unit tests stop and
    // kill independent processes at these exact publication boundaries.
    fn write_staged(
        &self,
        id: &Identifier,
        payload: Option<&[u8; PAYLOAD_SIZE]>,
        stage: impl Fn(WriteStage),
    ) -> io::Result<bool> {
        let index = self.index(id);
        let Some(_guard) = self.lock_slot(index, true)? else {
            return Ok(false);
        };
        let (target, state) = self.slot(index);
        // All raw accesses below stay within target..target + PAYLOAD_SIZE, and
        // the exclusive guard excludes all readers and writers. No Rust slice or
        // reference to shared payload bytes is created.
        stage(WriteStage::Locked);
        if payload.is_none() {
            let mut stored_id = [0; 32];
            // SAFETY: see above.
            unsafe {
                ptr::copy_nonoverlapping(target.add(ID.start), stored_id.as_mut_ptr(), ID.len());
            }
            if state.load(Ordering::Acquire) != COMMITTED || stored_id != *id {
                return Ok(false);
            }
        }
        // Invalidate BEFORE changing any payload byte. The full fence prevents
        // data writes moving before invalidation, including on weakly ordered CPUs.
        state.store(0, Ordering::SeqCst);
        fence(Ordering::SeqCst);
        stage(WriteStage::Invalidated);
        if let Some(payload) = payload {
            let half = PAYLOAD_SIZE / 2;
            // SAFETY: see above.
            unsafe { ptr::copy_nonoverlapping(payload.as_ptr(), target, half) };
            stage(WriteStage::HalfCopied);
            // SAFETY: see above.
            unsafe {
                ptr::copy_nonoverlapping(
                    payload.as_ptr().add(half),
                    target.add(half),
                    PAYLOAD_SIZE - half,
                );
            }
            // If killed earlier, the flag stays zero and readers miss. If this
            // release is visible, all bytes of the new record precede it.
            state.store(COMMITTED, Ordering::Release);
            stage(WriteStage::Published);
        } else {
            // SAFETY: see above.
            unsafe { ptr::write_bytes(target, 0, PAYLOAD_SIZE) };
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};

    fn directory() -> tempfile::TempDir {
        let dir = tempfile::tempdir_in("/dev/shm").unwrap();
        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        dir
    }

    #[test]
    #[ignore = "subprocess helper, launched by killed_writer_discards_partial_records"]
    fn fault_worker() {
        let path = PathBuf::from(std::env::var_os("FLOWFORM_CACHE_TEST_DIR").unwrap());
        let target = match std::env::var("FLOWFORM_CACHE_TEST_STAGE").unwrap().as_str() {
            "locked" => WriteStage::Locked,
            "invalidated" => WriteStage::Invalidated,
            "half" => WriteStage::HalfCopied,
            "published" => WriteStage::Published,
            _ => panic!("unknown test stage"),
        };
        let cache = Store::open("fault", 1, Some(path)).unwrap();
        let id = entry::identifier("versioned-key").unwrap();
        let payload = entry::encode(&id, &[9; 32], memory::now().unwrap() + 10_000_000_000);
        cache
            .write_staged(&id, Some(&payload), |stage| {
                if stage == target {
                    // Deliberately retain both locks and any in-progress bytes.
                    unsafe {
                        libc::raise(libc::SIGSTOP);
                    }
                }
            })
            .unwrap();
    }

    #[test]
    fn killed_writer_discards_partial_records() {
        for stage in ["locked", "invalidated", "half", "published"] {
            let directory = directory();
            let cache = Store::open("fault", 1, Some(directory.path().to_owned())).unwrap();
            let id = entry::identifier("versioned-key").unwrap();
            assert!(cache.set(&id, &[3; 32], 30.0).unwrap());
            let mut child = Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "table::tests::fault_worker", "--ignored"])
                .env("FLOWFORM_CACHE_TEST_DIR", directory.path())
                .env("FLOWFORM_CACHE_TEST_STAGE", stage)
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .unwrap();
            let deadline = Instant::now() + Duration::from_secs(5);
            let mut status = 0;
            loop {
                let result = unsafe {
                    libc::waitpid(
                        child.id() as i32,
                        &mut status,
                        libc::WNOHANG | libc::WUNTRACED,
                    )
                };
                if result > 0 {
                    break;
                }
                if Instant::now() >= deadline {
                    child.kill().unwrap();
                    child.wait().unwrap();
                    panic!("writer did not reach stage {stage}");
                }
                std::thread::sleep(Duration::from_millis(1));
            }
            if !libc::WIFSTOPPED(status) {
                let _ = child.wait();
                panic!("writer exited before stage {stage}");
            }
            // This parent has its own file description and local locks. Busy
            // calls must return while the independent owner is still alive.
            let started = Instant::now();
            let read = cache.get(&id).unwrap();
            let write = cache.set(&id, &[1; 32], 30.0).unwrap();
            child.kill().unwrap();
            child.wait().unwrap();
            assert_eq!(read, None);
            assert!(!write);
            assert!(started.elapsed() < Duration::from_secs(1));
            let expected = match stage {
                "locked" => Some([3; 32]),
                "published" => Some([9; 32]),
                _ => None,
            };
            assert_eq!(cache.get(&id).unwrap(), expected, "stage {stage}");
            assert!(cache.set(&id, &[5; 32], 30.0).unwrap());
            assert_eq!(cache.get(&id).unwrap(), Some([5; 32]));
        }
    }

    #[test]
    fn unwinding_invalidates_and_releases_the_slot() {
        let dir = directory();
        let cache = Store::open("panic", 1, Some(dir.path().to_owned())).unwrap();
        let id = entry::identifier("key").unwrap();
        cache.set(&id, &[1; 32], 30.0).unwrap();
        let payload = entry::encode(&id, &[2; 32], memory::now().unwrap() + 10_000_000_000);
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            cache
                .write_staged(&id, Some(&payload), |stage| {
                    if stage == WriteStage::HalfCopied {
                        panic!("simulated writer panic");
                    }
                })
                .unwrap();
        }));
        assert!(result.is_err());
        // The original local mutex is poisoned but still usable, and the OS guard
        // was released while unwinding, so the same handle recovers the slot.
        assert_eq!(cache.get(&id).unwrap(), None);
        assert!(cache.set(&id, &[3; 32], 30.0).unwrap());
        assert_eq!(cache.get(&id).unwrap(), Some([3; 32]));
        // A separately opened handle sees the same shared slot.
        let reopened = Store::open("panic", 1, Some(dir.path().to_owned())).unwrap();
        assert_eq!(reopened.get(&id).unwrap(), Some([3; 32]));
        assert!(reopened.set(&id, &[4; 32], 30.0).unwrap());
        assert_eq!(reopened.get(&id).unwrap(), Some([4; 32]));
    }
}
