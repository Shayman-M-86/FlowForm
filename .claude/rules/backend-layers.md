---
paths: backend/app/**/*.py
---

# Backend layers

Start with the owning feature in `backend/app/features/`. Keep HTTP handling in
routes, use cases in services, and database statements in repositories. Check
the request and transaction boundaries before changing a write.

- `api/` owns shared Litestar routing, guards, middleware and error translation.
- `capabilities/` holds reusable behaviour such as survey access and encryption.
- `models/orm/` and `models/schema/` define persistence and shared schema types.
- `database/` owns engines, sessions and integrity handling.
- `core/` assembles application settings and dependencies.

Use `just flowcheck query callers NAME` to trace consumers. Follow `backend/CLAUDE.md`
for detailed conventions.
