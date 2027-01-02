//! Nonblocking process-shared robust mutexes embedded in shared memory.

use std::io;

fn check(code: libc::c_int) -> io::Result<()> {
    if code == 0 {
        Ok(())
    } else {
        Err(io::Error::from_raw_os_error(code))
    }
}

/// # Safety
/// The mutex must be aligned, writable and never previously initialized. No
/// other process may use it until memory::open publishes initialization.
pub unsafe fn initialize(mutex: *mut libc::pthread_mutex_t) -> io::Result<()> {
    // SAFETY: zero is a valid attribute buffer; init initializes it.
    let mut attr: libc::pthread_mutexattr_t = unsafe { std::mem::zeroed() };
    // SAFETY: attr is a live writable buffer.
    check(unsafe { libc::pthread_mutexattr_init(&mut attr) })?;
    let result = (|| {
        // SAFETY: attr was initialized above and is exclusively owned here.
        check(unsafe {
            libc::pthread_mutexattr_setpshared(&mut attr, libc::PTHREAD_PROCESS_SHARED)
        })?;
        // SAFETY: attr is initialized and robust mutexes are supported on Linux.
        check(unsafe { libc::pthread_mutexattr_setrobust(&mut attr, libc::PTHREAD_MUTEX_ROBUST) })?;
        // SAFETY: caller guarantees an unpublished valid mutex location.
        check(unsafe { libc::pthread_mutex_init(mutex, &attr) })
    })();
    // SAFETY: attr is initialized and no longer used.
    unsafe { libc::pthread_mutexattr_destroy(&mut attr) };
    result
}

pub struct SlotGuard<'mapping> {
    mutex: *mut libc::pthread_mutex_t,
    pub abandoned: bool,
    // Unlock must run in the thread that acquired the mutex.
    _thread: std::marker::PhantomData<(&'mapping libc::pthread_mutex_t, std::rc::Rc<()>)>,
}

impl SlotGuard<'_> {
    /// # Safety
    /// The mutex must be initialized and its mapping must outlive the guard.
    pub unsafe fn try_acquire(mutex: *mut libc::pthread_mutex_t) -> io::Result<Option<Self>> {
        // SAFETY: caller guarantees a live initialized mutex.
        let code = unsafe { libc::pthread_mutex_trylock(mutex) };
        if code == libc::EBUSY {
            return Ok(None);
        }
        if code != libc::EOWNERDEAD {
            check(code)?;
        }
        Ok(Some(Self {
            mutex,
            abandoned: code == libc::EOWNERDEAD,
            _thread: std::marker::PhantomData,
        }))
    }

    /// Call after invalidating an abandoned owner's record. If recovery is
    /// interrupted, the next owner repeats it before making the mutex consistent.
    pub fn recovered(&mut self) -> io::Result<()> {
        // SAFETY: this thread owns this mutex after EOWNERDEAD.
        check(unsafe { libc::pthread_mutex_consistent(self.mutex) })?;
        self.abandoned = false;
        Ok(())
    }
}

impl Drop for SlotGuard<'_> {
    fn drop(&mut self) {
        // SAFETY: this guard owns the mutex in this thread and never outlives
        // the Store call that acquired it.
        unsafe { libc::pthread_mutex_unlock(self.mutex) };
    }
}
