---
paths: backend/tests/**/*.py
---

# Backend tests

Run focused tests from the repository root. The runner changes into `backend/`,
so use backend-relative pytest paths or a `-k` expression.

```bash
bash backend/scripts/run-tests.sh --ai tests/test_api_contracts.py
bash scripts/dev/test-local-api.sh -k submission
```

The second command starts disposable PostgreSQL with Docker and sets
`FLOWFORM_TEST_POSTGRES_URL`. Check skips when verifying database behaviour.
Use the fixtures in the relevant test module and `backend/tests/conftest.py`.
