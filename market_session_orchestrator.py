"""
market_session_orchestrator.py  [v14.0]
DST-aware market session management with institutional liquidity scoring.

Provides:
  - Full session windows adjusted for US/EU/AU daylight saving time
  - U-curve liquidity scoring within each session
  - Overlap detection with priority (London/NY = highest liquidity)
  - 3-hour post-open momentum window (Strauss Rule)
  - Weekend gap risk detection (Sunday reopen)
  - Institutional closing reference (16:00 ET = 21/22:00 UTC)
  - ATR trail multiplier recommendation per session phase
"""

from __future__ import annotations

import logging
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import config

logger = logging.getLogger(__name__)


# ── DST Detection ────────────────────────────────────────────────────────────

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> datetime:
    """
    n-th occurrence of weekday (Mon=0 … Sun=6) in given month/year.
    Positive n counts from start, negative from end (-1 = last).
    """
    if n > 0:
        d = datetime(year, month, 1)
        delta = (weekday - d.weekday()) % 7
        return d + timedelta(days=delta + (n - 1) * 7)
    # From end
    last = datetime(year, month, monthrange(year, month)[1])
    delta = (last.weekday() - weekday) % 7
    result = last - timedelta(days=delta)
    if n < -1:
        result -= timedelta(weeks=abs(n) - 1)
    return result


def _us_dst_active(dt: datetime) -> bool:
    """
    True if US EDT (UTC-4) is in effect.
    US clocks spring forward 2nd Sunday March 02:00 EST (= 07:00 UTC)
    and fall back 1st Sunday November 02:00 EDT (= 06:00 UTC).
    """
    y = dt.year
    start_utc = _nth_weekday(y, 3,  6, 2).replace(hour=7)
    end_utc   = _nth_weekday(y, 11, 6, 1).replace(hour=6)
    dt_naive  = dt.replace(tzinfo=None)
    return start_utc <= dt_naive < end_utc


def _eu_dst_active(dt: datetime) -> bool:
    """
    True if EU BST/CEST (UTC+1) is in effect.
    EU clocks change last Sunday March 01:00 UTC and last Sunday October 01:00 UTC.
    """
    y = dt.year
    start_utc = _nth_weekday(y, 3,  6, -1).replace(hour=1)
    end_utc   = _nth_weekday(y, 10, 6, -1).replace(hour=1)
    dt_naive  = dt.replace(tzinfo=None)
    return start_utc <= dt_naive < end_utc


def _au_dst_active(dt: datetime) -> bool:
    """
    True if AEDT (UTC+11) is in effect for Australian Eastern states (NSW/VIC).
    AEDT runs first Sunday October → first Sunday April (Southern Hemisphere).
    """
    y = dt.year
    # From Oct of current year to Apr of next year (and Jan-Apr of current)
    oct_start = _nth_weekday(y,     10, 6, 1).replace(hour=16)   # 02:00 AEST = 16:00 UTC
    apr_end   = _nth_weekday(y,     4,  6, 1).replace(hour=16)   # 02:00 AEDT = 15:00 UTC
    dt_naive  = dt.replace(tzinfo=None)
    return dt_naive < apr_end or dt_naive >= oct_start


# ── Session Windows ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class _SessionWindow:
    name: str
    open_h: int        # UTC open hour
    close_h: int       # UTC close hour (exclusive; next day if close_h < open_h)
    volume_pct: float  # approximate share of daily FX volume


def _session_windows(dt: datetime) -> list[_SessionWindow]:
    """DST-adjusted session windows for the given UTC datetime."""
    eu = _eu_dst_active(dt)
    us = _us_dst_active(dt)
    au = _au_dst_active(dt)

    # Sydney: AEST UTC+10 (winter) → open 21h, AEDT UTC+11 (summer) → open 20h
    syd_o = 20 if au else 21
    syd_c = 5  if au else 6

    # Tokyo: JST UTC+9, no DST
    tok_o, tok_c = 0, 9

    # London: GMT UTC+0 (winter) open 08h, BST UTC+1 (summer) open 07h
    lon_o = 7  if eu else 8
    lon_c = 16 if eu else 17

    # New York: EST UTC-5 (winter) open 14h, EDT UTC-4 (summer) open 13h
    ny_o = 13 if us else 14
    ny_c = 22 if us else 23

    return [
        _SessionWindow("sydney",   syd_o, syd_c, 0.04),
        _SessionWindow("tokyo",    tok_o, tok_c, 0.18),
        _SessionWindow("london",   lon_o, lon_c, 0.41),
        _SessionWindow("new_york", ny_o,  ny_c,  0.20),
    ]


def _in_window(h: int, o: int, c: int) -> bool:
    """True if hour h falls within [open_h, close_h), handling midnight wrap."""
    if o <= c:
        return o <= h < c
    return h >= o or h < c   # wrap-around (e.g. 21→06)


# ── U-curve liquidity model ──────────────────────────────────────────────────

def _liquidity_u_curve(elapsed_min: int, total_min: int) -> float:
    """
    U-curve score [0.0, 1.0] based on fraction of session elapsed.
    Score is highest at open/close, lowest at the midpoint.
    Parabola: score = 1 - 2.2 · t · (1 - t), minimum ≈ 0.45 at t = 0.5.
    """
    if total_min <= 0:
        return 0.5
    t = max(0.0, min(1.0, elapsed_min / total_min))
    return max(0.0, min(1.0, 1.0 - 2.2 * t * (1.0 - t)))


# ── Session context dataclass ────────────────────────────────────────────────

@dataclass
class SessionContext:
    """
    Rich session context computed by MarketSessionOrchestrator.

    Fields:
        session_name        Primary session label for this moment/pair.
        active_sessions     All sessions open simultaneously.
        is_overlap          True when London and New York are both open.
        liquidity_score     [0.0, 1.0] — U-curve position in primary session.
        is_first_3h         True if within the first 3 hours of primary session.
        is_weekend_gap_risk True on Sunday between 21:00 and 23:59 UTC.
        confidence_mult     Composite signal-quality multiplier [0.1, 1.3].
        trail_atr_mult      Recommended ATR multiplier for trailing SL.
        institutional_close_utc  Hour of the 16:00 ET daily close in UTC (21 or 22).
        dst_eu              True if EU summer time is active.
        dst_us              True if US summer time is active.
    """
    session_name: str
    active_sessions: list
    is_overlap: bool
    liquidity_score: float
    is_first_3h: bool
    is_weekend_gap_risk: bool
    confidence_mult: float
    trail_atr_mult: float
    institutional_close_utc: int
    dst_eu: bool
    dst_us: bool

    def __str__(self) -> str:
        return (
            f"Session={self.session_name} liq={self.liquidity_score:.2f} "
            f"overlap={self.is_overlap} first3h={self.is_first_3h} "
            f"gap_risk={self.is_weekend_gap_risk} "
            f"conf×{self.confidence_mult:.2f} trail×{self.trail_atr_mult:.2f}"
        )


# ── Main orchestrator ────────────────────────────────────────────────────────

class MarketSessionOrchestrator:
    """
    DST-aware session orchestrator.

    Usage:
        orch = MarketSessionOrchestrator()
        ctx  = orch.get_session_context("EURUSD")
        if ctx.liquidity_score < 0.3 and not ctx.is_overlap:
            skip_trade()
    """

    # Pairs active regardless of session (crypto, metals, indices)
    SESSION_AGNOSTIC = frozenset({
        "BTCUSD", "ETHUSD", "SOLUSD", "DOGEUSD", "ADAUSD", "AVAXUSD",
        "XAUUSD", "XAGUSD", "US30", "US500", "NAS100", "SPX500",
    })

    # Preferred primary session per pair
    _PAIR_SESSION: dict[str, str] = {
        "EURUSD": "london",   "GBPUSD": "london",   "EURGBP": "london",
        "USDCHF": "london",   "EURJPY": "london",   "GBPJPY": "london",
        "GBPAUD": "london",   "GBPNZD": "london",   "EURCAD": "london",
        "USOIL":  "new_york", "USDJPY": "new_york", "USDCAD": "new_york",
        "AUDUSD": "new_york", "NZDUSD": "new_york", "USDTRY": "new_york",
        "USDZAR": "london",   "UKOIL":  "london",
        "AUDJPY": "tokyo",    "NZDJPY": "tokyo",    "AUDCAD": "tokyo",
    }

    # ──────────────────────────────────────────────────────────────────────────

    def get_session_context(
        self,
        pair: str = "",
        dt: Optional[datetime] = None,
    ) -> SessionContext:
        """
        Return a SessionContext for the given pair at the given UTC datetime.
        If dt is None, uses the current UTC time.
        """
        if not getattr(config, "SESSION_ORCH_ENABLED", True):
            return self._fallback_context()

        if dt is None:
            dt = datetime.now(timezone.utc)

        # Work with naive UTC to avoid tz confusion
        dt = dt.replace(tzinfo=None) if dt.tzinfo else dt

        eu = _eu_dst_active(dt)
        us = _us_dst_active(dt)
        windows = _session_windows(dt)
        h = dt.hour

        # ── Active sessions ───────────────────────────────────────────────
        active: list[_SessionWindow] = [
            w for w in windows if _in_window(h, w.open_h, w.close_h)
        ]

        # ── Overlap London / New York ─────────────────────────────────────
        lon = next((w for w in windows if w.name == "london"), None)
        ny  = next((w for w in windows if w.name == "new_york"), None)
        is_overlap = bool(
            lon and ny
            and _in_window(h, lon.open_h, lon.close_h)
            and _in_window(h, ny.open_h,  ny.close_h)
        )

        # ── Primary session ───────────────────────────────────────────────
        primary = self._primary_session(pair, active, is_overlap, windows, h)

        # ── Liquidity score ───────────────────────────────────────────────
        liq = self._liquidity_score(primary, h, dt, windows)
        if is_overlap:
            liq = min(1.0, liq * 1.20)

        # ── First 3-hour window ───────────────────────────────────────────
        is_first_3h = (
            getattr(config, "SESSION_ORCH_3H_RULE_ENABLED", True)
            and self._is_first_3h(primary, h, windows)
        )

        # ── Weekend gap risk ──────────────────────────────────────────────
        gap_risk = (
            getattr(config, "SESSION_ORCH_WEEKEND_GAP_RISK", True)
            and self._is_weekend_gap_risk(dt)
        )

        # ── Confidence multiplier ─────────────────────────────────────────
        conf = self._confidence_mult(liq, is_overlap, is_first_3h, gap_risk)

        # ── Suggested ATR trail multiplier ────────────────────────────────
        trail_m = self._trail_mult(liq, is_overlap, is_first_3h)

        # ── Institutional close reference (16:00 ET in UTC) ───────────────
        inst_close = 21 if us else 22

        ctx = SessionContext(
            session_name=primary,
            active_sessions=[w.name for w in active],
            is_overlap=is_overlap,
            liquidity_score=round(liq, 3),
            is_first_3h=is_first_3h,
            is_weekend_gap_risk=gap_risk,
            confidence_mult=round(conf, 3),
            trail_atr_mult=round(trail_m, 2),
            institutional_close_utc=inst_close,
            dst_eu=eu,
            dst_us=us,
        )
        logger.debug(f"[SessionOrch] {pair} @ {dt.strftime('%H:%M')} UTC — {ctx}")
        return ctx

    # ──────────────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────────────

    def _primary_session(
        self,
        pair: str,
        active: list[_SessionWindow],
        is_overlap: bool,
        windows: list[_SessionWindow],
        h: int,
    ) -> str:
        if not active:
            return "dead"
        if is_overlap:
            return "overlap_lon_ny"
        # Pair-specific preference
        pref = self._PAIR_SESSION.get(pair.upper(), "")
        for w in active:
            if w.name == pref:
                return w.name
        # Fall back to highest-volume active session
        return max(active, key=lambda w: w.volume_pct).name

    def _liquidity_score(
        self,
        primary: str,
        h: int,
        dt: datetime,
        windows: list[_SessionWindow],
    ) -> float:
        if primary == "dead":
            return 0.10
        if primary == "overlap_lon_ny":
            return 0.95
        win = next((w for w in windows if w.name == primary), None)
        if win is None:
            return 0.50
        session_hours = (win.close_h - win.open_h) % 24 or 8
        elapsed_h = (h - win.open_h) % 24
        return _liquidity_u_curve(elapsed_h * 60, session_hours * 60)

    @staticmethod
    def _is_first_3h(
        primary: str,
        h: int,
        windows: list[_SessionWindow],
    ) -> bool:
        if primary in ("dead", "overlap_lon_ny"):
            return False
        win = next((w for w in windows if w.name == primary), None)
        if win is None:
            return False
        return (h - win.open_h) % 24 < 3

    @staticmethod
    def _is_weekend_gap_risk(dt: datetime) -> bool:
        """True on Sunday 21:00-23:59 UTC (market just reopened, gap risk elevated)."""
        return dt.weekday() == 6 and dt.hour >= 21

    @staticmethod
    def _confidence_mult(
        liq: float,
        is_overlap: bool,
        is_first_3h: bool,
        gap_risk: bool,
    ) -> float:
        base = 0.5 + liq * 0.5      # [0.5, 1.0]
        if is_overlap:
            base = min(1.30, base * 1.25)
        if is_first_3h:
            base = min(1.20, base * 1.10)
        if gap_risk:
            base *= 0.50            # Penalise gap risk heavily
        return max(0.10, base)

    @staticmethod
    def _trail_mult(
        liq: float,
        is_overlap: bool,
        is_first_3h: bool,
    ) -> float:
        base = float(getattr(config, "TRAILING_STOP_ATR_MULT", 1.5))
        if is_overlap or is_first_3h:
            # Give the trade more room to breathe during high-volatility windows
            return base * float(getattr(config, "SESSION_ORCH_OVERLAP_TRAIL_MULT", 1.30))
        if liq < 0.30:
            # Tighter trail in dead zone — less room for noise
            return base * float(getattr(config, "SESSION_ORCH_DEAD_ZONE_TRAIL_MULT", 0.70))
        return base

    @staticmethod
    def _fallback_context() -> SessionContext:
        return SessionContext(
            session_name="unknown",
            active_sessions=[],
            is_overlap=False,
            liquidity_score=0.5,
            is_first_3h=False,
            is_weekend_gap_risk=False,
            confidence_mult=1.0,
            trail_atr_mult=float(getattr(config, "TRAILING_STOP_ATR_MULT", 1.5)),
            institutional_close_utc=22,
            dst_eu=False,
            dst_us=False,
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Convenience: bulk probe for a pair list
    # ──────────────────────────────────────────────────────────────────────────

    def batch_context(
        self,
        pairs: list[str],
        dt: Optional[datetime] = None,
    ) -> dict[str, SessionContext]:
        """Return SessionContext for each pair in one call."""
        if dt is None:
            dt = datetime.now(timezone.utc)
        return {p: self.get_session_context(p, dt) for p in pairs}

    # ──────────────────────────────────────────────────────────────────────────
    # Static DST convenience
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def dst_status(dt: Optional[datetime] = None) -> dict[str, bool]:
        """Return DST status for US, EU and AU at the given UTC time."""
        if dt is None:
            dt = datetime.now(timezone.utc).replace(tzinfo=None)
        return {
            "us": _us_dst_active(dt),
            "eu": _eu_dst_active(dt),
            "au": _au_dst_active(dt),
        }


# ── Module-level singleton ────────────────────────────────────────────────────
_orchestrator: Optional[MarketSessionOrchestrator] = None


def get_orchestrator() -> MarketSessionOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = MarketSessionOrchestrator()
    return _orchestrator
