//! Python API. Cache contention is a miss; OS/format errors remain explicit.

#[cfg(not(all(target_os = "linux", target_has_atomic = "64")))]
compile_error!("flowform-cache requires Linux with native 64-bit atomics");

mod entry;
mod memory;
mod sync;
mod table;

use std::io;
use std::path::PathBuf;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

fn error(error: io::Error) -> PyErr {
    if error.kind() == io::ErrorKind::InvalidData {
        PyValueError::new_err(error.to_string())
    } else {
        error.into()
    }
}

#[pyclass(frozen, module = "flowform_cache._native")]
struct SharedKeyCache {
    store: table::Store,
    #[pyo3(get)]
    name: String,
    #[pyo3(get)]
    capacity: usize,
}

#[pymethods]
impl SharedKeyCache {
    #[new]
    #[pyo3(signature = (name, capacity=10_000, *, directory=None))]
    fn new(
        py: Python<'_>,
        name: String,
        capacity: usize,
        directory: Option<PathBuf>,
    ) -> PyResult<Self> {
        let store = py
            .detach(|| table::Store::open(&name, capacity, directory))
            .map_err(error)?;
        Ok(Self {
            store,
            name,
            capacity,
        })
    }

    /// Return a copied key, or None for absence, expiry, contention or corruption.
    fn get<'py>(&self, py: Python<'py>, identifier: &str) -> PyResult<Option<Bound<'py, PyBytes>>> {
        let id = entry::identifier(identifier).map_err(PyValueError::new_err)?;
        let key = py.detach(|| self.store.get(&id)).map_err(error)?;
        Ok(key.map(|value| PyBytes::new(py, &value)))
    }

    /// Publish a 32-byte key. False means the slot is busy; the caller still owns
    /// its freshly fetched key and may return it without retrying the cache.
    #[pyo3(signature = (identifier, key, ttl=300.0))]
    fn set(&self, py: Python<'_>, identifier: &str, key: &[u8], ttl: f64) -> PyResult<bool> {
        let id = entry::identifier(identifier).map_err(PyValueError::new_err)?;
        let value: entry::Key = key
            .try_into()
            .map_err(|_| PyValueError::new_err("key must be exactly 32 bytes"))?;
        py.detach(|| self.store.set(&id, &value, ttl))
            .map_err(error)
    }

    /// Invalidate and wipe the matching slot. False means busy or not present.
    fn delete(&self, py: Python<'_>, identifier: &str) -> PyResult<bool> {
        let id = entry::identifier(identifier).map_err(PyValueError::new_err)?;
        py.detach(|| self.store.delete(&id)).map_err(error)
    }

    fn __repr__(&self) -> String {
        format!(
            "SharedKeyCache(name={:?}, capacity={})",
            self.name, self.capacity
        )
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<SharedKeyCache>()
}
