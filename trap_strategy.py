"""
trap_strategy.py
Détection des pièges de breakout (Bull Trap / Bear Trap).

Mécanisme :
  Bull Trap : Le prix dépasse une résistance clé (clôture au-dessus)
              puis réintègre la zone sur la barre suivante → signal SHORT.
              Alimenté par la liquidation forcée des longs piégés +
              entrées institutionnelles agressives contre-tendance.

  Bear Trap : Le prix passe sous un support clé (clôture en-dessous)
              puis remonte au-dessus → signal LONG.

Confirmations cumulables :
  - Taille du breakout ≥ min_atr_mult × ATR  (filtrer micro-cassures)
  - Mèche de rejet sur la barre du breakout  (upper/lower wick > 50% corps)
  - Divergence RSI  (prix new high/low mais RSI ne confirme pas)
  - Volume relatif (optionnel, si disponible)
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
class TrapSignal:
    valid:      bool
    direction:  str          # "buy" | "sell"
    entry:      float
    stop_loss:  float
    take_profit: float
    setup_type: str          # "bull_trap" | "bear_trap"
    confidence: float
    confluence: List[str] = field(default_factory=list)
    reason:     str = ""


class TrapStrategy:
    """
    Stratégie de contre-tendance sur faux breakout (Bull/Bear Trap).

    Entre après qu'une cassure ait échoué à maintenir son élan,
    en exploitant la liquidation forcée des traders piégés.

    Séquence typique :
      Barre T-1 : breakout (clôture au-delà du niveau clé)
      Barre T   : failure  (clôture qui réintègre la zone)  ← entrée ici
    """

    def __init__(
        self,
        lookback:     int   = 20,   # Fenêtre pour déterminer les niveaux S/R
        min_atr_mult: float = 0.3,  # Breakout minimum en × ATR
        sl_atr_mult:  float = 0.5,  # Buffer SL au-delà de l'extreme du piège (× ATR)
        rr:           float = 2.0,  # Risk/Reward cible
    ):
        self.lookback     = lookback
        self.min_atr_mult = min_atr_mult
        self.sl_atr_mult  = sl_atr_mult
        self.rr           = rr

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> TrapSignal:
        needed = self.lookback + 5
        if len(df) < needed:
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed})",
            )

        atr = calc_atr(df)
        if atr <= 0:
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confidence=0, reason="ATR invalide",
            )

        close = df["close"].astype(float)
        high  = df["high"].astype(float)
        low   = df["low"].astype(float)
        open_ = df["open"].astype(float)

        rsi = self._calc_rsi(close)

        # ── Fenêtres temporelles ──
        # Historique   : [-(lookback+2) : -2]  → niveaux de référence
        # Barre breakout: iloc[-2]              → cassure du niveau
        # Barre failure : iloc[-1]              → réintégration (entrée)
        hist_s = -(self.lookback + 2)
        hist_e = -2

        resistance = float(high.iloc[hist_s:hist_e].max())
        support    = float(low.iloc[hist_s:hist_e].min())
        min_break  = atr * self.min_atr_mult

        # Barre breakout (T-1)
        bk_close = float(close.iloc[-2])
        bk_high  = float(high.iloc[-2])
        bk_low   = float(low.iloc[-2])
        bk_open  = float(open_.iloc[-2])
        bk_body  = abs(bk_close - bk_open)
        bk_range = bk_high - bk_low

        # Barre failure (T, plus récente)
        fa_close = float(close.iloc[-1])
        fa_high  = float(high.iloc[-1])
        fa_low   = float(low.iloc[-1])

        # ── Niveau minimum de touches requis ──
        min_touches = getattr(config, "TRAP_LEVEL_MIN_TOUCHES", 1)

        # ── BULL TRAP → SELL ──────────────────
        bull_break   = bk_close > resistance and (bk_high - resistance) >= min_break
        bull_failure = fa_close < resistance

        if bull_break and bull_failure:
            if min_touches > 1:
                touches = self._count_level_touches(high, low, resistance, atr)
                if touches < min_touches:
                    return TrapSignal(
                        valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                        setup_type="bull_trap", confidence=0,
                        reason=f"Niveau resistance touché {touches}× < {min_touches} requis",
                    )
            return self._build_sell(
                resistance, atr, rsi,
                bk_close, bk_high, bk_open, bk_body,
                fa_close, fa_high,
                hist_s, hist_e,
            )

        # ── BEAR TRAP → BUY ───────────────────
        bear_break   = bk_close < support and (support - bk_low) >= min_break
        bear_failure = fa_close > support

        if bear_break and bear_failure:
            if min_touches > 1:
                touches = self._count_level_touches(high, low, support, atr)
                if touches < min_touches:
                    return TrapSignal(
                        valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                        setup_type="bear_trap", confidence=0,
                        reason=f"Niveau support touché {touches}× < {min_touches} requis",
                    )
            return self._build_buy(
                support, atr, rsi,
                bk_close, bk_low, bk_open, bk_body,
                fa_close, fa_low,
                hist_s, hist_e,
            )

        return TrapSignal(
            valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
            setup_type="", confidence=0,
            reason="Pas de piège détecté",
        )

    # ──────────────────────────────────────────
    # CONSTRUCTION DES SIGNAUX
    # ──────────────────────────────────────────

    def _build_sell(
        self, resistance, atr, rsi,
        bk_close, bk_high, bk_open, bk_body,
        fa_close, fa_high,
        hist_s, hist_e,
    ) -> TrapSignal:
        # Engulfing obligatoire : barre T (failure baissière) engloutit corps de T-1
        if getattr(config, "TRAP_ENGULFING_REQUIRED", False):
            fa_open_proxy = bk_close   # approximation : T ouvre au close de T-1
            is_engulfing  = fa_close < bk_open and fa_open_proxy > bk_close
            if not is_engulfing:
                return TrapSignal(
                    valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                    setup_type="bull_trap", confidence=0,
                    reason="Engulfing baissier absent (TRAP_ENGULFING_REQUIRED)",
                )

        confluence = [
            f"Résistance {resistance:.5f} cassée (T-1) puis réintégrée (T)",
            f"Breakout +{bk_high - resistance:.5f} | Failure clôture {fa_close:.5f}",
        ]
        confidence = 0.55

        # Mèche de rejet haute sur la barre breakout
        upper_wick = bk_high - max(bk_open, bk_close)
        if bk_body > 0 and upper_wick > bk_body * 0.5:
            confluence.append(f"Mèche haute de rejet ({upper_wick:.5f} > 50% corps)")
            confidence += 0.10

        # Divergence RSI baissière
        rsi_at_bk    = float(rsi.iloc[-2])
        rsi_hist_max = float(rsi.iloc[hist_s:hist_e].max())
        has_divergence = rsi_at_bk < rsi_hist_max - 5
        if has_divergence:
            confluence.append(
                f"Divergence RSI baissière (RSI={rsi_at_bk:.1f} < max hist {rsi_hist_max:.1f})"
            )
            confidence += 0.10
        elif getattr(config, "TRAP_DIVERGENCE_REQUIRED", False):
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="bull_trap", confidence=0,
                reason="Divergence RSI baissière absente (TRAP_DIVERGENCE_REQUIRED)",
            )
        elif rsi_at_bk > 60:
            confluence.append(f"RSI élevé au breakout ({rsi_at_bk:.1f}) — contexte surachat")
            confidence += 0.05

        trap_high = max(bk_high, fa_high)
        entry     = fa_close
        sl        = trap_high + atr * self.sl_atr_mult
        sl_dist   = sl - entry
        if sl_dist <= 0:
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="bull_trap", confidence=0,
                reason="SL ≤ entry (bull trap — géométrie invalide)",
            )
        tp = entry - sl_dist * self.rr

        return TrapSignal(
            valid=True, direction="sell",
            entry=round(entry, 5), stop_loss=round(sl, 5), take_profit=round(tp, 5),
            setup_type="bull_trap",
            confidence=round(min(confidence, 0.95), 3),
            confluence=confluence,
            reason=f"Bull Trap — résistance {resistance:.5f}",
        )

    def _build_buy(
        self, support, atr, rsi,
        bk_close, bk_low, bk_open, bk_body,
        fa_close, fa_low,
        hist_s, hist_e,
    ) -> TrapSignal:
        # Engulfing obligatoire : barre T (failure haussière) engloutit corps de T-1
        if getattr(config, "TRAP_ENGULFING_REQUIRED", False):
            fa_open_proxy = bk_close
            is_engulfing  = fa_close > bk_open and fa_open_proxy < bk_close
            if not is_engulfing:
                return TrapSignal(
                    valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                    setup_type="bear_trap", confidence=0,
                    reason="Engulfing haussier absent (TRAP_ENGULFING_REQUIRED)",
                )

        confluence = [
            f"Support {support:.5f} cassé (T-1) puis réintégré (T)",
            f"Breakout -{support - bk_low:.5f} | Failure clôture {fa_close:.5f}",
        ]
        confidence = 0.55

        # Mèche de rejet basse sur la barre breakout
        lower_wick = min(bk_open, bk_close) - bk_low
        if bk_body > 0 and lower_wick > bk_body * 0.5:
            confluence.append(f"Mèche basse de rejet ({lower_wick:.5f} > 50% corps)")
            confidence += 0.10

        # Divergence RSI haussière
        rsi_at_bk    = float(rsi.iloc[-2])
        rsi_hist_min = float(rsi.iloc[hist_s:hist_e].min())
        has_divergence = rsi_at_bk > rsi_hist_min + 5
        if has_divergence:
            confluence.append(
                f"Divergence RSI haussière (RSI={rsi_at_bk:.1f} > min hist {rsi_hist_min:.1f})"
            )
            confidence += 0.10
        elif getattr(config, "TRAP_DIVERGENCE_REQUIRED", False):
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="bear_trap", confidence=0,
                reason="Divergence RSI haussière absente (TRAP_DIVERGENCE_REQUIRED)",
            )
        elif rsi_at_bk < 40:
            confluence.append(f"RSI bas au breakout ({rsi_at_bk:.1f}) — contexte survente")
            confidence += 0.05

        trap_low = min(bk_low, fa_low)
        entry    = fa_close
        sl       = trap_low - atr * self.sl_atr_mult
        sl_dist  = entry - sl
        if sl_dist <= 0:
            return TrapSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="bear_trap", confidence=0,
                reason="SL ≥ entry (bear trap — géométrie invalide)",
            )
        tp = entry + sl_dist * self.rr

        return TrapSignal(
            valid=True, direction="buy",
            entry=round(entry, 5), stop_loss=round(sl, 5), take_profit=round(tp, 5),
            setup_type="bear_trap",
            confidence=round(min(confidence, 0.95), 3),
            confluence=confluence,
            reason=f"Bear Trap — support {support:.5f}",
        )

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    @staticmethod
    def _calc_rsi(close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain  = delta.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
        rs    = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    @staticmethod
    def _count_level_touches(
        highs: pd.Series, lows: pd.Series, level: float, atr: float, lookback: int = 50
    ) -> int:
        """Compte les barres où le prix s'est approché du niveau à ±ATR×0.3."""
        tolerance = atr * 0.3
        h = highs.iloc[-lookback:].values
        l = lows.iloc[-lookback:].values
        return int(sum(1 for i in range(len(h)) if l[i] <= level + tolerance and h[i] >= level - tolerance))
