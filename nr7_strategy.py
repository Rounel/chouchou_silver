"""
nr7_strategy.py
Stratégie de compression Narrow Range N (NR7 / NR4).

Mécanisme :
  La barre courante a le plus petit range High-Low des N dernières barres,
  signalant une compression de volatilité précédant une expansion directionnelle.

  NR7 : 7 barres comparées (standard Toby Crabel)
  NR4 : variante plus sensible (4 barres) — activé si nr_period=4

Direction :
  BUY  : NR confirmé + close > EMA + RSI > 50
  SELL : NR confirmé + close < EMA + RSI < 50

Double compression :
  Si la barre NR7 est aussi la plus petite des 4 dernières (NR4 inclus dans NR7),
  la confluence est ajoutée et la confiance augmente.

SL : au-delà de l'extrême opposé + sl_atr_mult × ATR
TP : entry ± sl_dist × rr
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Optional
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class NR7Signal:
    valid:      bool
    direction:  str          # "buy" | "sell" | "dual"
    entry:      float
    stop_loss:  float
    take_profit: float
    setup_type: str
    confidence: float
    confluence: List[str] = field(default_factory=list)
    reason:     str = ""
    nr_bars:    int = 7        # Période effective (NR4 ou NR7)
    bar_range:  float = 0.0   # Range de la barre NR (High − Low)
    # Champs dual-stop (Crabel original : Buy Stop + Sell Stop simultanés)
    buy_stop:   Optional[float] = None
    sell_stop:  Optional[float] = None
    sl_buy:     Optional[float] = None
    sl_sell:    Optional[float] = None
    tp_buy:     Optional[float] = None
    tp_sell:    Optional[float] = None


class NR7Strategy:
    """
    Détecte les patterns de compression Narrow Range N et génère un signal
    dans la direction de la tendance de fond (EMA + RSI).

    Paramètres :
        nr_period     : barres de comparaison (7 = NR7, 4 = NR4)
        ema_period    : période EMA pour le filtre de tendance
        sl_atr_mult   : buffer SL au-delà de l'extrême NR (× ATR)
        max_range_atr : range max de la barre NR en fraction d'ATR
                        (filtre les NR7 formés en haute volatilité)
        rr            : Risk/Reward cible
    """

    def __init__(
        self,
        nr_period:     int   = 7,
        ema_period:    int   = 50,
        sl_atr_mult:   float = 0.3,
        max_range_atr: float = 0.8,
        rr:            float = 2.0,
    ):
        self.nr_period     = nr_period
        self.ema_period    = ema_period
        self.sl_atr_mult   = sl_atr_mult
        self.max_range_atr = max_range_atr
        self.rr            = rr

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

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> NR7Signal:
        needed = self.nr_period + self.ema_period + 5
        if len(df) < needed:
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="NR7", confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed})",
            )

        high  = df["high"].astype(float)
        low   = df["low"].astype(float)
        close = df["close"].astype(float)

        atr = calc_atr(df)
        if atr <= 0:
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="NR7", confidence=0, reason="ATR invalide",
            )

        # ── Détection NR ──
        ranges    = (high - low).values
        cur_range = float(ranges[-1])
        # Les (nr_period - 1) barres précédentes
        prev_ranges = ranges[-(self.nr_period):-1]

        if cur_range >= float(prev_ranges.min()):
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type=f"NR{self.nr_period}", confidence=0,
                reason=(
                    f"Pas de NR{self.nr_period} — range={cur_range:.5f} "
                    f"≥ min précédent {prev_ranges.min():.5f}"
                ),
            )

        # ── Filtre : range NR ne doit pas dépasser max_range_atr × ATR ──
        if cur_range > atr * self.max_range_atr:
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type=f"NR{self.nr_period}", confidence=0,
                reason=(
                    f"NR{self.nr_period} détecté mais range trop large "
                    f"({cur_range:.5f} > {atr * self.max_range_atr:.5f})"
                ),
            )

        # ── Filtre compression de volume (optionnel) ──
        if getattr(config, "NR7_VOL_COMPRESSION_REQ", False) and "volume" in df.columns:
            vol_ratio = getattr(config, "NR7_VOL_COMPRESSION_RATIO", 0.7)
            avg_vol   = df["volume"].astype(float).iloc[-20:-1].mean()
            cur_vol   = float(df["volume"].astype(float).iloc[-1])
            if avg_vol > 0 and cur_vol > avg_vol * vol_ratio:
                return NR7Signal(
                    valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                    setup_type=f"NR{self.nr_period}", confidence=0,
                    reason=(
                        f"NR{self.nr_period} valide mais volume insuffisamment comprimé "
                        f"({cur_vol:.0f} > {avg_vol * vol_ratio:.0f})"
                    ),
                )

        # ── Filtre de tendance EMA ──
        ema       = close.ewm(span=self.ema_period, adjust=False).mean()
        close_val = float(close.iloc[-1])
        ema_val   = float(ema.iloc[-1])
        nr_high   = float(high.iloc[-1])
        nr_low    = float(low.iloc[-1])

        above_ema = close_val > ema_val
        rsi       = self._rsi(close.values)

        # ── Mode dual-stop (Crabel original) ──
        if getattr(config, "NR7_DUAL_STOP_ENABLED", False):
            tick         = atr * 0.05          # tick approximatif = 5% de l'ATR
            buy_stop     = nr_high + tick
            sell_stop    = nr_low  - tick
            sl_buy_v     = nr_low  - atr * self.sl_atr_mult
            sl_sell_v    = nr_high + atr * self.sl_atr_mult
            tp_buy_v     = buy_stop  + (buy_stop  - sl_buy_v)  * self.rr
            tp_sell_v    = sell_stop - (sl_sell_v - sell_stop) * self.rr
            confluence   = [
                f"NR{self.nr_period} dual-stop (Crabel original)",
                f"Buy stop @ {buy_stop:.5f} | Sell stop @ {sell_stop:.5f}",
                f"RSI={rsi:.1f} | range={cur_range:.5f}",
            ]
            return NR7Signal(
                valid=True,
                direction="dual",
                entry=close_val,
                stop_loss=0,
                take_profit=0,
                setup_type=f"NR{self.nr_period}_DUAL",
                confidence=round(min(0.65, 0.50 + (0.12 if cur_range < atr * 0.50 else 0)), 3),
                confluence=confluence,
                reason=f"NR{self.nr_period} DUAL-STOP | range={cur_range:.5f}",
                nr_bars=self.nr_period,
                bar_range=round(cur_range, 5),
                buy_stop=round(buy_stop, 5),
                sell_stop=round(sell_stop, 5),
                sl_buy=round(sl_buy_v, 5),
                sl_sell=round(sl_sell_v, 5),
                tp_buy=round(tp_buy_v, 5),
                tp_sell=round(tp_sell_v, 5),
            )

        # ── Direction : alignement EMA + RSI requis ──
        if above_ema and rsi > 50:
            direction = "buy"
        elif not above_ema and rsi < 50:
            direction = "sell"
        else:
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type=f"NR{self.nr_period}", confidence=0,
                reason=(
                    f"NR{self.nr_period} valide mais direction ambiguë "
                    f"(EMA={'above' if above_ema else 'below'} | RSI={rsi:.1f})"
                ),
            )

        # ── SL / TP ──
        entry = close_val
        if direction == "buy":
            sl      = nr_low - atr * self.sl_atr_mult
            sl_dist = entry - sl
        else:
            sl      = nr_high + atr * self.sl_atr_mult
            sl_dist = sl - entry

        if sl_dist <= 0:
            return NR7Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type=f"NR{self.nr_period}", confidence=0,
                reason="Géométrie SL invalide",
            )

        tp = (
            entry + sl_dist * self.rr if direction == "buy"
            else entry - sl_dist * self.rr
        )

        # ── Confluences et confiance ──
        compression_ratio = cur_range / atr
        confluence = [
            f"NR{self.nr_period} — range={cur_range:.5f} ({compression_ratio:.0%} de l'ATR)",
            f"Tendance {'haussière' if direction == 'buy' else 'baissière'}"
            f" — close={'>' if direction == 'buy' else '<'} EMA{self.ema_period} ({ema_val:.5f})",
            f"RSI={rsi:.1f} {'> 50' if direction == 'buy' else '< 50'}",
        ]

        confidence = 0.50
        if compression_ratio < 0.5:
            confluence.append(f"Forte compression ({compression_ratio:.0%} ATR < 50%)")
            confidence += 0.15
        if (direction == "buy" and rsi > 55) or (direction == "sell" and rsi < 45):
            confluence.append(f"RSI confirme la direction ({rsi:.1f})")
            confidence += 0.10
        # Double compression : NR7 contient aussi un NR4
        if self.nr_period >= 7 and len(ranges) >= 4 and cur_range < float(ranges[-4:-1].min()):
            confluence.append(
                f"Double compression NR4 inclus dans NR{self.nr_period}"
            )
            confidence += 0.12

        return NR7Signal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=f"NR{self.nr_period}_{'BULL' if direction == 'buy' else 'BEAR'}",
            confidence=round(min(confidence, 0.95), 3),
            confluence=confluence,
            reason=(
                f"NR{self.nr_period} {direction.upper()} | "
                f"range={cur_range:.5f} | RSI={rsi:.1f}"
            ),
            nr_bars=self.nr_period,
            bar_range=round(cur_range, 5),
        )
