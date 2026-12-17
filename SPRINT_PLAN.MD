# TixEngine — Sprint Plan

## Recommended Stack

- **API:** FastAPI + Uvicorn (async)
- **Database:** PostgreSQL + SQLAlchemy 2.0 (`asyncpg`) + Alembic
- **Cache / Coordination:** Redis (`redis.asyncio`)
- **Testing & Load:** `pytest` + `httpx` (concurrency tests), k6 or Locust (load tests)
- **Infra:** Docker Compose (Postgres, Redis, Prometheus)

---

## Sprint 1: Foundation & Data Modeling

**Core Concept:** Async FastAPI Architecture & Relational Schema Design

- [x] Set up project layout (`app/api`, `app/services`, `app/models`, `app/core`) and `docker-compose.yml` (Postgres + Redis).
- [x] Configure async SQLAlchemy 2.0 + Alembic migrations.
- [x] Design core tables:
  - `events` (`id`, `name`, `starts_at`, `total_seats`)
  - `seats` (`id`, `event_id`, `seat_number`, `status`, `hold_id`, `held_by`, `held_until`, `version`)
  - `bookings` (`id`, `event_id`, `user_id`, `hold_id`, `status`, `created_at`)
- [x] Build basic endpoints:
  - `POST /events` (creates event + bulk-inserts seats)
  - `GET /events/{event_id}/seats` (direct DB read for now)

**Done when:** You can spin up the stack with `docker compose up`, create an event with 500 seats, and fetch the seat map.

---

## Sprint 2: Two-Phase Booking & Pessimistic Locking

**Core Concept:** ACID Transactions, Race Conditions & Deadlock Prevention

- [x] Implement the seat state machine: `AVAILABLE` → `HELD` → `BOOKED`.
- [x] `POST /events/{event_id}/holds`:
  - Accept `user_id` and `seat_ids[]`.
  - Sort `seat_ids` ascending before querying to prevent deadlocks when two users book overlapping seats (e.g., `[A1, A2]` vs `[A2, A1]`).
  - Lock rows with `SELECT ... FROM seats WHERE id IN (...) ORDER BY id FOR UPDATE`.
  - Verify all seats are `AVAILABLE`, then update to `HELD` with `held_until = NOW() + 5 min` and a generated `hold_id`.
- [x] `POST /holds/{hold_id}/confirm`:
  - Lock held seats, verify `held_by == user_id` and `held_until > NOW()`, mark `BOOKED`, and insert a `bookings` row in the same transaction.
- [x] `DELETE /holds/{hold_id}`: Manual release back to `AVAILABLE`.

**Done when:** An async `pytest` script fires 100 concurrent hold requests for the same seat and asserts exactly 1 succeeds (`201`) and 99 fail (`409 Conflict`) with 0 oversells.

---

## Sprint 3: Hold Expiry & Background Cleanup

**Core Concept:** TTL Expiry (Lazy + Active Reclamation)

- [x] **Lazy expiration:** Update hold and read queries so any seat with `status = 'HELD' AND held_until < NOW()` is immediately treated as `AVAILABLE` (even before the background worker runs).
- [x] **Active cleanup worker:** Build an async background loop (or standalone worker process) that runs every 10–15 seconds to reset expired `HELD` seats back to `AVAILABLE` in batches and logs/counts expired holds.
- [x] Add graceful shutdown handling so the worker finishes its current batch on `SIGTERM`.

**Done when:** A test holds a seat with a 2-second TTL, waits 3 seconds, and proves a second user can successfully hold and book that same seat.

---

## Sprint 4: Idempotency & Safe Retries

**Core Concept:** Idempotent API Design

- [x] Create an `idempotency_keys` table (`key`, `user_id`, `request_hash`, `status_code`, `response_body`, `created_at`).
- [x] Require an `Idempotency-Key` header on `POST /events/{id}/holds` and `POST /holds/{id}/confirm`.
- [x] Inside the transaction:
  - If the key doesn't exist → execute the operation and save the response.
  - If the key exists with the same payload hash → return the stored response immediately without re-executing.
  - If the key exists with a different payload hash → return `422 Unprocessable Entity`.

**Done when:** Sending the same confirm request 5 times concurrently returns the exact same `200 OK` booking response and creates only 1 booking row.

---

## Sprint 5: Read Scaling, Caching & Stampede Protection

**Core Concept:** Cache-Aside, Invalidation & Request Coalescing (`singleflight`)

- [x] Cache `GET /events/{event_id}/seats` in Redis with a short TTL (e.g., 30s).
- [x] Invalidate (or update) the event's cache key whenever a hold, confirm, release, or expiry sweep modifies seats.
- [x] Implement in-process request coalescing (`singleflight`) using an `asyncio.Lock` or `asyncio.Future` map keyed by `event_id`:
  - When a cache miss occurs under heavy load, only 1 coroutine queries PostgreSQL; all other concurrent requests await that same result.

**Done when:** You flush Redis, fire 200 concurrent `GET /seats` requests, and verify via logs/counters that PostgreSQL was queried only once.

---

## Sprint 6: Alternative Locking Strategies & Benchmarking

**Core Concept:** Distributed Locking (Redis Lua) vs. DB Locking Trade-offs

- [ ] Abstract the locking layer behind a strategy interface (`LOCK_STRATEGY` env var):
  - `postgres_pessimistic` (`SELECT ... FOR UPDATE` from Sprint 2)
  - `postgres_optimistic` (no row lock; `UPDATE ... WHERE status = 'AVAILABLE' AND version = :v` and check affected row count)
  - `redis_lua` (atomic Redis Lua script that checks & claims all requested seat keys with `NX EX`, then persists state)
- [ ] Write a k6 or Locust load test simulating a flash sale (e.g., 80% reads, 20% holds/confirms).
- [ ] Record RPS, p50/p95/p99 latency, and error rates for each strategy and document the comparison in `README.md`.

**Done when:** You have a reproducible load-test script and a benchmark table comparing all 3 strategies under contention.

---

## Sprint 7: Virtual Waiting Room, Observability & Polish

**Core Concept:** Traffic Shaping & Production Readiness

- [ ] **Observability:**
  - Expose `/metrics` (via `prometheus-fastapi-instrumentator`) with custom counters/histograms: `holds_created_total`, `holds_expired_total`, `cache_hits_total`, `cache_misses_total`, `lock_acquisition_seconds`.
  - Add structured JSON logging with a `request_id` middleware.
- [ ] **Virtual Waiting Room (Optional):**
  - Add a Redis Sorted Set (`ZADD`) queue for flash-sale events; issue short-lived admission tokens so only `N` users per second can hit `/holds`.
- [ ] **Resume Polish:**
  - Add an architecture diagram, API docs (FastAPI's OpenAPI), benchmark results, and a "Design Decisions & Trade-offs" section to `README.md`.

**Done when:** Anyone can run `docker compose up`, run the concurrency test suite, and view live metrics.
