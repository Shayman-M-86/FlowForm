"""FAKE feature showing how a service instance is constructed and injected.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete this package, its
router in ``app/api/routers.py``, its construction in ``app/core/app.py``,
``app/capabilities/fake_encryption/``, ``app/integrations/fake_kms.py``, its
operations in flowcheck's ``system.toml`` and ``tests/test_fake_encryption.py``
(grep "fake-encryption-demo").

The chain, constructed once at startup in dependency order::

    FakeKMSClient (integration)
      -> FakeEncryption (capability; consumes the client)
        -> FakeEncryptionService (feature service; consumes the capability)
        -> registered as the "fake_encryption_service" dependency
          -> injected into each route handler by parameter name
"""
