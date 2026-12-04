"""TODO(fake-encryption-demo): TEMPORARY AND FAKE. Tests the fake service
instantiation demo; delete with it (grep "fake-encryption-demo")."""

from uuid import uuid4

USER = {"Authorization": f"Bearer {uuid4()}"}


def test_fake_encryption_round_trips_through_the_injected_service(feature_client):
    encrypted = feature_client.post("/fake-encryption/encrypt", json={"plaintext": "hello"}, headers=USER)
    assert encrypted.status_code == 200
    body = encrypted.json()
    assert body["key_id"] == "fake-key-1"
    assert body["ciphertext"] != "hello"

    decrypted = feature_client.post("/fake-encryption/decrypt", json={"ciphertext": body["ciphertext"]}, headers=USER)
    assert decrypted.status_code == 200
    assert decrypted.json() == {"plaintext": "hello", "fingerprint": body["fingerprint"]}


def test_fake_encryption_refuses_machine_tokens(feature_client):
    response = feature_client.post("/fake-encryption/encrypt", json={"plaintext": "x"}, headers={"Authorization": "Bearer machine"})
    assert response.status_code == 403
