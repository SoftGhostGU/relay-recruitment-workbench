# Relay | Recruitment workbench

A runnable pre-award sample. This repository contains only original code and fictional data. It is not a deployed recruitment system. Do not load personal information into this fixture.

## Quick start

Prerequisites: Docker Engine or Docker Desktop with the Docker Compose plugin. Then:

```sh
docker compose up --build
```

Open http://127.0.0.1:8080, then select **Open synthetic demo**. The backend serves the compiled React app, interactive OpenAPI at /docs, and /health. The browser-facing port is loopback-only by default. The seeded fixture has three stations, twelve candidate profiles and interview slots relative to today. The demo sign-in has no real identity or permissions outside this fixture.

Tests from another terminal while the stack is running:

```sh
docker compose exec -T workbench python -m pytest -q -s test_workbench.py
```

For local verification without Docker (Linux x86-64 with Python 3.12 and Node 22; uses a temporary localhost database):

```sh
npm ci
npm run build
python -m venv .venv
.venv/bin/pip install -r requirements.txt pgserver==0.1.4
.venv/bin/python run-local.py
.venv/bin/python run-local.py --serve
```

## What to try

1. **Leads:** Import sample-leads.csv. Expect two new records and one duplicate, or zero new records if importing the fixture again. The API also accepts typed JSON and XLSX. Round-robin, exact station and region routing are tested.
2. **Candidate:** Open a profile from the queue. The list is masked. Reveal requires a reason and returns a synthetic identifier that clears from the view and is sent with no-store headers. Saving a summary leaves an audit event. An unsuitable decision requires a reason. The app never makes a hiring decision automatically.
3. **Bookings:** Filter for Ready to book, open a candidate, select an available slot and confirm. Use Interviews to reschedule or cancel. Manager-only station and slot controls adjust capacity. Failed moves roll back transactionally without relinquishing the original booking. Fresh PostgreSQL tests exercise 50 simultaneous requests for five places.
4. **Events:** The same DB transaction commits the business change and outbox event. Worker opts in only when an approved HTTPS receiver and signing secret are configured in the environment. Receiver deduplicates by Idempotency-Key. Retry intentionally reuses the same event ID and body; test verifies the retry through a local mock receiver. No data leaves this demo by default.
5. **Review:** The workbench and profile drawer show the signed-in employee name, employee ID and date. See VERIFICATION.md for measured results and limits.

## Integration boundaries

The PostgreSQL schema includes the contract's candidate, station and booking fields. All API routes are under /api/v1, except application, health, OpenAPI and explicitly local-only fixture endpoints. Tested errors use {code, message}. Employee auth uses signed JWTs; the fixture does not integrate a corporate identity provider. Candidate-side session/chat belongs to the upstream agent service. The profile summary is explicitly synthetic; fixture vault output is not a real phone, and production detokenization is disabled until the approved Task 5 adapter and authorization policy are wired. Do not use fixture defaults in production. No LLM or downstream web service is called by this sample.

Core application: FastAPI, PostgreSQL, React, Ant Design. Compose targets PostgreSQL 16 with pgvector and provides Valkey for downstream integration; the sample keeps transactional state and the outbox in PostgreSQL and does not use the cache. Redis/Valkey and real vault/upstream integration have not been verified against a buyer environment. The sample does not include Task 4's management dashboard or Task 5's vault implementation. Exported API and test evidence apply to the runnable fixture, not the confidential integration work.
