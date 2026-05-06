"""
silver_strategy.py
Routing Silver Mode.

Silver Mode does not trade silver from silver signals. It reads Fractal SMC
signals on gold (XAUUSD), then executes the converted signal on silver (XAGUSD).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Tuple

import config


SILVER_PAIRS: frozenset[str] = frozenset({
    getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper(),
})
SILVER_SOURCE_PAIR: str = getattr(config, "SILVER_SIGNAL_SOURCE_PAIR", "XAUUSD").upper()
SILVER_ALLOWED_STRATEGIES: tuple[str, ...] = ("fractal_smc",)

# Exposed for Discord status formatting; Silver Mode itself is always routable.
_WINDOWS: tuple[tuple[int, int], ...] = ((0, 24),)


def is_silver_pair(pair: str) -> bool:
    return pair.upper() in SILVER_PAIRS


def _in_window(hour: int) -> bool:
    return any(start <= hour < end for start, end in _WINDOWS)


class SilverRouter:
    """Routes XAGUSD to gold-led Fractal SMC."""

    @classmethod
    def route(
        cls,
        pair: str,
        condition=None,
        now: Optional[datetime] = None,
    ) -> Tuple[Optional[str], bool]:
        if not is_silver_pair(pair):
            return None, False
        now = now or datetime.now(timezone.utc)
        if not _in_window(now.hour):
            return None, True
        return "fractal_smc", False

    @staticmethod
    def _select(*_args, **_kwargs) -> str:
        return "fractal_smc"

    @classmethod
    def is_allowed(cls, strategy: str) -> bool:
        return strategy in SILVER_ALLOWED_STRATEGIES

    @classmethod
    def block_reason(cls, strategy: str, hour: int) -> str:
        if not _in_window(hour):
            return "Silver hors fenetre active"
        return (
            f"Strategie '{strategy}' non autorisee sur XAGUSD; "
            f"autorisee: {', '.join(SILVER_ALLOWED_STRATEGIES)}"
        )
