"""
mean_reversion_strategy.py
Stratégie de Retour à la Moyenne (Mean Reversion)
- Bandes de Bollinger (BB) : fenêtre configurable, N écarts-types
- Indicateur %B pour positionner le prix dans les bandes
- Confirmation RSI (surachat / survente)
- TP primaire : retour à la moyenne (milieu des bandes)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class MeanReversionSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    reason: str = ""


class MeanReversionStrategy:
    """
    Mean Reversion via Bandes de Bollinger + RSI.

    Achat   : prix touche/casse bande basse + RSI non en surachat.
    Vente   : prix touche/casse bande haute + RSI non en survente.
    TP      : retour à la MA (milieu), étendu si RR insuffisant.
    SL      : 0.5 ATR au-delà de la bande touchée.
    """

    def __init__(
        self,
        window: int   = 20,
        num_std: float = 2.0,
        rsi_os: int   = 35,
        rsi_ob: int   = 65,
        min_rr: float = 1.5,
    ):
        self.window  = window
        self.num_std = num_std
        self.rsi_os  = rsi_os   # RSI oversold (overridden by config at runtime)
        self.rsi_ob  = rsi_ob   # RSI overbought
        self.min_rr  = min_rr

    # ──────────────────────────────────────────
    # CALCULS INTERNES
    # ──────────────────────────────────────────

    @staticmethod
    def _rsi(closes: np.ndarray, period: int = 14) -> float:
        s = pd.Series(closes)
        delta = s.diff()
        gain  = delta.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
        rs    = gain / (loss.replace(0, np.nan))
        rsi   = (100 - 100 / (1 + rs)).iloc[-1]
        return float(rsi) if not np.isnan(rsi) else 50.0

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> MeanReversionSignal:
        if len(df) < self.window + 5:
            return MeanReversionSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {self.window + 5} barres)",
            )

        closes  = df['close'].values
        s_close = pd.Series(closes)

        # ─── Bollinger Bands ───
        ma    = s_close.rolling(self.window).mean()
        std   = s_close.rolling(self.window).std()
        upper = ma + std * self.num_std
        lower = ma - std * self.num_std

        ma_now    = float(ma.iloc[-1])
        upper_now = float(upper.iloc[-1])
        lower_now = float(lower.iloc[-1])
        close     = float(closes[-1])
        close_p   = float(closes[-2])

        if np.isnan(ma_now):
            return MeanReversionSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason="Bandes de Bollinger non calculées",
            )

        # ─── %B et bandwidth ───
        band_range = upper_now - lower_now + 1e-10
        pct_b      = (close - lower_now) / band_range        # 0 = bande basse, 1 = bande haute
        bandwidth  = band_range / (ma_now + 1e-10)

        # Bandwidth précédente pour détection de sortie de squeeze
        upper_p = float(upper.iloc[-2]) if len(upper) > 1 else upper_now
        lower_p = float(lower.iloc[-2]) if len(lower) > 1 else lower_now
        ma_p    = float(ma.iloc[-2])    if len(ma) > 1    else ma_now
        bw_prev = (upper_p - lower_p) / (ma_p + 1e-10)

        # ─── RSI ───
        rsi = self._rsi(closes)

        # ─── ATR ───
        atr = calc_atr(df)

        # ─── Seuils RSI depuis config (70/30 par défaut, remplace les 65/35 hardcodés) ───
        rsi_ob = getattr(config, "MR_RSI_OVERBOUGHT", 70)
        rsi_os = getattr(config, "MR_RSI_OVERSOLD",   30)

        confluence = []
        direction  = None

        # ── BB Squeeze breakout (signal prioritaire si activé) ──
        if getattr(config, "MR_BB_SQUEEZE_ENABLED", False):
            squeeze_thr = getattr(config, "MR_BB_SQUEEZE_THRESHOLD", 0.005)
            if bw_prev < squeeze_thr and bandwidth > bw_prev * 1.1:
                # Sortie de squeeze : direction déterminée par position du close vs mid
                direction = "buy" if close > ma_now else "sell"
                confluence.append(f"BB Squeeze breakout (BW={bandwidth:.4f})")

        # ── Signal ACHAT : prix sur / sous bande basse ──
        touch_lower  = close <= lower_now
        bounce_lower = close_p <= lower_now and close > close_p

        if direction is None and (touch_lower or bounce_lower):
            if rsi < rsi_ob:          # pas déjà en surachat
                direction = "buy"
                if touch_lower:
                    confluence.append(f"Prix sur bande basse BB ({lower_now:.5f})")
                if bounce_lower and not touch_lower:
                    confluence.append("Rebond sur bande basse BB")
                if rsi < rsi_os:
                    confluence.append(f"RSI survendu ({rsi:.1f} < {rsi_os})")
                if pct_b < 0.05:
                    confluence.append(f"%B extrême bas ({pct_b:.3f})")

        # ── Signal VENTE : prix sur / au-dessus bande haute ──
        touch_upper  = close >= upper_now
        bounce_upper = close_p >= upper_now and close < close_p

        if direction is None and (touch_upper or bounce_upper):
            if rsi > rsi_os:
                direction = "sell"
                if touch_upper:
                    confluence.append(f"Prix sur bande haute BB ({upper_now:.5f})")
                if bounce_upper and not touch_upper:
                    confluence.append("Rebond baissier sur bande haute BB")
                if rsi > rsi_ob:
                    confluence.append(f"RSI suracheté ({rsi:.1f} > {rsi_ob})")
                if pct_b > 0.95:
                    confluence.append(f"%B extrême haut ({pct_b:.3f})")

        if direction is None:
            return MeanReversionSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=(
                    f"Prix dans les bandes BB [{lower_now:.5f} — {upper_now:.5f}] "
                    f"| %B={pct_b:.2f} | RSI={rsi:.1f}"
                ),
            )

        # ─── Contexte de volatilité ───
        if bandwidth > 0.025:
            confluence.append(f"Bandes larges — volatilité élevée (BW={bandwidth:.3f})")
        elif bandwidth < 0.005:
            confluence.append(f"Squeeze BB — expansion imminente (BW={bandwidth:.3f})")

        # ─── SL / TP ───
        entry = close
        if direction == "buy":
            sl  = lower_now - atr * 0.5
            tp  = ma_now                              # TP primaire = retour à la moyenne
            # TP bande opposée si range confirmé (bandwidth faible)
            if getattr(config, "MR_TP_OPPOSITE_BAND", False) and bandwidth < 0.03:
                tp = upper_now
            rr  = (tp - entry) / (entry - sl + 1e-10)
            if rr < self.min_rr:                      # étendre si RR insuffisant
                tp = entry + (entry - sl) * self.min_rr
        else:
            sl  = upper_now + atr * 0.5
            tp  = ma_now
            if getattr(config, "MR_TP_OPPOSITE_BAND", False) and bandwidth < 0.03:
                tp = lower_now
            rr  = (entry - tp) / (sl - entry + 1e-10)
            if rr < self.min_rr:
                tp = entry - (sl - entry) * self.min_rr

        confidence = min(1.0, len(confluence) * 0.30)

        return MeanReversionSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type="BOLLINGER_REVERSION",
            confluence=confluence,
            confidence=confidence,
            reason=f"Mean Reversion {direction.upper()} | BB+RSI | {len(confluence)} confluences",
        )
