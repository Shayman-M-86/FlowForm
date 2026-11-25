//! Fixed-size records. Shared payload bytes are accessed only under slot locks.

use std::ops::Range;

use sha2::{Digest, Sha256};

pub const SLOT_SIZE: usize = 128;
/// Bytes before the payload in each slot: the atomic publication flag.
pub const FLAG_SIZE: usize = 8;
pub const PAYLOAD_SIZE: usize = 104;
pub const COMMITTED: u64 = 0x46464b4559433031;
pub type Key = [u8; 32];
pub type Identifier = [u8; 32];

/// Payload layout, relative to the start of the payload (after the flag).
pub const ID: Range<usize> = 0..32;
const KEY: Range<usize> = 32..64;
const EXPIRES: Range<usize> = 64..72;
const CHECKSUM: Range<usize> = 72..PAYLOAD_SIZE;

const _: () = assert!(FLAG_SIZE + PAYLOAD_SIZE <= SLOT_SIZE);
const _: () = assert!(CHECKSUM.end - CHECKSUM.start == 32);

pub fn identifier(value: &str) -> Result<Identifier, &'static str> {
    if value.is_empty() || value.len() > 4096 {
        return Err("identifier must contain 1 to 4096 UTF-8 bytes");
    }
    Ok(Sha256::digest(value.as_bytes()).into())
}

pub fn encode(identifier: &Identifier, key: &Key, expires: u64) -> [u8; PAYLOAD_SIZE] {
    let mut payload = [0; PAYLOAD_SIZE];
    payload[ID].copy_from_slice(identifier);
    payload[KEY].copy_from_slice(key);
    payload[EXPIRES].copy_from_slice(&expires.to_le_bytes());
    let checksum = Sha256::digest(&payload[..CHECKSUM.start]);
    payload[CHECKSUM].copy_from_slice(&checksum);
    payload
}

pub fn decode(payload: &[u8; PAYLOAD_SIZE], identifier: &Identifier, now: u64) -> Option<Key> {
    if payload[ID] != identifier[..]
        || Sha256::digest(&payload[..CHECKSUM.start])[..] != payload[CHECKSUM]
    {
        return None;
    }
    let expires = u64::from_le_bytes(*payload[EXPIRES].first_chunk()?);
    if now >= expires {
        return None;
    }
    payload[KEY].first_chunk().copied()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn altered_values_and_wrong_identifiers_are_misses() {
        let id = identifier("tenant/1/key/2").unwrap();
        let mut payload = encode(&id, &[7; 32], 100);
        assert_eq!(decode(&payload, &id, 99), Some([7; 32]));
        assert_eq!(decode(&payload, &id, 100), None);
        assert_eq!(decode(&payload, &identifier("other").unwrap(), 1), None);
        payload[KEY.start] ^= 1;
        assert_eq!(decode(&payload, &id, 1), None);
    }
}
