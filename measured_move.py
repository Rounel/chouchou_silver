"""
measured_move.py
Moteur de Take Profit par Symétrie de Mouvement (Measured Move / Swing Measurement).

Principe : la "mémoire" institutionnelle reproduit des amplitudes d'impulsion
identiques. Une Jambe 1 (A→B) se répète après correction (C) pour donner D.
    Target D = C + (B − A)     [buy]
    Target D = C − (A − B)     [sell]

Trois méthodes de projection (sélection automatique, meilleur résultat retenu) :

  1. ABCD Symétrie   — Pattern A→B→C→D avec validation Fibonacci facultative
                       Extension 1.0 (standard) ou 1.618 (Elliott Vague 3)
  2. Range Breakout  — Hauteur du range projetée depuis le point de cassure
  3. Measuring Gap   — Amplitude pré-gap reportée au-delà du gap

Filtres de qualité :
  • Fibonacci BC : retracement 38.2 % – 78.6 % de AB
  • RR minimum   : garantit un risque/récompense cohérent avec le SL stratégie
  • Chiffres ronds : arrondi institutionnel pour XAUUSD, indices (désactivable)
  • TP améliorant  : seul un MM > TP existant de la stratégie est conservé
"""

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd

from market_analysis import calc_atr

logger = logging.getLogger(__name__)

try:
    from scipy.signal import find_peaks as _sp_find_peaks
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False
    logger.warning("[MM] scipy non installé — pivot detection via lookback manuel")

# Actifs sur lesquels l'arrondi institutionnel est appliqué
_ROUND_NUMBER_ASSETS = {"XAUUSD", "XAGUSD", "US30", "US500", "NAS100"}


# ──────────────────────────────────────────────────────────────────────
# RÉSULTAT
# ──────────────────────────────────────────────────────────────────────

@dataclass
class MeasuredMoveResult:
    tp:              float          # Target D
    method:          str            # "abcd" | "range_breakout" | "measuring_gap"
    rr:              float          # Ratio Risk/Reward avec ce TP
    pivot_a:         float = 0.0
    pivot_b:         float = 0.0
    pivot_c:         float = 0.0
    fib_extension:   float = 1.0   # 1.0 ou 1.618
    fib_bc_ratio:    float = 0.0   # Retracement BC/AB
    round_adjusted:  bool  = False
    confluences:     List[str] = field(default_factory=list)


# ──────────────────────────────────────────────────────────────────────
# DÉTECTION DE PIVOTS
# ──────────────────────────────────────────────────────────────────────

def _find_pivots(
    prices: np.ndarray,
    prominence: float,
    lookback: int = 3,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Retourne (highs_idx, lows_idx) — indices des pivots significatifs.
    Utilise scipy si disponible, sinon lookback manuel.
    """
    if _HAS_SCIPY:
        highs, _ = _sp_find_peaks( prices,  prominence=prominence, distance=lookback)
        lows,  _ = _sp_find_peaks(-prices,  prominence=prominence, distance=lookback)
        return highs, lows

    # Fallback manuel : pivot si local max/min sur +/- lookback barres
    highs_list, lows_list = [], []
    for i in range(lookback, len(prices) - lookback):
        window = prices[i - lookback: i + lookback + 1]
        if prices[i] == window.max():
            highs_list.append(i)
        if prices[i] == window.min():
            lows_list.append(i)
    return np.array(highs_list), np.array(lows_list)


def _round_institutional(price: float, pair: str) -> float:
    """
    Arrondi au chiffre rond institutionnel le plus proche selon l'actif.
    XAUUSD / indices : arrondi à 10.  Autres : 5 pips.
    """
    if pair in ("XAUUSD", "XAGUSD"):
        return round(price / 10.0) * 10.0
    if pair in ("US30", "NAS100"):
        return round(price / 50.0) * 50.0
    if pair == "US500":
        return round(price / 5.0) * 5.0
    return price   # Pas d'arrondi pour les autres actifs


# ──────────────────────────────────────────────────────────────────────
# MOTEUR PRINCIPAL
# ──────────────────────────────────────────────────────────────────────

class MeasuredMoveEngine:
    """
    Calcule le Take Profit optimal via trois méthodes de symétrie.

    Paramètres :
        fib_bc_min / fib_bc_max  : validation Fibonacci du retracement BC
        fib_extension            : multiplicateur d'amplitude (1.0 ou 1.618)
        pivot_lookback           : demi-fenêtre pour la détection de pivots
        pivot_prominence_atr     : prominence minimum en multiples d'ATR
        range_lookback           : barres analysées pour la détection d'un range
        range_max_atr            : hauteur max du range considéré (× ATR)
        gap_min_atr              : taille min d'un gap significatif (× ATR)
        round_numbers            : activer l'arrondi institutionnel
        rr_min                   : RR minimum pour qu'un TP soit retenu
    """

    def __init__(
        self,
        fib_bc_min:          float = 0.382,
        fib_bc_max:          float = 0.786,
        fib_extension:       float = 1.0,
        pivot_lookback:      int   = 5,
        pivot_prominence_atr: float = 0.5,
        range_lookback:      int   = 30,
        range_max_atr:       float = 3.0,
        gap_min_atr:         float = 0.5,
        round_numbers:       bool  = True,
        rr_min:              float = 1.5,
    ):
        self.fib_bc_min           = fib_bc_min
        self.fib_bc_max           = fib_bc_max
        self.fib_extension        = fib_extension
        self.pivot_lookback       = pivot_lookback
        self.pivot_prominence_atr = pivot_prominence_atr
        self.range_lookback       = range_lookback
        self.range_max_atr        = range_max_atr
        self.gap_min_atr          = gap_min_atr
        self.round_numbers        = round_numbers
        self.rr_min               = rr_min

    # ──────────────────────────────────────────
    # API PRINCIPALE
    # ──────────────────────────────────────────

    def compute(
        self,
        df:        pd.DataFrame,
        direction: str,
        entry:     float,
        sl:        float,
        pair:      str = "",
    ) -> Optional[MeasuredMoveResult]:
        """
        Tente les 3 méthodes et retourne le meilleur résultat (TP le plus distant
        avec RR >= rr_min), ou None si aucune méthode n'aboutit.

        df        : données OHLCV (même TF que la stratégie)
        direction : "buy" | "sell"
        entry     : prix d'entrée du signal
        sl        : stop loss du signal (pour calculer le RR)
        pair      : symbole (pour l'arrondi institutionnel)
        """
        if len(df) < 20:
            return None

        atr = calc_atr(df)
        if atr <= 0:
            return None

        sl_dist = abs(entry - sl)
        if sl_dist <= 0:
            return None

        candidates: List[MeasuredMoveResult] = []

        r1 = self._abcd_projection(df, direction, entry, sl_dist, atr)
        if r1 is not None:
            candidates.append(r1)

        r2 = self._range_breakout_projection(df, direction, entry, sl_dist, atr)
        if r2 is not None:
            candidates.append(r2)

        r3 = self._measuring_gap_projection(df, direction, entry, sl_dist, atr)
        if r3 is not None:
            candidates.append(r3)

        if not candidates:
            return None

        # Sélection : TP le plus éloigné parmi ceux qui respectent rr_min
        eligible = [r for r in candidates if r.rr >= self.rr_min]
        if not eligible:
            return None

        best = (
            max(eligible, key=lambda r: r.tp)
            if direction == "buy"
            else min(eligible, key=lambda r: r.tp)
        )

        # Arrondi institutionnel (chiffres ronds sur actifs psychologiques)
        if self.round_numbers and pair in _ROUND_NUMBER_ASSETS:
            raw_tp = best.tp
            best.tp = _round_institutional(best.tp, pair)
            if best.tp != raw_tp:
                best.round_adjusted = True
                best.confluences.append(
                    f"Arrondi institutionnel : {raw_tp:.5f} → {best.tp:.5f}"
                )
            # Recalcul RR après arrondi
            best.rr = round(abs(best.tp - entry) / sl_dist, 2) if sl_dist > 0 else 0

        logger.debug(
            f"[MM] {pair} {direction} | methode={best.method} "
            f"TP={best.tp:.5f} RR={best.rr:.1f}x extension={best.fib_extension}"
        )
        return best

    # ──────────────────────────────────────────
    # MÉTHODE 1 — ABCD SYMÉTRIE
    # ──────────────────────────────────────────

    def _abcd_projection(
        self,
        df:        pd.DataFrame,
        direction: str,
        entry:     float,
        sl_dist:   float,
        atr:       float,
    ) -> Optional[MeasuredMoveResult]:
        """
        Projette Target D = C + (B − A) × extension depuis les 3 derniers pivots.

        Buy  : A(low) → B(high) → C(low, retracement)  → D = C + (B−A)×ext
        Sell : A(high) → B(low) → C(high, retracement) → D = C − (A−B)×ext

        Validation optionnelle Fibonacci : BC/AB ∈ [fib_bc_min, fib_bc_max].
        """
        close     = df["close"].astype(float).values
        high_arr  = df["high"].astype(float).values
        low_arr   = df["low"].astype(float).values
        prominence = atr * self.pivot_prominence_atr

        highs_idx, lows_idx = _find_pivots(close, prominence, self.pivot_lookback)

        if direction == "buy":
            # Need at least 2 lows (A, C) and 1 high (B) after A
            if len(lows_idx) < 2 or len(highs_idx) < 1:
                return None

            a_idx = lows_idx[-2]
            b_candidates = highs_idx[highs_idx > a_idx]
            if len(b_candidates) == 0:
                return None
            b_idx = b_candidates[-1]

            c_candidates = lows_idx[lows_idx > b_idx]
            if len(c_candidates) == 0:
                return None
            c_idx = c_candidates[-1]

            pt_a = float(low_arr[a_idx])
            pt_b = float(high_arr[b_idx])
            pt_c = float(low_arr[c_idx])

            if pt_b <= pt_a:
                return None   # B doit être plus haut que A

            leg_ab   = pt_b - pt_a
            bc_retrace = (pt_b - pt_c) / leg_ab if leg_ab > 0 else 0

            if not (self.fib_bc_min <= bc_retrace <= self.fib_bc_max):
                return None   # Retracement Fibonacci BC invalide

            target_d = pt_c + leg_ab * self.fib_extension

        else:  # sell
            if len(highs_idx) < 2 or len(lows_idx) < 1:
                return None

            a_idx = highs_idx[-2]
            b_candidates = lows_idx[lows_idx > a_idx]
            if len(b_candidates) == 0:
                return None
            b_idx = b_candidates[-1]

            c_candidates = highs_idx[highs_idx > b_idx]
            if len(c_candidates) == 0:
                return None
            c_idx = c_candidates[-1]

            pt_a = float(high_arr[a_idx])
            pt_b = float(low_arr[b_idx])
            pt_c = float(high_arr[c_idx])

            if pt_b >= pt_a:
                return None   # B doit être plus bas que A

            leg_ab   = pt_a - pt_b
            bc_retrace = (pt_c - pt_b) / leg_ab if leg_ab > 0 else 0

            if not (self.fib_bc_min <= bc_retrace <= self.fib_bc_max):
                return None

            target_d = pt_c - leg_ab * self.fib_extension

        rr = abs(target_d - entry) / sl_dist if sl_dist > 0 else 0

        ext_lbl = f"×{self.fib_extension:.3f}" if self.fib_extension != 1.0 else "100%"
        return MeasuredMoveResult(
            tp=round(target_d, 5),
            method="abcd",
            rr=round(rr, 2),
            pivot_a=pt_a,
            pivot_b=pt_b,
            pivot_c=pt_c,
            fib_extension=self.fib_extension,
            fib_bc_ratio=round(bc_retrace, 3),
            confluences=[
                f"ABCD A={pt_a:.5f} B={pt_b:.5f} C={pt_c:.5f} → D={target_d:.5f} ({ext_lbl})",
                f"Retracement BC = {bc_retrace:.1%} (Fib {self.fib_bc_min:.1%}-{self.fib_bc_max:.1%})",
            ],
        )

    # ──────────────────────────────────────────
    # MÉTHODE 2 — RANGE BREAKOUT
    # ──────────────────────────────────────────

    def _range_breakout_projection(
        self,
        df:        pd.DataFrame,
        direction: str,
        entry:     float,
        sl_dist:   float,
        atr:       float,
    ) -> Optional[MeasuredMoveResult]:
        """
        Détecte un range de consolidation et projette sa hauteur depuis la cassure.

        Conditions :
          - Les N dernières barres forment un range (max-min ≤ range_max_atr × ATR)
          - La dernière barre close au-delà de la résistance (buy) ou du support (sell)
          - TP = breakout_price + range_height (buy) ou − range_height (sell)
        """
        lb = min(self.range_lookback, len(df) - 2)
        if lb < 10:
            return None

        recent    = df.iloc[-(lb + 1):-1]   # barres du range (hors barre courante)
        range_high = float(recent["high"].max())
        range_low  = float(recent["low"].min())
        range_h    = range_high - range_low

        # Le range ne doit pas être trop large (sinon c'est une tendance, pas un range)
        if range_h > atr * self.range_max_atr:
            return None

        cur_close = float(df["close"].iloc[-1])

        if direction == "buy":
            if cur_close <= range_high:
                return None   # Pas encore cassé au-dessus
            breakout_pt = range_high
            target_d    = breakout_pt + range_h
        else:
            if cur_close >= range_low:
                return None
            breakout_pt = range_low
            target_d    = breakout_pt - range_h

        rr = abs(target_d - entry) / sl_dist if sl_dist > 0 else 0

        return MeasuredMoveResult(
            tp=round(target_d, 5),
            method="range_breakout",
            rr=round(rr, 2),
            pivot_a=range_low,
            pivot_b=range_high,
            pivot_c=breakout_pt,
            fib_extension=1.0,
            confluences=[
                f"Range breakout : résistance={range_high:.5f} support={range_low:.5f}",
                f"Hauteur du range = {range_h:.5f} → TP = {target_d:.5f}",
            ],
        )

    # ──────────────────────────────────────────
    # MÉTHODE 3 — MEASURING GAP
    # ──────────────────────────────────────────

    def _measuring_gap_projection(
        self,
        df:        pd.DataFrame,
        direction: str,
        entry:     float,
        sl_dist:   float,
        atr:       float,
    ) -> Optional[MeasuredMoveResult]:
        """
        Détecte un gap de continuation et projette le mouvement pré-gap au-delà.

        Un "Measuring Gap" survient au milieu d'un mouvement et indique
        que le mouvement total sera approximativement le double du pré-gap.

        TP = gap_top + pre_gap_amplitude     (buy)
        TP = gap_bottom − pre_gap_amplitude  (sell)
        """
        if len(df) < 15:
            return None

        opens  = df["open"].astype(float).values
        closes = df["close"].astype(float).values

        # Chercher le gap le plus récent dans les 20 dernières barres
        gap_min = atr * self.gap_min_atr
        gap_bar  = None

        for i in range(len(df) - 2, max(len(df) - 21, 1), -1):
            gap_size = opens[i] - closes[i - 1]  # positif = gap haussier
            if direction == "buy" and gap_size >= gap_min:
                gap_bar = i
                break
            if direction == "sell" and gap_size <= -gap_min:
                gap_bar = i
                break

        if gap_bar is None:
            return None

        gap_top    = opens[gap_bar]
        gap_bottom = closes[gap_bar - 1]

        # Amplitude pré-gap : du plus bas/haut avant le gap jusqu'au gap
        pre_len = min(gap_bar, 15)
        if direction == "buy":
            pre_low   = float(df["low"].iloc[gap_bar - pre_len: gap_bar].min())
            pre_amp   = gap_bottom - pre_low
            if pre_amp <= 0:
                return None
            target_d  = gap_top + pre_amp
        else:
            pre_high  = float(df["high"].iloc[gap_bar - pre_len: gap_bar].max())
            pre_amp   = pre_high - gap_top
            if pre_amp <= 0:
                return None
            target_d  = gap_bottom - pre_amp

        rr = abs(target_d - entry) / sl_dist if sl_dist > 0 else 0

        return MeasuredMoveResult(
            tp=round(target_d, 5),
            method="measuring_gap",
            rr=round(rr, 2),
            pivot_a=gap_bottom if direction == "buy" else gap_top,
            pivot_b=gap_top    if direction == "buy" else gap_bottom,
            pivot_c=gap_top    if direction == "buy" else gap_bottom,
            fib_extension=1.0,
            confluences=[
                f"Measuring Gap (barre {gap_bar}) : "
                f"gap_bottom={gap_bottom:.5f} gap_top={gap_top:.5f}",
                f"Amplitude pré-gap = {pre_amp:.5f} → TP = {target_d:.5f}",
            ],
        )
