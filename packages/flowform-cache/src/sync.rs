//! Linux open-file-description locks; all hot-path acquisitions are nonblocking.

use std::fs::File;
use std::io;
use std::os::fd::AsRawFd;
use std::sync::atomic::{Ordering, fence};
use std::time::{Duration, Instant};

pub struct FileLock<'a> {
    file: &'a File,
    offset: i64,
}

fn change(file: &File, offset: i64, kind: libc::c_short) -> io::Result<bool> {
    // SAFETY: all-zero is a valid initial flock; the following assignments define
    // every field used by F_OFD_SETLK. OFD locks require l_pid == 0.
    let mut lock: libc::flock = unsafe { std::mem::zeroed() };
    lock.l_type = kind;
    lock.l_whence = libc::SEEK_SET as libc::c_short;
    lock.l_start = offset;
    lock.l_len = 1;
    // SAFETY: file is live and lock points to a valid flock for this syscall.
    if unsafe { libc::fcntl(file.as_raw_fd(), libc::F_OFD_SETLK, &lock) } == 0 {
        return Ok(true);
    }
    let error = io::Error::last_os_error();
    match error.raw_os_error() {
        Some(libc::EAGAIN | libc::EACCES | libc::EINTR) => Ok(false),
        _ => Err(error),
    }
}

impl<'a> FileLock<'a> {
    pub fn try_acquire(file: &'a File, offset: i64, write: bool) -> io::Result<Option<Self>> {
        let kind = if write { libc::F_WRLCK } else { libc::F_RDLCK };
        if change(file, offset, kind as libc::c_short)? {
            fence(Ordering::Acquire);
            Ok(Some(Self { file, offset }))
        } else {
            Ok(None)
        }
    }

    pub fn initialize(file: &'a File) -> io::Result<Self> {
        let deadline = Instant::now() + Duration::from_secs(1);
        loop {
            if let Some(guard) = Self::try_acquire(file, 0, true)? {
                return Ok(guard);
            }
            if Instant::now() >= deadline {
                return Err(io::Error::new(
                    io::ErrorKind::WouldBlock,
                    "cache initialization is busy",
                ));
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }
}

impl Drop for FileLock<'_> {
    fn drop(&mut self) {
        fence(Ordering::Release);
        // A failed unlock leaves a slot unavailable to other descriptors; it
        // cannot publish an invalid record. Closing the descriptor also unlocks.
        let _ = change(self.file, self.offset, libc::F_UNLCK as libc::c_short);
    }
}
