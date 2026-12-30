import ssl

from app.core.settings import Database

SERVER_SETTINGS = {"statement_timeout": "30000", "lock_timeout": "10000"}
PLATFORM_RESPONSE_STORE = {"bind_key": "response"}


def connection_tls(database: Database) -> ssl.SSLContext | bool | None:
    mode, ca = database.ssl_mode, database.ssl_ca_file
    if mode == "verify-full" or ca is not None:
        return ssl.create_default_context(cafile=str(ca) if ca is not None else None)
    return False if mode == "disable" else None
