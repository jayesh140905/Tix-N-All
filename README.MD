# TixEngine

A high-concurrency event ticketing engine built with **FastAPI**, **PostgreSQL**, **SQLAlchemy 2.0 (async)**, and **Redis**, designed to handle flash-sale traffic with zero oversells.

---

## Tech Stack

- **API:** FastAPI + Uvicorn (async)
- **Database:** PostgreSQL 16 + SQLAlchemy 2.0 (`asyncpg`) + Alembic
- **Cache / Coordination:** Redis 7 (`redis.asyncio`)
- **Testing & Load:** `pytest`, `pytest-asyncio`, `httpx` (concurrency tests); k6 / Locust (upcoming load tests)
- **Infrastructure:** Docker Compose

---

## What's Built So Far

### Sprint 1 — Foundation & Data Modeling
- Layered async FastAPI project layout (`app/api`, `app/services`, `app/models`, `app/schemas`, `app/core`).
- Docker Compose stack running **PostgreSQL**, **Redis**, and the **FastAPI** service with automatic Alembic migrations on startup.
- Relational schema (`events`, `seats`, `bookings`) with unique constraints, composite indexes, optimistic-locking `version` column, and hold metadata (`hold_id`, `held_by`, `held_until`).
- Endpoints:
  - `POST /events` — creates an event and atomically bulk-inserts all seats.
  - `GET /events/{event_id}/seats` — returns the event's seat map.
  - `GET /health` — health check endpoint.

### Sprint 2 — Two-Phase Booking & Pessimistic Locking
- Enforced seat state machine: `AVAILABLE` → `HELD` → `BOOKED` (and `HELD` → `AVAILABLE` on manual release).
- **Deadlock-safe pessimistic locking:** `seat_ids` are deduplicated and sorted ascending before acquiring PostgreSQL row locks via `SELECT ... ORDER BY id FOR UPDATE`.
- Endpoints:
  - `POST /events/{event_id}/holds` — atomically holds one or more seats for 5 minutes (`201 Created` or `409 Conflict`).
  - `POST /holds/{hold_id}/confirm` — verifies ownership and expiry, marks seats `BOOKED`, and creates a `bookings` row in a single ACID transaction (`200 OK`, `403 Forbidden`, or `409 Conflict`).
  - `DELETE /holds/{hold_id}` — releases held seats back to `AVAILABLE`.
- **Concurrency test suite (`tests/test_concurrency.py`):**
  - 100 concurrent hold requests for the same seat → **1** `201 Created`, **99** `409 Conflict`, **0** oversells.
  - Overlapping multi-seat holds (`[A, B]` vs `[B, A]`) → **0** deadlocks.

---

## Planned Roadmap

Full sprint breakdown and acceptance criteria are tracked in [SPRINT_PLAN.MD](./SPRINT_PLAN.MD).

- **Sprint 3 — Hold Expiry & Background Cleanup:** Lazy expiration on reads/holds plus an async background cleanup worker with graceful `SIGTERM` shutdown.
- **Sprint 4 — Idempotency & Safe Retries:** `idempotency_keys` table and `Idempotency-Key` header enforcement on hold and confirm endpoints (safe replay on matching payload, `422` on mismatch).
- **Sprint 5 — Read Scaling, Caching & Stampede Protection:** Redis cache-aside for `GET /events/{event_id}/seats`, cache invalidation on writes, and in-process request coalescing (`singleflight`).
- **Sprint 6 — Alternative Locking Strategies & Benchmarking:** Pluggable `LOCK_STRATEGY` (`postgres_pessimistic`, `postgres_optimistic`, `redis_lua`) with k6/Locust flash-sale load tests and comparative benchmarks.
- **Sprint 7 — Virtual Waiting Room, Observability & Polish:** Prometheus `/metrics` with custom counters/histograms, structured JSON logging with `request_id`, optional Redis Sorted Set (`ZADD`) waiting room, and architecture/benchmark docs.

---

## Quick Start

### 1. Start the Stack
```bash
docker compose up -d --build
```
The API will be available at `http://localhost:8000` (interactive OpenAPI docs at `http://localhost:8000/docs`).

### 2. Run the Concurrency Tests
```bash
docker compose exec api pytest -v
```

### 3. Example Flow
```bash
# Create an event with 500 seats
curl -X POST http://localhost:8000/events \
  -H "Content-Type: application/json" \
  -d '{"name": "World Tour", "starts_at": "2027-01-15T20:00:00Z", "total_seats": 500}'

# Fetch the seat map
curl http://localhost:8000/events/<event_id>/seats
```

---

## Project Structure

```text
.
├── alembic/                 # Async Alembic migrations
├── app/
│   ├── api/                 # FastAPI routers (events, holds)
│   ├── core/                # Settings & async SQLAlchemy engine/session
│   ├── models/              # ORM models (Event, Seat, Booking)
│   ├── schemas/             # Pydantic request/response models
│   ├── services/            # Business logic & transaction boundaries
│   └── main.py              # FastAPI application entrypoint
├── tests/                   # Async concurrency & integration tests
├── docker-compose.yml       # Postgres, Redis, and API services
├── Dockerfile
├── pyproject.toml
└── SPRINT_PLAN.MD           # Detailed 7-sprint plan & checklist
```
