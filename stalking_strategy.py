"""
stalking_strategy.py
Stratégie de Stalking Ultime (Multi-Timeframe Sniper H1 → M1).

Principe :
  Le H1 définit le biais directionnel institutionnel via un triple filtre
  (EMA 200, EMA 30/150, Dow structure, RSI, MACD).
  Le M1 capture l'entrée chirurgicale via une compression NR7 + Signal Bar
  Brooks au contact d'une zone de confluence H1.
  SL micro M1 / TP structurel H1 → ratios Risk/Reward massifs (1:5 à 1:10+).

Architecture :
  1. TrendValidatorHTF — Biais H1 (5 couches : Dow, EMA200, EMA30/150, RSI, MACD)
  2. Kill Zone ICT       — Entrée uniquement pendant London/NY Open
  3. Compression NR7    — La dernière barre M1 a le plus petit range des N barres
  4. Brooks Signal Bar  — Corps ≥ min_body × range, bougie directionnelle
  5. Entry Stop         — Buy/Sell Stop au tick au-dessus/dessous de la Signal Bar
  6. SL structurel M1   — Juste sous/sur l'extrême NR7 + buffer ATR
  7. TP structurel H1   — Prochain swing H1 visible (min rr_min × SL)
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd

from market_analysis import calc_atr

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ──────────────────────────────────────────────────────────────────────
# SIGNAL DATACLASS
# ──────────────────────────────────────────────────────────────────────

@dataclass
class StalkingSignal:
    valid:        bool
    direction:    str          # "buy" | "sell" | ""
    entry:        float
    stop_loss:    float
    take_profit:  float
    setup_type:   str          # "STALKING_BULL" | "STALKING_BEAR"
    confidence:   float
    confluence:   List[str] = field(default_factory=list)
    reason:       str = ""
    h1_bias:      str = "neutral"   # biais H1 validé
    kill_zone:    str = ""          # Kill Zone active
    nr7_range:    float = 0.0       # range de la barre NR7 M1
    brooks_valid: bool = False      # Signal Bar Brooks validée


# ──────────────────────────────────────────────────────────────────────
# VALIDATEUR DE TENDANCE HTF (Triple Filtre Institutionnel)
# ──────────────────────────────────────────────────────────────────────

class TrendValidatorHTF:
    """
    Valide le biais directionnel sur les données H1 via 5 couches :

    Couche 1 — Structure de Dow : HH/HL (bull) ou LH/LL (bear) sur 3 barres H1
    Couche 2 — EMA 200 institutionnelle : prix > EMA200 (bull) ou < (bear)
    Couche 3 — Golden Cross EMA 30/150 : EMA30 > EMA150 (bull) ou < (bear)
    Couche 4 — Momentum RSI : RSI > rsi_bull_thr (bull) ou < rsi_bear_thr (bear)
    Couche 5 — MACD Histogramme : croissant positif (bull) ou décroissant négatif (bear)

    Le biais est confirmé si au moins `min_layers` couches convergent.
    """

    def __init__(
        self,
        ema_fast:      int   = 30,
        ema_slow:      int   = 150,
        ema_inst:      int   = 200,
        rsi_period:    int   = 14,
        rsi_bull_thr:  float = 55.0,
        rsi_bear_thr:  float = 45.0,
        macd_fast:     int   = 12,
        macd_slow:     int   = 26,
        macd_signal_p: int   = 9,
        min_layers:    int   = 3,
    ):
        self.ema_fast      = ema_fast
        self.ema_slow      = ema_slow
        self.ema_inst      = ema_inst
        self.rsi_period    = rsi_period
        self.rsi_bull_thr  = rsi_bull_thr
        self.rsi_bear_thr  = rsi_bear_thr
        self.macd_fast     = macd_fast
        self.macd_slow     = macd_slow
        self.macd_signal_p = macd_signal_p
        self.min_layers    = min_layers

    def _rsi(self, closes: np.ndarray) -> float:
        s    = pd.Series(closes)
        d    = s.diff()
        gain = d.clip(lower=0).ewm(com=self.rsi_period - 1, adjust=False).mean()
        loss = (-d.clip(upper=0)).ewm(com=self.rsi_period - 1, adjust=False).mean()
        rs   = gain / loss.replace(0, np.nan)
        val  = (100 - 100 / (1 + rs)).iloc[-1]
        return float(val) if not np.isnan(val) else 50.0

    def _macd_hist(self, closes: pd.Series) -> Tuple[float, float]:
        """Retourne (hist_courant, hist_précédent)."""
        ema_f = closes.ewm(span=self.macd_fast,  adjust=False).mean()
        ema_s = closes.ewm(span=self.macd_slow,  adjust=False).mean()
        macd  = ema_f - ema_s
        sig   = macd.ewm(span=self.macd_signal_p, adjust=False).mean()
        hist  = macd - sig
        return float(hist.iloc[-1]), float(hist.iloc[-2])

    def _dow_structure(
        self, high: pd.Series, low: pd.Series
    ) -> Tuple[bool, bool]:
        """
        Bull : dernier high > high précédent ET low T-2 > low T-3 (HH + HL).
        Bear : dernier high < high précédent ET low T-2 < low T-3 (LH + LL).
        """
        h = high.values
        l = low.values
        is_bull = bool(h[-1] > h[-2] and l[-2] > l[-3])
        is_bear = bool(h[-1] < h[-2] and l[-2] < l[-3])
        return is_bull, is_bear

    def analyze(
        self, df_h1: pd.DataFrame
    ) -> Tuple[str, List[str]]:
        """
        Retourne (biais, liste_confluences) où biais ∈ {"bullish", "bearish", "neutral"}.
        """
        needed = self.ema_inst + 10
        if len(df_h1) < needed:
            return "neutral", [
                f"H1 données insuffisantes ({len(df_h1)} < {needed})"
            ]

        close = df_h1["close"].astype(float)
        high  = df_h1["high"].astype(float)
        low   = df_h1["low"].astype(float)

        ema30  = close.ewm(span=self.ema_fast, adjust=False).mean()
        ema150 = close.ewm(span=self.ema_slow, adjust=False).mean()
        ema200 = close.ewm(span=self.ema_inst, adjust=False).mean()

        close_val  = float(close.iloc[-1])
        ema200_val = float(ema200.iloc[-1])
        ema30_val  = float(ema30.iloc[-1])
        ema150_val = float(ema150.iloc[-1])

        rsi              = self._rsi(close.values)
        hist_cur, hist_p = self._macd_hist(close)
        is_dow_bull, is_dow_bear = self._dow_structure(high, low)

        bull_score  = 0
        bear_score  = 0
        confluences: List[str] = []

        # Couche 1 — Dow Structure
        if is_dow_bull:
            bull_score += 1
            confluences.append("Dow H1 haussier (HH/HL confirmé)")
        elif is_dow_bear:
            bear_score += 1
            confluences.append("Dow H1 baissier (LH/LL confirmé)")

        # Couche 2 — EMA 200 institutionnelle
        if close_val > ema200_val:
            bull_score += 1
            confluences.append(f"Price > EMA200 H1 ({ema200_val:.5f})")
        elif close_val < ema200_val:
            bear_score += 1
            confluences.append(f"Price < EMA200 H1 ({ema200_val:.5f})")

        # Couche 3 — Golden Cross EMA 30/150
        if ema30_val > ema150_val:
            bull_score += 1
            confluences.append(
                f"Golden Cross H1 : EMA30 ({ema30_val:.5f}) > EMA150 ({ema150_val:.5f})"
            )
        elif ema30_val < ema150_val:
            bear_score += 1
            confluences.append(
                f"Death Cross H1 : EMA30 ({ema30_val:.5f}) < EMA150 ({ema150_val:.5f})"
            )

        # Couche 4 — RSI Momentum
        if rsi > self.rsi_bull_thr:
            bull_score += 1
            confluences.append(
                f"RSI H1 = {rsi:.1f} > {self.rsi_bull_thr} (momentum haussier fort)"
            )
        elif rsi < self.rsi_bear_thr:
            bear_score += 1
            confluences.append(
                f"RSI H1 = {rsi:.1f} < {self.rsi_bear_thr} (momentum baissier fort)"
            )

        # Couche 5 — MACD Histogramme
        if hist_cur > 0 and hist_cur > hist_p:
            bull_score += 1
            confluences.append(f"MACD hist H1 croissant ({hist_cur:.6f} ↑)")
        elif hist_cur < 0 and hist_cur < hist_p:
            bear_score += 1
            confluences.append(f"MACD hist H1 décroissant ({hist_cur:.6f} ↓)")

        if bull_score >= self.min_layers and bull_score > bear_score:
            return "bullish", confluences
        if bear_score >= self.min_layers and bear_score > bull_score:
            return "bearish", confluences
        return "neutral", confluences


# ──────────────────────────────────────────────────────────────────────
# STRATÉGIE STALKING ULTIME
# ──────────────────────────────────────────────────────────────────────

class StalkingStrategy:
    """
    Stratégie Multi-Timeframe Sniper : H1 biais → M1 entrée chirurgicale.

    Flow d'exécution :
      1. TrendValidatorHTF confirme le biais H1 (≥ min_htf_layers couches)
      2. Kill Zone active (London Open 07-10h UTC ou NY Open 13-16h UTC)
      3. NR7 détecté sur la dernière barre M1 (energie compressée)
      4. Brooks Signal Bar : corps ≥ brooks_min_body × range, directionnelle
      5. Entry = Buy/Sell Stop au-dessus/dessous de la barre NR7
      6. SL = extrême opposé NR7 − sl_atr_mult × ATR
      7. TP = prochain swing structurel H1 (fallback : rr_min × SL dist)
      8. Vérification RR minimum (rr_min)
    """

    KILL_ZONES = {
        "london_open": (time(7, 0),  time(10, 0)),
        "ny_open":     (time(13, 0), time(16, 0)),
    }

    def __init__(
        self,
        ema_fast:          int   = 30,
        ema_slow:          int   = 150,
        ema_inst:          int   = 200,
        rsi_bull_thr:      float = 55.0,
        rsi_bear_thr:      float = 45.0,
        min_htf_layers:    int   = 3,
        nr_period:         int   = 7,
        sl_atr_mult:       float = 0.3,
        max_range_atr:     float = 0.8,
        brooks_min_body:   float = 0.50,
        rr_min:            float = 3.0,
        h1_swing_lookback: int   = 20,
        kill_zone_required: bool = True,
    ):
        self.validator = TrendValidatorHTF(
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            ema_inst=ema_inst,
            rsi_bull_thr=rsi_bull_thr,
            rsi_bear_thr=rsi_bear_thr,
            min_layers=min_htf_layers,
        )
        self.nr_period           = nr_period
        self.sl_atr_mult         = sl_atr_mult
        self.max_range_atr       = max_range_atr
        self.brooks_min_body     = brooks_min_body
        self.rr_min              = rr_min
        self.h1_swing_lookback   = h1_swing_lookback
        self.kill_zone_required  = kill_zone_required

    # ──────────────────────────────────────────
    # HELPERS PRIVÉS
    # ──────────────────────────────────────────

    def _current_kill_zone(
        self, dt: Optional[datetime] = None
    ) -> Optional[str]:
        """Retourne le nom de la Kill Zone active ou None."""
        t = (dt or _utcnow()).time()
        for name, (start, end) in self.KILL_ZONES.items():
            if start <= t <= end:
                return name
        return None

    def _detect_nr7(
        self, high: np.ndarray, low: np.ndarray
    ) -> bool:
        """
        True si la dernière barre a le plus petit range des nr_period dernières.
        (Toby Crabel NR7 — compression maximale avant explosion directionnelle.)
        """
        if len(high) < self.nr_period:
            return False
        ranges    = high - low
        cur_range = ranges[-1]
        prev_min  = ranges[-self.nr_period:-1].min()
        return bool(cur_range < prev_min)

    def _brooks_signal_bar(
        self,
        open_: float,
        high:  float,
        low:   float,
        close: float,
        direction: str,
    ) -> bool:
        """
        Validation Signal Bar Al Brooks :
          • corps (|close − open|) ≥ brooks_min_body × range total
          • bougie directionnelle (bull bar pour BUY, bear bar pour SELL)
        """
        bar_range = high - low
        if bar_range <= 0:
            return False
        body = abs(close - open_)
        if body < self.brooks_min_body * bar_range:
            return False
        if direction == "buy":
            return bool(close > open_)
        return bool(close < open_)

    def _find_h1_tp(
        self,
        df_h1:     pd.DataFrame,
        direction: str,
        entry:     float,
        sl_dist:   float,
    ) -> Optional[float]:
        """
        Cherche le prochain niveau structurel H1 comme cible TP.

        Buy  : prochain swing high H1 > entry + rr_min × sl_dist
        Sell : prochain swing low  H1 < entry − rr_min × sl_dist

        Retourne None si aucun niveau éligible n'est trouvé dans le lookback.
        """
        if df_h1 is None or len(df_h1) < 5:
            return None

        lb          = min(self.h1_swing_lookback, len(df_h1) - 1)
        min_tp_dist = sl_dist * self.rr_min

        if direction == "buy":
            highs      = df_h1["high"].astype(float).values[-lb:]
            candidates = [h for h in highs if h > entry + min_tp_dist]
            return float(min(candidates)) if candidates else None
        else:
            lows       = df_h1["low"].astype(float).values[-lb:]
            candidates = [l for l in lows if l < entry - min_tp_dist]
            return float(max(candidates)) if candidates else None

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(
        self,
        df:     pd.DataFrame,
        pair:   str,
        htf_df: Optional[pd.DataFrame] = None,
    ) -> StalkingSignal:
        """
        Génère un signal de stalking ou retourne un signal invalide avec raison.

        df     : données M1 (LTF, au moins nr_period + 5 barres)
        pair   : symbole (pour logs)
        htf_df : données H1 (HTF, au moins ema_inst + 10 barres requises)
        """

        def _no(reason: str, h1_bias: str = "neutral") -> StalkingSignal:
            return StalkingSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="STALKING", confidence=0,
                reason=reason, h1_bias=h1_bias,
            )

        # ── 1. Validation du biais HTF ───────────────────────────────────────
        if htf_df is None or len(htf_df) < self.validator.ema_inst + 10:
            return _no("H1 non disponible ou insuffisant pour le stalking")

        h1_bias, h1_confluences = self.validator.analyze(htf_df)

        if h1_bias == "neutral":
            return _no(
                f"Biais H1 neutre — triple filtre non aligné "
                f"({len(h1_confluences)} couche(s))",
                h1_bias=h1_bias,
            )

        direction = "buy" if h1_bias == "bullish" else "sell"

        # ── 2. Kill Zone ─────────────────────────────────────────────────────
        kz = self._current_kill_zone()
        if self.kill_zone_required and kz is None:
            return _no(
                "Hors Kill Zone — entrée requise London Open (7-10h) ou NY Open (13-16h UTC)",
                h1_bias=h1_bias,
            )

        # ── 3. Données M1 ────────────────────────────────────────────────────
        needed = self.nr_period + 5
        if len(df) < needed:
            return _no(
                f"M1 données insuffisantes ({len(df)} < {needed})",
                h1_bias=h1_bias,
            )

        high_m1  = df["high"].astype(float).values
        low_m1   = df["low"].astype(float).values
        open_m1  = df["open"].astype(float).values
        close_m1 = df["close"].astype(float).values

        atr = calc_atr(df)
        if atr <= 0:
            return _no("ATR M1 invalide", h1_bias=h1_bias)

        # ── 4. Compression NR7 ───────────────────────────────────────────────
        if not self._detect_nr7(high_m1, low_m1):
            ranges = high_m1 - low_m1
            return _no(
                f"Pas de NR{self.nr_period} M1 — "
                f"range={ranges[-1]:.5f} ≥ min_précédent={ranges[-self.nr_period:-1].min():.5f}",
                h1_bias=h1_bias,
            )

        nr7_range = float(high_m1[-1] - low_m1[-1])
        if nr7_range > atr * self.max_range_atr:
            return _no(
                f"NR{self.nr_period} trop large "
                f"({nr7_range:.5f} > {atr * self.max_range_atr:.5f} = {self.max_range_atr}×ATR)",
                h1_bias=h1_bias,
            )

        # ── 5. Brooks Signal Bar ─────────────────────────────────────────────
        bar_o = float(open_m1[-1])
        bar_h = float(high_m1[-1])
        bar_l = float(low_m1[-1])
        bar_c = float(close_m1[-1])

        brooks_ok = self._brooks_signal_bar(bar_o, bar_h, bar_l, bar_c, direction)
        if not brooks_ok:
            bar_range = bar_h - bar_l
            body_pct  = abs(bar_c - bar_o) / bar_range if bar_range > 0 else 0
            return _no(
                f"Brooks Signal Bar invalide "
                f"(corps={body_pct:.0%} seuil={self.brooks_min_body:.0%}, "
                f"dir={'bull' if bar_c > bar_o else 'bear'} vs {direction})",
                h1_bias=h1_bias,
            )

        # ── 6. Entry + SL (micro M1) ─────────────────────────────────────────
        if direction == "buy":
            entry   = bar_h                          # Buy Stop au-dessus de la Signal Bar
            sl      = bar_l - atr * self.sl_atr_mult # SL sous le plus bas NR7
            sl_dist = entry - sl
        else:
            entry   = bar_l                          # Sell Stop sous la Signal Bar
            sl      = bar_h + atr * self.sl_atr_mult # SL sur le plus haut NR7
            sl_dist = sl - entry

        if sl_dist <= 0:
            return _no("Géométrie SL invalide (sl_dist ≤ 0)", h1_bias=h1_bias)

        # ── 7. TP structurel H1 ──────────────────────────────────────────────
        tp = self._find_h1_tp(htf_df, direction, entry, sl_dist)
        tp_source = "H1 swing structurel"
        if tp is None:
            # Fallback ATR-based si aucun swing H1 éligible visible
            tp = (
                entry + sl_dist * self.rr_min if direction == "buy"
                else entry - sl_dist * self.rr_min
            )
            tp_source = f"ATR fallback ({self.rr_min}×SL)"

        rr_achieved = abs(tp - entry) / sl_dist
        if rr_achieved < self.rr_min:
            return _no(
                f"RR insuffisant ({rr_achieved:.2f} < {self.rr_min}) — "
                f"structure H1 trop proche",
                h1_bias=h1_bias,
            )

        # ── 8. Confluences et confiance ──────────────────────────────────────
        m1_confluences = [
            f"NR{self.nr_period} M1 — range={nr7_range:.5f} ({nr7_range/atr:.0%} ATR)",
            f"Brooks Signal Bar {'BULL' if direction == 'buy' else 'BEAR'} "
            f"(corps={abs(bar_c-bar_o)/max(bar_h-bar_l, 1e-9):.0%})",
            f"Entry Stop : {entry:.5f}  |  SL M1 : {sl:.5f}  |  SL dist : {sl_dist:.5f}",
            f"TP {tp_source} : {tp:.5f}  |  RR = {rr_achieved:.1f}:1",
        ]
        if kz:
            m1_confluences.append(
                f"Kill Zone active : {kz.replace('_', ' ').title()}"
            )

        all_confluences = [f"[H1] {c}" for c in h1_confluences] + m1_confluences

        # Score de confiance de base : 0.50
        # +0.06 par couche H1 validée (max +0.30 sur 5 couches)
        n_h1 = len(h1_confluences)
        confidence = 0.50 + min(n_h1 * 0.06, 0.30)

        # Bonus compression forte (< 50% ATR)
        if nr7_range < atr * 0.50:
            confidence += 0.07
            all_confluences.append(
                f"Forte compression ({nr7_range/atr:.0%} ATR < 50%)"
            )

        # Bonus Kill Zone active
        if kz:
            confidence += 0.05

        # Bonus RR exceptionnel
        if rr_achieved >= 5.0:
            confidence += 0.04

        # RSI H1 : bonus si extrême dans le sens de la correction (setup Stalking parfait),
        # malus si extrême contre le trade (risque pullback inverse)
        rsi_h1 = self.validator._rsi(htf_df["close"].astype(float).values)
        if getattr(config, "STALKING_RSI_EXTREME_BOOST", True):
            if (direction == "buy" and rsi_h1 < 25) or (direction == "sell" and rsi_h1 > 75):
                confidence = min(1.0, confidence * 1.15)
                all_confluences.append(
                    f"✅ RSI H1 extrême de correction ({rsi_h1:.1f}) — setup Stalking optimal"
                )
            elif (direction == "buy" and rsi_h1 > 75) or (direction == "sell" and rsi_h1 < 25):
                confidence *= 0.80
                all_confluences.append(
                    f"⚠️ RSI H1 surachat/survente ({rsi_h1:.1f}) — risque pullback"
                )
        else:
            if (direction == "buy" and rsi_h1 > 75) or (direction == "sell" and rsi_h1 < 25):
                confidence *= 0.80
                all_confluences.append(
                    f"⚠️ RSI H1 zone extrême ({rsi_h1:.1f}) — lot réduit recommandé"
                )

        logger.info(
            f"[Stalking] {pair} {direction.upper()} | H1={h1_bias} | "
            f"NR{self.nr_period}={nr7_range:.5f} | RR={rr_achieved:.1f} | "
            f"KZ={kz or 'hors'} | conf={confidence:.2f}"
        )

        return StalkingSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=f"STALKING_{'BULL' if direction == 'buy' else 'BEAR'}",
            confidence=round(min(confidence, 0.95), 3),
            confluence=all_confluences,
            reason=(
                f"Stalking {direction.upper()} | H1={h1_bias} ({n_h1}/5 couches) | "
                f"NR{self.nr_period}={nr7_range:.5f} | RR={rr_achieved:.1f}:1"
                + (f" | KZ={kz}" if kz else "")
            ),
            h1_bias=h1_bias,
            kill_zone=kz or "",
            nr7_range=round(nr7_range, 5),
            brooks_valid=brooks_ok,
        )
