//! Private named mappings. Initialization publishes a complete inode by rename.

use std::ffi::CString;
use std::fs::{self, DirBuilder, File};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::{DirBuilderExt, FileExt, MetadataExt};
use std::path::PathBuf;
use std::ptr::NonNull;

use sha2::{Digest, Sha256};

use crate::entry::SLOT_SIZE;
use crate::sync::FileLock;

pub const HEADER_SIZE: usize = 4096;
const MAGIC: &[u8; 8] = b"FFKEY001";
const MAX_CAPACITY: usize = 1_000_000;
/// Version 2 dropped the header checksum: `open` compares every header byte.
const FORMAT_VERSION: u64 = 2;

pub fn now() -> io::Result<u64> {
    // SAFETY: zero is a valid timespec and clock_gettime initializes it.
    let mut value: libc::timespec = unsafe { std::mem::zeroed() };
    // SAFETY: value is a valid, writable timespec.
    if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut value) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(value.tv_sec as u64 * 1_000_000_000 + value.tv_nsec as u64)
}

pub fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

fn c_name(name: &str) -> io::Result<CString> {
    CString::new(name).map_err(|_| invalid("invalid file name"))
}

fn private_file(directory: &File, name: &str, flags: i32) -> io::Result<File> {
    let name = c_name(name)?;
    // SAFETY: the directory descriptor and C string are live. O_NOFOLLOW and
    // openat anchor access to the already-validated private directory.
    let fd = unsafe {
        libc::openat(
            directory.as_raw_fd(),
            name.as_ptr(),
            flags | libc::O_RDWR | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            0o600,
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: openat returned a new owned descriptor.
    let file = unsafe { File::from_raw_fd(fd) };
    let meta = file.metadata()?;
    // SAFETY: geteuid has no preconditions and cannot fail.
    if !meta.is_file()
        || meta.uid() != unsafe { libc::geteuid() }
        || meta.mode() & 0o777 != 0o600
        || meta.nlink() != 1
    {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "cache files must be owner-only regular files with one link",
        ));
    }
    Ok(file)
}

fn directory(path: Option<PathBuf>) -> io::Result<File> {
    // SAFETY: geteuid has no preconditions and cannot fail.
    let euid = unsafe { libc::geteuid() };
    let path = path.unwrap_or_else(|| PathBuf::from(format!("/dev/shm/flowform-keys-{euid}")));
    match DirBuilder::new().mode(0o700).create(&path) {
        Ok(()) => (),
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => (),
        Err(error) => return Err(error),
    }
    use std::os::unix::fs::OpenOptionsExt;
    let dir = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(path)?;
    let meta = dir.metadata()?;
    if meta.uid() != euid || meta.mode() & 0o777 != 0o700 {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "cache directory must be owner-only (0700)",
        ));
    }
    // A directory override is for another private tmpfs mount, not for storing
    // plaintext keys in a persistent filesystem.
    // SAFETY: zero is a valid statfs and fstatfs initializes it.
    let mut filesystem: libc::statfs = unsafe { std::mem::zeroed() };
    // SAFETY: dir is a live descriptor and filesystem is a valid, writable statfs.
    if unsafe { libc::fstatfs(dir.as_raw_fd(), &mut filesystem) } != 0 {
        return Err(io::Error::last_os_error());
    }
    if filesystem.f_type != libc::TMPFS_MAGIC {
        return Err(invalid("cache directory must be on a tmpfs filesystem"));
    }
    Ok(dir)
}

fn header(capacity: usize) -> io::Result<[u8; HEADER_SIZE]> {
    let mut bytes = [0; HEADER_SIZE];
    bytes[..8].copy_from_slice(MAGIC);
    bytes[8..16].copy_from_slice(&FORMAT_VERSION.to_le_bytes());
    bytes[16..24].copy_from_slice(&(capacity as u64).to_le_bytes());
    bytes[24..32].copy_from_slice(&(SLOT_SIZE as u64).to_le_bytes());
    // Shared timestamps are valid only in the same host boot.
    bytes[32..64].copy_from_slice(&Sha256::digest(fs::read(
        "/proc/sys/kernel/random/boot_id",
    )?));
    Ok(bytes)
}

fn create_data(
    dir: &File,
    name: &str,
    bytes: &[u8; HEADER_SIZE],
    length: usize,
) -> io::Result<File> {
    // SAFETY: getpid has no preconditions and cannot fail.
    let pid = unsafe { libc::getpid() };
    let temporary = format!(".{name}.{pid}-{}.tmp", now()?);
    let file = private_file(dir, &temporary, libc::O_CREAT | libc::O_EXCL)?;
    let result = (|| {
        // Reserve all pages before publication so ENOSPC is an exception here,
        // rather than a later SIGBUS from writing an unallocated tmpfs page.
        // SAFETY: file is a live descriptor; posix_fallocate takes no pointers.
        let error = unsafe { libc::posix_fallocate(file.as_raw_fd(), 0, length as libc::off_t) };
        if error != 0 {
            return Err(io::Error::from_raw_os_error(error));
        }
        file.write_all_at(bytes, 0)?;
        let source = c_name(&temporary)?;
        let destination = c_name(&format!("{name}.map"))?;
        // SAFETY: dir is a live descriptor and both C strings outlive the call.
        if unsafe {
            libc::renameat(
                dir.as_raw_fd(),
                source.as_ptr(),
                dir.as_raw_fd(),
                destination.as_ptr(),
            )
        } != 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    })();
    if result.is_err() {
        let temporary = c_name(&temporary)?;
        // SAFETY: dir is a live descriptor and temporary outlives the call. This
        // is best-effort cleanup; the original error is returned below.
        unsafe {
            libc::unlinkat(dir.as_raw_fd(), temporary.as_ptr(), 0);
        }
    }
    result?;
    Ok(file)
}

pub struct Mapping {
    pub pointer: NonNull<u8>,
    length: usize,
}

// SAFETY: only table::Store accesses the raw mapping, under both a local slot
// mutex and an OFD slot lock. No slice/reference to shared payload is exposed.
// Header geometry is checked before mapping and cached in Store; the package
// never resizes or unlinks a published inode. Other processes must obey the same
// protocol and must not truncate the files (the same-UID trust boundary).
unsafe impl Send for Mapping {}
unsafe impl Sync for Mapping {}

impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: this object owns this exact mapping, with no surviving Store.
        unsafe {
            libc::munmap(self.pointer.as_ptr().cast(), self.length);
        }
    }
}

pub fn open(name: &str, capacity: usize, path: Option<PathBuf>) -> io::Result<(Mapping, File)> {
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
    let dir = directory(path)?;
    let lock = private_file(&dir, &format!("{name}.lock"), libc::O_CREAT)?;
    let guard = FileLock::initialize(&lock)?;
    let expected = header(capacity)?;
    let length = HEADER_SIZE + capacity * SLOT_SIZE;
    let file = match private_file(&dir, &format!("{name}.map"), 0) {
        Ok(file) => file,
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            create_data(&dir, name, &expected, length)?
        }
        Err(error) => return Err(error),
    };
    let mut actual = [0; HEADER_SIZE];
    if file.metadata()?.len() != length as u64 {
        return Err(invalid("cache length or capacity mismatch"));
    }
    file.read_exact_at(&mut actual, 0)?;
    if actual != expected {
        return Err(invalid("cache layout, capacity or boot mismatch"));
    }
    // SAFETY: exact file length/header are validated; published files are never
    // resized. Shared access is confined to locked raw copies and atomic flags.
    let pointer = unsafe {
        libc::mmap(
            std::ptr::null_mut(),
            length,
            libc::PROT_READ | libc::PROT_WRITE,
            libc::MAP_SHARED,
            file.as_raw_fd(),
            0,
        )
    };
    if pointer == libc::MAP_FAILED {
        return Err(io::Error::last_os_error());
    }
    let mapping = Mapping {
        pointer: NonNull::new(pointer.cast()).expect("non-null Linux mapping"),
        length,
    };
    // Exclude the mapping from core dumps. Returned Python byte copies have their
    // own lifetimes and are not covered by this advice.
    // SAFETY: pointer/length describe the mapping just created above.
    if unsafe { libc::madvise(pointer, length, libc::MADV_DONTDUMP) } != 0 {
        return Err(io::Error::last_os_error());
    }
    drop(guard);
    Ok((mapping, lock))
}
