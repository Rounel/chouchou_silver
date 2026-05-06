"""
volatility_strategy.py
Stratégie de Volatilité adaptée au trading SPOT

Traduit les concepts options en signaux directionnels pour Forex/Gold/Crypto :

  GARCH expansion + Backwardation → Momentum (gros mouvement imminent)
  GARCH contraction + Contango    → Mean Reversion (marché en range)
  Straddle ATM                    → Niveaux de breakout/retest
  Vol Spike                       → Signal de retournement (fear = bottom)
  Gamma trailing stop             → Ajustement dynamique du SL

N'exécute PAS d'options — génère des signaux SPOT directionnels.
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Optional
import logging

from options_model import OptionsModel, VolatilityRegime, StraddleAnalysis
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class VolatilitySignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    vol_regime: Optional[VolatilityRegime] = None
    straddle:   Optional[StraddleAnalysis] = None
    trailing_stop_active: bool = False
    reason: str = ""


class VolatilityStrategy:
    """
    Stratégie spot guidée par l'analyse de volatilité (options math).

    Logique de signal :
    ┌────────────────────┬──────────────────┬────────────────────────┐
    │ Régime GARCH       │ Term Structure   │ Signal                 │
    ├────────────────────┼──────────────────┼────────────────────────┤
    │ high_vol + expand  │ backwardation    │ Momentum breakout      │
    │ vol_spike          │ any              │ Contrarian (reversal)  │
    │ low_vol + contract │ contango         │ Mean Reversion         │
    │ normal_vol         │ flat             │ Breakout straddle      │
    └────────────────────┴──────────────────┴────────────────────────┘
    """

    def __init__(
        self,
        risk_free_rate:    float = 0.05,
        t_days:            int   = 10,     # horizon option synthétique (jours)
        momentum_rr:       float = 3.0,
        reversion_rr:      float = 1.5,
        vol_spike_rr:      float = 2.0,
    ):
        self.model        = OptionsModel(risk_free_rate=risk_free_rate)
        self.t_days       = t_days
        self.momentum_rr  = momentum_rr
        self.reversion_rr = reversion_rr
        self.spike_rr     = vol_spike_rr

    # ──────────────────────────────────────────
    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> VolatilitySignal:
        if len(df) < 40:
            return VolatilitySignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason="Données insuffisantes pour l'analyse de volatilité",
            )

        close = float(df["close"].iloc[-1])
        atr   = calc_atr(df)

        # ── 1. Analyse du régime de volatilité ──
        vol = self.model.analyze_vol_regime(df, cache_key=f"{pair}_vol")

        # ── 2. Straddle ATM synthétique ──
        sigma  = vol.hv_current / 100   # % → décimal
        T      = self.t_days / 365.0
        straddle = self.model.straddle_atm(close, sigma, T)

        # ── 3. Sélection du type de signal ──
        confluence = [
            f"Régime volatilité : {vol.regime.replace('_', ' ')} "
            f"(HV={vol.hv_current:.1f}%, p{vol.vol_percentile:.0f})",
            f"GARCH 5j : {vol.garch_forecast:.1f}% "
            f"({'↑ expansion' if vol.expanding else '↓ contraction'})",
            f"Term structure : {vol.term_structure}",
        ]

        direction  = None
        setup_type = ""
        rr         = self.momentum_rr
        trailing   = False

        # ── Cas 1 : VOL SPIKE → signal de retournement (peur = excès) ──
        if vol.regime == "vol_spike":
            # En vol spike, les marchés sur-réagissent → signal contrarian
            # Direction : contra le dernier mouvement fort (ATR)
            last_move = float(df["close"].iloc[-1]) - float(df["close"].iloc[-5])
            direction  = "buy" if last_move < 0 else "sell"
            setup_type = "VOL_SPIKE_REVERSAL"
            rr         = self.spike_rr
            confluence.append(
                f"Vol Spike détecté (p{vol.vol_percentile:.0f}e) → "
                f"signal contrarian {direction.upper()}"
            )

        # ── Cas 2 : HIGH VOL + EXPANSION + BACKWARDATION → Momentum ──
        elif vol.regime == "high_vol" and vol.expanding and vol.term_structure == "backwardation":
            # Les deux breakevens du straddle = niveaux de breakout directionnels
            # Direction confirmée par la position du prix vs la moyenne
            mid = (straddle.breakeven_up + straddle.breakeven_down) / 2
            direction  = "buy" if close > mid else "sell"
            setup_type = "VOL_MOMENTUM_BREAKOUT"
            rr         = self.momentum_rr
            trailing   = True   # trailing stop actif (vol élevée)
            confluence.append(
                f"Momentum vol : prix {'au-dessus' if direction == 'buy' else 'sous'} "
                f"zone straddle [{straddle.breakeven_down:.4f} — {straddle.breakeven_up:.4f}]"
            )
            confluence.append(f"Backwardation + GARCH expansion → force du mouvement")

        # ── Cas 3 : LOW VOL + CONTRACTION → Mean Reversion ──
        elif vol.regime == "low_vol" and not vol.expanding and vol.term_structure == "contango":
            # Marché calme → rebond depuis les extrêmes
            # Utilise les breakevens comme bandes (similaire Bollinger)
            if close <= straddle.breakeven_down:
                direction  = "buy"
                setup_type = "VOL_MEAN_REVERSION_BUY"
            elif close >= straddle.breakeven_up:
                direction  = "sell"
                setup_type = "VOL_MEAN_REVERSION_SELL"

            if direction:
                rr = self.reversion_rr
                confluence.append(
                    f"Low Vol + Contango → mean reversion | "
                    f"prix {'sous' if direction == 'buy' else 'sur'} "
                    f"breakeven {'bas' if direction == 'buy' else 'haut'} "
                    f"({straddle.breakeven_down:.4f} / {straddle.breakeven_up:.4f})"
                )

        # ── Cas 4 : NORMAL VOL → Breakout straddle ──
        elif vol.regime == "normal_vol":
            # Breakout au-delà des niveaux straddle → signal directionnel
            if close > straddle.breakeven_up:
                direction  = "buy"
                setup_type = "STRADDLE_BREAKOUT_UP"
                confluence.append(
                    f"Prix ({close:.4f}) au-dessus du breakeven straddle haut "
                    f"({straddle.breakeven_up:.4f}) → breakout haussier"
                )
            elif close < straddle.breakeven_down:
                direction  = "sell"
                setup_type = "STRADDLE_BREAKOUT_DOWN"
                confluence.append(
                    f"Prix ({close:.4f}) sous le breakeven straddle bas "
                    f"({straddle.breakeven_down:.4f}) → breakout baissier"
                )

        if direction is None:
            return VolatilitySignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=confluence, confidence=0,
                vol_regime=vol, straddle=straddle,
                reason=(
                    f"Pas de signal vol clair | "
                    f"régime={vol.regime} | "
                    f"term={vol.term_structure} | "
                    f"expanding={vol.expanding}"
                ),
            )

        # ── 4. SL / TP ajustés à la volatilité ──
        # GARCH forecast → ajuste la distance du SL
        garch_ratio = vol.garch_forecast / max(vol.hv_current, 1.0)
        sl_mult     = max(1.0, min(3.0, 1.5 * garch_ratio))
        sl_dist     = atr * sl_mult

        if direction == "buy":
            sl = close - sl_dist
            tp = close + sl_dist * rr
        else:
            sl = close + sl_dist
            tp = close - sl_dist * rr

        # ── 5. Confluences Vega / Gamma ──
        if straddle.vega > 0:
            confluence.append(
                f"Vega straddle : {straddle.vega:.5f} / 1% vol "
                f"→ SL ajusté ×{sl_mult:.2f}"
            )
        if straddle.gamma > 0:
            confluence.append(
                f"Gamma ATM : {straddle.gamma:.2e}"
                + (" → trailing stop actif" if trailing else "")
            )

        # Bonus confiance si GARCH et HV sont cohérents
        garch_hv_aligned = abs(vol.garch_forecast - vol.hv_current) < vol.hv_current * 0.2
        if garch_hv_aligned:
            confluence.append("GARCH ≈ HV (prévision cohérente)")

        confidence = min(1.0, 0.30 + len(confluence) * 0.12)

        return VolatilitySignal(
            valid=True,
            direction=direction,
            entry=round(close, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_type,
            confluence=confluence,
            confidence=round(confidence, 3),
            vol_regime=vol,
            straddle=straddle,
            trailing_stop_active=trailing,
            reason=(
                f"Vol {direction.upper()} | {setup_type} | "
                f"HV={vol.hv_current:.1f}% GARCH={vol.garch_forecast:.1f}% | "
                f"{len(confluence)} confluences"
            ),
        )
