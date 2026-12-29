from typing import Literal

import msgspec


class HealthStatusResponse(msgspec.Struct):
    status: Literal["ok", "ready"]
