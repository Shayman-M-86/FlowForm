---
paths: backend/app/api/**
---

# backend/app/api/

Start with `routers.py` for route registration. Shared HTTP behaviour lives in `guards/`, `middleware/`, `execution/` and `extensions/`. Check `errors.py` and `problems.py` for failure translation. Feature handlers live under `backend/app/features/`.
