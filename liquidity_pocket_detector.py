"""
liquidity_pocket_detector.py
Détection mathématique rigoureuse des poches de liquidité (Smart Money Concepts).

Formalisations :
  - Swing Highs/Lows : P_t = max/min sur fenêtre [t-k, t+k]
  - EQH/EQL : paires dans epsilon = ATR × LIQUIDITY_EPSILON_ATR_MULT
  - FVG (Fair Value Gap) : règle 3 bougies, gap > ATR × LIQUIDITY_FVG_MIN_ATR_MULT
  - Sweep : mèche franchit un niveau mais bougie clôture de l'autre côté
  - Imbalance Score : (bid_vol - ask_vol) / (bid_vol + ask_vol)

Réutilise EQH_EQL_LOOKBACK et EQH_EQL_TOLERANCE_PCT déjà dans config.py.
Peut être injecté dans smc_strategy.py et ict_strategy.py comme enrichisseur optionnel.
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
class LiquidityZone:
    level:        float
    type:         str    # "EQH" | "EQL" | "FVG_bull" | "FVG_bear" | "swing_high" | "swing_low"
    strength:     float  # 0.0 à 1.0 (relative gap size / touches count)
    swept:        bool   # True = le prix a balayé ce niveau et clôturé de l'autre côté
    atr_distance: float  # distance du niveau au prix courant, en ATR
    index:        int    # indice de la barre (dans le DataFrame source)


# ──────────────────────────────────────────────────────────────
# LiquidityPocketDetector
# ──────────────────────────────────────────────────────────────

class LiquidityPocketDetector:
    """
    Détecte les poches de liquidité dans un DataFrame OHLCV.

    Point d'intégration :
        detector = LiquidityPocketDetector()
        zones = detector.detect_all(df, atr)
        imb   = detector.imbalance_score(df)

    Utilisé par setup_scanner.py et optionnellement par smc_strategy.py / ict_strategy.py.
    """

    def __init__(
        self,
        window: int = 0,
        epsilon_atr_mult: float = 0.0,
    ):
        self.window           = window           if window > 0           else getattr(config, "LIQUIDITY_SWING_WINDOW",      10)
        self.epsilon_atr_mult = epsilon_atr_mult if epsilon_atr_mult > 0 else getattr(config, "LIQUIDITY_EPSILON_ATR_MULT",  0.1)

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def detect_all(
        self,
        df: pd.DataFrame,
        atr: float,
        current_price: Optional[float] = None,
    ) -> List[LiquidityZone]:
        """
        Détecte toutes les poches de liquidité et les trie par force décroissante.
        """
        if df is None or len(df) < self.window * 2 + 5:
            return []

        current = current_price if current_price is not None else float(df["close"].iloc[-1])
        zones: List[LiquidityZone] = []

        zones.extend(self._find_swing_levels(df, atr, current))
        zones.extend(self._find_eqh_eql(df, atr, current))
        zones.extend(self._find_fvg(df, atr, current))

        return sorted(zones, key=lambda z: z.strength, reverse=True)

    # ──────────────────────────────────────────
    # SWING HIGHS / LOWS
    # ──────────────────────────────────────────

    def _find_swing_levels(
        self,
        df: pd.DataFrame,
        atr: float,
        current: float,
    ) -> List[LiquidityZone]:
        """
        P_t est un swing high si P_t = max sur [t-k, t+k] (k = window//2).
        Même logique pour les swing lows.
        """
        k      = max(self.window // 2, 2)
        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        n      = len(highs)
        zones  = []

        for i in range(k, n - k):
            h_window = highs[i - k : i + k + 1]
            l_window = lows[i - k : i + k + 1]

            if highs[i] == np.max(h_window):
                atr_dist = abs(highs[i] - current) / (atr + 1e-10)
                zones.append(LiquidityZone(
                    level=highs[i], type="swing_high", strength=0.3,
                    swept=self._is_swept(df, i, highs[i], "high"),
                    atr_distance=round(atr_dist, 2), index=i,
                ))

            if lows[i] == np.min(l_window):
                atr_dist = abs(lows[i] - current) / (atr + 1e-10)
                zones.append(LiquidityZone(
                    level=lows[i], type="swing_low", strength=0.3,
                    swept=self._is_swept(df, i, lows[i], "low"),
                    atr_distance=round(atr_dist, 2), index=i,
                ))

        return zones

    # ──────────────────────────────────────────
    # EQUAL HIGHS / EQUAL LOWS
    # ──────────────────────────────────────────

    def _find_eqh_eql(
        self,
        df: pd.DataFrame,
        atr: float,
        current: float,
    ) -> List[LiquidityZone]:
        """
        Paire (l_i, l_j) forme un EQL si |Price(l_i) - Price(l_j)| ≤ epsilon.
        Même logique pour EQH.
        La force est proportionnelle au nombre de niveaux quasi-identiques.
        """
        # Récupérer les swing levels préalablement calculés (via _find_swing_levels)
        swing_zones = self._find_swing_levels(df, atr, current)

        highs_levels = [z.level for z in swing_zones if z.type == "swing_high"]
        lows_levels  = [z.level for z in swing_zones if z.type == "swing_low"]

        lookback  = getattr(config, "EQH_EQL_LOOKBACK",       30)
        tolerance = getattr(config, "EQH_EQL_TOLERANCE_PCT",  0.0002)
        # Priorité : tolérance exprimée en fraction ATR (plus adaptative)
        epsilon_atr = atr * self.epsilon_atr_mult
        epsilon = max(epsilon_atr, tolerance)

        zones = []

        # EQH
        zones.extend(self._find_equal_pairs(
            highs_levels[-lookback:], epsilon, "EQH", current, atr, df
        ))
        # EQL
        zones.extend(self._find_equal_pairs(
            lows_levels[-lookback:], epsilon, "EQL", current, atr, df
        ))

        return zones

    @staticmethod
    def _find_equal_pairs(
        levels: list,
        epsilon: float,
        zone_type: str,
        current: float,
        atr: float,
        df: pd.DataFrame,
    ) -> List[LiquidityZone]:
        """Trouve les paires de niveaux quasi-identiques et retourne les zones."""
        seen: dict = {}  # level_rounded -> count
        for lv in levels:
            key = round(lv / epsilon) * epsilon
            seen[key] = seen.get(key, 0) + 1

        zones = []
        for key, count in seen.items():
            if count >= 2:
                strength  = min(1.0, count / 4.0)
                atr_dist  = abs(key - current) / (atr + 1e-10)
                is_swept  = False  # simplification — sweep détecté séparément
                zones.append(LiquidityZone(
                    level=key, type=zone_type, strength=round(strength, 3),
                    swept=is_swept, atr_distance=round(atr_dist, 2), index=-1,
                ))
        return zones

    # ──────────────────────────────────────────
    # FAIR VALUE GAPS (FVG)
    # ──────────────────────────────────────────

    def _find_fvg(
        self,
        df: pd.DataFrame,
        atr: float,
        current: float,
    ) -> List[LiquidityZone]:
        """
        Règle 3 bougies :
          FVG Bull : high[i-2] < low[i]  → gap = low[i] - high[i-2]
          FVG Bear : low[i-2]  > high[i] → gap = low[i-2] - high[i]
        Force = gap_size / atr (normalisée).
        Seuil minimum : LIQUIDITY_FVG_MIN_ATR_MULT × ATR.
        """
        min_gap = atr * getattr(config, "LIQUIDITY_FVG_MIN_ATR_MULT", 0.3)
        highs   = df["high"].values.astype(float)
        lows    = df["low"].values.astype(float)
        n       = len(highs)
        zones   = []

        for i in range(2, n):
            # FVG haussier
            gap = lows[i] - highs[i - 2]
            if gap > min_gap:
                mid      = (lows[i] + highs[i - 2]) / 2.0
                strength = min(1.0, gap / (atr + 1e-10))
                atr_dist = abs(mid - current) / (atr + 1e-10)
                swept    = self._is_swept(df, i, mid, "low")
                zones.append(LiquidityZone(
                    level=mid, type="FVG_bull", strength=round(strength, 3),
                    swept=swept, atr_distance=round(atr_dist, 2), index=i,
                ))

            # FVG baissier
            gap = lows[i - 2] - highs[i]
            if gap > min_gap:
                mid      = (lows[i - 2] + highs[i]) / 2.0
                strength = min(1.0, gap / (atr + 1e-10))
                atr_dist = abs(mid - current) / (atr + 1e-10)
                swept    = self._is_swept(df, i, mid, "high")
                zones.append(LiquidityZone(
                    level=mid, type="FVG_bear", strength=round(strength, 3),
                    swept=swept, atr_distance=round(atr_dist, 2), index=i,
                ))

        return zones

    # ──────────────────────────────────────────
    # DÉTECTION DE SWEEP
    # ──────────────────────────────────────────

    def detect_sweep(
        self,
        df: pd.DataFrame,
        zone: LiquidityZone,
        atr: float,
    ) -> bool:
        """
        Vérifie si un Liquidity Sweep a eu lieu sur cette zone.

        Critères (wick-based) :
          - Bullish sweep (zone EQL/FVG_bull) : low < level ET close > level
          - Bearish sweep (zone EQH/FVG_bear): high > level ET close < level
          - Volume spike optionnel : volume > LIQUIDITY_SWEEP_VOL_MULT × avg_vol
        """
        if df is None or len(df) < 3:
            return False

        recent = df.tail(10)
        level  = zone.level
        vol_mult = getattr(config, "LIQUIDITY_SWEEP_VOL_MULT", 1.5)
        avg_vol  = float(recent["volume"].mean()) if "volume" in recent.columns else 0.0

        for _, row in recent.iterrows():
            low   = float(row["low"])
            high  = float(row["high"])
            close = float(row["close"])
            vol   = float(row.get("volume", 0) or 0)

            bullish_sweep = low < level and close > level
            bearish_sweep = high > level and close < level

            if bullish_sweep or bearish_sweep:
                if avg_vol > 0 and vol_mult > 0:
                    if vol < vol_mult * avg_vol:
                        continue  # volume insuffisant — probablement pas institutionnel
                return True

        return False

    # ──────────────────────────────────────────
    # IMBALANCE SCORE (synthétique)
    # ──────────────────────────────────────────

    def imbalance_score(
        self,
        df: pd.DataFrame,
        lookback: int = 10,
    ) -> float:
        """
        Imbalance = (sum_bid_vol - sum_ask_vol) / (sum_bid_vol + sum_ask_vol)
        bid_vol proxy = volume des barres à clôture ≥ ouverture
        ask_vol proxy = volume des barres à clôture < ouverture
        Résultat ∈ [-1, +1] : >0 = pression acheteuse.
        """
        if df is None or len(df) < 2:
            return 0.0
        recent = df.tail(lookback)
        if "volume" not in recent.columns or recent["volume"].sum() == 0:
            return 0.0

        closes = recent["close"].values
        opens  = recent["open"].values
        vols   = recent["volume"].values.astype(float)

        bid_vol = float(vols[closes >= opens].sum())
        ask_vol = float(vols[closes < opens].sum())
        total   = bid_vol + ask_vol + 1e-10

        return round((bid_vol - ask_vol) / total, 4)

    # ──────────────────────────────────────────
    # HELPER
    # ──────────────────────────────────────────

    @staticmethod
    def _is_swept(
        df: pd.DataFrame,
        zone_idx: int,
        level: float,
        side: str,
    ) -> bool:
        """
        Retourne True si, après zone_idx, le prix a franchi `level` et clôturé de l'autre côté.
        side="high" → cherche un sweep baissier (high > level, close < level)
        side="low"  → cherche un sweep haussier (low < level, close > level)
        """
        if zone_idx >= len(df) - 1:
            return False
        future = df.iloc[zone_idx + 1:]
        if side == "high":
            return bool(
                ((future["high"] > level) & (future["close"] < level)).any()
            )
        else:
            return bool(
                ((future["low"] < level) & (future["close"] > level)).any()
            )
