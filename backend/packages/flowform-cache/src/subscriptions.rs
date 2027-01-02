//! Each topic hashes to one bounded bucket. Leases reclaim dead workers even
//! when nobody publishes to their topic again. Only routing metadata is shared.
use std::io;

use pyo3::prelude::*;
use sha2::{Digest, Sha256};

use crate::error;
use crate::memory::{self, Layout, MUTEX_SIZE, Mapping};

#[repr(C)]
#[derive(Clone, Copy)]
struct Lease {
    topic: [u8; 32],
    worker: u64,
    expires: u64,
    missed: u64,
}

const BUCKETS: usize = 256;
const LEASES: usize = 64;
const TTL_NS: u64 = 120_000_000_000;
type Bucket = [Lease; LEASES];
const STRIDE: usize = (MUTEX_SIZE + size_of::<Bucket>()).next_multiple_of(64);

#[pyclass(frozen, module = "flowform_cache._native")]
pub struct SubscriptionRegistry {
    mapping: Mapping,
}

impl SubscriptionRegistry {
    fn bucket<T>(
        &self,
        topic: &str,
        visit: impl FnOnce(&mut Bucket, [u8; 32], u64) -> io::Result<T>,
    ) -> io::Result<T> {
        let digest: [u8; 32] = Sha256::digest(topic).into();
        let index = usize::from(digest[0]);
        let (_guard, slot) = self
            .mapping
            .lock_slot(index)?
            .ok_or(io::ErrorKind::WouldBlock)?;
        // SAFETY: only integer fields, zero is valid, and the reference stays
        // inside this call while the process-shared mutex is held.
        visit(
            unsafe { &mut *slot.add(MUTEX_SIZE).cast::<Bucket>() },
            digest,
            memory::now()?,
        )
    }
}

#[pymethods]
impl SubscriptionRegistry {
    #[new]
    fn new(name: &str) -> PyResult<Self> {
        let layout = Layout {
            namespace: "flowform-live-v2",
            magic: b"FFWATCH2",
            stride: STRIDE,
            record_size: size_of::<Lease>(),
        };
        Ok(Self {
            mapping: memory::open(name, BUCKETS, layout).map_err(error)?,
        })
    }

    /// Start or renew a lease. True means a message was missed since the last renewal.
    fn subscribe(&self, topic: &str, worker: u64) -> PyResult<bool> {
        self.bucket(topic, |leases, digest, now| {
            let index = leases
                .iter()
                .position(|r| r.topic == digest && r.worker == worker)
                .or_else(|| leases.iter().position(|r| r.expires <= now))
                .ok_or_else(|| io::Error::other("live subscription bucket is full"))?;
            let lease = Lease {
                topic: digest,
                worker,
                expires: now + TTL_NS,
                missed: 0,
            };
            let previous = std::mem::replace(&mut leases[index], lease);
            Ok(previous.worker == worker && previous.missed != 0)
        })
        .map_err(error)
    }

    fn unsubscribe(&self, topic: &str, worker: u64) -> PyResult<()> {
        self.bucket(topic, |leases, digest, _| {
            if let Some(row) = leases
                .iter_mut()
                .find(|r| r.topic == digest && r.worker == worker)
            {
                row.expires = 0;
            }
            Ok(())
        })
        .map_err(error)
    }

    fn mark_missed(&self, topic: &str, worker: u64) -> PyResult<()> {
        self.bucket(topic, |leases, digest, _| {
            if let Some(row) = leases
                .iter_mut()
                .find(|r| r.topic == digest && r.worker == worker)
            {
                row.missed = 1;
            }
            Ok(())
        })
        .map_err(error)
    }

    fn watchers(&self, topic: &str) -> PyResult<Vec<u64>> {
        self.bucket(topic, |leases, digest, now| {
            Ok(leases
                .iter()
                .filter(|r| r.expires > now && r.topic == digest)
                .map(|r| r.worker)
                .collect())
        })
        .map_err(error)
    }

    fn unlink(&self) -> PyResult<()> {
        self.mapping.unlink().map_err(error)
    }
}
