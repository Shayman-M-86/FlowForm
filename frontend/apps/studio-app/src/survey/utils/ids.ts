const CROCKFORD_BASE32 = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'

export type TypedUlid<Prefix extends string> = `${Prefix}_${string}`

export type SectionId = TypedUlid<'section'>
export type BlockId = TypedUlid<'block'>
export type FieldId = TypedUlid<'field'>
export type OptionId = TypedUlid<'option'>
export type RuleId = TypedUlid<'rule'>

export type DocumentIdPrefix = 'section' | 'block' | 'field' | 'option' | 'rule'

const ULID_PATTERN = '[0-9A-HJKMNP-TV-Z]{26}'

/** Returns whether a value is a canonical, typed ULID for the given prefix. */
export function isTypedUlid<Prefix extends string>(
  value: string,
  prefix: Prefix,
): value is TypedUlid<Prefix> {
  return new RegExp(`^${prefix}_${ULID_PATTERN}$`).test(value)
}

function encodeTime(timestamp: number): string {
  let value = timestamp
  let encoded = ''
  for (let index = 0; index < 10; index += 1) {
    encoded = CROCKFORD_BASE32[value % 32] + encoded
    value = Math.floor(value / 32)
  }
  return encoded
}

function randomBytes(length: number): Uint8Array {
  const bytes = new Uint8Array(length)
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    return crypto.getRandomValues(bytes)
  }

  for (let index = 0; index < length; index += 1) {
    bytes[index] = Math.floor(Math.random() * 256)
  }
  return bytes
}

function encodeRandom(): string {
  const bytes = randomBytes(10)
  let encoded = ''
  let buffer = 0
  let bits = 0

  for (const byte of bytes) {
    buffer = (buffer << 8) | byte
    bits += 8
    while (bits >= 5) {
      bits -= 5
      encoded += CROCKFORD_BASE32[(buffer >>> bits) & 31]
      buffer &= (1 << bits) - 1
    }
  }

  return encoded
}

/** Generates a typed ULID with a sortable timestamp and 80 bits of entropy. */
export function uid<Prefix extends string>(prefix: Prefix): TypedUlid<Prefix> {
  return `${prefix}_${encodeTime(Date.now())}${encodeRandom()}`
}

/**
 * A readable export key derived from a prompt, e.g. "Do you smoke?" ->
 * "do_you_smoke". Keys are for humans reading exported data; field ids remain
 * the actual answer identity.
 */
export function slugifyKey(text: string, fallback = 'field'): string {
  const slug = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40)

  return slug || fallback
}

/** Ensures a key is unique within the survey by appending a counter. */
export function uniqueKey(base: string, taken: Set<string>): string {
  if (!taken.has(base)) return base
  let counter = 2
  while (taken.has(`${base}_${counter}`)) counter += 1
  return `${base}_${counter}`
}
