//! Bounded direct-mapped survey key table. One slot per operation; no scans.

use std::io;
use std::ptr;

use crate::entry::{Identifier, MUTEX_SIZE, PAYLOAD_SIZE, PublicKeys, SLOT_HEADER, SLOT_SIZE};
use crate::memory::{self, HEADER_SIZE, Mapping};
use crate::sync::SlotGuard;

pub struct Store {
    mapping: Mapping,
    capacity: usize,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WriteStage {
    Locked,
    Invalidated,
    HalfCopied,
    Published,
}

impl Store {
    pub fn open(name: &str, capacity: usize) -> io::Result<Self> {
        Ok(Self {
            mapping: memory::open(name, capacity)?,
            capacity,
        })
    }

    pub fn unlink(&self) -> io::Result<()> {
        self.mapping.unlink()
    }

    fn index(&self, id: Identifier) -> usize {
        // Integer arithmetic only: no digesting, encoding or allocations for lookup.
        (id.survey_id
            .wrapping_mul(0x9e3779b97f4a7c15)
            .wrapping_add(u64::from(id.key_version))
            % self.capacity as u64) as usize
    }

    fn slot(&self, index: usize) -> *mut u8 {
        debug_assert!(index < self.capacity);
        // SAFETY: fixed aligned stride, validated capacity and mapping length.
        unsafe {
            self.mapping
                .pointer
                .as_ptr()
                .add(HEADER_SIZE + index * SLOT_SIZE)
        }
    }

    fn lock_slot(&self, index: usize) -> io::Result<Option<SlotGuard>> {
        let slot = self.slot(index);
        // SAFETY: mutex was initialized once before the mapping was published.
        let Some(mut guard) = (unsafe { SlotGuard::try_acquire(slot.cast())? }) else {
            return Ok(None);
        };
        if guard.abandoned {
            // SAFETY: this thread owns the abandoned slot. Discard its record
            // before declaring recovery complete, even if its writer published.
            unsafe { ptr::write_bytes(slot.add(MUTEX_SIZE), 0, SLOT_SIZE - MUTEX_SIZE) };
            guard.recovered()?;
        }
        Ok(Some(guard))
    }

    pub fn get(
        &self,
        id: Identifier,
        expected: Option<&[u8; 32]>,
    ) -> io::Result<Option<PublicKeys>> {
        let index = self.index(id);
        let Some(_guard) = self.lock_slot(index)? else {
            return Ok(None);
        };
        let slot = self.slot(index);
        // SAFETY: slot is aligned, in bounds and exclusively locked.
        if unsafe { ptr::read(slot.add(MUTEX_SIZE).cast::<u64>()) } != 1 {
            return Ok(None);
        }
        let mut bytes = [0; PAYLOAD_SIZE];
        // SAFETY: fixed payload fits the slot, and no writer can race this copy.
        unsafe {
            ptr::copy_nonoverlapping(slot.add(SLOT_HEADER), bytes.as_mut_ptr(), PAYLOAD_SIZE)
        };
        if !PublicKeys::matches(&bytes, id) {
            return Ok(None);
        }
        let keys = PublicKeys::decode(&bytes, id, memory::now()?, expected);
        if keys.is_none() {
            // Reclaim expired or invalid entries lazily under the same lock.
            // SAFETY: the guard excludes all other readers and writers.
            unsafe { ptr::write_bytes(slot.add(MUTEX_SIZE), 0, SLOT_SIZE - MUTEX_SIZE) };
        }
        Ok(keys)
    }

    pub fn insert(&self, keys: &PublicKeys, ttl: f64) -> io::Result<[u8; 32]> {
        if !ttl.is_finite() || ttl <= 0.0 || ttl > 31_536_000.0 {
            return Err(memory::invalid(
                "ttl must be finite, positive and at most 31536000 seconds",
            ));
        }
        let expires = memory::now()?
            .checked_add((ttl * 1_000_000_000.0) as u64)
            .ok_or_else(|| memory::invalid("ttl exceeds clock range"))?;
        let digest = keys.digest();
        let bytes = keys.encode(expires, &digest);
        // A busy slot declines caching. The caller still gets the fingerprint
        // of its database value and can sign it without depending on insertion.
        self.write_staged(keys.id, &bytes, |_| {})?;
        Ok(digest)
    }

    fn write_staged(
        &self,
        id: Identifier,
        bytes: &[u8; PAYLOAD_SIZE],
        stage: impl Fn(WriteStage),
    ) -> io::Result<bool> {
        let Some(_guard) = self.lock_slot(self.index(id))? else {
            return Ok(false);
        };
        let slot = self.slot(self.index(id));
        stage(WriteStage::Locked);
        // SAFETY: all access to slot and payload is under the exclusive guard.
        unsafe { ptr::write(slot.add(MUTEX_SIZE).cast::<u64>(), 0) };
        stage(WriteStage::Invalidated);
        let target = unsafe { slot.add(SLOT_HEADER) };
        let half = PAYLOAD_SIZE / 2;
        // SAFETY: source and destination do not overlap and fit their buffers.
        unsafe { ptr::copy_nonoverlapping(bytes.as_ptr(), target, half) };
        stage(WriteStage::HalfCopied);
        // SAFETY: same bounded, locked buffers as above.
        unsafe {
            ptr::copy_nonoverlapping(
                bytes.as_ptr().add(half),
                target.add(half),
                PAYLOAD_SIZE - half,
            )
        };
        // SAFETY: guard excludes readers; unlocking publishes the complete record.
        unsafe { ptr::write(slot.add(MUTEX_SIZE).cast::<u64>(), 1) };
        stage(WriteStage::Published);
        Ok(true)
    }

    pub fn delete(&self, id: Identifier) -> io::Result<bool> {
        let Some(_guard) = self.lock_slot(self.index(id))? else {
            return Ok(false);
        };
        let slot = self.slot(self.index(id));
        let mut bytes = [0; PAYLOAD_SIZE];
        // SAFETY: exclusive guard protects all raw accesses to this slot.
        unsafe {
            if ptr::read(slot.add(MUTEX_SIZE).cast::<u64>()) != 1 {
                return Ok(false);
            }
            ptr::copy_nonoverlapping(slot.add(SLOT_HEADER), bytes.as_mut_ptr(), PAYLOAD_SIZE);
            if !PublicKeys::matches(&bytes, id) {
                return Ok(false);
            }
            ptr::write_bytes(slot.add(MUTEX_SIZE), 0, SLOT_SIZE - MUTEX_SIZE);
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::entry::PUBLIC_KEY_SIZE;
    use std::process::{Command, Stdio};
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{Duration, Instant};

    static NEXT: AtomicU64 = AtomicU64::new(0);

    struct TestStore(Store, String);
    impl TestStore {
        fn new() -> Self {
            let name = format!(
                "rust-test-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            Self(Store::open(&name, 1).unwrap(), name)
        }
    }
    impl Drop for TestStore {
        fn drop(&mut self) {
            self.0.unlink().unwrap();
        }
    }

    fn keys(byte: u8) -> PublicKeys {
        PublicKeys::new(
            Identifier::new(42, 1).unwrap(),
            1,
            &[byte; PUBLIC_KEY_SIZE],
            &[byte + 1; PUBLIC_KEY_SIZE],
        )
        .unwrap()
    }

    #[test]
    #[ignore = "subprocess helper explicitly launched by killed_writer_recovers"]
    fn fault_worker() {
        let name = std::env::var("FLOWFORM_CACHE_TEST_NAME").unwrap();
        let target = match std::env::var("FLOWFORM_CACHE_TEST_STAGE").unwrap().as_str() {
            "locked" => WriteStage::Locked,
            "invalidated" => WriteStage::Invalidated,
            "half" => WriteStage::HalfCopied,
            "published" => WriteStage::Published,
            _ => panic!("unknown stage"),
        };
        let cache = Store::open(&name, 1).unwrap();
        let key = keys(8);
        let bytes = key.encode(memory::now().unwrap() + 10_000_000_000, &key.digest());
        cache
            .write_staged(key.id, &bytes, |stage| {
                if stage == target {
                    // SAFETY: deliberate test stop; the parent supervises and kills us.
                    unsafe { libc::raise(libc::SIGSTOP) };
                }
            })
            .unwrap();
    }

    #[test]
    fn killed_writer_recovers() {
        for stage in ["locked", "invalidated", "half", "published"] {
            let fixture = TestStore::new();
            let cache = &fixture.0;
            let key = keys(3);
            cache.insert(&key, 30.0).unwrap();
            let mut child = Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "table::tests::fault_worker", "--ignored"])
                .env("FLOWFORM_CACHE_TEST_NAME", &fixture.1)
                .env("FLOWFORM_CACHE_TEST_STAGE", stage)
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .unwrap();
            let deadline = Instant::now() + Duration::from_secs(5);
            let mut status = 0;
            loop {
                // SAFETY: child is our owned process and status is writable.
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
                    panic!("writer did not reach {stage}");
                }
                std::thread::sleep(Duration::from_millis(1));
            }
            if !libc::WIFSTOPPED(status) {
                let _ = child.wait();
                panic!("writer exited before {stage}");
            }
            let started = Instant::now();
            let read = cache.get(key.id, None).unwrap();
            let bytes = key.encode(memory::now().unwrap() + 10_000_000_000, &key.digest());
            let written = cache.write_staged(key.id, &bytes, |_| {}).unwrap();
            child.kill().unwrap();
            child.wait().unwrap();
            assert_eq!(read, None);
            assert!(!written);
            assert!(started.elapsed() < Duration::from_secs(1));
            // An abandoned lock always discards its record, even if published.
            assert_eq!(cache.get(key.id, None).unwrap(), None, "{stage}");
            cache.insert(&key, 30.0).unwrap();
            assert_eq!(cache.get(key.id, Some(&key.digest())).unwrap(), Some(key));
        }
    }

    #[test]
    fn panic_and_corruption_are_misses_and_slots_remain_usable() {
        let fixture = TestStore::new();
        let cache = &fixture.0;
        let key = keys(1);
        cache.insert(&key, 30.0).unwrap();
        let bytes = key.encode(memory::now().unwrap() + 10_000_000_000, &key.digest());
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            cache
                .write_staged(key.id, &bytes, |stage| {
                    if stage == WriteStage::HalfCopied {
                        panic!("test writer panic")
                    }
                })
                .unwrap();
        }));
        assert!(result.is_err());
        assert_eq!(cache.get(key.id, None).unwrap(), None);
        cache.insert(&key, 30.0).unwrap();
        {
            let _guard = cache.lock_slot(0).unwrap().unwrap();
            // SAFETY: test-only corruption under the exclusive slot guard.
            unsafe { *cache.slot(0).add(SLOT_HEADER + 20) ^= 1 };
        }
        assert_eq!(cache.get(key.id, None).unwrap(), None);
        cache.insert(&key, 30.0).unwrap();
        let other = Store::open(&fixture.1, 1).unwrap();
        assert_eq!(other.get(key.id, None).unwrap(), Some(key));
    }
}
