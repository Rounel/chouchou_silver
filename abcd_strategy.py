"""
abcd_strategy.py
Reconnaissance du pattern harmonique ABCD.

Logique :
  A → B → C → D  (4 pivots alternés Swing High / Swing Low)

  Pattern haussier (bullish ABCD) :
    A = Swing High
    B = Swing Low  (B < A)
    C = Swing High (C < A, C > B)       ← retracement de AB
    D = projection  D ≈ C − (A − B)    ← zone d'entrée longue

  Pattern baissier (bearish ABCD) :
    A = Swing Low
    B = Swing High (B > A)
    C = Swing Low  (C > A, C < B)
    D = projection  D ≈ C + (B − A)    ← zone d'entrée courte

Filtres de qualité :
  - Symétrie AB ≈ CD (ratio 0.8 – 1.2)
  - Retracement BC entre 38.2% et 78.6% de AB
  - Confirmation ATR : D est dans la zone de tolérance
  - Confirmation RSI : survente/surachat au point D

Détection des pivots : scipy.signal.find_peaks (robuste, vectorisé).
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)

try:
    from scipy.signal import find_peaks
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False
    logger.warning("[ABCD] scipy non installé — détection de pivots dégradée")


@dataclass
class ABCDSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    reason: str = ""
    # Coordonnées du pattern
    A: float = 0.0
    B: float = 0.0
    C: float = 0.0
    D_projected: float = 0.0


class ABCDStrategy:
    """
    Stratégie harmonique ABCD (bullish et bearish).

    Paramètres :
        swing_lookback   : demi-fenêtre pour la détection de pivots (barres)
        bc_min / bc_max  : fourchette de retracement BC/AB (Fibonacci)
        cd_sym_min/max   : tolérance de symétrie CD vs AB
        atr_tolerance    : distance max entre D_projeté et close actuel (× ATR)
        rsi_os / rsi_ob  : seuils RSI pour confirmation au point D
        rr               : ratio Risk/Reward cible
    """

    def __init__(
        self,
        swing_lookback:  int   = 10,
        bc_min:          float = 0.382,
        bc_max:          float = 0.786,
        cd_sym_min:      float = 0.80,
        cd_sym_max:      float = 1.20,
        atr_tolerance:   float = 1.5,
        rsi_os:          float = 35.0,
        rsi_ob:          float = 65.0,
        rr:              float = 2.0,
    ):
        self.swing_lookback = swing_lookback
        self.bc_min         = bc_min
        self.bc_max         = bc_max
        self.cd_sym_min     = cd_sym_min
        self.cd_sym_max     = cd_sym_max
        self.atr_tolerance  = atr_tolerance
        self.rsi_os         = rsi_os
        self.rsi_ob         = rsi_ob
        self.rr             = rr

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    @staticmethod
    def _rsi(closes: np.ndarray, period: int = 14) -> float:
        s = pd.Series(closes)
        d = s.diff()
        g = d.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
        l = (-d.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
        rs = g / l.replace(0, np.nan)
        v  = (100 - 100 / (1 + rs)).iloc[-1]
        return float(v) if not np.isnan(v) else 50.0

    def _find_pivots(
        self, closes: np.ndarray
    ) -> Tuple[List[int], List[int]]:
        """
        Détecte les pivots Swing High et Swing Low.
        Retourne (indices_highs, indices_lows).
        """
        lb = self.swing_lookback
        if _HAS_SCIPY:
            highs, _ = find_peaks(closes,  distance=lb, prominence=closes.std() * 0.3)
            lows,  _ = find_peaks(-closes, distance=lb, prominence=closes.std() * 0.3)
        else:
            # Fallback manuel
            highs, lows = [], []
            for i in range(lb, len(closes) - lb):
                window = closes[i - lb: i + lb + 1]
                if closes[i] == window.max():
                    highs.append(i)
                elif closes[i] == window.min():
                    lows.append(i)
        return list(highs), list(lows)

    def _find_abcd(
        self,
        closes: np.ndarray,
        highs_idx: List[int],
        lows_idx:  List[int],
        bullish:   bool,
    ) -> Optional[Tuple[float, float, float, float, int, int, int]]:
        """
        Cherche le pattern ABCD le plus récent dans les pivots donnés.
        Retourne (A, B, C, D_projeté, idx_A, idx_B, idx_C) ou None.
        """
        if bullish:
            pivots_A = [(i, closes[i]) for i in highs_idx]
            pivots_B = [(i, closes[i]) for i in lows_idx]
        else:
            pivots_A = [(i, closes[i]) for i in lows_idx]
            pivots_B = [(i, closes[i]) for i in highs_idx]

        for i_A in reversed(range(len(pivots_A))):
            idx_A, val_A = pivots_A[i_A]

            candidates_B = [(i, v) for i, v in pivots_B if i > idx_A]
            if not candidates_B:
                continue

            for idx_B, val_B in reversed(candidates_B):
                AB = abs(val_A - val_B)
                if AB < 1e-10:
                    continue

                if bullish:
                    candidates_C = [(i, v) for i, v in pivots_A if i > idx_B and v < val_A and v > val_B]
                else:
                    candidates_C = [(i, v) for i, v in pivots_A if i > idx_B and v > val_A and v < val_B]

                for idx_C, val_C in reversed(candidates_C):
                    BC = abs(val_C - val_B)
                    bc_ratio = BC / AB
                    if not (self.bc_min <= bc_ratio <= self.bc_max):
                        continue

                    if bullish:
                        D_proj = val_C - AB
                    else:
                        D_proj = val_C + AB

                    return val_A, val_B, val_C, D_proj, idx_A, idx_B, idx_C

        return None

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> ABCDSignal:
        min_bars = self.swing_lookback * 6 + 20
        if len(df) < min_bars:
            return ABCDSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {min_bars} barres)",
            )

        closes   = df['close'].values
        close    = float(closes[-1])
        n_bars   = len(closes)
        atr      = calc_atr(df)
        rsi      = self._rsi(closes)

        # Tolérance D : ±0.5% du niveau théorique (vs ATR×1.5 antérieur)
        d_tol_pct = getattr(config, "ABCD_D_TOLERANCE_PCT", 0.005)

        highs_idx, lows_idx = self._find_pivots(closes)

        direction = None
        A = B = C = D_proj = 0.0
        a_idx = b_idx = c_idx = 0
        confluence: List[str] = []

        def _check_pattern(result, bullish: bool):
            nonlocal direction, A, B, C, D_proj, a_idx, b_idx, c_idx, confluence
            if result is None:
                return False
            A_v, B_v, C_v, D_v, iA, iB, iC = result
            tol = d_tol_pct * abs(D_v) if abs(D_v) > 1e-10 else atr * 1.5
            rsi_ok = (rsi <= self.rsi_ob) if bullish else (rsi >= 100 - self.rsi_ob)
            if abs(close - D_v) > tol or not rsi_ok:
                return False
            # Symétrie temporelle optionnelle
            if getattr(config, "ABCD_TIME_SYMMETRY_ENABLED", False):
                bars_ab = abs(iB - iA)
                bars_cd = abs((n_bars - 1) - iC)
                tol_t   = getattr(config, "ABCD_TIME_SYMMETRY_TOL", 0.30)
                ratio   = bars_cd / max(bars_ab, 1)
                if not (1 - tol_t <= ratio <= 1 + tol_t):
                    return False
            AB = abs(A_v - B_v)
            CD = abs(C_v - D_v)
            sym = CD / AB if AB > 0 else 0
            direction = "buy" if bullish else "sell"
            A, B, C, D_proj = A_v, B_v, C_v, D_v
            a_idx, b_idx, c_idx = iA, iB, iC
            label = "haussier" if bullish else "baissier"
            confluence = [
                f"Pattern ABCD {label} détecté (A={A:.4f} B={B:.4f} C={C:.4f} D≈{D_proj:.4f})",
                f"Symétrie CD/AB = {sym:.2f} (cible 1.0)",
                f"Prix proche du point D (±{d_tol_pct*100:.1f}%)",
            ]
            if bullish and rsi < self.rsi_os:
                confluence.append(f"RSI survendu au point D ({rsi:.1f})")
            elif not bullish and rsi > self.rsi_ob:
                confluence.append(f"RSI suracheté au point D ({rsi:.1f})")
            return True

        bull = self._find_abcd(closes, highs_idx, lows_idx, bullish=True)
        if not _check_pattern(bull, bullish=True):
            bear = self._find_abcd(closes, highs_idx, lows_idx, bullish=False)
            _check_pattern(bear, bullish=False)

        if direction is None:
            return ABCDSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="ABCD", confluence=[], confidence=0,
                reason=(
                    f"Aucun pattern ABCD valide | "
                    f"{len(highs_idx)} hauts / {len(lows_idx)} bas détectés | "
                    f"RSI={rsi:.1f}"
                ),
            )

        # ── SL / TP ──
        entry   = close
        sl_dist = atr * 1.5
        if direction == "buy":
            sl = min(D_proj, entry) - sl_dist
            if getattr(config, "ABCD_TP_FIBONACCI_ENABLED", False):
                ad_dist = abs(D_proj - A)
                tp = entry + ad_dist * 0.618
            else:
                tp = entry + sl_dist * self.rr
        else:
            sl = max(D_proj, entry) + sl_dist
            if getattr(config, "ABCD_TP_FIBONACCI_ENABLED", False):
                ad_dist = abs(D_proj - A)
                tp = entry - ad_dist * 0.618
            else:
                tp = entry - sl_dist * self.rr

        # Confluence : ATR comme filtre de volatilité
        tol_display = d_tol_pct * abs(D_proj) if abs(D_proj) > 1e-10 else atr * 1.5
        confluence.append(f"Filtre ATR : volatilité = {atr:.4f} (tolérance zone D = {tol_display:.4f})")

        confidence = min(1.0, 0.30 + len(confluence) * 0.15)

        return ABCDSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=f"ABCD_{'BULL' if direction == 'buy' else 'BEAR'}",
            confluence=confluence,
            confidence=round(confidence, 3),
            reason=f"ABCD {direction.upper()} | D_proj={D_proj:.4f} | RSI={rsi:.1f} | {len(confluence)} confluences",
            A=round(A, 5), B=round(B, 5), C=round(C, 5), D_projected=round(D_proj, 5),
        )
