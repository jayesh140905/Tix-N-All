from prometheus_client import Counter, Histogram

holds_created_total = Counter(
    "holds_created_total",
    "Total number of seat holds successfully created",
    ["strategy"],
)

holds_expired_total = Counter(
    "holds_expired_total",
    "Total number of expired held seats reclaimed by background cleanup",
)

cache_hits_total = Counter(
    "cache_hits_total",
    "Total number of Redis seat-map cache hits",
)

cache_misses_total = Counter(
    "cache_misses_total",
    "Total number of Redis seat-map cache misses",
)

lock_acquisition_seconds = Histogram(
    "lock_acquisition_seconds",
    "Time spent acquiring seat locks",
    ["strategy"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
