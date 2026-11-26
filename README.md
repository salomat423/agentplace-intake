# Agentplace test task: booking requests to an external system

An Agentplace agent for a demo hair studio lets a customer pick one of five services and submit a
request with contact details and a preferred time. The agent hands each request to this intake service,
which validates the fields, refuses duplicates and is the source of truth for service availability.

- **Agent:** built in Agentplace with the free Luna model from [docs/agentplace-builder-brief.md](docs/agentplace-builder-brief.md); the published link is in the application email
- **Intake service:** `https://desktop-k5m80k4.tail7aab50.ts.net:8443` · OpenAPI at `https://desktop-k5m80k4.tail7aab50.ts.net:8443/docs`
- **Deployment diagram:** [docs/deployment.svg](docs/deployment.svg)

![deployment](docs/deployment.svg)

## The four required cases

| Case | What the agent sends | Service answer | What the agent does |
|---|---|---|---|
| Successful submission | all fields, `Idempotency-Key` | `201` with `request_id` | tells the customer the request id and that the studio will confirm |
| Incomplete data | e.g. no contact, no time | `422` with every problem in `fields[]` | asks only for those fields, in one message, then resubmits |
| Repeated submission | same request again (retry, double click, the model resending later) | `200`, same `request_id`, `duplicate: true` | says the request already exists; nothing new is created |
| Unavailable service | `keratin_treatment` | `409 service_unavailable` with `alternatives[]` | explains why and offers the alternatives |

All four are covered by automated tests (`tests/test_intake.py`, 16 tests) and by a smoke script that
runs them against a live deployment:

```
$ python scripts/smoke.py https://desktop-k5m80k4.tail7aab50.ts.net:8443 --key $INTAKE_API_KEY
PASS  1. successful submission    201 (want 201)   req_1f7b0d3ea802
PASS  2. incomplete data          422 (want 422)   missing: contact, preferred_time
PASS  3a. repeat, same key        200 (want 200)   req_1f7b0d3ea802
PASS  3b. repeat, new key         200 (want 200)   req_1f7b0d3ea802
PASS  3c. one request, not three                   req_1f7b0d3ea802
PASS  4. unavailable service      409 (want 409)   service_unavailable
```

## How duplicates are prevented

Two independent guards, both enforced by `UNIQUE` constraints in the database rather than by a
check-then-insert in code, so concurrent retries can't race past them:

1. **Idempotency-Key.** The agent creates one key per confirmed request and reuses it on every retry.
   Same key and same request: the stored request comes back with `200`. Same key and a *different*
   request: `409 idempotency_key_reused`, so a key bug can't silently drop a real booking.
2. **Fingerprint** = service + normalized contact (phone digits, or lower-cased email) + slot in UTC.
   This catches the case keys can't: the model resubmitting the same booking in a later turn with a
   fresh key, or with the phone formatted differently.

`test_concurrent_retries_create_exactly_one_request` fires 16 parallel submissions and checks that
exactly one is `201`, fifteen are `200`, and the database holds one row.

## Validation

All problems are returned together, each with a field, a machine code and a sentence the agent can
relay, so the customer gets one follow-up question instead of several round trips.

- `service_id` must be one of the five ids (`GET /v1/services`); availability is checked at submit time.
- `name`, 2–80 characters. A `phone` (normalized to E.164 digits) **or** an `email` is required.
- `preferred_time` is ISO 8601 **with an offset** (no guessing timezones), at least 60 minutes ahead,
  at most 60 days ahead, and the whole appointment must fit in opening hours (Mon–Sat 10:00–20:00,
  `America/Los_Angeles`). A 120-minute coloring at 19:00 is rejected; a 60-minute haircut at 19:00 is fine.

## Run it

```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # or bin/pip
pytest -q
INTAKE_API_KEY=dev uvicorn app.main:app --port 8000
python scripts/smoke.py http://127.0.0.1:8000 --key dev
```

Docker: `docker build -t intake . && docker run -p 8000:8000 -e INTAKE_API_KEY=... -v intake:/data intake`.

Environment: `INTAKE_API_KEY` (required in production; requests without `Authorization: Bearer <key>`
get `401`), `INTAKE_DB` (SQLite path), `BUSINESS_TZ`, `PORT`.

## API

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/v1/services` | public | five services, availability, hours, timezone |
| POST | `/v1/requests` | Bearer | submit a request (`Idempotency-Key` header recommended) |
| GET | `/v1/requests/{id}` | Bearer | read one request back |
| GET | `/v1/requests` | Bearer | recent requests and the total count (to verify no duplicates) |
| GET | `/health` | public | liveness |

## Deployment notes

- Hosting for this review: the container-free `run_server.py` (uvicorn on 127.0.0.1:8720, started by a
  scheduled task) published over HTTPS with Tailscale Funnel. For a customer deployment the same app
  runs from the Dockerfile on any container host; only `INTAKE_API_KEY` and a volume for `/data` are needed.
- The agent owns the conversation; the service owns the truth. The agent never tells a customer a
  request was received unless it got `201` or `200` with a `request_id`.
- On a timeout or `5xx` the agent retries twice with the **same** key; that is safe by design.
- Logs are one JSON line per submission: outcome, latency, a hash of the key, masked contact. No raw
  phone numbers or emails in logs.
- SQLite in WAL mode is enough for one studio. For several customers or replicas, the same two
  `UNIQUE` constraints move to Postgres unchanged; nothing else in the design depends on SQLite.
- Out of scope for the task, the next steps for a real deployment would be: confirming a slot against
  the studio's calendar instead of accepting a preference, a webhook to notify staff, and rate limiting.
