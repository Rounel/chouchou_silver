"""
ict_strategy.py
ICT (Inner Circle Trader) Concepts :
- OTE (Optimal Trade Entry) : zone Fibonacci 0.62-0.79
- Liquidity pools (BSL/SSL)
- Market manipulation zones (Judas Swing)
- Kill zones (sessions London/NY)
- Breaker blocks
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional, List, Tuple
from datetime import datetime, time, timezone
import logging

import config
from market_analysis import MarketAnalyzer

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

logger = logging.getLogger(__name__)


@dataclass
class ICTSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str     # "OTE" | "LIQUIDITY_POOL" | "JUDAS_SWING"
    confluence: List[str]
    confidence: float
    reason: str = ""


class ICTStrategy:
    """Stratégie basée sur les concepts ICT."""

    KILL_ZONES = {
        "london_open":  (time(7, 0),  time(10, 0)),
        "new_york_open": (time(13, 0), time(16, 0)),
        "london_close": (time(15, 0), time(17, 0)),
        "asian_range":  (time(0, 0),  time(3, 0)),
    }

    def __init__(
        self,
        atr_sl_mult:   float = 1.5,   # Multiplicateur ATR pour le Stop Loss
        rr:            float = 2.5,   # Risk-Reward (TP = SL × rr)
        swing_lookback: int  = 5,     # Nombre de swing highs/lows à conserver
        ote_fib_low:   float = 0.62,  # Fibonacci bas de la zone OTE
        ote_fib_high:  float = 0.79,  # Fibonacci haut de la zone OTE
    ):
        self.analyzer       = MarketAnalyzer()
        self.atr_sl_mult    = atr_sl_mult
        self.rr             = rr
        self.swing_lookback = swing_lookback
        self.ote_fib_low    = ote_fib_low
        self.ote_fib_high   = ote_fib_high

    # ──────────────────────────────────────────
    # KILL ZONES
    # ──────────────────────────────────────────

    def is_kill_zone(self, dt: Optional[datetime] = None) -> Optional[str]:
        """Vérifie si on est dans une kill zone ICT (heure UTC)."""
        dt = dt or _utcnow()
        t = dt.time()
        for name, (start, end) in self.KILL_ZONES.items():
            if start <= t <= end:
                return name
        return None

    # ──────────────────────────────────────────
    # OTE (Optimal Trade Entry)
    # ──────────────────────────────────────────

    def find_ote_zone(
        self, swing_high: float, swing_low: float, direction: str
    ) -> Tuple[float, float]:
        """
        Zone OTE = retracement Fibonacci 0.62 à 0.79.
        Direction buy : retracement depuis swing high vers swing low.
        Direction sell : retracement depuis swing low vers swing high.
        """
        rng = swing_high - swing_low
        if direction == "buy":
            ote_high = swing_high - rng * self.ote_fib_low
            ote_low  = swing_high - rng * self.ote_fib_high
        else:
            ote_low  = swing_low + rng * self.ote_fib_low
            ote_high = swing_low + rng * self.ote_fib_high
        return ote_low, ote_high

    # ──────────────────────────────────────────
    # LIQUIDITY POOLS
    # ──────────────────────────────────────────

    def find_liquidity_pools(self, df: pd.DataFrame) -> dict:
        """
        Buy-side liquidity (BSL) = swing highs avec clusters de stops.
        Sell-side liquidity (SSL) = swing lows avec clusters de stops.
        """
        swing_highs = self.analyzer.find_swing_highs(df)
        swing_lows  = self.analyzer.find_swing_lows(df)

        bsl = [h for _, h in swing_highs[-self.swing_lookback:]] if swing_highs else []
        ssl = [l for _, l in swing_lows[-self.swing_lookback:]]  if swing_lows  else []

        return {"BSL": bsl, "SSL": ssl}

    # ──────────────────────────────────────────
    # JUDAS SWING (faux mouvement avant reversal)
    # ──────────────────────────────────────────

    def detect_judas_swing(self, df: pd.DataFrame) -> Optional[str]:
        """
        Judas Swing = faux breakout pendant la session asiatique ou early Londres.
        Identifié quand le prix dépasse un niveau clé et revient rapidement.
        """
        close = df['close'].iloc[-1]
        high  = df['high'].iloc[-1]
        low   = df['low'].iloc[-1]
        prev_close = df['close'].iloc[-2]

        # Mouvement fort suivi d'un retournement
        body = abs(close - prev_close)
        upper_wick = high - max(close, prev_close)
        lower_wick = min(close, prev_close) - low

        if upper_wick > body * 2 and close < prev_close:
            return "bearish_judas"
        if lower_wick > body * 2 and close > prev_close:
            return "bullish_judas"
        return None

    # ──────────────────────────────────────────
    # BREAKER BLOCKS
    # ──────────────────────────────────────────

    def find_breaker_blocks(self, df: pd.DataFrame) -> List[dict]:
        """
        Breaker Block = Order block qui a été cassé et devient support/résistance.
        """
        obs = []
        closes = df['close'].values
        highs  = df['high'].values
        lows   = df['low'].values
        opens_ = df['open'].values
        n = len(df)

        for i in range(5, n - 5):
            if closes[i] < opens_[i]:
                ob_low = lows[i]
                broken = any(closes[j] < ob_low for j in range(i+1, min(i+10, n)))
                if broken:
                    # Marquer si le breaker a déjà été retesté (tested = moins de force)
                    tested = any(
                        lows[j] <= highs[i] and highs[j] >= lows[i]
                        for j in range(i + 3, n)
                    )
                    obs.append({
                        "type": "bearish_breaker",
                        "high": highs[i], "low": lows[i],
                        "index": i, "tested": tested,
                    })

        result = obs[-5:]
        if getattr(config, "ICT_BREAKER_FRESH_ONLY", False):
            result = [b for b in result if not b.get("tested", False)]
        return result

    @staticmethod
    def _get_midnight_open(df: pd.DataFrame) -> Optional[float]:
        """Retourne le prix d'ouverture de la bougie 00:00 UTC du jour courant."""
        if df.index.dtype != "datetime64[ns]" and not hasattr(df.index, "hour"):
            return None
        try:
            today = pd.Timestamp.utcnow().normalize()
            mask = df.index >= today
            if mask.any():
                return float(df.loc[mask, "open"].iloc[0])
        except Exception:
            pass
        return None

    @staticmethod
    def _kz_weight(current_dt: datetime, kz_start: time, kz_end: time) -> float:
        """Poids décroissant dans la KZ : 1.0 au début, 0.6 à la fin."""
        t = current_dt.time()
        start_min = kz_start.hour * 60 + kz_start.minute
        end_min   = kz_end.hour   * 60 + kz_end.minute
        cur_min   = t.hour * 60 + t.minute
        if end_min <= start_min:
            return 1.0
        elapsed = (cur_min - start_min) / (end_min - start_min)
        return max(0.6, 1.0 - elapsed * 0.4)

    # ──────────────────────────────────────────
    # SWEEP DETECTION (local, évite import circulaire)
    # ──────────────────────────────────────────

    def _detect_recent_sweep(self, df: pd.DataFrame,
                             lookback_bars: int = 10) -> Optional[str]:
        """
        Détecte si un liquidity sweep a eu lieu dans les dernières `lookback_bars` barres.
        Retourne 'bullish_sweep' | 'bearish_sweep' | None.
        """
        swing_highs = self.analyzer.find_swing_highs(df, lookback=3)
        swing_lows  = self.analyzer.find_swing_lows(df,  lookback=3)
        if not swing_highs or not swing_lows:
            return None

        last_swing_high = swing_highs[-1][1]
        last_swing_low  = swing_lows[-1][1]

        window = df.iloc[-lookback_bars:]
        for i in range(len(window)):
            bar_high  = window['high'].iloc[i]
            bar_low   = window['low'].iloc[i]
            bar_close = window['close'].iloc[i]

            if bar_high > last_swing_high and bar_close < last_swing_high:
                return "bearish_sweep"
            if bar_low < last_swing_low and bar_close > last_swing_low:
                return "bullish_sweep"
        return None

    # ──────────────────────────────────────────
    # SIGNAL ICT
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> ICTSignal:
        """Génère un signal ICT complet."""
        condition = self.analyzer.analyze(df)
        ind = self.analyzer.get_indicators(df)
        close = df['close'].iloc[-1]
        atr = ind.atr

        confluence = []
        direction  = None
        setup_type = ""
        entry      = close

        # Kill zone check + pondération optionnelle
        now = _utcnow()
        kz  = self.is_kill_zone(now)
        if kz:
            if getattr(config, "ICT_KILL_ZONE_WEIGHTED", False):
                kz_info = self.KILL_ZONES[kz]
                kz_w    = self._kz_weight(now, kz_info[0], kz_info[1])
                confluence.append(f"Kill Zone : {kz} (poids={kz_w:.2f})")
            else:
                confluence.append(f"Kill Zone : {kz}")
        else:
            kz_w = 1.0

        # Midnight Open (00:00 UTC) comme niveau de pivot supplémentaire
        if getattr(config, "ICT_MIDNIGHT_OPEN_ENABLED", False):
            mo = self._get_midnight_open(df)
            if mo is not None:
                confluence.append(f"Midnight Open @ {mo:.5f}")

        # Liquidity pools
        pools = self.find_liquidity_pools(df)
        swing_highs = self.analyzer.find_swing_highs(df)
        swing_lows  = self.analyzer.find_swing_lows(df)

        if not swing_highs or not swing_lows:
            return ICTSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason="Pas assez de données de structure"
            )

        last_sh = swing_highs[-1][1]
        last_sl = swing_lows[-1][1]
        prev_sh = swing_highs[-2][1] if len(swing_highs) > 1 else last_sh
        prev_sl = swing_lows[-2][1]  if len(swing_lows)  > 1 else last_sl

        # ── Détection sweep préalable ──
        recent_sweep = self._detect_recent_sweep(df, config.ICT_SWEEP_LOOKBACK)

        # ── OTE Setup Bullish ──
        if condition.trend == "bullish" and close < last_sh:
            ote_low, ote_high = self.find_ote_zone(last_sh, last_sl, "buy")
            sweep_ok = (not config.ICT_OTE_REQUIRES_SWEEP) or (recent_sweep == "bullish_sweep")
            if sweep_ok and ote_low <= close <= ote_high:
                direction  = "buy"
                setup_type = "OTE"
                confluence.append(f"OTE zone ({ote_low:.5f} - {ote_high:.5f})")
                confluence.append("Trend haussier confirmé")
                if recent_sweep == "bullish_sweep":
                    confluence.append("Bullish sweep préalable")

        # ── OTE Setup Bearish ──
        elif condition.trend == "bearish" and close > last_sl:
            ote_low, ote_high = self.find_ote_zone(last_sh, last_sl, "sell")
            sweep_ok = (not config.ICT_OTE_REQUIRES_SWEEP) or (recent_sweep == "bearish_sweep")
            if sweep_ok and ote_low <= close <= ote_high:
                direction  = "sell"
                setup_type = "OTE"
                confluence.append(f"OTE zone ({ote_low:.5f} - {ote_high:.5f})")
                confluence.append("Trend baissier confirmé")
                if recent_sweep == "bearish_sweep":
                    confluence.append("Bearish sweep préalable")

        # ── Judas Swing ──
        judas = self.detect_judas_swing(df)
        if judas and not direction:
            if judas == "bullish_judas":
                direction  = "buy"
                setup_type = "JUDAS_SWING"
                confluence.append("Bullish Judas Swing")
            elif judas == "bearish_judas":
                direction  = "sell"
                setup_type = "JUDAS_SWING"
                confluence.append("Bearish Judas Swing")

        # ── Liquidity Pool Targets ──
        if pools["BSL"] and direction == "sell":
            nearest_bsl = max([l for l in pools["BSL"] if l < close], default=None)
            if nearest_bsl:
                confluence.append(f"BSL target @ {nearest_bsl:.5f}")

        if pools["SSL"] and direction == "buy":
            nearest_ssl = max([l for l in pools["SSL"] if l < close], default=None)
            if nearest_ssl:
                confluence.append(f"SSL swept @ {nearest_ssl:.5f}")

        # Confluence EMA
        if direction == "buy" and ind.above_ema_slow:
            confluence.append("Au-dessus EMA200")
        elif direction == "sell" and not ind.above_ema_slow:
            confluence.append("En dessous EMA200")

        if not direction:
            return ICTSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Pas de setup ICT (trend={condition.trend}, kz={kz})"
            )

        # ── Stop Loss et Take Profit ──
        sl_dist = atr * self.atr_sl_mult
        if direction == "buy":
            sl = entry - sl_dist
            tp = entry + sl_dist * self.rr
            # Target vers BSL
            bsl_targets = [h for h in pools["BSL"] if h > entry + sl_dist * 2]
            if bsl_targets:
                tp = min(bsl_targets)
                confluence.append(f"TP vers BSL @ {tp:.5f}")
        else:
            sl = entry + sl_dist
            tp = entry - sl_dist * self.rr
            ssl_targets = [l for l in pools["SSL"] if l < entry - sl_dist * 2]
            if ssl_targets:
                tp = max(ssl_targets)
                confluence.append(f"TP vers SSL @ {tp:.5f}")

        confidence = min(1.0, len(confluence) * 0.2)
        # Pondération KZ si activée (début de session = plus de poids)
        if getattr(config, "ICT_KILL_ZONE_WEIGHTED", False) and kz:
            confidence = min(1.0, confidence * kz_w)

        return ICTSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_type,
            confluence=confluence,
            confidence=confidence,
            reason=f"Setup ICT : {setup_type} | Kill Zone : {kz}",
        )
