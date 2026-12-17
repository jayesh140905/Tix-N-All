# TixEngine

A high-concurrency event ticketing engine built with **FastAPI**, **PostgreSQL**, **SQLAlchemy 2.0 (async)**, **Redis**, and **Prometheus**, designed to handle flash-sale traffic with zero oversells.

---

## Architecture

```mermaid
flowchart LR
    Client["Client / Load Generator"] -->|"HTTP + Idempotency-Key + X-Request-ID"| API["FastAPI (Async Uvicorn)"]
    API -->|"GET /seats (Cache-Aside + Singleflight)"| Redis["Redis 7\n(Seat Cache, Lua Locks, ZADD Queue)"]
    API -->|"ACID Transactions\n(FOR UPDATE / OCC / Advisory Locks)"| PG["PostgreSQL 16\n(events, seats, bookings, idempotency_keys)"]
    Worker["Async Expiry Worker\n(FOR UPDATE SKIP LOCKED)"] -->|"Reclaim expired holds"| PG
    Worker -->|"Invalidate stale keys"| Redis
    Prom["Prometheus (:9090)"] -->|"Scrape /metrics"| API
```

---

## Tech Stack

- **API:** FastAPI + Uvicorn (async), OpenAPI docs (`/docs`), `X-Request-ID` middleware, structured JSON logging
- **Database:** PostgreSQL 16 + SQLAlchemy 2.0 (`asyncpg`) + Alembic
- **Cache & Coordination:** Redis 7 (`redis.asyncio`) — cache-aside, Lua distributed locks, `ZADD` virtual waiting room
- **Observability:** Prometheus (`/metrics` via `prometheus-fastapi-instrumentator` + custom counters/histograms)
- **Testing & Load:** `pytest`, `pytest-asyncio`, `httpx`, and reproducible flash-sale benchmark (`loadtests/flash_sale_benchmark.py`)
- **Infrastructure:** Docker Compose (PostgreSQL, Redis, FastAPI, Prometheus)

---

## Features Implemented (Sprints 1–7)

1. **Foundation & Data Modeling:** Layered async FastAPI architecture, Docker Compose stack, Alembic migrations, atomic bulk seat creation (`POST /events`), and seat map reads (`GET /events/{event_id}/seats`).
2. **Two-Phase Booking & Deadlock-Safe Locking:** Strict `AVAILABLE → HELD → BOOKED` state machine with sorted `seat_ids` + `SELECT ... ORDER BY id FOR UPDATE` (`POST /events/{event_id}/holds`, `POST /holds/{hold_id}/confirm`, `DELETE /holds/{hold_id}`).
3. **Hybrid Hold Expiry (Lazy + Active):** Immediate lazy expiration on reads and holds (`held_until <= NOW()`), plus an async background cleanup worker (`FOR UPDATE SKIP LOCKED` in batches of 500) with graceful shutdown via FastAPI `lifespan`.
4. **Transactional Idempotency:** Required `Idempotency-Key` header on hold and confirm endpoints, serialized via PostgreSQL `pg_advisory_xact_lock`, replaying identical responses on retries and returning `422 Unprocessable Entity` on payload mismatch.
5. **Read Scaling & Stampede Protection:** Redis cache-aside (30s TTL) with write/expiry invalidation and in-process `singleflight` (`asyncio.Future`) coalescing so 200 concurrent cold reads hit PostgreSQL **only once**.
6. **Pluggable Locking Strategies (`LOCK_STRATEGY`):** Runtime-selectable `postgres_pessimistic`, `postgres_optimistic`, and `redis_lua`, all verified for **0 oversells**.
7. **Observability & Virtual Waiting Room:** Prometheus `/metrics` (`holds_created_total`, `holds_expired_total`, `cache_hits_total`, `cache_misses_total`, `lock_acquisition_seconds`), structured JSON logs with `request_id`, and a Redis Sorted Set (`ZADD`) waiting room (`POST /events/{event_id}/queue/join`, `GET /events/{event_id}/queue/status`).

---

## Locking Strategy Benchmarks

Reproducible 80/20 flash-sale load test (`loadtests/flash_sale_benchmark.py`): 40 concurrent workers, 80% `GET /events/{id}/seats`, 20% contended `POST /holds` + `POST /confirm` over 20 hot seats.

| `LOCK_STRATEGY` | RPS | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | 5xx Error Rate | Oversells |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `postgres_pessimistic` | 83.0 | 470.8 | 338.8 | 1338.7 | 1852.4 | 0.00% | 0 |
| `postgres_optimistic` | 92.5 | 423.0 | 311.2 | 1197.0 | 1545.2 | 0.00% | 0 |
| `redis_lua` | 94.6 | 405.1 | 282.8 | 1122.3 | 1765.8 | 0.00% | 0 |

---

## Design Decisions & Trade-offs

- **Pessimistic (`FOR UPDATE`) vs. Optimistic (OCC) vs. Redis Lua:**
  - `postgres_pessimistic` is the simplest single-store ACID guarantee and eliminates wasted rollbacks under extreme hot-seat contention, at the cost of holding DB row locks/connections slightly longer.
  - `postgres_optimistic` avoids row locks on read and achieves higher throughput when contention is spread across seats, but competing writers fail fast and rely on client retries.
  - `redis_lua` delivers the highest RPS and lowest median latency by rejecting contended holds in memory via an atomic Lua script before touching Postgres, at the cost of cross-store coordination (cleaning up Redis keys on DB failure/release).
- **Hybrid Expiry (Lazy + Active):** Lazy expiration guarantees zero-delay correctness the instant a hold expires, while the `SKIP LOCKED` background worker prevents stale `HELD` rows from accumulating without blocking active checkouts.
- **Advisory Locks for Idempotency:** Using `pg_advisory_xact_lock(hashtext(key))` inside the same transaction as the booking write prevents the in-flight duplicate race condition when 5 identical retries arrive in the same millisecond.
- **Singleflight + Short-TTL Cache:** In-process `asyncio.Future` coalescing turns a 200-request cache stampede into 1 Postgres query, while write/expiry invalidation + lazy-expiry normalization keeps seat maps fresh.

---

## Quick Start

### 1. Start the Stack
```bash
docker compose up -d --build
```
- **API & Swagger Docs:** `http://localhost:8000/docs`
- **Live Metrics:** `http://localhost:8000/metrics`
- **Prometheus UI:** `http://localhost:9090`

### 2. Run the Full Test Suite (15 tests)
```bash
docker compose exec api pytest -v
```

### 3. Run the Flash-Sale Benchmark
```bash
docker compose exec api python loadtests/flash_sale_benchmark.py --concurrency 40 --duration 6 --seats 50
```
To test another locking strategy:
```bash
LOCK_STRATEGY=redis_lua docker compose up -d api
```
