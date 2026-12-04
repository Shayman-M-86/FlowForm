"""FAKE capability for the fake encryption demo.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete with the rest of the
demo (grep "fake-encryption-demo"). Nothing here is cryptography; the real
encryption capability is ``app/capabilities/encryption``.

``encryption.FakeEncryption`` is one capability: everything encryption-related
a feature needs (encrypt, decrypt, fingerprint) behind one instance, which
consumes the fake KMS client.
"""
