from litestar.logging import LoggingConfig

from app.core.settings import Settings


def logging_config(settings: Settings) -> LoggingConfig:
    return LoggingConfig(
        root={"handlers": ["console"], "level": settings.log_level},
    )
