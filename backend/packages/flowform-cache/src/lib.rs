//! Process-shared survey key cache and live subscription registry.

#[cfg(not(all(target_os = "linux", target_has_atomic = "64")))]
compile_error!("flowform-cache requires Linux with native 64-bit atomics");

mod entry;
mod memory;
mod subscriptions;
mod sync;
mod table;

use std::io;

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
struct SurveyPublicKeyCache {
    store: table::Store,
    #[pyo3(get)]
    name: String,
    #[pyo3(get)]
    capacity: usize,
}

type KeyPair<'py> = (u16, Bound<'py, PyBytes>, Bound<'py, PyBytes>);

#[pymethods]
impl SurveyPublicKeyCache {
    #[new]
    #[pyo3(signature = (name, capacity=1_000))]
    fn new(py: Python<'_>, name: String, capacity: usize) -> PyResult<Self> {
        let store = py
            .detach(|| table::Store::open(&name, capacity))
            .map_err(error)?;
        Ok(Self {
            store,
            name,
            capacity,
        })
    }

    /// Return (protocol_version, encryption_public_key, linkage_public_key).
    /// Expired, evicted, busy, corrupted or substituted records are misses.
    #[pyo3(signature = (survey_id, key_version, *, expected_digest=None))]
    fn get<'py>(
        &self,
        py: Python<'py>,
        survey_id: u64,
        key_version: u16,
        expected_digest: Option<&[u8]>,
    ) -> PyResult<Option<KeyPair<'py>>> {
        let id = entry::Identifier::new(survey_id, key_version).map_err(error)?;
        let expected: Option<&[u8; 32]> = expected_digest
            .map(|bytes| {
                bytes
                    .try_into()
                    .map_err(|_| PyValueError::new_err("expected_digest must be exactly 32 bytes"))
            })
            .transpose()?;
        let keys = py.detach(|| self.store.get(id, expected)).map_err(error)?;
        Ok(keys.map(|keys| {
            (
                keys.protocol_version,
                PyBytes::new(py, &keys.encryption),
                PyBytes::new(py, &keys.linkage),
            )
        }))
    }

    /// Return the keys' signed-token fingerprint. A busy slot skips caching;
    /// the fingerprint still describes the caller's keys, so issuance proceeds.
    #[pyo3(signature = (survey_id, key_version, protocol_version, encryption_public_key, linkage_public_key, ttl=300.0))]
    #[allow(clippy::too_many_arguments)] // The fixed record's fields are the Python API.
    fn insert<'py>(
        &self,
        py: Python<'py>,
        survey_id: u64,
        key_version: u16,
        protocol_version: u16,
        encryption_public_key: &[u8],
        linkage_public_key: &[u8],
        ttl: f64,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let id = entry::Identifier::new(survey_id, key_version).map_err(error)?;
        let keys = entry::PublicKeys::new(
            id,
            protocol_version,
            encryption_public_key,
            linkage_public_key,
        )
        .map_err(error)?;
        let digest = py.detach(|| self.store.insert(&keys, ttl)).map_err(error)?;
        Ok(PyBytes::new(py, &digest))
    }

    fn delete(&self, py: Python<'_>, survey_id: u64, key_version: u16) -> PyResult<bool> {
        let id = entry::Identifier::new(survey_id, key_version).map_err(error)?;
        py.detach(|| self.store.delete(id)).map_err(error)
    }

    /// Deployment teardown only. Existing attached workers remain usable.
    fn unlink(&self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| self.store.unlink()).map_err(error)
    }

    fn __repr__(&self) -> String {
        format!(
            "SurveyPublicKeyCache(name={:?}, capacity={})",
            self.name, self.capacity
        )
    }
}

/// The same fingerprint as insert(), without needing a shared-memory handle.
#[pyfunction]
fn public_keys_digest<'py>(
    py: Python<'py>,
    survey_id: u64,
    key_version: u16,
    protocol_version: u16,
    encryption_public_key: &[u8],
    linkage_public_key: &[u8],
) -> PyResult<Bound<'py, PyBytes>> {
    let id = entry::Identifier::new(survey_id, key_version).map_err(error)?;
    let keys = entry::PublicKeys::new(
        id,
        protocol_version,
        encryption_public_key,
        linkage_public_key,
    )
    .map_err(error)?;
    let digest = py.detach(|| keys.digest());
    Ok(PyBytes::new(py, &digest))
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<subscriptions::SubscriptionRegistry>()?;
    module.add_class::<SurveyPublicKeyCache>()?;
    module.add_function(wrap_pyfunction!(public_keys_digest, module)?)
}
