"""
rsi_momentum_strategy.py
Stratégie Momentum basée sur le RSI (Relative Strength Index)

Points clés vs implémentation naïve :
  - RSI est le signal PRIMAIRE (pas juste une confluence)
  - Anti look-ahead bias : décisions basées sur RSI[i-1], pas RSI[i]
  - Détection de divergences prix/RSI (signal avancé)
  - Momentum du RSI : vitesse de sortie des zones extrêmes
  - Tout vectorisé (pas de boucle Python)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class RSIMomentumSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    rsi_value: float = 0.0
    reason: str = ""


class RSIMomentumStrategy:
    """
    Stratégie Momentum RSI avec 3 niveaux de signal :

    NIVEAU 1 — Croisement de seuils (basique)
        Achat  : RSI[i-1] < oversold  ET RSI[i] >= oversold  (sortie de survente)
        Vente  : RSI[i-1] > overbought ET RSI[i] <= overbought (sortie de surachat)

    NIVEAU 2 — Divergence prix/RSI (avancé)
        Bullish divergence : prix fait un plus bas, RSI fait un plus haut → BUY
        Bearish divergence : prix fait un plus haut, RSI fait un plus bas → SELL

    NIVEAU 3 — RSI 50 comme confirmateur de tendance
        RSI > 50 et montant → tendance haussière confirmée
        RSI < 50 et descendant → tendance baissière confirmée

    Anti look-ahead : tout signal utilise RSI.shift(1) pour la décision.
    """

    def __init__(
        self,
        period:      int   = 14,
        oversold:    float = 30.0,
        overbought:  float = 70.0,
        rr:          float = 2.0,
        divergence_lookback: int = 10,
        green_enabled:       bool  = True,   # Indicateur Green (Strauss)
        green_rsi_period:    int   = 13,     # RSI court terme (réactif)
        green_slope_period:  int   = 5,      # Fenêtre de pente du RSI
        green_rsi_buy_max:   float = 35.0,   # RSI doit être < seuil pour BUY
        green_rsi_sell_min:  float = 65.0,   # RSI doit être > seuil pour SELL
        rsi50_gate_enabled:  bool  = True,   # Gate Strauss : BUY si RSI>50, SELL si RSI<50
        ema_filter_enabled:  bool  = True,   # Confluence EMA directionnelle obligatoire
        ema_period:          int   = 30,     # Période EMA pour le filtre directionnel
    ):
        self.period           = period
        self.oversold         = oversold
        self.overbought       = overbought
        self.rr               = rr
        self.div_lookback     = divergence_lookback
        self.green_enabled    = green_enabled
        self.green_rsi_period = green_rsi_period
        self.green_slope_period = green_slope_period
        self.green_rsi_buy_max  = green_rsi_buy_max
        self.green_rsi_sell_min = green_rsi_sell_min
        self.rsi50_gate_enabled = rsi50_gate_enabled
        self.ema_filter_enabled = ema_filter_enabled
        self.ema_period         = ema_period

    # ──────────────────────────────────────────
    # INDICATEURS VECTORISÉS
    # ──────────────────────────────────────────

    def _calc_rsi(self, closes: pd.Series) -> pd.Series:
        """RSI vectorisé — aucune boucle Python."""
        delta = closes.diff()
        gain  = delta.clip(lower=0).ewm(com=self.period - 1, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=self.period - 1, adjust=False).mean()
        rs    = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def _calc_ema(self, closes: pd.Series, period: int) -> float:
        """Retourne la dernière valeur EMA(period)."""
        return float(closes.ewm(span=period, adjust=False).mean().iloc[-1])

    def _calc_rsi_period(self, closes: pd.Series, period: int) -> pd.Series:
        """RSI avec période configurable."""
        delta = closes.diff()
        gain  = delta.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
        rs    = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def _green_signal(self, closes: pd.Series) -> Optional[tuple]:
        """
        Indicateur Green de Strauss (Rainbow collection).

        Calcule RSI(green_rsi_period=13) puis sa pente sur green_slope_period=5 barres.
        La pente est la différence linéaire entre la valeur actuelle et la valeur
        d'il y a N barres — simple, rapide, sans look-ahead.

        Signaux :
          BUY  : pente[i-1] < 0  ET  pente[i] >= 0  ET  RSI[i] < green_rsi_buy_max
          SELL : pente[i-1] > 0  ET  pente[i] <= 0  ET  RSI[i] > green_rsi_sell_min

        Retourne (direction, rsi_green, slope_now) ou None.
        """
        needed = self.green_rsi_period + self.green_slope_period + 3
        if len(closes) < needed:
            return None

        rsi_g = self._calc_rsi_period(closes, self.green_rsi_period)

        # Pente = différence sur green_slope_period barres (vectorisé)
        slope = rsi_g.diff(self.green_slope_period)

        slope_now  = float(slope.iloc[-1])
        slope_prev = float(slope.iloc[-2])
        rsi_now    = float(rsi_g.iloc[-1])

        if np.isnan(slope_now) or np.isnan(slope_prev) or np.isnan(rsi_now):
            return None

        # BUY : croisement à la hausse + RSI encore bas (range / survente légère)
        if slope_prev < 0 and slope_now >= 0 and rsi_now < self.green_rsi_buy_max:
            return ("buy", rsi_now, slope_now)

        # SELL : croisement à la baisse + RSI encore élevé
        if slope_prev > 0 and slope_now <= 0 and rsi_now > self.green_rsi_sell_min:
            return ("sell", rsi_now, slope_now)

        return None

    def _detect_divergence(
        self, prices: pd.Series, rsi: pd.Series
    ) -> Optional[str]:
        """
        Détecte les divergences prix/RSI sur la fenêtre lookback.
        Retourne 'bullish', 'bearish', ou None.

        Anti look-ahead : utilise rsi.shift(1) — le RSI connu AVANT la bougie actuelle.
        """
        lb = self.div_lookback
        if len(prices) < lb + 2:
            return None

        price_window = prices.iloc[-(lb + 1):-1].values   # exclut la bougie actuelle
        rsi_window   = rsi.shift(1).iloc[-(lb + 1):-1].values

        if np.any(np.isnan(rsi_window)):
            return None

        price_min_idx = int(np.argmin(price_window))
        price_max_idx = int(np.argmax(price_window))

        # Bullish divergence : prix baisse, RSI monte
        if price_min_idx > 0:
            price_makes_ll = price_window[-1] < price_window[price_min_idx]
            rsi_makes_hl   = rsi_window[-1]   > rsi_window[price_min_idx]
            if price_makes_ll and rsi_makes_hl and rsi_window[-1] < 45:
                return "bullish"

        # Bearish divergence : prix monte, RSI baisse
        if price_max_idx > 0:
            price_makes_hh = price_window[-1] > price_window[price_max_idx]
            rsi_makes_lh   = rsi_window[-1]   < rsi_window[price_max_idx]
            if price_makes_hh and rsi_makes_lh and rsi_window[-1] > 55:
                return "bearish"

        return None

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> RSIMomentumSignal:
        needed = self.period * 3 + self.div_lookback + 2
        if len(df) < needed:
            return RSIMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0, rsi_value=0,
                reason=f"Données insuffisantes ({len(df)} < {needed} barres)",
            )

        closes = df['close']

        # ── Période RSI adaptative au timeframe (optionnel) ──
        if getattr(config, "RSI_AUTO_PERIOD", False):
            active_tf = getattr(config, "ACTIVE_TIMEFRAME", "H1")
            rsi_period = (
                getattr(config, "RSI_LTF_PERIOD", 7)
                if active_tf in ("M1", "M5")
                else self.period
            )
            rsi = self._calc_rsi_period(closes, rsi_period)
        else:
            rsi = self._calc_rsi(closes)

        # ── ANTI LOOK-AHEAD : décision basée sur RSI de la bougie PRÉCÉDENTE ──
        # rsi.iloc[-1] = RSI de la bougie actuelle (confirmée)
        # rsi.iloc[-2] = RSI de la bougie PRÉCÉDENTE (utilisé comme signal)
        rsi_now  = float(rsi.iloc[-1])   # bougie actuelle
        rsi_prev = float(rsi.iloc[-2])   # bougie précédente → BASE DE DÉCISION
        rsi_prev2 = float(rsi.iloc[-3])

        # Pente du RSI sur les 3 dernières bougies confirmées
        rsi_slope = rsi_now - rsi_prev2

        close = float(closes.iloc[-1])
        atr   = calc_atr(df)

        confluence = []
        direction  = None
        setup_type = ""

        # ──────────────────────────────────────
        # NIVEAU 1 : Croisement de seuils RSI
        # Décision basée sur rsi_prev (shift=1) ← ANTI LOOK-AHEAD
        # ──────────────────────────────────────

        # Sortie de zone survendue (RSI passe au-dessus de oversold)
        if rsi_prev < self.oversold and rsi_now >= self.oversold:
            direction  = "buy"
            setup_type = "RSI_OVERSOLD_CROSS"
            confluence.append(
                f"RSI sort de survente : {rsi_prev:.1f} → {rsi_now:.1f} "
                f"(seuil {self.oversold})"
            )

        # Sortie de zone surachetée (RSI passe sous overbought)
        elif rsi_prev > self.overbought and rsi_now <= self.overbought:
            direction  = "sell"
            setup_type = "RSI_OVERBOUGHT_CROSS"
            confluence.append(
                f"RSI sort de surachat : {rsi_prev:.1f} → {rsi_now:.1f} "
                f"(seuil {self.overbought})"
            )

        # ──────────────────────────────────────
        # NIVEAU 2 : Divergence prix/RSI
        # ──────────────────────────────────────
        divergence = self._detect_divergence(closes, rsi)

        if divergence == "bullish" and direction != "sell":
            if direction is None:
                direction  = "buy"
                setup_type = "RSI_BULLISH_DIVERGENCE"
            confluence.append(
                f"Divergence haussière Prix/RSI (RSI={rsi_prev:.1f})"
            )

        elif divergence == "bearish" and direction != "buy":
            if direction is None:
                direction  = "sell"
                setup_type = "RSI_BEARISH_DIVERGENCE"
            confluence.append(
                f"Divergence baissière Prix/RSI (RSI={rsi_prev:.1f})"
            )

        # ──────────────────────────────────────
        # NIVEAU 4 : Indicateur Green (Strauss)
        # RSI(13) + pente(5) — signaux de range ultra-courts
        # ──────────────────────────────────────
        if direction is None and self.green_enabled:
            green = self._green_signal(closes)
            if green is not None:
                green_dir, rsi_green, slope_val = green
                direction  = green_dir
                setup_type = "GREEN_SLOPE_RSI"
                confluence.append(
                    f"Green (Strauss) : RSI({self.green_rsi_period})={rsi_green:.1f} "
                    f"| pente({self.green_slope_period}) croise 0 ({slope_val:+.2f})"
                )

        if direction is None:
            return RSIMomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0, rsi_value=rsi_now,
                reason=(
                    f"RSI={rsi_now:.1f} | prev={rsi_prev:.1f} — "
                    f"pas de croisement (OS<{self.oversold} | OB>{self.overbought}), "
                    f"ni divergence, ni Green"
                ),
            )

        # ──────────────────────────────────────
        # GATE A : RSI 50 — filtre bloquant Strauss
        # BUY uniquement si RSI > 50 (momentum haussier confirmé)
        # SELL uniquement si RSI < 50 (momentum baissier confirmé)
        # ──────────────────────────────────────
        if self.rsi50_gate_enabled and config.RSI_50_GATE_ENABLED:
            if direction == "buy" and rsi_now < 50:
                return RSIMomentumSignal(
                    valid=False, direction="buy", entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, confluence=confluence, confidence=0,
                    rsi_value=rsi_now,
                    reason=f"Gate RSI50 : BUY bloqué (RSI={rsi_now:.1f} < 50)",
                )
            if direction == "sell" and rsi_now > 50:
                return RSIMomentumSignal(
                    valid=False, direction="sell", entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, confluence=confluence, confidence=0,
                    rsi_value=rsi_now,
                    reason=f"Gate RSI50 : SELL bloqué (RSI={rsi_now:.1f} > 50)",
                )
            confluence.append(f"Gate RSI50 validé ({rsi_now:.1f})")

        # ──────────────────────────────────────
        # GATE B : Filtre EMA directionnel (confluence MA obligatoire)
        # BUY filtré si close < EMA(ema_period)
        # SELL filtré si close > EMA(ema_period)
        # ──────────────────────────────────────
        if self.ema_filter_enabled and config.RSI_EMA_FILTER_ENABLED:
            ema_val = self._calc_ema(closes, self.ema_period)
            if direction == "buy" and close < ema_val:
                return RSIMomentumSignal(
                    valid=False, direction="buy", entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, confluence=confluence, confidence=0,
                    rsi_value=rsi_now,
                    reason=(
                        f"Filtre EMA({self.ema_period}) : BUY bloqué "
                        f"(close={close:.5f} < EMA={ema_val:.5f})"
                    ),
                )
            if direction == "sell" and close > ema_val:
                return RSIMomentumSignal(
                    valid=False, direction="sell", entry=0, stop_loss=0, take_profit=0,
                    setup_type=setup_type, confluence=confluence, confidence=0,
                    rsi_value=rsi_now,
                    reason=(
                        f"Filtre EMA({self.ema_period}) : SELL bloqué "
                        f"(close={close:.5f} > EMA={ema_val:.5f})"
                    ),
                )
            confluence.append(
                f"EMA({self.ema_period}) alignée "
                f"({'close > EMA' if direction == 'buy' else 'close < EMA'})"
            )

        # ──────────────────────────────────────
        # NIVEAU 3 : Confirmations supplémentaires
        # ──────────────────────────────────────

        # RSI au-dessus/en-dessous de 50 (biais directionnel)
        if direction == "buy" and rsi_now > 50:
            confluence.append(f"RSI au-dessus de 50 ({rsi_now:.1f}) — biais haussier")
        elif direction == "sell" and rsi_now < 50:
            confluence.append(f"RSI sous 50 ({rsi_now:.1f}) — biais baissier")

        # Momentum du RSI (pente)
        if direction == "buy" and rsi_slope > 2:
            confluence.append(f"Momentum RSI positif (pente +{rsi_slope:.1f})")
        elif direction == "sell" and rsi_slope < -2:
            confluence.append(f"Momentum RSI négatif (pente {rsi_slope:.1f})")

        # Zone extrême : RSI très bas/haut renforce le signal
        if direction == "buy" and rsi_prev < 20:
            confluence.append(f"RSI en zone extrême survendue ({rsi_prev:.1f} < 20)")
        elif direction == "sell" and rsi_prev > 80:
            confluence.append(f"RSI en zone extrême surachetée ({rsi_prev:.1f} > 80)")

        # ── SL / TP ──
        entry  = close
        sl_dist = atr * 1.5
        if direction == "buy":
            sl = entry - sl_dist
            tp = entry + sl_dist * self.rr
        else:
            sl = entry + sl_dist
            tp = entry - sl_dist * self.rr

        confidence = min(1.0, len(confluence) * 0.30)

        return RSIMomentumSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_type,
            confluence=confluence,
            confidence=confidence,
            rsi_value=rsi_now,
            reason=(
                f"RSI Momentum {direction.upper()} | {setup_type} | "
                f"RSI={rsi_now:.1f} | {len(confluence)} confluences"
            ),
        )
