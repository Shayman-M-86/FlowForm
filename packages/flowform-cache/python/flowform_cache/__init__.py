"""A process-shared cache for fixed-size keys, independent of application code."""

from ._native import SharedKeyCache

__all__ = ["SharedKeyCache"]
