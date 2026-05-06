"""
panic_detector.py
Détecte les conditions de panique de marché (RSI extrême, volume spike, sentiment).
Supporte deux modes : circuit_breaker (stop bot) et contrarian (inversion de signal).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd

import config

logger = logging.getLogger(__name__)


@dataclass
class PanicState:
    is_panic:     bool
    rsi:          float
    vol_ratio:    float
    sentiment:    Optional[float]
    criteria_met: int
    triggered_at: Optional[datetime] = field(default=None)


class PanicDetector:
    """Détecteur de panique marché — circuit breaker ou mode contrarian."""

    def __init__(self) -> None:
        self._contrarian_bars_remaining: int = 0
        self._triggered_at: Optional[datetime] = None
        self._invert_was_active: bool = False

    # ──────────────────────────────────────────
    # API publique
    # ──────────────────────────────────────────

    def check(self, df: pd.DataFrame,
              sentiment_score: Optional[float] = None) -> PanicState:
        """Évalue les critères de panique et retourne l'état courant."""
        rsi       = self._calc_rsi(df)
        vol_ratio = self._calc_vol_ratio(df)

        criteria_met = 0
        if rsi < config.PANIC_RSI_THRESHOLD:
            criteria_met += 1
        if vol_ratio >= config.PANIC_VOL_MULT:
            criteria_met += 1
        if sentiment_score is not None and sentiment_score < config.PANIC_SENTIMENT_THRESHOLD:
            criteria_met += 1

        is_panic = criteria_met >= config.PANIC_MIN_CRITERIA

        if is_panic and self._triggered_at is None:
            self._triggered_at = datetime.utcnow()
            logger.warning(
                f"[PanicDetector] PANIC détecté — RSI={rsi:.1f} "
                f"Vol×{vol_ratio:.2f} Sentiment={sentiment_score} "
                f"({criteria_met} critères)"
            )

        return PanicState(
            is_panic=is_panic,
            rsi=rsi,
            vol_ratio=vol_ratio,
            sentiment=sentiment_score,
            criteria_met=criteria_met,
            triggered_at=self._triggered_at,
        )

    def activate_contrarian(self) -> None:
        """Active le mode contrarian pour N barres et inverse les signaux."""
        self._invert_was_active = config.SIGNAL_INVERT
        config.SIGNAL_INVERT = True
        self._contrarian_bars_remaining = config.PANIC_CONTRARIAN_BARS
        logger.info(
            f"[PanicDetector] Mode contrarian activé ({config.PANIC_CONTRARIAN_BARS} barres)"
        )

    def tick_contrarian(self) -> bool:
        """
        Décrémente le compteur de barres contrarian.
        Retourne True et réinitialise si le compteur atteint 0.
        """
        if self._contrarian_bars_remaining <= 0:
            return False
        self._contrarian_bars_remaining -= 1
        if self._contrarian_bars_remaining == 0:
            self.reset()
            return True
        return False

    def reset(self) -> None:
        """Réinitialise l'état du détecteur (appel manuel ou expiration)."""
        self._contrarian_bars_remaining = 0
        self._triggered_at              = None
        config.SIGNAL_INVERT            = self._invert_was_active
        self._invert_was_active         = False
        logger.info("[PanicDetector] Reset — état panique effacé.")

    # ──────────────────────────────────────────
    # Propriétés
    # ──────────────────────────────────────────

    @property
    def is_active(self) -> bool:
        return self._triggered_at is not None

    @property
    def contrarian_bars_remaining(self) -> int:
        return self._contrarian_bars_remaining

    # ──────────────────────────────────────────
    # Calculs internes
    # ──────────────────────────────────────────

    @staticmethod
    def _calc_rsi(df: pd.DataFrame, period: int = 14) -> float:
        close = df['close']
        if len(close) < period + 1:
            return 50.0
        delta    = close.diff()
        gain     = delta.clip(lower=0)
        loss     = -delta.clip(upper=0)
        avg_gain = gain.ewm(com=period - 1, adjust=False).mean()
        avg_loss = loss.ewm(com=period - 1, adjust=False).mean()
        rs       = avg_gain / avg_loss.replace(0, np.nan)
        rsi      = 100 - (100 / (1 + rs))
        return float(rsi.iloc[-1])

    @staticmethod
    def _calc_vol_ratio(df: pd.DataFrame, avg_period: int = 20) -> float:
        if 'volume' not in df.columns or len(df) < avg_period + 1:
            return 0.0
        vol     = df['volume'].astype(float)
        avg_vol = vol.rolling(avg_period).mean().iloc[-1]
        cur_vol = vol.iloc[-1]
        return float(cur_vol / avg_vol) if avg_vol > 0 else 0.0
