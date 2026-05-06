"""
roc_momentum_strategy.py
Stratégie de Momentum Quantitatif — Rate of Change (ROC) + Percentile

Principes des sources :
  - ROC = (Prix[t] - Prix[t-n]) / Prix[t-n] × 100  → inertie de prix
  - Signal si ROC dépasse le Nème percentile historique ("top decile")
  - Multi-fenêtres (court/moyen/long) → score composite
  - Vectorisé NumPy/pandas, anti look-ahead avec .shift(1)

Architecture du signal :
  SCORE = α·ROC_court + β·ROC_moyen + γ·ROC_long
  BUY  si SCORE > percentile_haut (ex. 80e) de la distribution historique
  SELL si SCORE < percentile_bas  (ex. 20e) de la distribution historique
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Tuple
import logging

from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class ROCMomentumSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    composite_score: float = 0.0
    score_percentile: float = 0.0
    reason: str = ""


class ROCMomentumStrategy:
    """
    Momentum Quantitatif multi-fenêtres basé sur le Rate of Change.

    Score composite = somme pondérée de 3 ROC :
      - Court terme (window_short)  — poids 0.5
      - Moyen terme (window_mid)    — poids 0.3
      - Long terme  (window_long)   — poids 0.2

    Seuils basés sur le percentile HISTORIQUE de la série de scores,
    avec .shift(1) pour éviter le look-ahead bias.

    Volume optionnel : si disponible, pondère le score par le ratio volume.
    """

    def __init__(
        self,
        window_short:       int   = 5,
        window_mid:         int   = 10,
        window_long:        int   = 20,
        pct_buy:            float = 80.0,   # signal achat si score > 80e percentile
        pct_sell:           float = 20.0,   # signal vente si score < 20e percentile
        rr:                 float = 2.5,
        history_window:     int   = 100,    # fenêtre de calcul des percentiles
        weights:            Tuple = (0.5, 0.3, 0.2),
    ):
        self.short        = window_short
        self.mid          = window_mid
        self.long         = window_long
        self.pct_buy      = pct_buy
        self.pct_sell     = pct_sell
        self.rr           = rr
        self.hist_window  = history_window
        self.w_s, self.w_m, self.w_l = weights

    # ──────────────────────────────────────────
    # CALCULS VECTORISÉS
    # ──────────────────────────────────────────

    @staticmethod
    def _roc(series: pd.Series, window: int) -> pd.Series:
        """
        Rate of Change vectorisé.
        ROC[t] = (series[t] - series[t-window]) / series[t-window] * 100
        """
        return series.pct_change(periods=window) * 100.0

    def _composite_score(self, closes: pd.Series) -> pd.Series:
        """
        Score composite = somme pondérée des 3 ROC.
        Toutes les opérations sont vectorisées.
        """
        roc_s = self._roc(closes, self.short)
        roc_m = self._roc(closes, self.mid)
        roc_l = self._roc(closes, self.long)
        return self.w_s * roc_s + self.w_m * roc_m + self.w_l * roc_l

    def _volume_multiplier(self, df: pd.DataFrame) -> pd.Series:
        """
        Ratio volume / volume moyen, capé à [0.5, 2.0].
        Renforce le signal si le volume est fort.
        """
        if 'volume' not in df.columns:
            return pd.Series(1.0, index=df.index)
        vol      = df['volume']
        vol_avg  = vol.rolling(20, min_periods=5).mean()
        ratio    = (vol / vol_avg.replace(0, np.nan)).fillna(1.0)
        return ratio.clip(0.5, 2.0)

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> ROCMomentumSignal:
        needed = self.long + self.hist_window + 2
        if len(df) < needed:
            return ROCMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed} barres)",
            )

        closes = df['close']

        # ── Score composite (vectorisé) ──
        score_raw  = self._composite_score(closes)
        vol_mult   = self._volume_multiplier(df)
        score_adj  = score_raw * vol_mult   # score pondéré par le volume

        # ── ANTI LOOK-AHEAD : on décide sur score[i-1] (shift=1) ──
        # score_adj[-1] = score du bar actuel (connu)
        # score_adj[-2] = score du bar PRÉCÉDENT → sert de signal
        score_signal = score_adj.shift(1)   # décalage d'une période

        # ── Percentiles calculés sur la FENÊTRE HISTORIQUE (hors bar actuel) ──
        historical_scores = score_signal.dropna().iloc[-(self.hist_window):-1]
        if len(historical_scores) < 20:
            return ROCMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Historique insuffisant pour les percentiles ({len(historical_scores)} < 20)",
            )

        threshold_buy  = float(np.percentile(historical_scores, self.pct_buy))
        threshold_sell = float(np.percentile(historical_scores, self.pct_sell))

        # Score courant (bar précédent = décision anti look-ahead)
        current_score = float(score_signal.iloc[-1])

        # ROC individuels pour les confluences
        roc_s = float(self._roc(closes, self.short).iloc[-2])
        roc_m = float(self._roc(closes, self.mid).iloc[-2])
        roc_l = float(self._roc(closes, self.long).iloc[-2])

        if np.isnan(current_score):
            return ROCMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason="Score composite NaN — données insuffisantes",
            )

        # Percentile du score courant dans la distribution
        score_pct = float(
            np.searchsorted(np.sort(historical_scores), current_score)
            / len(historical_scores) * 100
        )

        confluence = [
            f"Score composite = {current_score:+.3f}% "
            f"(percentile {score_pct:.0f}e)",
        ]

        # ── Détermination du signal ──
        direction  = None
        setup_type = ""

        if current_score > threshold_buy:
            direction  = "buy"
            setup_type = "ROC_TOP_PERCENTILE"
            confluence.append(
                f"Score > seuil achat {threshold_buy:+.3f}% "
                f"({self.pct_buy:.0f}e percentile)"
            )
        elif current_score < threshold_sell:
            direction  = "sell"
            setup_type = "ROC_BOTTOM_PERCENTILE"
            confluence.append(
                f"Score < seuil vente {threshold_sell:+.3f}% "
                f"({100-self.pct_sell:.0f}e percentile bas)"
            )
        else:
            return ROCMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                composite_score=current_score,
                score_percentile=score_pct,
                reason=(
                    f"Score {current_score:+.3f}% dans la zone neutre "
                    f"[{threshold_sell:+.3f}%, {threshold_buy:+.3f}%] "
                    f"(percentile {score_pct:.0f}e)"
                ),
            )

        # ── Confluences ROC multi-fenêtres ──
        if direction == "buy":
            aligned = sum(1 for r in (roc_s, roc_m, roc_l) if r > 0)
            confluence.append(
                f"ROC alignés haussier : {aligned}/3 "
                f"(court={roc_s:+.2f}%, moyen={roc_m:+.2f}%, long={roc_l:+.2f}%)"
            )
            if roc_s > roc_m > roc_l > 0:
                confluence.append("Momentum accélérant (ROC court > moyen > long)")
        else:
            aligned = sum(1 for r in (roc_s, roc_m, roc_l) if r < 0)
            confluence.append(
                f"ROC alignés baissier : {aligned}/3 "
                f"(court={roc_s:+.2f}%, moyen={roc_m:+.2f}%, long={roc_l:+.2f}%)"
            )
            if roc_s < roc_m < roc_l < 0:
                confluence.append("Momentum décélérant (ROC court < moyen < long)")

        # Volume confirmation
        vol_now = float(vol_mult.iloc[-2])
        if vol_now > 1.3:
            confluence.append(f"Volume fort ({vol_now:.1f}× la moyenne)")

        # ── SL / TP ──
        close  = float(closes.iloc[-1])
        atr    = calc_atr(df)
        sl_dist = atr * 2.0

        if direction == "buy":
            sl = close - sl_dist
            tp = close + sl_dist * self.rr
        else:
            sl = close + sl_dist
            tp = close - sl_dist * self.rr

        # Confiance : combinaison percentile + alignement ROC
        pct_factor = abs(score_pct - 50) / 50.0          # 0=neutre, 1=extrême
        confidence = min(1.0, 0.30 + pct_factor * 0.50 + len(confluence) * 0.05)

        return ROCMomentumSignal(
            valid=True,
            direction=direction,
            entry=round(close, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_type,
            confluence=confluence,
            confidence=round(confidence, 3),
            composite_score=round(current_score, 4),
            score_percentile=round(score_pct, 1),
            reason=(
                f"ROC Momentum {direction.upper()} | "
                f"score={current_score:+.3f}% (p{score_pct:.0f}) | "
                f"{len(confluence)} confluences"
            ),
        )
