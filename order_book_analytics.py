"""
order_book_analytics.py
Analyse synthétique du carnet d'ordres (Order Book) basée sur le volume OHLCV.
Sans Level 2 ni données tick, l'imbalance est estimée via :
  - Volume sur barres haussières (proxy bid)
  - Volume sur barres baissières (proxy ask)
  - Détection d'absorption institutionnelle (fort volume + faible mouvement)
"""

import logging
from dataclasses import dataclass

import pandas as pd

import config

logger = logging.getLogger(__name__)


@dataclass
class OBImbalance:
    bid_pressure:        float   # fraction du volume provenant de barres haussières [0-1]
    ask_pressure:        float   # fraction du volume provenant de barres baissières [0-1]
    imbalance_score:     float   # (bid-ask)/(bid+ask) ∈ [-1, +1] ; >0 = pression acheteuse
    absorption_detected: bool    # fort volume + faible déplacement = absorption institutionnelle
    dom_density:         float   # proxy profondeur : ATR × volume_moyen (unité arbitraire)
    lookback_bars:       int


class OrderBookAnalytics:
    """
    Analyse synthétique de l'imbalance d'order book à partir de données OHLCV.

    Utilisé comme couche de confluence supplémentaire dans check_confluences()
    de strategy_engine.py (gate MODULE 12).
    """

    def analyze(
        self,
        df: pd.DataFrame,
        atr: float,
        lookback: int = 0,
    ) -> OBImbalance:
        """
        Calcule l'imbalance synthétique sur les `lookback` dernières barres.
        Si lookback=0, utilise OB_ANALYTICS_LOOKBACK depuis config.
        """
        lb = lookback if lookback > 0 else getattr(config, "OB_ANALYTICS_LOOKBACK", 20)

        if df is None or len(df) < 2:
            return OBImbalance(0.5, 0.5, 0.0, False, 0.0, 0)

        recent = df.tail(lb).copy()
        n = len(recent)
        if n == 0:
            return OBImbalance(0.5, 0.5, 0.0, False, 0.0, 0)

        # Volume manquant → fallback uniforme
        if "volume" not in recent.columns or recent["volume"].sum() == 0:
            return OBImbalance(0.5, 0.5, 0.0, False, 0.0, n)

        closes = recent["close"].values
        opens  = recent["open"].values
        vols   = recent["volume"].values.astype(float)

        up_mask   = closes >= opens
        down_mask = ~up_mask

        bid_vol = float(vols[up_mask].sum())
        ask_vol = float(vols[down_mask].sum())
        total   = bid_vol + ask_vol + 1e-10

        imbalance = (bid_vol - ask_vol) / total

        absorption = self._detect_absorption(recent, atr)
        dom = float(atr * (total / n)) if n > 0 else 0.0

        logger.debug(
            f"[OBAnalytics] imbalance={imbalance:+.3f} "
            f"bid={bid_vol:.0f} ask={ask_vol:.0f} absorption={absorption}"
        )

        return OBImbalance(
            bid_pressure=round(bid_vol / total, 4),
            ask_pressure=round(ask_vol / total, 4),
            imbalance_score=round(imbalance, 4),
            absorption_detected=absorption,
            dom_density=round(dom, 6),
            lookback_bars=n,
        )

    def _detect_absorption(self, df: pd.DataFrame, atr: float) -> bool:
        """
        Détecte l'absorption institutionnelle sur la dernière bougie :
          - volume > OB_ABSORPTION_VOL_MULT × volume moyen des N-1 barres précédentes
          - ET amplitude prix (high - low) < OB_ABSORPTION_PRICE_MULT × ATR

        Signifie : beaucoup de volume échangé mais le prix n'a pas bougé →
        quelqu'un absorbe les ordres de marché (institution = acheteur/vendeur invisible).
        """
        if len(df) < 2:
            return False

        vol_mult   = getattr(config, "OB_ABSORPTION_VOL_MULT",   2.0)
        price_mult = getattr(config, "OB_ABSORPTION_PRICE_MULT", 0.3)

        last      = df.iloc[-1]
        prev      = df.iloc[:-1]

        last_vol  = float(last.get("volume", 0) or 0)
        avg_vol   = float(prev["volume"].mean()) if "volume" in prev.columns else 0.0

        if avg_vol <= 0:
            return False

        last_range = float(last["high"] - last["low"]) if "high" in last and "low" in last else 0.0

        return (
            last_vol > vol_mult * avg_vol
            and atr > 0
            and last_range < price_mult * atr
        )
