"""API responses: the ``msgspec.Struct`` types routes return.

Every response type is a ``msgspec.Struct`` named ``...Response``. Requests stay
Pydantic models, validated where they enter; a response is built from data the
application already holds (ORM rows, row mappings, values it computed), so it
is not validated again on the way out. Litestar encodes it with msgspec
directly, with no intermediate dictionary.

Fields reuse the shared vocabulary (``app/models/schema/types.py``) so OpenAPI
documents them as before; their Pydantic constraints are not enforced on output.
A survey document a response only passes on is sent as the JSON text it is
stored as (``stored_document``), not parsed, validated and serialised again;
a generated survey stays its validated Pydantic model. Recovery decodes
snapshots into the canonical SubmissionSnapshot and answer models, which
also supply their response schema directly.
"""

from collections.abc import Mapping
from typing import cast

import msgspec

from app.models.schema.survey_document import SurveyContent


# flowcheck: ignore[FF-C-004] every response built from a row goes through this one small function: wide use is its purpose
def from_row[R: msgspec.Struct](response: type[R], source: object) -> R:
    """``response`` with each of its fields copied by name from an ORM object, a row or a row mapping."""
    names = response.__struct_fields__
    if isinstance(source, Mapping):
        return response(**{name: source[name] for name in names})
    return response(**{name: getattr(source, name) for name in names})


def stored_document(json_text: str) -> SurveyContent:
    """A stored survey document, sent as its JSON text without parsing it (see
    ``document_json``). Typed as ``SurveyContent`` so OpenAPI documents the
    field as one; the value is a ``msgspec.Raw``, which only encoding may use."""
    return cast(SurveyContent, msgspec.Raw(json_text))
