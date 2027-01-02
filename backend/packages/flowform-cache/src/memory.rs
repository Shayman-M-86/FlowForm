//! Named System V shared memory: no files, directories or filesystem locks.

use std::io;
use std::ptr::{self, NonNull};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use sha2::{Digest, Sha256};

use crate::sync;

pub const MUTEX_SIZE: usize = size_of::<libc::pthread_mutex_t>().div_ceil(8) * 8;
const HEADER_SIZE: usize = 256;
const READY: u64 = 1;
const FORMAT_VERSION: u64 = 3;
const MAX_CAPACITY: usize = 1_000_000;
const MAX_LENGTH: usize = 1 << 30;

pub fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

pub fn now() -> io::Result<u64> {
    // SAFETY: zero is a valid timespec; clock_gettime initializes it.
    let mut value: libc::timespec = unsafe { std::mem::zeroed() };
    // SAFETY: value is writable and CLOCK_BOOTTIME is supported on Linux.
    if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut value) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(value.tv_sec as u64 * 1_000_000_000 + value.tv_nsec as u64)
}

#[derive(Clone, Copy)]
pub struct Layout {
    pub namespace: &'static str,
    pub magic: &'static [u8; 8],
    pub stride: usize,
    pub record_size: usize,
}

fn header(name: &str, capacity: usize, layout: Layout) -> [u8; HEADER_SIZE] {
    let mut bytes = [0; HEADER_SIZE];
    // The first word is the atomic initialization flag, published last.
    bytes[8..16].copy_from_slice(layout.magic);
    bytes[16..24].copy_from_slice(&FORMAT_VERSION.to_le_bytes());
    bytes[24..32].copy_from_slice(&(capacity as u64).to_le_bytes());
    bytes[32..40].copy_from_slice(&(layout.stride as u64).to_le_bytes());
    bytes[40..48].copy_from_slice(&(layout.record_size as u64).to_le_bytes());
    bytes[48..56].copy_from_slice(&(size_of::<libc::pthread_mutex_t>() as u64).to_le_bytes());
    bytes[56..64].copy_from_slice(&(name.len() as u64).to_le_bytes());
    bytes[64..64 + name.len()].copy_from_slice(name.as_bytes());
    bytes
}

pub struct Mapping {
    pointer: NonNull<u8>,
    pub capacity: usize,
    stride: usize,
    id: libc::c_int,
}

// SAFETY: Store accesses payload only under process-shared slot mutexes. The
// header is published before slots are used; shared references never escape.
// A System V segment cannot be resized while attached.
unsafe impl Send for Mapping {}
unsafe impl Sync for Mapping {}

impl Mapping {
    /// The caller may access the returned slot only while holding the guard.
    pub fn lock_slot(&self, index: usize) -> io::Result<Option<(sync::SlotGuard<'_>, *mut u8)>> {
        assert!(index < self.capacity);
        // SAFETY: the mapping owns capacity initialized slots of this stride.
        let slot = unsafe { self.pointer.as_ptr().add(HEADER_SIZE + index * self.stride) };
        let Some(mut guard) = (unsafe { sync::SlotGuard::try_acquire(slot.cast())? }) else {
            return Ok(None);
        };
        if guard.abandoned {
            // Interrupted writes invalidate the payload before mutex recovery.
            unsafe { ptr::write_bytes(slot.add(MUTEX_SIZE), 0, self.stride - MUTEX_SIZE) };
            guard.recovered()?;
        }
        Ok(Some((guard, slot)))
    }

    /// Remove the name; existing attachments remain valid until their last drop.
    /// Only deployment teardown should call this, after workers stop opening it.
    pub fn unlink(&self) -> io::Result<()> {
        // SAFETY: IPC_RMID takes a segment ID and ignores the pointer.
        if unsafe { libc::shmctl(self.id, libc::IPC_RMID, ptr::null_mut()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
}

impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: this object owns one attachment at precisely this address.
        unsafe { libc::shmdt(self.pointer.as_ptr().cast()) };
    }
}

pub fn open(name: &str, capacity: usize, layout: Layout) -> io::Result<Mapping> {
    if name.is_empty()
        || name.len() > 64
        || !name.as_bytes()[0].is_ascii_alphanumeric()
        || !name
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
    {
        return Err(invalid(
            "name must contain 1 to 64 ASCII letters, digits, underscores or hyphens, starting with a letter or digit",
        ));
    }
    if !(1..=MAX_CAPACITY).contains(&capacity) {
        return Err(invalid("capacity must be between 1 and 1000000"));
    }
    let length = capacity
        .checked_mul(layout.stride)
        .and_then(|n| n.checked_add(HEADER_SIZE))
        .filter(|&n| n <= MAX_LENGTH)
        .ok_or_else(|| invalid("mapping must not exceed 1 GiB"))?;
    // System V keys are finite. Include UID and a package namespace, then verify
    // the full name and geometry in the header to reject hash collisions.
    // SAFETY: geteuid has no preconditions.
    let uid = unsafe { libc::geteuid() };
    let hash = Sha256::digest(format!("{}:{uid}:{name}", layout.namespace));
    let key =
        (u32::from_le_bytes(hash[..4].try_into().unwrap()) & 0x7fff_ffff).max(1) as libc::key_t;
    // SAFETY: shmget accepts integer arguments and zero-initializes new memory.
    let mut id = unsafe { libc::shmget(key, length, libc::IPC_CREAT | libc::IPC_EXCL | 0o600) };
    let created = id >= 0;
    if !created {
        let error = io::Error::last_os_error();
        if error.raw_os_error() != Some(libc::EEXIST) {
            return Err(error);
        }
        // SAFETY: size 1 permits opening before explicitly validating geometry.
        id = unsafe { libc::shmget(key, 1, 0o600) };
        if id < 0 {
            return Err(io::Error::last_os_error());
        }
    }
    let result = attach(id, created, name, capacity, length, uid, layout);
    if created && result.is_err() {
        // SAFETY: remove only the segment this call created.
        unsafe { libc::shmctl(id, libc::IPC_RMID, ptr::null_mut()) };
    }
    result
}

fn attach(
    id: libc::c_int,
    created: bool,
    name: &str,
    capacity: usize,
    length: usize,
    uid: libc::uid_t,
    layout: Layout,
) -> io::Result<Mapping> {
    // SAFETY: zero is a valid shmid_ds; IPC_STAT fills it.
    let mut metadata: libc::shmid_ds = unsafe { std::mem::zeroed() };
    // SAFETY: metadata is writable for this call.
    if unsafe { libc::shmctl(id, libc::IPC_STAT, &mut metadata) } != 0 {
        return Err(io::Error::last_os_error());
    }
    if metadata.shm_perm.uid != uid
        || metadata.shm_perm.cuid != uid
        || metadata.shm_perm.mode & 0o777 != 0o600
    {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "cache shared memory must be owner-only (0600)",
        ));
    }
    if metadata.shm_segsz != length {
        return Err(invalid("cache length or capacity mismatch"));
    }
    // SAFETY: attach a validated segment at an OS-selected page-aligned address.
    let address = unsafe { libc::shmat(id, ptr::null(), 0) };
    if address == libc::MAP_FAILED {
        return Err(io::Error::last_os_error());
    }
    let mapping = Mapping {
        pointer: NonNull::new(address.cast())
            .ok_or_else(|| invalid("null shared memory address"))?,
        id,
        capacity,
        stride: layout.stride,
    };
    // SAFETY: aligned storage, at least HEADER_SIZE bytes; this word is accessed
    // atomically only, and shmget initially zeroes it.
    let ready = unsafe { AtomicU64::from_ptr(mapping.pointer.as_ptr().cast()) };
    let expected = header(name, capacity, layout);
    if created {
        // SAFETY: only the creator writes the header; openers wait on ready.
        unsafe {
            ptr::copy_nonoverlapping(
                expected.as_ptr().add(8),
                mapping.pointer.as_ptr().add(8),
                HEADER_SIZE - 8,
            );
        }
        for index in 0..capacity {
            // SAFETY: each mutex is aligned, inside its slot, and initialized
            // once before the release publication below.
            unsafe {
                sync::initialize(
                    mapping
                        .pointer
                        .as_ptr()
                        .add(HEADER_SIZE + index * layout.stride)
                        .cast(),
                )?;
            }
        }
        ready.store(READY, Ordering::Release);
    } else {
        let deadline = Instant::now() + Duration::from_secs(1);
        while ready.load(Ordering::Acquire) != READY {
            if Instant::now() >= deadline {
                return Err(io::Error::new(
                    io::ErrorKind::WouldBlock,
                    "cache initialization is incomplete",
                ));
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        let mut actual = [0; HEADER_SIZE];
        // SAFETY: the header is immutable after READY. Exclude the atomic word
        // from this copy; no Rust reference to shared payload is created.
        unsafe {
            ptr::copy_nonoverlapping(
                mapping.pointer.as_ptr().add(8),
                actual.as_mut_ptr().add(8),
                HEADER_SIZE - 8,
            );
        }
        if actual != expected {
            return Err(invalid("cache name, layout or capacity mismatch"));
        }
    }
    Ok(mapping)
}
