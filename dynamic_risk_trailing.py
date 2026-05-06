"""
dynamic_risk_trailing.py  [v15.0]
Multi-mode dynamic trailing stop — ATR Chandelier, SMC Structural, MA-based, Composite.

Ratchet principle: SL can only move in the trade's favor (never against it).

Modes:
    "atr"        — Chandelier Exit: highest_seen - n×ATR (BUY) / lowest_seen + n×ATR (SELL)
    "structural" — SMC trailing: SL trails just below last validated swing low (BUY) or high (SELL)
    "ma"         — SL at EMA/SMMA with a small ATR buffer
    "composite"  — weighted blend of ATR + structural

All modes share:
    • Breakeven phase: SL → entry when profit ≥ breakeven_rr × initial_risk
    • Session-aware multiplier via MarketSessionOrchestrator
    • Per-trade state stored in a module-level registry
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd

import config

logger = logging.getLogger(__name__)


# ── Per-trade state ──────────────────────────────────────────────────────────

@dataclass
class TrailState:
    trade_id: str
    entry: float
    direction: str        # "buy" | "sell"
    mode: str
    current_stop: float
    highest_seen: float   # ratchet anchor for BUY (Chandelier)
    lowest_seen: float    # ratchet anchor for SELL
    atr_mult: float
    breakeven_done: bool = False
    last_struct_level: float = 0.0   # most recent structural SL level


# Module-level state: trade_id → TrailState
_registry: dict[str, TrailState] = {}


def _get_state(
    trade_id: str,
    entry: float,
    direction: str,
    initial_sl: float,
    mode: str,
    atr_mult: float,
) -> TrailState:
    if trade_id not in _registry:
        _registry[trade_id] = TrailState(
            trade_id=trade_id,
            entry=entry,
            direction=direction.lower(),
            mode=mode,
            current_stop=initial_sl,
            highest_seen=entry,
            lowest_seen=entry,
            atr_mult=atr_mult,
        )
    return _registry[trade_id]


def remove_state(trade_id: str) -> None:
    """Release trailing state when the trade is closed."""
    _registry.pop(trade_id, None)


def active_trade_ids() -> list[str]:
    return list(_registry.keys())


# ── ATR computation ──────────────────────────────────────────────────────────

def _atr(df: pd.DataFrame, period: int = 14) -> float:
    if df is None or len(df) < period + 1:
        return 0.0
    h = df["high"].values
    l = df["low"].values
    c = df["close"].values
    tr = np.maximum(
        h[-period:] - l[-period:],
        np.maximum(
            np.abs(h[-period:] - c[-period - 1: -1]),
            np.abs(l[-period:] - c[-period - 1: -1]),
        ),
    )
    return float(np.mean(tr))


# ── Swing detection ──────────────────────────────────────────────────────────

def _swing_lows(df: pd.DataFrame, lookback: int = 5) -> list[float]:
    """Confirmed swing lows: local minimum with a subsequent higher high."""
    lows  = df["low"].values
    highs = df["high"].values
    n = len(lows)
    result: list[float] = []
    for i in range(lookback, n - 1):
        window = lows[max(0, i - lookback): i + lookback + 1]
        if lows[i] == window.min() and highs[i + 1] > highs[i]:
            result.append(float(lows[i]))
    return result


def _swing_highs(df: pd.DataFrame, lookback: int = 5) -> list[float]:
    """Confirmed swing highs: local maximum with a subsequent lower low."""
    highs = df["high"].values
    lows  = df["low"].values
    n = len(highs)
    result: list[float] = []
    for i in range(lookback, n - 1):
        window = highs[max(0, i - lookback): i + lookback + 1]
        if highs[i] == window.max() and lows[i + 1] < lows[i]:
            result.append(float(highs[i]))
    return result


# ── MA computation ───────────────────────────────────────────────────────────

def _ma(df: pd.DataFrame, period: int, ma_type: str = "ema") -> float:
    close = df["close"]
    if len(close) < period:
        return float(close.iloc[-1])
    if ma_type == "smma":
        # Wilder's smoothing (same as in market_analysis.py)
        s = float(close.iloc[:period].mean())
        for c in close.iloc[period:].values:
            s = s * (period - 1) / period + c / period
        return s
    return float(close.ewm(span=period, adjust=False).mean().iloc[-1])


# ── Main class ───────────────────────────────────────────────────────────────

class DynamicRiskTrailing:
    """
    Stateful multi-mode trailing stop engine.

    Instantiate once; call update() on every tick for each open trade.
    State is tracked per trade_id and persists until remove_state() is called.

    Example:
        trailer = DynamicRiskTrailing(mode="atr", atr_mult=3.0)
        new_sl  = trailer.update(
            trade_id="abc123", pair="EURUSD", current_price=1.0850,
            entry=1.0800, direction="buy", df=df, current_sl=1.0750
        )
    """

    def __init__(
        self,
        mode: Optional[str] = None,
        atr_mult: Optional[float] = None,
        atr_period: int = 14,
        ma_period: Optional[int] = None,
        ma_type: Optional[str] = None,
        structural_lookback: int = 5,
        structural_close_filter: Optional[bool] = None,
        breakeven_rr: Optional[float] = None,
        breakeven_buffer_atr: float = 0.10,
        min_profit_pct: float = 0.0,
        session_aware: Optional[bool] = None,
        atr_weight: float = 0.60,
        structural_weight: float = 0.40,
    ):
        self.mode = mode or getattr(config, "DYNAMIC_TRAIL_MODE", "atr")
        self.atr_mult = atr_mult or getattr(config, "DYNAMIC_TRAIL_ATR_MULT", 3.0)
        self.atr_period = atr_period
        self.ma_period = ma_period or getattr(config, "DYNAMIC_TRAIL_MA_PERIOD", 20)
        self.ma_type = ma_type or getattr(config, "DYNAMIC_TRAIL_MA_TYPE", "ema")
        self.structural_lookback = structural_lookback
        self.structural_close_filter = (
            structural_close_filter
            if structural_close_filter is not None
            else getattr(config, "DYNAMIC_TRAIL_STRUCT_CLOSE_FILT", True)
        )
        self.breakeven_rr = (
            breakeven_rr
            if breakeven_rr is not None
            else getattr(config, "DYNAMIC_TRAIL_BE_RR", 1.0)
        )
        self.breakeven_buffer_atr = breakeven_buffer_atr
        self.min_profit_pct = min_profit_pct
        self.session_aware = (
            session_aware
            if session_aware is not None
            else getattr(config, "DYNAMIC_TRAIL_SESSION_AWARE", True)
        )
        self.atr_weight = atr_weight
        self.structural_weight = structural_weight
        self._orchestrator = None

    # ──────────────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────────────

    def update(
        self,
        trade_id: str,
        pair: str,
        current_price: float,
        entry: float,
        direction: str,
        df: pd.DataFrame,
        current_sl: float,
        dt: Optional[datetime] = None,
        candle_close: bool = True,
        candle_range: float = 0.0,
    ) -> float:
        """
        Compute and return the updated SL level (ratchet enforced).

        If ATR_TRAIL_CLOSE_ONLY=True and candle_close=False, the SL is
        returned unchanged (trail only on confirmed bar close).

        Args:
            trade_id      : Unique trade identifier (for state tracking).
            pair          : Symbol (e.g. "EURUSD").
            current_price : Current market price (close or live bid/ask).
            entry         : Trade entry price.
            direction     : "buy" or "sell".
            df            : OHLCV DataFrame (most recent bar last).
            current_sl    : Current stop-loss level on the trade.
            dt            : UTC datetime (None = now).
            candle_close  : True if this is a confirmed bar close.
            candle_range  : High - Low of the current bar (for spike filter).

        Returns:
            New SL level (always at least as good as current_sl for the trade).
        """
        if getattr(config, "ATR_TRAIL_CLOSE_ONLY", True) and not candle_close:
            return current_sl

        if dt is None:
            dt = datetime.now(timezone.utc)

        atr_val = _atr(df, self.atr_period)

        # Minimum profit gate
        if self.min_profit_pct > 0:
            pnl_pct = (
                (current_price - entry) / entry if direction.lower() == "buy"
                else (entry - current_price) / entry
            )
            if pnl_pct < self.min_profit_pct:
                return current_sl

        # Session-aware ATR multiplier
        effective_mult = self._effective_atr_mult(pair, atr_val, dt)

        # Get or create per-trade state
        state = _get_state(
            trade_id=trade_id,
            entry=entry,
            direction=direction.lower(),
            initial_sl=current_sl,
            mode=self.mode,
            atr_mult=effective_mult,
        )
        state.atr_mult = effective_mult

        # Keep current_stop in sync with broker-side SL (in case of manual changes)
        if direction.lower() == "buy":
            state.current_stop = max(state.current_stop, current_sl)
            state.highest_seen = max(state.highest_seen, current_price)
        else:
            state.current_stop = min(state.current_stop, current_sl)
            state.lowest_seen  = min(state.lowest_seen, current_price)

        # Phase 1 — Breakeven
        be_sl = self._breakeven(state, current_price, atr_val)
        state.current_stop = be_sl

        # Phase 2 — Trail
        trail_sl = self._trail(state, current_price, df, atr_val, candle_range)

        # Ratchet: SL can only improve
        if direction.lower() == "buy":
            new_sl = max(state.current_stop, trail_sl)
        else:
            new_sl = min(state.current_stop, trail_sl)

        if new_sl != state.current_stop:
            logger.debug(
                f"[DynTrail] {trade_id} {direction.upper()} {self.mode} "
                f"SL {state.current_stop:.5f} → {new_sl:.5f}"
            )
            state.current_stop = new_sl

        return new_sl

    # ──────────────────────────────────────────────────────────────────────────
    # Session-aware multiplier
    # ──────────────────────────────────────────────────────────────────────────

    def _effective_atr_mult(self, pair: str, atr_val: float, dt: datetime) -> float:
        if not self.session_aware:
            return self.atr_mult
        orch = self._get_orchestrator()
        if orch is None:
            return self.atr_mult
        try:
            ctx = orch.get_session_context(pair, dt)
            return ctx.trail_atr_mult
        except Exception:
            return self.atr_mult

    def _get_orchestrator(self):
        if self._orchestrator is None:
            try:
                from market_session_orchestrator import get_orchestrator
                self._orchestrator = get_orchestrator()
            except Exception:
                pass
        return self._orchestrator

    # ──────────────────────────────────────────────────────────────────────────
    # Breakeven
    # ──────────────────────────────────────────────────────────────────────────

    def _breakeven(self, state: TrailState, current_price: float, atr_val: float) -> float:
        if state.breakeven_done:
            return state.current_stop

        sl_dist = abs(state.entry - state.current_stop)
        if sl_dist == 0:
            return state.current_stop

        pnl = (
            current_price - state.entry if state.direction == "buy"
            else state.entry - current_price
        )
        if pnl < self.breakeven_rr * sl_dist:
            return state.current_stop

        buf = atr_val * self.breakeven_buffer_atr if atr_val > 0 else sl_dist * 0.05
        if state.direction == "buy":
            be = state.entry + buf
            if be > state.current_stop:
                state.breakeven_done = True
                logger.info(
                    f"[DynTrail] {state.trade_id} BUY — breakeven @ {be:.5f} "
                    f"(profit={pnl:.5f} ≥ thr={self.breakeven_rr * sl_dist:.5f})"
                )
                return be
        else:
            be = state.entry - buf
            if be < state.current_stop:
                state.breakeven_done = True
                logger.info(
                    f"[DynTrail] {state.trade_id} SELL — breakeven @ {be:.5f}"
                )
                return be

        return state.current_stop

    # ──────────────────────────────────────────────────────────────────────────
    # Trail dispatch
    # ──────────────────────────────────────────────────────────────────────────

    def _trail(
        self,
        state: TrailState,
        current_price: float,
        df: pd.DataFrame,
        atr_val: float,
        candle_range: float,
    ) -> float:
        m = state.mode
        if m == "atr":
            return self._atr_trail(state, atr_val, candle_range)
        if m == "structural":
            return self._structural_trail(state, current_price, df, atr_val)
        if m == "ma":
            return self._ma_trail(state, df, atr_val)
        if m == "composite":
            return self._composite_trail(state, current_price, df, atr_val, candle_range)
        return self._atr_trail(state, atr_val, candle_range)

    # ── ATR Chandelier ────────────────────────────────────────────────────────

    def _atr_trail(
        self,
        state: TrailState,
        atr_val: float,
        candle_range: float,
    ) -> float:
        if atr_val <= 0:
            return state.current_stop

        mult = state.atr_mult
        # Spike filter: temporarily widen the trail on a large-range candle
        if (candle_range > 0
                and getattr(config, "ATR_TRAIL_SPIKE_FILTER", True)
                and candle_range > atr_val * getattr(config, "ATR_TRAIL_SPIKE_CANDLE_THRESH", 1.5)):
            mult *= getattr(config, "ATR_TRAIL_SPIKE_MULT", 1.5)

        if state.direction == "buy":
            return state.highest_seen - atr_val * mult
        return state.lowest_seen + atr_val * mult

    # ── SMC Structural ────────────────────────────────────────────────────────

    def _structural_trail(
        self,
        state: TrailState,
        current_price: float,
        df: pd.DataFrame,
        atr_val: float,
    ) -> float:
        min_bars = self.structural_lookback * 2 + 2
        if df is None or len(df) < min_bars:
            return self._atr_trail(state, atr_val, 0.0)

        buf = atr_val * 0.10 if atr_val > 0 else 0.0

        if state.direction == "buy":
            levels = _swing_lows(df, self.structural_lookback)
            if not levels:
                return self._atr_trail(state, atr_val, 0.0)
            # Candidates: swing lows above current stop (after buffer deduction)
            candidates = [lv - buf for lv in levels if lv - buf > state.current_stop]
            if not candidates:
                return state.current_stop
            new_sl = max(candidates)   # highest valid level

            if self.structural_close_filter:
                # Only validate if last close held above the level (no sweep)
                if float(df["close"].iloc[-1]) < new_sl:
                    return state.current_stop

            state.last_struct_level = new_sl
            return new_sl

        else:
            levels = _swing_highs(df, self.structural_lookback)
            if not levels:
                return self._atr_trail(state, atr_val, 0.0)
            candidates = [lv + buf for lv in levels if lv + buf < state.current_stop]
            if not candidates:
                return state.current_stop
            new_sl = min(candidates)

            if self.structural_close_filter:
                if float(df["close"].iloc[-1]) > new_sl:
                    return state.current_stop

            state.last_struct_level = new_sl
            return new_sl

    # ── MA-based ──────────────────────────────────────────────────────────────

    def _ma_trail(
        self,
        state: TrailState,
        df: pd.DataFrame,
        atr_val: float,
    ) -> float:
        if df is None or len(df) < self.ma_period + 5:
            return self._atr_trail(state, atr_val, 0.0)

        ma_val = _ma(df, self.ma_period, self.ma_type)
        buf = atr_val * 0.05 if atr_val > 0 else 0.0

        if state.direction == "buy":
            return ma_val - buf
        return ma_val + buf

    # ── Composite ─────────────────────────────────────────────────────────────

    def _composite_trail(
        self,
        state: TrailState,
        current_price: float,
        df: pd.DataFrame,
        atr_val: float,
        candle_range: float,
    ) -> float:
        atr_sl = self._atr_trail(state, atr_val, candle_range)
        str_sl = self._structural_trail(state, current_price, df, atr_val)

        w_a = self.atr_weight
        w_s = self.structural_weight
        total = w_a + w_s
        if total <= 0:
            return atr_sl

        blended = (atr_sl * w_a + str_sl * w_s) / total

        # Conservative blend: don't overshoot the pure ATR floor
        if state.direction == "buy":
            return min(atr_sl, blended)
        return max(atr_sl, blended)
