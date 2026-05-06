"""
gap_strategy.py
Stratégie de Gap avec filtre de volatilité ATR.

Logique :
  Un gap est la différence entre le Close de la bougie N-1 et l'Open de la bougie N.
  Deux sous-stratégies :

  1. Gap Fill (Mean Reversion) — par défaut
     Gap haussier (Open > Close_prev) → signal SELL (prix revient combler le gap)
     Gap baissier (Open < Close_prev) → signal BUY  (prix revient combler le gap)

  2. Gap Continuation (Momentum)
     Gap haussier + volume fort → signal BUY  (continuation de l'impulsion)
     Gap baissier + volume fort → signal SELL (continuation)

Filtres :
  - Taille du gap > ATR × min_size_multiplier (gap "tradable")
  - Volume supérieur à la moyenne mobile (confirmation)
  - Heure d'ouverture (évite les gaps du week-end sur crypto)
  - RSI pour éviter les zones extrêmes
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List
import logging

logger = logging.getLogger(__name__)


@dataclass
class GapSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    gap_size: float = 0.0
    gap_pct:  float = 0.0
    reason:   str   = ""


class GapStrategy:
    """
    Détection et trading des gaps de prix avec filtre ATR.

    Paramètres :
        mode              : "fill" (retour à la moyenne) ou "continuation"
        min_size_mult     : taille min du gap en multiples d'ATR (défaut = 1.0)
        atr_period        : période ATR (défaut = 14)
        vol_ma_period     : période de la moyenne de volume (défaut = 20)
        vol_mult          : volume minimum en × de sa moyenne (défaut = 1.2)
        max_gap_mult      : gap max en × ATR — évite les gaps extrêmes (défaut = 5.0)
        rsi_period        : période RSI
        rsi_os / rsi_ob   : seuils RSI
        rr                : ratio Risk/Reward
    """

    def __init__(
        self,
        mode:           str   = "fill",
        min_size_mult:  float = 1.0,
        atr_period:     int   = 14,
        vol_ma_period:  int   = 20,
        vol_mult:       float = 1.2,
        max_gap_mult:   float = 5.0,
        rsi_period:     int   = 14,
        rsi_os:         float = 30.0,
        rsi_ob:         float = 70.0,
        rr:             float = 1.5,
    ):
        self.mode          = mode
        self.min_size_mult = min_size_mult
        self.atr_period    = atr_period
        self.vol_ma_period = vol_ma_period
        self.vol_mult      = vol_mult
        self.max_gap_mult  = max_gap_mult
        self.rsi_period    = rsi_period
        self.rsi_os        = rsi_os
        self.rsi_ob        = rsi_ob
        self.rr            = rr

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    @staticmethod
    def _calc_atr(df: pd.DataFrame, period: int) -> pd.Series:
        h = df['high']
        l = df['low']
        c = df['close'].shift(1)
        tr = pd.concat([
            h - l,
            (h - c).abs(),
            (l - c).abs(),
        ], axis=1).max(axis=1)
        return tr.ewm(span=period, adjust=False).mean()

    @staticmethod
    def _rsi(closes: np.ndarray, period: int = 14) -> float:
        s = pd.Series(closes)
        d = s.diff()
        g = d.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
        l = (-d.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
        rs = g / l.replace(0, np.nan)
        v  = (100 - 100 / (1 + rs)).iloc[-1]
        return float(v) if not np.isnan(v) else 50.0

    # ──────────────────────────────────────────
    # DÉTECTION DU GAP
    # ──────────────────────────────────────────

    def _detect_gap(self, df: pd.DataFrame) -> dict:
        """
        Détecte le gap sur la bougie la plus récente.
        Retourne un dict avec : size, pct, direction, atr, atr_mult.
        """
        atr_series = self._calc_atr(df, self.atr_period)
        atr        = float(atr_series.iloc[-1])
        if atr < 1e-10:
            return {}

        open_now   = float(df['open'].iloc[-1])
        close_prev = float(df['close'].iloc[-2])

        gap_size = open_now - close_prev  # positif = gap haussier
        gap_pct  = gap_size / close_prev * 100

        atr_mult = abs(gap_size) / atr

        return {
            "size":     gap_size,
            "pct":      gap_pct,
            "abs_size": abs(gap_size),
            "atr":      atr,
            "atr_mult": atr_mult,
            "up":       gap_size > 0,
        }

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> GapSignal:
        needed = max(self.atr_period, self.vol_ma_period) + 5
        if len(df) < needed:
            return GapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="GAP", confluence=[], confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed} barres)",
            )

        gap = self._detect_gap(df)
        if not gap:
            return GapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="GAP", confluence=[], confidence=0,
                reason="ATR nul — gap non calculable",
            )

        close  = float(df['close'].iloc[-1])
        atr    = gap["atr"]
        rsi    = self._rsi(df['close'].values, self.rsi_period)

        # ── Filtre 1 : taille minimale ──
        if gap["atr_mult"] < self.min_size_mult:
            return GapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="GAP", confluence=[], confidence=0,
                gap_size=gap["size"], gap_pct=gap["pct"],
                reason=(
                    f"Gap trop petit : {gap['atr_mult']:.2f}× ATR "
                    f"(min={self.min_size_mult}× | {gap['pct']:+.3f}%)"
                ),
            )

        # ── Filtre 2 : gap extrême (outlier, ex: week-end crypto) ──
        if gap["atr_mult"] > self.max_gap_mult:
            return GapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="GAP", confluence=[], confidence=0,
                gap_size=gap["size"], gap_pct=gap["pct"],
                reason=(
                    f"Gap extrême ignoré : {gap['atr_mult']:.1f}× ATR "
                    f"(max={self.max_gap_mult}×)"
                ),
            )

        # ── Filtre 3 : volume (si disponible) ──
        vol_ok   = True
        vol_line = ""
        if 'volume' in df.columns:
            vol_now = float(df['volume'].iloc[-1])
            vol_avg = float(df['volume'].rolling(self.vol_ma_period).mean().iloc[-1])
            vol_ratio = vol_now / (vol_avg + 1e-10)
            if vol_ratio >= self.vol_mult:
                vol_line = f"Volume fort : {vol_ratio:.1f}× la moyenne"
            else:
                vol_ok   = (self.mode == "fill")   # Fill ne nécessite pas volume fort
                vol_line = f"Volume faible : {vol_ratio:.1f}× (min {self.vol_mult}×)"

        confluence: List[str] = []
        direction  = None

        # ────────────────────────────────────
        # Mode FILL (Mean Reversion)
        # ────────────────────────────────────
        if self.mode == "fill":
            gap_type = "haussier" if gap["up"] else "baissier"
            if gap["up"] and rsi < self.rsi_ob:
                # Open > Close_prev → gap haussier → signal de comblement → SELL
                direction = "sell"
                confluence = [
                    f"Gap haussier ({gap['pct']:+.3f}% = {gap['atr_mult']:.2f}× ATR) — comblement attendu",
                    f"RSI={rsi:.1f} (non suracheté → espace de retour)",
                ]
            elif not gap["up"] and rsi > self.rsi_os:
                # Open < Close_prev → gap baissier → signal de comblement → BUY
                direction = "buy"
                confluence = [
                    f"Gap baissier ({gap['pct']:+.3f}% = {gap['atr_mult']:.2f}× ATR) — comblement attendu",
                    f"RSI={rsi:.1f} (non survendu → espace de retour)",
                ]
            if direction and vol_line:
                confluence.append(vol_line)

        # ────────────────────────────────────
        # Mode CONTINUATION (Momentum)
        # ────────────────────────────────────
        elif self.mode == "continuation":
            if not vol_ok:
                return GapSignal(
                    valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                    setup_type="GAP_CONT", confluence=[], confidence=0,
                    gap_size=gap["size"], gap_pct=gap["pct"],
                    reason=f"Continuation annulée — {vol_line}",
                )
            if gap["up"] and rsi < self.rsi_ob:
                direction = "buy"
                confluence = [
                    f"Gap haussier ({gap['pct']:+.3f}% = {gap['atr_mult']:.2f}× ATR) — continuation momentum",
                    vol_line,
                    f"RSI={rsi:.1f} (non suracheté)",
                ]
            elif not gap["up"] and rsi > self.rsi_os:
                direction = "sell"
                confluence = [
                    f"Gap baissier ({gap['pct']:+.3f}% = {gap['atr_mult']:.2f}× ATR) — continuation momentum",
                    vol_line,
                    f"RSI={rsi:.1f} (non survendu)",
                ]

        if direction is None:
            return GapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="GAP", confluence=[], confidence=0,
                gap_size=gap["size"], gap_pct=gap["pct"],
                reason=(
                    f"Conditions non réunies | mode={self.mode} | "
                    f"gap={gap['pct']:+.3f}% | RSI={rsi:.1f}"
                ),
            )

        # ── SL / TP ──
        sl_dist = atr * 1.5
        if direction == "buy":
            sl = close - sl_dist
            # Fill : TP = combler le gap (close précédent)
            tp_fill = float(df['close'].iloc[-2]) if self.mode == "fill" else close + sl_dist * self.rr
            tp = max(tp_fill, close + sl_dist * 1.0)   # RR minimum 1
        else:
            sl = close + sl_dist
            tp_fill = float(df['close'].iloc[-2]) if self.mode == "fill" else close - sl_dist * self.rr
            tp = min(tp_fill, close - sl_dist * 1.0)

        # Ajustement RR minimum
        actual_rr = abs(tp - close) / (sl_dist + 1e-10)
        if actual_rr < 1.0:
            if direction == "buy":
                tp = close + sl_dist * self.rr
            else:
                tp = close - sl_dist * self.rr

        mode_fr   = "Comblement" if self.mode == "fill" else "Continuation"
        setup_tag = f"GAP_{'FILL' if self.mode == 'fill' else 'CONT'}_{'UP' if gap['up'] else 'DN'}"
        confidence = min(1.0, 0.30 + len([c for c in confluence if c]) * 0.18)

        return GapSignal(
            valid=True,
            direction=direction,
            entry=round(close, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_tag,
            confluence=[c for c in confluence if c],
            confidence=round(confidence, 3),
            gap_size=round(gap["size"], 5),
            gap_pct=round(gap["pct"], 4),
            reason=(
                f"Gap {mode_fr} {direction.upper()} | "
                f"{gap['pct']:+.3f}% ({gap['atr_mult']:.2f}× ATR) | "
                f"RSI={rsi:.1f}"
            ),
        )
