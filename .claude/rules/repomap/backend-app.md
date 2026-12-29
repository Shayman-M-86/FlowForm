---
paths: backend/app/{*.py,core/**,database/**,integrations/**,workers/**}
---

# backend/app/

Start at `core/app.py` for the Litestar factory and `core/settings.py` for configuration. Follow route registration in `api/routers.py` into `features/`. Check `database/sessions.py` and `database/native.py` for database boundaries, `integrations/` for external adapters and `workers/` for background work.
