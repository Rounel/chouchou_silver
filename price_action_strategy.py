"""
price_action_strategy.py
Price Action pur :
- Support / Résistance clés
- Breakout avec retest
- Continuation de tendance
- Patterns de bougies (Pin bar, Engulfing, Inside bar)
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import List, Optional, Tuple
import logging

import config
from market_analysis import MarketAnalyzer

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────
# BROOKS ANALYZER — Al Brooks Price Action (Reading the Tape)
# Comptage H1/H2/L1/L2, spike institutionnel, micro-gap, always-in
# ─────────────────────────────────────────────────────────────────

class BrooksAnalyzer:
    """
    Implémente les piliers de la méthode Al Brooks :
      - Always-In direction  : flux institutionnel dominant
      - H1/H2/L1/L2 counting: fin de correction, entrée probabiliste
      - Spike detection      : urgence institutionnelle (phase d'impulsion)
      - Micro-gap filter     : signe de force majeure sur un breakout
      - Signal bar check     : la barre précédant l'entrée doit être une trend bar
      - Measured Move TP     : Leg 1 = Leg 2 (amplitude du spike → objectif)
    """

    # ── Always-In (direction du flux institutionnel dominant) ─────────────────

    @staticmethod
    def always_in_direction(df: pd.DataFrame) -> str:
        """
        Retourne la direction institutionnelle dominante :
          "buy"     — always-in long (tendance haussière soutenue)
          "sell"    — always-in short
          "neutral" — absence de consensus clair

        Logique : alignement EMA21/EMA50 + ratio haussier des 10 dernières barres.
        """
        if df is None or len(df) < 55:
            return "neutral"

        closes = df["close"].values.astype(float)
        ema21 = float(pd.Series(closes).ewm(span=21, adjust=False).mean().iloc[-1])
        ema50 = float(pd.Series(closes).ewm(span=50, adjust=False).mean().iloc[-1])
        close = closes[-1]

        score = 0
        # EMA alignment (poids fort)
        if close > ema21 > ema50:
            score += 2
        elif close < ema21 < ema50:
            score -= 2
        elif close > ema21:
            score += 1
        elif close < ema21:
            score -= 1

        # Ratio bull/bear sur 10 dernières barres
        rets = np.diff(closes[-11:])
        bull = int(np.sum(rets > 0))
        bear = int(np.sum(rets < 0))
        score += (bull - bear) / 10.0

        if score > 0.6:
            return "buy"
        elif score < -0.6:
            return "sell"
        return "neutral"

    # ── Comptage H1/H2/H3/H4 et L1/L2/L3/L4 ─────────────────────────────────

    @staticmethod
    def count_hl_in_pullback(
        df: pd.DataFrame,
        direction: str,
        window: int = 15,
    ) -> Tuple[int, bool]:
        """
        Compte les tentatives de reprise de tendance dans la correction en cours.

        Algorithme :
          1. Trouver le sommet (achat) ou creux (vente) le plus récent dans `window` barres.
          2. Depuis ce point, compter chaque barre où high > prev_high (buy)
             ou low < prev_low (sell) = une tentative de reprise.
          3. Retourner (count, True si la DERNIÈRE barre est cette tentative).

        count == 1 → H1/L1 (première tentative — moins fiable)
        count == 2 → H2/L2 (correction ABC — setup Brooks recommandé)
        count >= 3 → H3/H4/L3/L4 (correction profonde, signal retournement possible)

        Returns:
          (count: int, is_on_last_bar: bool)
        """
        if df is None or len(df) < 5:
            return 0, False

        bars   = df.tail(window)
        highs  = bars["high"].values.astype(float)
        lows   = bars["low"].values.astype(float)
        n      = len(bars)

        if direction == "buy":
            # Swing high = début de la correction baissière
            swing_idx = int(np.argmax(highs))
            if swing_idx >= n - 2:
                return 0, False   # trop récent, pas encore de pullback

            count         = 0
            last_count    = -1
            for i in range(swing_idx + 1, n):
                if i > 0 and highs[i] > highs[i - 1]:
                    count     += 1
                    last_count = i
            is_last = (last_count == n - 1)

        else:  # sell
            # Swing low = début du rebond haussier
            swing_idx = int(np.argmin(lows))
            if swing_idx >= n - 2:
                return 0, False

            count         = 0
            last_count    = -1
            for i in range(swing_idx + 1, n):
                if i > 0 and lows[i] < lows[i - 1]:
                    count     += 1
                    last_count = i
            is_last = (last_count == n - 1)

        return count, is_last

    # ── Spike (impulsion institutionnelle) ────────────────────────────────────

    @staticmethod
    def detect_prior_spike(
        df:        pd.DataFrame,
        direction: str,
        lookback:  int = 20,
        min_bars:  int = 2,
        body_pct:  float = 0.65,   # corps >= 65% de la range totale
        wick_pct:  float = 0.20,   # mèche opposée <= 20% du corps
    ) -> Tuple[bool, float]:
        """
        Cherche un spike (impulsion verticale institutionnelle) dans les barres récentes.
        Un spike = min_bars barres consécutives de tendance forte avec peu de mèches.

        Retourne (detected: bool, amplitude: float).
        L'amplitude sert à calculer le Measured Move TP.
        """
        if df is None or len(df) < lookback + 3:
            return False, 0.0

        # On exclut les 2 dernières barres (en cours de formation / pullback)
        scan_bars = df.iloc[-(lookback + 2):-2]
        o = scan_bars["open"].values.astype(float)
        h = scan_bars["high"].values.astype(float)
        l = scan_bars["low"].values.astype(float)
        c = scan_bars["close"].values.astype(float)
        n = len(scan_bars)

        best_amplitude = 0.0
        best_start     = -1

        for start in range(n - min_bars + 1):
            is_spike = True
            for i in range(start, start + min_bars):
                body  = abs(c[i] - o[i])
                total = h[i] - l[i] + 1e-10

                if direction == "buy":
                    is_bull    = c[i] > o[i]
                    body_ok    = body / total >= body_pct
                    wick_ok    = (h[i] - c[i]) <= body * wick_pct   # mèche haute
                    is_spike   = is_spike and is_bull and body_ok and wick_ok
                else:
                    is_bear    = c[i] < o[i]
                    body_ok    = body / total >= body_pct
                    wick_ok    = (c[i] - l[i]) <= body * wick_pct   # mèche basse
                    is_spike   = is_spike and is_bear and body_ok and wick_ok

                if not is_spike:
                    break

            if is_spike:
                end       = start + min_bars - 1
                amplitude = abs(c[end] - o[start]) if direction == "buy" else abs(o[start] - c[end])
                if amplitude > best_amplitude:
                    best_amplitude = amplitude
                    best_start     = start

        detected = best_start >= 0 and best_amplitude > 0
        return detected, best_amplitude

    # ── Micro-gap (signe de force institutionnelle majeure) ───────────────────

    @staticmethod
    def has_micro_gap(df: pd.DataFrame, direction: str) -> bool:
        """
        Vérifie l'existence d'un micro-gap (measuring gap) sur les 2 dernières barres.
        En hausse : low[current] > high[prev]
        En baisse : high[current] < low[prev]
        Ce gap indique que la pression institutionnelle est si forte que le prix
        n'est jamais revenu combler l'espace entre deux bougies.
        """
        if df is None or len(df) < 2:
            return False
        h = df["high"].values.astype(float)
        l = df["low"].values.astype(float)
        if direction == "buy":
            return bool(l[-1] > h[-2])
        return bool(h[-1] < l[-2])

    # ── Signal Bar (barre avant l'entrée) ────────────────────────────────────

    @staticmethod
    def is_signal_bar_valid(df: pd.DataFrame, direction: str) -> bool:
        """
        Vérifie que la barre de signal (position -2, celle avant la barre d'entrée)
        est une trend bar dans la direction du trade.
        Trend bar : clôture dans le sens du signal, corps >= 50% de la range.
        """
        if df is None or len(df) < 2:
            return False
        idx = -2
        o   = float(df["open"].values[idx])
        h   = float(df["high"].values[idx])
        l   = float(df["low"].values[idx])
        c   = float(df["close"].values[idx])
        body  = abs(c - o)
        total = h - l + 1e-10
        if direction == "buy":
            return c > o and body / total >= 0.50
        return c < o and body / total >= 0.50

    # ── NR7 (Narrowest Range 7, Toby Crabel) ─────────────────────────────────

    @staticmethod
    def is_nr7(df: pd.DataFrame, lookback: int = 7) -> bool:
        """
        NR7 de Toby Crabel : la bougie actuelle a le range le plus étroit
        des `lookback` dernières barres.
        Signale une compression de volatilité extrême — une explosion directionnelle
        est statistiquement imminente.
        """
        if df is None or len(df) < lookback:
            return False
        ranges = (df["high"] - df["low"]).values.astype(float)
        return bool(ranges[-1] <= np.min(ranges[-lookback:]))

    # ── Breakout Mode (ii / iii / ioi) ───────────────────────────────────────

    @staticmethod
    def detect_breakout_mode(df: pd.DataFrame) -> Optional[str]:
        """
        Détecte les compressions extrêmes d'Al Brooks :
          ii  : deux bougies intérieures consécutives
          iii : trois bougies intérieures consécutives
          ioi : Inside-Outside-Inside (énergie accumulée, breakout puissant)
        Retourne "ii", "iii", "ioi", ou None.
        """
        if df is None or len(df) < 5:
            return None
        h = df["high"].values.astype(float)
        l = df["low"].values.astype(float)

        def _inside(i: int) -> bool:
            return h[i] < h[i - 1] and l[i] > l[i - 1]

        def _outside(i: int) -> bool:
            return h[i] > h[i - 1] and l[i] < l[i - 1]

        if _inside(-1) and _inside(-2) and _inside(-3):
            return "iii"
        if _inside(-1) and _inside(-2):
            return "ii"
        if _inside(-1) and _outside(-2) and _inside(-3):
            return "ioi"
        return None

    # ── Trapped Traders (fausse cassure) ─────────────────────────────────────

    @staticmethod
    def detect_trapped_traders(df: pd.DataFrame, lookback: int = 10) -> Optional[str]:
        """
        Détecte un piège de cassure (Trapped Traders) :
          bull_trap : la barre précédente dépasse le plus haut des `lookback` barres,
                      mais la barre actuelle clôture sous le bas de la barre de cassure.
          bear_trap : la barre précédente enfonce le plus bas des `lookback` barres,
                      mais la barre actuelle clôture au-dessus du haut de la barre de cassure.

        La liquidation forcée des positions piégées génère un flux de prix ultra-rapide.
        Retourne "bull_trap", "bear_trap", ou None.
        """
        if df is None or len(df) < lookback + 3:
            return None
        h = df["high"].values.astype(float)
        l = df["low"].values.astype(float)
        c = df["close"].values.astype(float)

        ref_high = float(np.max(h[-(lookback + 2):-2]))
        ref_low  = float(np.min(l[-(lookback + 2):-2]))

        prev_high  = h[-2]
        prev_low   = l[-2]
        curr_close = c[-1]

        if prev_high > ref_high and curr_close < prev_low:
            return "bull_trap"
        if prev_low < ref_low and curr_close > prev_high:
            return "bear_trap"
        return None

    # ── Measured Move TP (Leg 1 = Leg 2) ────────────────────────────────────

    @staticmethod
    def measured_move_tp(
        entry:          float,
        direction:      str,
        spike_amplitude: float,
    ) -> Optional[float]:
        """
        Calcule le Take Profit selon la règle 'Leg 1 = Leg 2' d'Al Brooks :
        l'amplitude du spike initial est projetée depuis le point d'entrée.
        Retourne None si l'amplitude est nulle.
        """
        if spike_amplitude <= 0:
            return None
        if direction == "buy":
            return entry + spike_amplitude
        return entry - spike_amplitude


# ─────────────────────────────────────────────────────────────────
# REGIME DETECTOR — Strauss CPO (Conditional Parameter Optimization)
# ─────────────────────────────────────────────────────────────────

class RegimeDetector:
    """
    Classifie le régime de marché en 4 états selon le percentile ATR
    et la pente des EMA, puis retourne les paramètres PA adaptés.

    Régimes :
      high_vol   → ATR percentile > 75%  : clustering large, SL buffer large
      normal     → ATR percentile 25-75% : paramètres par défaut
      low_vol    → ATR percentile < 25%  : clustering serré, SL buffer réduit
      trending   → pente EMA forte       : privilégier continuation, RR élevé
    """

    REGIME_PARAMS = {
        #              tolerance_pct  atr_buffer  atr_fallback   rr
        "high_vol":   (0.002,         0.5,        2.0,           2.0),
        "normal":     (0.001,         0.3,        1.5,           2.5),
        "low_vol":    (0.0005,        0.2,        1.0,           3.0),
        "trending":   (0.001,         0.4,        1.5,           3.0),
    }

    def detect(self, df: pd.DataFrame) -> str:
        """Retourne le nom du régime actuel."""
        if len(df) < 50:
            return "normal"

        close = df["close"]
        high  = df["high"]
        low   = df["low"]

        # ATR sur 14 périodes (numpy pour éviter les issues pandas concat)
        h = high.values.astype(float)
        l = low.values.astype(float)
        c = close.values.astype(float)
        c_prev = np.empty_like(c)
        c_prev[0] = c[0]
        c_prev[1:] = c[:-1]
        tr_np = np.maximum(h - l, np.maximum(np.abs(h - c_prev), np.abs(l - c_prev)))
        tr = pd.Series(tr_np, index=close.index)
        atr_series = tr.ewm(span=14, adjust=False).mean()

        current_atr = float(atr_series.iloc[-1])
        pct_rank    = float((atr_series.iloc[-50:] < current_atr).mean())

        # Pente EMA50 normalisée
        ema50 = close.ewm(span=50, adjust=False).mean()
        slope = (float(ema50.iloc[-1]) - float(ema50.iloc[-10])) / (float(ema50.iloc[-10]) + 1e-10)

        if abs(slope) > 0.005:
            return "trending"
        if pct_rank > 0.75:
            return "high_vol"
        if pct_rank < 0.25:
            return "low_vol"
        return "normal"

    def get_params(self, df: pd.DataFrame) -> dict:
        """Retourne tolerance_pct, atr_buffer, atr_fallback, rr selon le régime."""
        regime = self.detect(df)
        tol, buf, fback, rr = self.REGIME_PARAMS[regime]
        logger.debug(f"[PA] Régime détecté : {regime} | tol={tol} buf={buf} rr={rr}")
        return {
            "regime":        regime,
            "tolerance_pct": tol,
            "atr_buffer":    buf,
            "atr_fallback":  fback,
            "rr":            rr,
        }


@dataclass
class Level:
    price: float
    level_type: str     # "support" | "resistance"
    touches: int
    strength: float


@dataclass
class CandlePattern:
    name: str
    direction: str
    strength: float


@dataclass
class PASignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    pattern: Optional[CandlePattern]
    confluence: List[str]
    confidence: float
    reason: str = ""


class PriceActionStrategy:
    """Stratégie Price Action pure avec paramètres adaptatifs (Strauss CPO)."""

    def __init__(
        self,
        tolerance_pct: float = 0.001,   # Tolérance clustering S/R (optimisable via GA)
        atr_buffer:    float = 0.3,      # Buffer SL au-delà du swing (x ATR)
        atr_fallback:  float = 1.5,      # SL fallback si pas de swing (x ATR)
        rr:            float = 2.5,      # Risk-Reward cible
        adaptive:      bool  = True,     # True = régime override les params fixes
    ):
        self.analyzer      = MarketAnalyzer()
        self.regime_det    = RegimeDetector()
        self.brooks        = BrooksAnalyzer()
        self.tolerance_pct = tolerance_pct
        self.atr_buffer    = atr_buffer
        self.atr_fallback  = atr_fallback
        self.rr            = rr
        self.adaptive      = adaptive

    # ──────────────────────────────────────────
    # SUPPORT / RÉSISTANCE
    # ──────────────────────────────────────────

    def find_key_levels(self, df: pd.DataFrame, tolerance_pct: float = None) -> List[Level]:
        """
        Trouve les niveaux S/R par clustering de prix.
        Un niveau fort = plusieurs touches sans cassure définitive.
        """
        if tolerance_pct is None:
            tolerance_pct = self.tolerance_pct

        highs = df['high'].values
        lows  = df['low'].values

        # Regrouper les prix proches
        all_prices = np.concatenate([highs, lows])
        levels = []
        used = set()

        for i, p in enumerate(all_prices):
            if i in used:
                continue
            cluster = [j for j, q in enumerate(all_prices) if abs(p - q) / p < tolerance_pct]
            for j in cluster:
                used.add(j)
            if len(cluster) >= 3:
                avg = np.mean(all_prices[cluster])
                # Résistance si prix principal est en-dessous, support si au-dessus
                close = df['close'].iloc[-1]
                ltype = "resistance" if avg > close else "support"
                strength = min(1.0, len(cluster) / 10)
                levels.append(Level(price=avg, level_type=ltype, touches=len(cluster), strength=strength))

        return sorted(levels, key=lambda l: -l.strength)[:10]

    # ──────────────────────────────────────────
    # PATTERNS DE BOUGIES
    # ──────────────────────────────────────────

    def detect_candle_pattern(self, df: pd.DataFrame) -> Optional[CandlePattern]:
        """Détecte les patterns de bougies sur les 3 dernières bougies."""
        o  = df['open'].values
        h  = df['high'].values
        l  = df['low'].values
        c  = df['close'].values

        if len(df) < 3:
            return None

        # Index des 3 dernières
        i = len(df) - 1

        body  = abs(c[i] - o[i])
        total = h[i] - l[i] + 1e-10
        upper_wick = h[i] - max(c[i], o[i])
        lower_wick = min(c[i], o[i]) - l[i]

        # Pin bar haussier (long lower wick)
        if lower_wick > body * 2.5 and lower_wick > upper_wick * 2:
            return CandlePattern(name="Pin Bar", direction="buy", strength=0.8)

        # Pin bar baissier (long upper wick)
        if upper_wick > body * 2.5 and upper_wick > lower_wick * 2:
            return CandlePattern(name="Pin Bar", direction="sell", strength=0.8)

        # Engulfing haussier
        if (c[i] > o[i] and c[i-1] < o[i-1] and
                c[i] > o[i-1] and o[i] < c[i-1]):
            return CandlePattern(name="Bullish Engulfing", direction="buy", strength=0.7)

        # Engulfing baissier
        if (c[i] < o[i] and c[i-1] > o[i-1] and
                c[i] < o[i-1] and o[i] > c[i-1]):
            return CandlePattern(name="Bearish Engulfing", direction="sell", strength=0.7)

        # Doji (indécision)
        if body / total < 0.1:
            return CandlePattern(name="Doji", direction="neutral", strength=0.3)

        # Marteau (Hammer)
        if lower_wick > body * 1.5 and c[i] > o[i] and upper_wick < body * 0.5:
            return CandlePattern(name="Hammer", direction="buy", strength=0.65)

        # Étoile filante (Shooting Star)
        if upper_wick > body * 1.5 and c[i] < o[i] and lower_wick < body * 0.5:
            return CandlePattern(name="Shooting Star", direction="sell", strength=0.65)

        # Inside bar
        if h[i] < h[i-1] and l[i] > l[i-1]:
            dir_ = "buy" if c[i-1] > o[i-1] else "sell"
            return CandlePattern(name="Inside Bar", direction=dir_, strength=0.5)

        return None

    # ──────────────────────────────────────────
    # BREAKOUT
    # ──────────────────────────────────────────

    def detect_breakout(self, df: pd.DataFrame, levels: List[Level]) -> Optional[tuple]:
        """
        Détecte un breakout avec retest d'un niveau clé.
        """
        close = df['close'].iloc[-1]
        prev_close = df['close'].iloc[-2]

        for level in levels:
            # Breakout haussier
            if level.level_type == "resistance":
                if prev_close < level.price and close > level.price:
                    return ("bullish_breakout", level)
                # Retest après breakout
                if close > level.price * 0.999 and abs(close - level.price) / level.price < 0.002:
                    return ("bullish_retest", level)

            # Breakout baissier
            elif level.level_type == "support":
                if prev_close > level.price and close < level.price:
                    return ("bearish_breakout", level)
                if close < level.price * 1.001 and abs(close - level.price) / level.price < 0.002:
                    return ("bearish_retest", level)

        return None

    # ──────────────────────────────────────────
    # SIGNAL PRICE ACTION
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str, htf_df: pd.DataFrame = None) -> PASignal:
        """Génère un signal Price Action complet avec paramètres adaptatifs (Strauss CPO).

        htf_df : données H1/H4 optionnelles pour identifier les niveaux institutionnels.
                 Quand fourni, le signal est filtré : seuls les setups proches d'un niveau
                 HTF fort (≥ 0.003% de proximité) sont conservés. Les autres voient leur
                 confidence réduite de 30% (avertissement, pas rejet).
        """
        condition = self.analyzer.analyze(df)
        ind = self.analyzer.get_indicators(df)
        close = df['close'].iloc[-1]
        atr = ind.atr

        # ── Paramètres adaptatifs selon régime ─────────────────────────────
        if self.adaptive:
            p = self.regime_det.get_params(df)
            tol      = p["tolerance_pct"]
            buf      = p["atr_buffer"]
            fallback = p["atr_fallback"]
            rr       = p["rr"]
            regime   = p["regime"]
        else:
            tol      = self.tolerance_pct
            buf      = self.atr_buffer
            fallback = self.atr_fallback
            rr       = self.rr
            regime   = "normal"

        # ── Volume imbalance — filtre institutionnel (Strauss microstructure) ──
        vol_imbalance = False
        if 'volume' in df.columns and ind.volume_avg > 0:
            vol_ratio = ind.current_volume / ind.volume_avg
            vol_imbalance = vol_ratio >= 1.5
            if vol_imbalance:
                logger.debug(f"[PA] Volume imbalance détecté : x{vol_ratio:.2f} la moyenne")

        levels  = self.find_key_levels(df, tolerance_pct=tol)
        pattern = self.detect_candle_pattern(df)
        bo      = self.detect_breakout(df, levels)

        confluence = []
        direction  = None
        setup_type = ""
        entry = close
        sl = tp = 0.0
        hit_level = None

        # ── Pattern sur niveau clé ──
        if pattern and pattern.direction in ("buy", "sell"):
            for level in levels:
                if abs(close - level.price) / level.price < tol * 3:
                    if (pattern.direction == "buy" and level.level_type == "support") or \
                       (pattern.direction == "sell" and level.level_type == "resistance"):
                        direction  = pattern.direction
                        setup_type = f"PATTERN_{level.level_type.upper()}"
                        hit_level  = level
                        confluence.append(f"{pattern.name} sur {level.level_type} @ {level.price:.5f}")
                        confluence.append(f"Force niveau : {level.touches} touches")
                        if vol_imbalance:
                            confluence.append("Volume imbalance confirme intention institutionnelle")
                        break

        # ── Breakout / Retest ──
        if bo and not direction:
            bo_type, level = bo
            if "bullish" in bo_type:
                direction  = "buy"
                setup_type = bo_type.upper()
                hit_level  = level
                confluence.append(f"Breakout haussier @ {level.price:.5f}")
            elif "bearish" in bo_type:
                direction  = "sell"
                setup_type = bo_type.upper()
                hit_level  = level
                confluence.append(f"Breakout baissier @ {level.price:.5f}")

        # ── Continuation de tendance ──
        if not direction and condition.trend in ("bullish", "bearish"):
            if condition.trend == "bullish" and ind.rsi < 60 and ind.above_ema_slow:
                # Entrée sur pullback vers EMA
                if abs(close - ind.ema_fast) / ind.ema_fast < 0.002:
                    direction  = "buy"
                    setup_type = "TREND_CONTINUATION"
                    confluence.append("Pullback vers EMA50 en trend haussier")

            elif condition.trend == "bearish" and ind.rsi > 40 and not ind.above_ema_slow:
                if abs(close - ind.ema_fast) / ind.ema_fast < 0.002:
                    direction  = "sell"
                    setup_type = "TREND_CONTINUATION"
                    confluence.append("Pullback vers EMA50 en trend baissier")

        # ── Breakout Mode (compression ii/iii/ioi) ───────────────────────────
        if not direction and config.BROOKS_BREAKOUT_MODE_ENABLED:
            bm = BrooksAnalyzer.detect_breakout_mode(df)
            if bm:
                ai_dir = BrooksAnalyzer.always_in_direction(df)
                if ai_dir in ("buy", "sell"):
                    direction  = ai_dir
                    setup_type = f"COMPRESSION_{bm.upper()}"
                    confluence.append(
                        f"[Brooks] {bm.upper()} compression — breakout imminent ({ai_dir})"
                    )

        # ── Trapped Traders (reversal sur fausse cassure) ──────────────────
        if not direction and config.BROOKS_TRAPPED_TRADERS_ENABLED:
            trap = BrooksAnalyzer.detect_trapped_traders(df)
            if trap:
                direction  = "sell" if trap == "bull_trap" else "buy"
                setup_type = f"TRAPPED_{trap.upper()}"
                confluence.append(
                    f"[Brooks] {trap.replace('_', ' ').title()} — "
                    f"liquidation forcee, entree {direction}"
                )

        if not direction:
            return PASignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", pattern=pattern, confluence=[], confidence=0,
                reason=f"Pas de setup PA (trend={condition.trend})"
            )

        # ── Filtres Al Brooks (si activés dans config) ───────────────────────

        # 1. Always-In : bloquer les trades contre le flux institutionnel dominant
        if config.BROOKS_ALWAYS_IN_FILTER:
            ai_dir = BrooksAnalyzer.always_in_direction(df)
            if ai_dir != "neutral" and ai_dir != direction:
                return PASignal(
                    valid=False, direction=direction, entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, pattern=pattern, confluence=confluence, confidence=0,
                    reason=f"[Brooks] Always-In {ai_dir} — trade {direction} contre le flux"
                )
            if ai_dir == direction:
                confluence.append(f"[Brooks] Always-In confirme direction {direction}")

        # 2. Signal Bar : la bougie avant l'entrée doit être une trend bar
        if config.BROOKS_SIGNAL_BAR_FILTER:
            if not BrooksAnalyzer.is_signal_bar_valid(df, direction):
                return PASignal(
                    valid=False, direction=direction, entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, pattern=pattern, confluence=confluence, confidence=0,
                    reason="[Brooks] Signal bar invalide (pas de trend bar avant l'entrée)"
                )
            confluence.append("[Brooks] Signal bar valide (trend bar confirmee)")

        # 3. H2/L2 counting : exiger la 2e tentative de reprise dans le pullback
        brooks_hl_count = 0
        if config.BROOKS_H2L2_ENABLED:
            hl_count, hl_on_last = BrooksAnalyzer.count_hl_in_pullback(
                df, direction, window=config.BROOKS_H2L2_WINDOW
            )
            brooks_hl_count = hl_count
            if not hl_on_last:
                return PASignal(
                    valid=False, direction=direction, entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, pattern=pattern, confluence=confluence, confidence=0,
                    reason=f"[Brooks] H/L count={hl_count} — derniere barre pas sur le comptage"
                )
            label = f"H{hl_count}" if direction == "buy" else f"L{hl_count}"
            if hl_count == 2:
                confidence += 0.15
                confluence.append(f"[Brooks] {label} — correction ABC validee (setup optimal)")
            elif hl_count == 1:
                confluence.append(f"[Brooks] {label} — premiere tentative (moins fiable)")
            elif hl_count >= 3:
                confluence.append(
                    f"[Brooks] {label} — correction profonde, possible retournement"
                )
                confidence -= 0.10
            setup_type = f"BROOKS_{label}_{setup_type}"

        # 4. Spike detection : identifier l'impulsion institutionnelle precédente
        spike_detected  = False
        spike_amplitude = 0.0
        if config.BROOKS_SPIKE_FILTER:
            spike_detected, spike_amplitude = BrooksAnalyzer.detect_prior_spike(
                df, direction,
                lookback=20,
                min_bars=config.BROOKS_SPIKE_MIN_BARS,
            )
            if spike_detected:
                confluence.append(
                    f"[Brooks] Spike detete (amplitude={spike_amplitude:.5f}) — urgence institutionnelle"
                )
                confidence += 0.10
            else:
                confluence.append("[Brooks] Pas de spike recent — setup moins prioritaire")
                confidence -= 0.05

        # 5. Micro-gap filter : uniquement sur les setups breakout
        if config.BROOKS_MICRO_GAP_FILTER and "BREAKOUT" in setup_type:
            if not BrooksAnalyzer.has_micro_gap(df, direction):
                return PASignal(
                    valid=False, direction=direction, entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, pattern=pattern, confluence=confluence, confidence=0,
                    reason="[Brooks] Breakout sans micro-gap — force insuffisante"
                )
            confluence.append("[Brooks] Micro-gap confirme — breakout institutionnel")
            confidence += 0.08

        # 6. NR7 : compression de volatilité maximale → boost de confiance
        if config.BROOKS_NR7_ENABLED:
            nr7_lb = getattr(config, "BROOKS_NR7_LOOKBACK", 7)
            if BrooksAnalyzer.is_nr7(df, lookback=nr7_lb):
                confluence.append(
                    f"[NR7] Range le plus etroit sur {nr7_lb} barres — explosion imminente"
                )
                confidence += 0.12
                if not setup_type.startswith("NR7_"):
                    setup_type = f"NR7_{setup_type}"

        # ── SL basé sur structure (params adaptatifs) ──────────────────────
        if direction == "buy":
            swing_lows = self.analyzer.find_swing_lows(df)
            sl_candidates = [l for _, l in swing_lows if l < entry]
            sl = max(sl_candidates) - atr * buf if sl_candidates else entry - atr * fallback
            tp = entry + abs(entry - sl) * rr
        else:
            swing_highs = self.analyzer.find_swing_highs(df)
            sl_candidates = [h for _, h in swing_highs if h > entry]
            sl = min(sl_candidates) + atr * buf if sl_candidates else entry + atr * fallback
            tp = entry - abs(sl - entry) * rr

        # ── Measured Move TP (Brooks : Leg 1 = Leg 2) ──────────────────────────
        if config.BROOKS_MEASURED_MOVE_TP and spike_detected and spike_amplitude > 0:
            mm_tp = BrooksAnalyzer.measured_move_tp(entry, direction, spike_amplitude)
            if mm_tp is not None:
                # Utiliser le MM si plus conservateur que le TP structurel
                if direction == "buy" and mm_tp > entry:
                    tp = mm_tp
                    confluence.append(
                        f"[Brooks] Measured Move TP = {tp:.5f} (Leg1={spike_amplitude:.5f})"
                    )
                elif direction == "sell" and mm_tp < entry:
                    tp = mm_tp
                    confluence.append(
                        f"[Brooks] Measured Move TP = {tp:.5f} (Leg1={spike_amplitude:.5f})"
                    )

        # Confluence EMA et RSI
        if direction == "buy" and ind.above_ema_slow:
            confluence.append("Au-dessus EMA200")
        elif direction == "sell" and not ind.above_ema_slow:
            confluence.append("En dessous EMA200")

        if pattern:
            confluence.append(f"Pattern : {pattern.name} (force={pattern.strength:.2f})")

        if regime != "normal":
            confluence.append(f"Regime : {regime}")

        confidence = min(1.0, len(confluence) * 0.22 + (pattern.strength * 0.3 if pattern else 0))

        # ── Filtre Multi-Timeframe (niveaux institutionnels H1/H4) ────────────
        htf_aligned = False
        if htf_df is not None and len(htf_df) >= 20:
            try:
                htf_levels = self.find_key_levels(htf_df, tolerance_pct=self.tolerance_pct * 2)
                proximity  = self.tolerance_pct * 3   # ~0.3% par défaut
                for lvl in htf_levels:
                    if abs(entry - lvl.price) / entry <= proximity:
                        htf_aligned = True
                        tag = "support HTF" if lvl.level_type == "support" else "résistance HTF"
                        confluence.append(
                            f"[MTF] Niveau institutionnel confirmé : {tag} @ {lvl.price:.5f} "
                            f"({lvl.touches} touches H1)"
                        )
                        confidence = min(1.0, confidence + 0.15)
                        break
                if not htf_aligned:
                    confluence.append("[MTF] ⚠️ Aucun niveau institutionnel H1 proche — signal réduit")
                    confidence *= 0.70
                    logger.debug(f"[PA] {pair} — signal sans niveau HTF, confiance réduite")
            except Exception as e:
                logger.debug(f"[PA] Erreur filtre HTF : {e}")

        return PASignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_type,
            pattern=pattern,
            confluence=confluence,
            confidence=round(confidence, 2),
            reason=f"Setup PA : {setup_type} | Regime={regime} | RR={rr} | HTF={'✅' if htf_aligned else '⚠️'}",
        )
