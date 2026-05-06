"""
setup_scanner.py
Scanner unifié de setups institutionnels (SMC / candlestick / chart patterns / stat).

Scoring par confluence :
  SMC  : OB +40, FVG +20, Sweep +30, Inducement +15
  Candles : Engulfing +25, Hammer +20, Doji +15, Morning/Evening Star +35, Inside +20
  Patterns : Double bottom/top +30, Head & Shoulders +35
  Stats : RSI divergence +20, TD Sequential +25, BB rejection +20

Activé par SETUP_SCANNER_ENABLED = True.
Retourne jusqu'à SETUP_SCANNER_MAX_RESULTS setups filtrés par SETUP_SCANNER_MIN_SCORE.
"""

import logging
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
import pandas as pd

import config

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Dataclass
# ──────────────────────────────────────────────────────────────

@dataclass
class SetupScore:
    setup_type:  str
    direction:   str          # "buy" | "sell" | "neutral"
    score:       float        # 0–100
    confluences: List[str]    = field(default_factory=list)
    timeframe:   str          = "unknown"
    source:      str          = "unknown"  # "smc"|"candlestick"|"chart_pattern"|"stat"


# ──────────────────────────────────────────────────────────────
# SetupScanner
# ──────────────────────────────────────────────────────────────

class SetupScanner:
    """
    Scanner de setups multi-source.

    Usage :
        scanner = SetupScanner()
        setups  = scanner.scan(df, pair, atr, timeframe, smc_signal)
        for s in setups:
            logger.info(f"{s.setup_type} {s.direction} score={s.score:.0f}")
    """

    def scan(
        self,
        df: pd.DataFrame,
        pair: str,
        atr: float,
        timeframe: str = "H1",
        smc_signal: Optional[dict] = None,
    ) -> List[SetupScore]:
        """
        Lance tous les scanners et retourne les N meilleurs setups filtrés.
        Retourne [] si SETUP_SCANNER_ENABLED=False ou données insuffisantes.
        """
        if not getattr(config, "SETUP_SCANNER_ENABLED", False):
            return []
        if df is None or len(df) < 10:
            return []

        min_score  = getattr(config, "SETUP_SCANNER_MIN_SCORE",  50.0)
        max_results = getattr(config, "SETUP_SCANNER_MAX_RESULTS", 3)

        all_setups: List[SetupScore] = []
        all_setups.extend(self._scan_smc(df, pair, atr, smc_signal, timeframe))
        all_setups.extend(self._scan_candlestick(df, atr, timeframe))
        all_setups.extend(self._scan_chart_patterns(df, atr, timeframe))
        all_setups.extend(self._scan_stat_setups(df, atr, timeframe))

        filtered = [s for s in all_setups if s.score >= min_score]
        filtered.sort(key=lambda s: s.score, reverse=True)
        return filtered[:max_results]

    # ──────────────────────────────────────────
    # SMC SETUPS
    # ──────────────────────────────────────────

    def _scan_smc(
        self,
        df: pd.DataFrame,
        pair: str,
        atr: float,
        smc_signal: Optional[dict],
        timeframe: str,
    ) -> List[SetupScore]:
        results = []

        if smc_signal is None:
            return results

        sig_dir = str(smc_signal.get("signal", "")).lower()
        if sig_dir not in ("buy", "sell"):
            return results

        score = 0.0
        confs = []

        # Order Block présent
        if smc_signal.get("order_block"):
            score += 40.0
            confs.append("OB")

        # Fair Value Gap
        if smc_signal.get("fvg"):
            score += 20.0
            confs.append("FVG")

        # Liquidity Sweep
        if smc_signal.get("sweep") or smc_signal.get("liquidity_sweep"):
            score += 30.0
            confs.append("Sweep")

        # Inducement / Stop Hunt
        if smc_signal.get("inducement") or smc_signal.get("stop_hunt"):
            score += 15.0
            confs.append("Inducement")

        # BOS / CHoCH
        if smc_signal.get("bos") or smc_signal.get("choch"):
            score += 10.0
            confs.append("BOS/CHoCH")

        if score > 0:
            results.append(SetupScore(
                setup_type="smc_confluence",
                direction=sig_dir,
                score=min(score, 100.0),
                confluences=confs,
                timeframe=timeframe,
                source="smc",
            ))

        return results

    # ──────────────────────────────────────────
    # CANDLESTICK SETUPS
    # ──────────────────────────────────────────

    def _scan_candlestick(
        self,
        df: pd.DataFrame,
        atr: float,
        timeframe: str,
    ) -> List[SetupScore]:
        results = []
        if len(df) < 3:
            return results

        opens  = df["open"].values.astype(float)
        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        closes = df["close"].values.astype(float)
        n = len(closes)

        c0, o0, h0, l0 = closes[-1], opens[-1], highs[-1], lows[-1]
        c1, o1, h1, l1 = closes[-2], opens[-2], highs[-2], lows[-2]
        c2, o2         = closes[-3], opens[-3] if n >= 3 else (c1, o1)

        body0 = abs(c0 - o0)
        body1 = abs(c1 - o1)
        range0 = h0 - l0 + 1e-10
        range1 = h1 - l1 + 1e-10

        # Bullish Engulfing
        if c1 < o1 and c0 > o0 and c0 > o1 and o0 < c1 and body0 > body1 * 0.8:
            results.append(SetupScore(
                setup_type="bullish_engulfing", direction="buy", score=25.0,
                confluences=["BullEngulfing"], timeframe=timeframe, source="candlestick",
            ))

        # Bearish Engulfing
        if c1 > o1 and c0 < o0 and c0 < o1 and o0 > c1 and body0 > body1 * 0.8:
            results.append(SetupScore(
                setup_type="bearish_engulfing", direction="sell", score=25.0,
                confluences=["BearEngulfing"], timeframe=timeframe, source="candlestick",
            ))

        # Hammer (bullish) : petite bougie avec longue mèche basse
        lower_wick0 = (min(c0, o0) - l0)
        upper_wick0 = (h0 - max(c0, o0))
        if lower_wick0 > body0 * 2.0 and upper_wick0 < body0 * 0.5 and body0 > atr * 0.1:
            results.append(SetupScore(
                setup_type="hammer", direction="buy", score=20.0,
                confluences=["Hammer"], timeframe=timeframe, source="candlestick",
            ))

        # Shooting Star (bearish)
        if upper_wick0 > body0 * 2.0 and lower_wick0 < body0 * 0.5 and body0 > atr * 0.1:
            results.append(SetupScore(
                setup_type="shooting_star", direction="sell", score=20.0,
                confluences=["ShootingStar"], timeframe=timeframe, source="candlestick",
            ))

        # Doji : corps < 10% du range
        if body0 < range0 * 0.10 and range0 > atr * 0.3:
            results.append(SetupScore(
                setup_type="doji", direction="neutral", score=15.0,
                confluences=["Doji"], timeframe=timeframe, source="candlestick",
            ))

        # Morning Star (3 bougies bullish reversal)
        if n >= 3:
            body2 = abs(c2 - o2)
            if (c2 < o2 and body2 > atr * 0.4         # bougie 1 : bearish forte
                    and abs(c1 - o1) < atr * 0.3       # bougie 2 : petite
                    and c0 > o0 and body0 > atr * 0.3  # bougie 3 : bullish forte
                    and c0 > (o2 + c2) / 2):
                results.append(SetupScore(
                    setup_type="morning_star", direction="buy", score=35.0,
                    confluences=["MorningStar"], timeframe=timeframe, source="candlestick",
                ))

        # Evening Star (3 bougies bearish reversal)
        if n >= 3:
            body2 = abs(c2 - o2)
            if (c2 > o2 and body2 > atr * 0.4
                    and abs(c1 - o1) < atr * 0.3
                    and c0 < o0 and body0 > atr * 0.3
                    and c0 < (o2 + c2) / 2):
                results.append(SetupScore(
                    setup_type="evening_star", direction="sell", score=35.0,
                    confluences=["EveningStar"], timeframe=timeframe, source="candlestick",
                ))

        # Inside Bar
        if h0 <= h1 and l0 >= l1:
            direction = "buy" if c1 > o1 else "sell"
            results.append(SetupScore(
                setup_type="inside_bar", direction=direction, score=20.0,
                confluences=["InsideBar"], timeframe=timeframe, source="candlestick",
            ))

        return results

    # ──────────────────────────────────────────
    # CHART PATTERNS
    # ──────────────────────────────────────────

    def _scan_chart_patterns(
        self,
        df: pd.DataFrame,
        atr: float,
        timeframe: str,
    ) -> List[SetupScore]:
        results = []
        if len(df) < 20:
            return results

        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        closes = df["close"].values.astype(float)

        # Double Bottom
        db = self._detect_double_bottom(lows, closes, atr)
        if db:
            results.append(SetupScore(
                setup_type="double_bottom", direction="buy", score=30.0,
                confluences=["DoubleBottom"], timeframe=timeframe, source="chart_pattern",
            ))

        # Double Top
        dt = self._detect_double_top(highs, closes, atr)
        if dt:
            results.append(SetupScore(
                setup_type="double_top", direction="sell", score=30.0,
                confluences=["DoubleTop"], timeframe=timeframe, source="chart_pattern",
            ))

        # Head and Shoulders (bearish)
        hns = self._detect_head_shoulders(highs, lows, closes, atr)
        if hns == "bearish":
            results.append(SetupScore(
                setup_type="head_and_shoulders", direction="sell", score=35.0,
                confluences=["HnS_Bear"], timeframe=timeframe, source="chart_pattern",
            ))
        elif hns == "bullish":
            results.append(SetupScore(
                setup_type="inverse_head_shoulders", direction="buy", score=35.0,
                confluences=["HnS_Bull"], timeframe=timeframe, source="chart_pattern",
            ))

        return results

    @staticmethod
    def _detect_double_bottom(
        lows: np.ndarray,
        closes: np.ndarray,
        atr: float,
        lookback: int = 30,
    ) -> bool:
        window = lows[-lookback:]
        if len(window) < 10:
            return False
        idx_min1 = int(np.argmin(window[:len(window)//2]))
        idx_min2 = int(np.argmin(window[len(window)//2:])) + len(window)//2
        if idx_min1 == idx_min2:
            return False
        l1, l2 = window[idx_min1], window[idx_min2]
        if abs(l1 - l2) > atr * 0.5:
            return False
        middle_high = float(np.max(window[idx_min1:idx_min2 + 1]))
        if middle_high - max(l1, l2) < atr * 0.5:
            return False
        return float(closes[-1]) > middle_high * 0.99

    @staticmethod
    def _detect_double_top(
        highs: np.ndarray,
        closes: np.ndarray,
        atr: float,
        lookback: int = 30,
    ) -> bool:
        window = highs[-lookback:]
        if len(window) < 10:
            return False
        idx_max1 = int(np.argmax(window[:len(window)//2]))
        idx_max2 = int(np.argmax(window[len(window)//2:])) + len(window)//2
        if idx_max1 == idx_max2:
            return False
        h1, h2 = window[idx_max1], window[idx_max2]
        if abs(h1 - h2) > atr * 0.5:
            return False
        middle_low = float(np.min(window[idx_max1:idx_max2 + 1]))
        if min(h1, h2) - middle_low < atr * 0.5:
            return False
        return float(closes[-1]) < middle_low * 1.01

    @staticmethod
    def _detect_head_shoulders(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        atr: float,
        lookback: int = 50,
    ) -> str:
        if len(highs) < lookback:
            return "none"
        h = highs[-lookback:]
        l = lows[-lookback:]
        n = len(h)
        third = n // 3

        ls = float(np.max(h[:third]))
        head = float(np.max(h[third:2*third]))
        rs = float(np.max(h[2*third:]))

        if head > ls * 1.01 and head > rs * 1.01 and abs(ls - rs) < atr:
            neckline = float(np.min(l[third//2: 2*third + third//2]))
            if float(closes[-1]) < neckline:
                return "bearish"

        # Inverse HnS
        ls_l = float(np.min(l[:third]))
        head_l = float(np.min(l[third:2*third]))
        rs_l = float(np.min(l[2*third:]))

        if head_l < ls_l * 0.99 and head_l < rs_l * 0.99 and abs(ls_l - rs_l) < atr:
            neckline = float(np.max(h[third//2: 2*third + third//2]))
            if float(closes[-1]) > neckline:
                return "bullish"

        return "none"

    # ──────────────────────────────────────────
    # STAT SETUPS
    # ──────────────────────────────────────────

    def _scan_stat_setups(
        self,
        df: pd.DataFrame,
        atr: float,
        timeframe: str,
    ) -> List[SetupScore]:
        results = []
        if len(df) < 20:
            return results

        closes = df["close"].values.astype(float)

        # RSI divergence
        rsi_div = self._detect_rsi_divergence(closes)
        if rsi_div == "bullish":
            results.append(SetupScore(
                setup_type="rsi_divergence_bull", direction="buy", score=20.0,
                confluences=["RSIDivBull"], timeframe=timeframe, source="stat",
            ))
        elif rsi_div == "bearish":
            results.append(SetupScore(
                setup_type="rsi_divergence_bear", direction="sell", score=20.0,
                confluences=["RSIDivBear"], timeframe=timeframe, source="stat",
            ))

        # TD Sequential (simplified 9-count)
        td = self._td_sequential_count(closes)
        if td >= 9:
            direction = "sell" if closes[-1] > closes[-5] else "buy"
            results.append(SetupScore(
                setup_type="td_sequential", direction=direction, score=25.0,
                confluences=[f"TDSeq{td}"], timeframe=timeframe, source="stat",
            ))

        # Bollinger Band rejection
        bb = self._bb_rejection(closes, atr)
        if bb == "buy":
            results.append(SetupScore(
                setup_type="bb_lower_rejection", direction="buy", score=20.0,
                confluences=["BBRejectLow"], timeframe=timeframe, source="stat",
            ))
        elif bb == "sell":
            results.append(SetupScore(
                setup_type="bb_upper_rejection", direction="sell", score=20.0,
                confluences=["BBRejectHigh"], timeframe=timeframe, source="stat",
            ))

        return results

    @staticmethod
    def _detect_rsi_divergence(closes: np.ndarray, period: int = 14) -> str:
        """Détecte divergence RSI : prix fait nouveau low/high mais RSI ne confirme pas."""
        if len(closes) < period + 10:
            return "none"

        def rsi(arr, p=14):
            deltas = np.diff(arr)
            gains  = np.where(deltas > 0, deltas, 0.0)
            losses = np.where(deltas < 0, -deltas, 0.0)
            avg_g  = np.mean(gains[:p])
            avg_l  = np.mean(losses[:p])
            rsi_vals = [0.0] * p
            for i in range(p, len(arr) - 1):
                avg_g = (avg_g * (p - 1) + gains[i]) / p
                avg_l = (avg_l * (p - 1) + losses[i]) / p
                rs = avg_g / (avg_l + 1e-10)
                rsi_vals.append(100.0 - 100.0 / (1.0 + rs))
            return rsi_vals

        rsi_vals = rsi(closes, period)
        if len(rsi_vals) < 10:
            return "none"

        # Comparer les 5 dernières barres vs les 5 barres avant
        price_recent  = closes[-5:]
        price_prev    = closes[-10:-5]
        rsi_recent    = rsi_vals[-5:]
        rsi_prev      = rsi_vals[-10:-5]

        price_new_low = float(np.min(price_recent)) < float(np.min(price_prev))
        rsi_higher    = float(np.min(rsi_recent))   > float(np.min(rsi_prev))
        if price_new_low and rsi_higher:
            return "bullish"

        price_new_high = float(np.max(price_recent)) > float(np.max(price_prev))
        rsi_lower      = float(np.max(rsi_recent))   < float(np.max(rsi_prev))
        if price_new_high and rsi_lower:
            return "bearish"

        return "none"

    @staticmethod
    def _td_sequential_count(closes: np.ndarray) -> int:
        """Compte le setup TD Sequential (barres consécutives close > close 4 barres avant)."""
        if len(closes) < 14:
            return 0
        count = 0
        for i in range(4, len(closes)):
            if closes[i] > closes[i - 4]:
                count += 1
            else:
                count = 0
        return count

    @staticmethod
    def _bb_rejection(closes: np.ndarray, atr: float, period: int = 20) -> str:
        """Détecte un rejet des bandes de Bollinger sur la dernière bougie."""
        if len(closes) < period:
            return "none"
        window = closes[-period:]
        mean   = float(np.mean(window))
        std    = float(np.std(window))
        upper  = mean + 2.0 * std
        lower  = mean - 2.0 * std
        last   = float(closes[-1])
        prev   = float(closes[-2])

        if prev <= lower and last > lower:
            return "buy"
        if prev >= upper and last < upper:
            return "sell"
        return "none"
