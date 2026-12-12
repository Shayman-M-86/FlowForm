//! Fixed records for the survey encryption and linkage public keys (profile 1).

use std::io;

use sha2::{Digest, Sha256};

use crate::memory;

pub const PUBLIC_KEY_SIZE: usize = 1216;
pub const MUTEX_SIZE: usize = size_of::<libc::pthread_mutex_t>().div_ceil(8) * 8;
pub const SLOT_HEADER: usize = MUTEX_SIZE + 8;
pub const PAYLOAD_SIZE: usize = 20 + 2 * PUBLIC_KEY_SIZE + 32;
pub const SLOT_SIZE: usize = (SLOT_HEADER + PAYLOAD_SIZE).div_ceil(64) * 64;
const ENCRYPTION: std::ops::Range<usize> = 20..20 + PUBLIC_KEY_SIZE;
const LINKAGE: std::ops::Range<usize> = ENCRYPTION.end..ENCRYPTION.end + PUBLIC_KEY_SIZE;
const DIGEST: std::ops::Range<usize> = LINKAGE.end..PAYLOAD_SIZE;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Identifier {
    pub survey_id: u64,
    pub key_version: u16,
}

impl Identifier {
    pub fn new(survey_id: u64, key_version: u16) -> io::Result<Self> {
        if survey_id == 0
            || survey_id > i64::MAX as u64
            || key_version == 0
            || key_version > i16::MAX as u16
        {
            return Err(memory::invalid(
                "survey_id and key_version must be positive database identifiers",
            ));
        }
        Ok(Self {
            survey_id,
            key_version,
        })
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PublicKeys {
    pub id: Identifier,
    pub protocol_version: u16,
    pub encryption: [u8; PUBLIC_KEY_SIZE],
    pub linkage: [u8; PUBLIC_KEY_SIZE],
}

impl PublicKeys {
    pub fn new(
        id: Identifier,
        protocol_version: u16,
        encryption: &[u8],
        linkage: &[u8],
    ) -> io::Result<Self> {
        if protocol_version != 1 {
            return Err(memory::invalid(
                "survey public-key cache supports protocol_version 1",
            ));
        }
        Ok(Self {
            id,
            protocol_version,
            encryption: encryption
                .try_into()
                .map_err(|_| memory::invalid("encryption public key must be exactly 1216 bytes"))?,
            linkage: linkage
                .try_into()
                .map_err(|_| memory::invalid("linkage public key must be exactly 1216 bytes"))?,
        })
    }

    /// Signed-token integrity fingerprint; never used for table lookup.
    pub fn digest(&self) -> [u8; 32] {
        let mut digest = Sha256::new();
        // Preserve the access token's canonical MessagePack fingerprint without
        // allocating or serializing in Python: a five-item array, three positive
        // integers, then the two fixed-length binary public keys.
        digest.update([0x95]);
        digest_integer(&mut digest, self.id.survey_id);
        digest_integer(&mut digest, u64::from(self.id.key_version));
        digest_integer(&mut digest, u64::from(self.protocol_version));
        digest.update([0xc5, 0x04, 0xc0]); // bin16, 1216 bytes
        digest.update(self.encryption);
        digest.update([0xc5, 0x04, 0xc0]);
        digest.update(self.linkage);
        digest.finalize().into()
    }

    pub fn encode(&self, expires: u64, digest: &[u8; 32]) -> [u8; PAYLOAD_SIZE] {
        let mut bytes = [0; PAYLOAD_SIZE];
        bytes[..8].copy_from_slice(&self.id.survey_id.to_le_bytes());
        bytes[8..10].copy_from_slice(&self.id.key_version.to_le_bytes());
        bytes[10..12].copy_from_slice(&self.protocol_version.to_le_bytes());
        bytes[12..20].copy_from_slice(&expires.to_le_bytes());
        bytes[ENCRYPTION].copy_from_slice(&self.encryption);
        bytes[LINKAGE].copy_from_slice(&self.linkage);
        bytes[DIGEST].copy_from_slice(digest);
        bytes
    }

    pub fn matches(bytes: &[u8; PAYLOAD_SIZE], id: Identifier) -> bool {
        bytes[..8] == id.survey_id.to_le_bytes() && bytes[8..10] == id.key_version.to_le_bytes()
    }

    pub fn decode(
        bytes: &[u8; PAYLOAD_SIZE],
        id: Identifier,
        now: u64,
        expected: Option<&[u8; 32]>,
    ) -> Option<Self> {
        if !Self::matches(bytes, id) || now >= u64::from_le_bytes(bytes[12..20].try_into().ok()?) {
            return None;
        }
        let keys = Self::new(
            id,
            u16::from_le_bytes(bytes[10..12].try_into().ok()?),
            &bytes[ENCRYPTION],
            &bytes[LINKAGE],
        )
        .ok()?;
        let digest = keys.digest();
        if bytes[DIGEST] != digest || expected.is_some_and(|signed| *signed != digest) {
            return None;
        }
        Some(keys)
    }
}

fn digest_integer(digest: &mut Sha256, value: u64) {
    if value <= 0x7f {
        digest.update([value as u8]);
    } else if value <= u8::MAX as u64 {
        digest.update([0xcc, value as u8]);
    } else if value <= u16::MAX as u64 {
        digest.update([0xcd]);
        digest.update((value as u16).to_be_bytes());
    } else if value <= u32::MAX as u64 {
        digest.update([0xce]);
        digest.update((value as u32).to_be_bytes());
    } else {
        digest.update([0xcf]);
        digest.update(value.to_be_bytes());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn identities_expiry_and_signed_keys_are_checked() {
        let id = Identifier::new(42, 1).unwrap();
        let keys = PublicKeys::new(id, 1, &[7; PUBLIC_KEY_SIZE], &[8; PUBLIC_KEY_SIZE]).unwrap();
        let mut bytes = keys.encode(100, &keys.digest());
        assert_eq!(
            PublicKeys::decode(&bytes, id, 99, Some(&keys.digest())),
            Some(keys)
        );
        assert_eq!(PublicKeys::decode(&bytes, id, 100, None), None);
        assert_eq!(
            PublicKeys::decode(&bytes, Identifier::new(43, 1).unwrap(), 1, None),
            None
        );
        assert_eq!(PublicKeys::decode(&bytes, id, 1, Some(&[0; 32])), None);
        bytes[ENCRYPTION.start] ^= 1;
        assert_eq!(PublicKeys::decode(&bytes, id, 1, None), None);
    }
}
