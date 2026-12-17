from app.core.config import settings
from app.services.locking.base import SeatLockStrategy
from app.services.locking.postgres_optimistic import PostgresOptimisticStrategy
from app.services.locking.postgres_pessimistic import PostgresPessimisticStrategy
from app.services.locking.redis_lua import RedisLuaStrategy

_STRATEGIES: dict[str, SeatLockStrategy] = {
    "postgres_pessimistic": PostgresPessimisticStrategy(),
    "postgres_optimistic": PostgresOptimisticStrategy(),
    "redis_lua": RedisLuaStrategy(),
}


def get_lock_strategy(name: str | None = None) -> SeatLockStrategy:
    strategy_name = name or settings.lock_strategy
    strategy = _STRATEGIES.get(strategy_name)
    if strategy is None:
        raise ValueError(f"Unknown LOCK_STRATEGY: {strategy_name}")
    return strategy
