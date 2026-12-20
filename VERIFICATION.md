# Verification

- React/Ant Design production bundle: `npm ci` then `npm run build`; build completed.
- Database/runtime: PostgreSQL 16.2 on a temporary local instance, Python 3.12. Command: `.venv/bin/python run-local.py`.
- API result: **69 passed**. Test coverage includes 64 ordered candidate state pairs, JSON/CSV/XLSX import, contact masking/reason/audit/no-store, OpenAPI and employee authentication, booking race/rollback/cancel, and signed webhook retry/idempotency-key behavior.
- Lead input: 100 synthetic submissions made from 80 distinct tokens and 20 duplicates. Expected and observed: 80 inserted, 20 skipped. Station, region and round-robin fixtures passed.
- Capacity test: one station with five places, 50 synthetic callers synchronized by a barrier against the FastAPI API. Expected and observed: five HTTP 201 and 45 HTTP 409, zero places remain. Failed reschedule keeps the original booking; cancellation restores one place.
- Webhook fixture returns 503 once, then 200. Verified stable event ID, signature, retry, and no further delivery after success. The receiving application must apply an idempotency key once; no live buyer endpoint was used.
- Limits: Docker Compose configuration is supplied but the clean Docker run was not executed on the development computer (Docker unavailable). Verify clean image build and Compose startup before any final acceptance claim. The production identity, Task 1 and Task 5 systems are outside this fixture.
