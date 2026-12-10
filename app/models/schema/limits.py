"""Every size and range limit: shared text lengths, the survey document's and
the submission protocol's."""

# Shared string lengths, used by the types in ``types.py``.
SHORT_TEXT = 100
MEDIUM_TEXT = 255
LONG_TEXT = 2_000

# Survey document.
LONG_STRING_MAX = 10_000
COLLECTION_MAX = 100
# Answerable fields in one survey; a submission answers at most this many.
MAX_FIELDS = 1_000
MAX_SAFE_INTEGER = 2**53 - 1
SURVEY_BLOCKS_MAX = 1_000
READABLE_ID_MAX = 128
PROMPT_MAX = 1_000
TITLE_MAX = 200
FIELD_KEY_MIN, FIELD_KEY_MAX = 1, 2**16 - 1
ITEM_KEY_MIN, ITEM_KEY_MAX = 0, 2**8 - 1

# Submission protocol.
MAX_REQUEST_BYTES = 2_097_152
MAX_REVISION = 2**63 - 1
# Bounds on compiled definition decoding and decompression.
MAX_DEFINITIONS_CLAIM = 184_320
MAX_DEFINITIONS_BYTES = 1_048_576
