"""
brooks_strategy.py
Modules de lecture Price Action inspirés d'Al Brooks (scalping M1/M5).

Trois composants indépendants et cumulables :

──────────────────────────────────────────────────────────────────────
1. BrooksBarFilter (filtre universel)
   La barre T-1 doit être une "Trend Bar" dans le sens du trade :
   |close - open| ≥ min_body_pct × (high - low).
   Filtre les entrées sur des barres doji ou contre-courant.

──────────────────────────────────────────────────────────────────────
2. HL2Strategy (H2/L2 — deuxième signal de pullback)
   Dans une tendance, le premier signal de reprise (H1/L1) est ignoré
   car il attire les "weak bulls/bears". On entre au second signal (H2/L2)
   quand le H1/L1 a échoué et que les traders piégés liquident.

   Séquence H2 (bull trend) :
     … pullback bars … H1 (higher-high bar) … failure bar(s) … H2 ← entrée

   Séquence L2 (bear trend) :
     … pullback bars … L1 (lower-low bar) … failure bar(s) … L2 ← entrée

──────────────────────────────────────────────────────────────────────
3. AlwaysInStrategy (Spike Mode — Always-In de Brooks)
   Quand N barres consécutives sont toutes des Trend Bars avec peu de
   chevauchement (micro-gaps institutionnels), le marché est en "Spike".
   Le bot entre "at the market" tant que le prix reste du bon côté de
   la MA20 (pas de pullback significatif).

   Détection du Spike :
   • N barres consécutives de tendance (corps ≥ spike_min_body_pct × range)
   • Chevauchement inter-barres < overlap_atr_mult × ATR
     (quasi absence de correction = institutions seules présentes)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
import logging

from market_analysis import calc_atr

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────
# 1. FILTRE SIGNAL BAR  (utilitaire statique)
# ──────────────────────────────────────────────────────────────────────

class BrooksBarFilter:
    """
    Vérifie que la barre précédant l'entrée est une vraie "Trend Bar"
    dans la direction du trade.

    Usage dans strategy_engine._normalize() :
        if not BrooksBarFilter.is_valid(df, direction):
            return StrategySignal(valid=False, reason="Filtre Brooks Signal Bar")
    """

    @staticmethod
    def is_valid(
        df: pd.DataFrame,
        direction: str,
        min_body_pct: float = 0.50,
    ) -> bool:
        """
        True si la barre T-1 est une Trend Bar dans le sens du trade.

        Conditions :
          • body ≥ min_body_pct × range
          • close > open (bull bar) pour BUY
          • close < open (bear bar) pour SELL
        """
        if len(df) < 2:
            return True   # Pas assez de données → ne pas bloquer

        bar   = df.iloc[-2]
        high  = float(bar["high"])
        low   = float(bar["low"])
        open_ = float(bar["open"])
        close = float(bar["close"])

        bar_range = high - low
        if bar_range <= 0:
            return False

        body = abs(close - open_)
        if body < bar_range * min_body_pct:
            return False

        if direction == "buy"  and close <= open_:
            return False
        if direction == "sell" and close >= open_:
            return False

        return True


# ──────────────────────────────────────────────────────────────────────
# 2. H2 / L2 STRATEGY
# ──────────────────────────────────────────────────────────────────────

@dataclass
class HL2Signal:
    valid:       bool
    direction:   str
    entry:       float
    stop_loss:   float
    take_profit: float
    setup_type:  str          # "H2" | "L2"
    confidence:  float
    confluence:  List[str] = field(default_factory=list)
    reason:      str = ""
    h_count:     int = 0      # 1 = H1/L1, 2 = H2/L2


class HL2Strategy:
    """
    Détecte les patterns H2/L2 d'Al Brooks dans les pullbacks.

    Dans une tendance haussière (close > EMA) :
      H1 = première barre dont le high > high de la barre précédente
           pendant le pullback → souvent un piège pour les "weak bulls"
      H2 = deuxième occurrence, après que H1 ait échoué
           → les longs H1 sont stoppés, les bears piégés liquident
           → entrée aggressive avec SL sous le plus bas du pullback

    Paramètres :
        ema_period   : EMA de tendance (20 pour M1/M5, 50 pour H1)
        lookback     : barres à analyser pour trouver le pullback + H1/H2
        pb_min_bars  : barres de pullback minimum (filtrer les microcorrections)
        pb_max_bars  : barres de pullback maximum (pullback trop long = fin tendance)
        sl_atr_mult  : SL au-delà de l'extrême du pullback (× ATR)
        rr           : Risk/Reward cible
    """

    def __init__(
        self,
        ema_period:  int   = 20,
        lookback:    int   = 20,
        pb_min_bars: int   = 2,
        pb_max_bars: int   = 10,
        sl_atr_mult: float = 1.0,
        rr:          float = 2.0,
    ):
        self.ema_period  = ema_period
        self.lookback    = lookback
        self.pb_min_bars = pb_min_bars
        self.pb_max_bars = pb_max_bars
        self.sl_atr_mult = sl_atr_mult
        self.rr          = rr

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

    def _detect_h2_l2(
        self,
        high: np.ndarray,
        low:  np.ndarray,
        bullish: bool,
    ) -> Tuple[int, int]:
        """
        Cherche H2 (bullish) ou L2 (bearish) dans les `lookback` dernières barres.

        Retourne (h_count, pullback_extreme_idx).
        h_count == 2 signifie que la BARRE COURANTE (dernière du tableau) est
        la barre H2/L2, ou qu'elle est dans un rayon de pb_min_bars barres après H2.

        Machine à états :
          PULLBACK → H1_FOUND → H1_FAILED → H2_FOUND
          On n'entre que sur H2_FOUND ET si H2 est récent (≤ recency barres).

        Contrairement à un simple compteur de "higher highs", cette approche
        s'assure que H1 a bien échoué (au moins une barre baissière après H1)
        avant de compter H2, évitant les faux comptages H4/H6.
        """
        n       = len(high)
        window  = min(self.lookback, n - 1)
        pb_idx  = -1

        if bullish:
            pb_idx = int(np.argmin(low[n - window: n - 1])) + (n - window)
        else:
            pb_idx = int(np.argmax(high[n - window: n - 1])) + (n - window)

        if pb_idx >= n - 2:
            return 0, pb_idx

        pb_length = (n - 2) - pb_idx
        if not (self.pb_min_bars <= pb_length <= self.pb_max_bars):
            return 0, pb_idx

        # ── Machine à états ──────────────────────────────────────────────────
        # États : 0=pullback, 1=H1 trouvé, 2=H1 échoué (barre baissière vue), 3=H2 trouvé
        state    = 0
        h2_idx   = -1

        for i in range(pb_idx + 1, n):
            if bullish:
                is_push    = high[i] > high[i - 1]   # Barre "higher high"
                is_retreat = low[i]  < low[i - 1]    # Barre baissière (H1 échoue)
            else:
                is_push    = low[i]  < low[i - 1]    # Barre "lower low"
                is_retreat = high[i] > high[i - 1]   # Barre haussière (L1 échoue)

            if state == 0:
                if is_push:
                    state = 1      # Premier push : H1 détecté
            elif state == 1:
                if is_retreat:
                    state = 2      # H1 suivi d'une retraite → H1 a échoué
                elif is_push:
                    pass           # H1 continue (multi-barres) : rester en état 1
            elif state == 2:
                if is_push:
                    state = 2      # Continuer d'attendre
                    # Le 2e push après l'échec de H1 = H2
                    if bullish and high[i] > high[i - 1]:
                        h2_idx = i
                        state  = 3
                    elif not bullish and low[i] < low[i - 1]:
                        h2_idx = i
                        state  = 3
            elif state == 3:
                break   # H2 déjà trouvé, inutile de continuer

        if state != 3 or h2_idx < 0:
            return 0, pb_idx

        # ── Fraîcheur : H2 doit être dans les dernières pb_min_bars barres ──
        # Évite d'entrer sur un H2 vieux de 10 barres (déjà exploité par le marché)
        recency = max(self.pb_min_bars, 3)
        if (n - 1) - h2_idx > recency:
            return 0, pb_idx   # H2 trop vieux

        return 2, pb_idx

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> HL2Signal:
        needed = self.lookback + self.ema_period + 5
        if len(df) < needed:
            return HL2Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="HL2", confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed})",
            )

        high  = df["high"].astype(float).values
        low   = df["low"].astype(float).values
        close = df["close"].astype(float)

        atr = calc_atr(df)
        if atr <= 0:
            return HL2Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="HL2", confidence=0, reason="ATR invalide",
            )

        ema       = close.ewm(span=self.ema_period, adjust=False).mean()
        close_val = float(close.iloc[-1])
        ema_val   = float(ema.iloc[-1])
        rsi       = self._rsi(close.values)

        # Tendance : EMA + RSI
        bull_trend = close_val > ema_val and rsi > 45
        bear_trend = close_val < ema_val and rsi < 55

        if not bull_trend and not bear_trend:
            return HL2Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="HL2", confidence=0,
                reason=f"Pas de tendance claire (EMA={'above' if close_val > ema_val else 'below'} RSI={rsi:.1f})",
            )

        bullish   = bull_trend
        h_count, pb_idx = self._detect_h2_l2(high, low, bullish)

        if h_count != 2:
            return HL2Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="HL2", confidence=0,
                reason=f"Pas de {'H2' if bullish else 'L2'} récent détecté",
            )

        direction = "buy" if bullish else "sell"
        entry     = close_val

        # SL : au-delà de l'extrême du pullback + buffer ATR
        if direction == "buy":
            pb_low  = float(low[pb_idx])
            sl      = pb_low - atr * self.sl_atr_mult
            sl_dist = entry - sl
        else:
            pb_high = float(high[pb_idx])
            sl      = pb_high + atr * self.sl_atr_mult
            sl_dist = sl - entry

        if sl_dist <= 0:
            return HL2Signal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="HL2", confidence=0, reason="Géométrie SL invalide",
            )

        tp = (
            entry + sl_dist * self.rr if direction == "buy"
            else entry - sl_dist * self.rr
        )

        confluence = [
            f"{'H2' if direction == 'buy' else 'L2'} confirmé — "
            f"{'H1' if direction == 'buy' else 'L1'} échoué, traders piégés",
            f"Tendance {'haussière' if bullish else 'baissière'} "
            f"(EMA{self.ema_period}={ema_val:.5f} | RSI={rsi:.1f})",
            f"Pullback de {abs(int(np.argmin(low[-self.lookback:]) if bullish else np.argmax(high[-self.lookback:]))+1)} barres",
        ]
        if (direction == "buy" and rsi < 50) or (direction == "sell" and rsi > 50):
            confluence.append(f"RSI en survente/surachat au pullback ({rsi:.1f})")
        confidence = min(0.95, 0.55 + len(confluence) * 0.08)

        setup = "H2" if direction == "buy" else "L2"
        return HL2Signal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup,
            confidence=round(confidence, 3),
            confluence=confluence,
            reason=f"{setup} Brooks | EMA{self.ema_period} | RSI={rsi:.1f}",
            h_count=2,
        )


# ──────────────────────────────────────────────────────────────────────
# 3. ALWAYS-IN / SPIKE MODE
# ──────────────────────────────────────────────────────────────────────

@dataclass
class AlwaysInSignal:
    valid:       bool
    direction:   str
    entry:       float
    stop_loss:   float
    take_profit: float
    setup_type:  str
    confidence:  float
    confluence:  List[str] = field(default_factory=list)
    reason:      str = ""
    spike_bars:  int = 0      # Nombre de barres du spike détecté
    ma_value:    float = 0.0  # Valeur MA20 au moment du signal


class AlwaysInStrategy:
    """
    Mode Always-In d'Al Brooks : entrée agressive sur Spike institutionnel.

    Un Spike est une séquence de N barres consécutives de tendance pure :
    - Chaque barre est une Trend Bar (corps ≥ spike_min_body_pct × range)
    - Peu de chevauchement entre barres successives (institutions seules)
    - Volume en hausse (optionnel)

    Entrée : "at the market" (close de la dernière barre du spike)
    Condition de maintien : prix reste du bon côté de la MA20
    SL : sous/au-dessus du bas/haut du spike + buffer ATR
    TP : ATR × rr (ou trailing stop si activé globalement)

    Paramètres :
        ma_period          : MA de référence (20 par défaut — Brooks standard)
        min_spike_bars     : barres consécutives minimum pour qualifier un spike
        spike_min_body_pct : corps minimum (fraction du range) pour être une Trend Bar
        max_overlap_pct    : chevauchement max entre barres successives
                             (high[i] - low[i+1]) / ATR — 0 = pas de chevauchement
        sl_atr_mult        : SL au-delà de l'extrême du spike
        rr                 : Risk/Reward cible
    """

    def __init__(
        self,
        ma_period:           int   = 20,
        min_spike_bars:      int   = 3,
        spike_min_body_pct:  float = 0.60,
        max_overlap_pct:     float = 0.30,
        sl_atr_mult:         float = 1.0,
        rr:                  float = 2.0,
    ):
        self.ma_period          = ma_period
        self.min_spike_bars     = min_spike_bars
        self.spike_min_body_pct = spike_min_body_pct
        self.max_overlap_pct    = max_overlap_pct
        self.sl_atr_mult        = sl_atr_mult
        self.rr                 = rr

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    def _count_spike_bars(
        self,
        open_: np.ndarray,
        high:  np.ndarray,
        low:   np.ndarray,
        close: np.ndarray,
        atr:   float,
        bullish: bool,
    ) -> int:
        """
        Compte le nombre de barres de spike consécutives se terminant à la
        barre courante (index -1).

        Critères par barre :
          1. Trend Bar dans le bon sens (corps ≥ spike_min_body_pct × range)
          2. Chevauchement avec la barre suivante ≤ max_overlap_pct × ATR
        """
        n     = len(close)
        count = 0

        for i in range(n - 1, max(n - 20, 0) - 1, -1):
            bar_range = high[i] - low[i]
            if bar_range <= 0:
                break

            body = abs(close[i] - open_[i])
            if body < bar_range * self.spike_min_body_pct:
                break

            # Direction de la barre
            if bullish and close[i] <= open_[i]:
                break
            if not bullish and close[i] >= open_[i]:
                break

            # Chevauchement avec la barre précédente (i-1)
            if i > 0 and atr > 0:
                if bullish:
                    overlap = low[i] - high[i - 1]   # Positif = micro-gap haussier
                    # On accepte les micro-gaps (overlap > 0) et une légère superposition
                    if overlap < -atr * self.max_overlap_pct:
                        break
                else:
                    overlap = low[i - 1] - high[i]   # Positif = micro-gap baissier
                    if overlap < -atr * self.max_overlap_pct:
                        break

            count += 1

        return count

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> AlwaysInSignal:
        needed = self.ma_period + self.min_spike_bars + 5
        if len(df) < needed:
            return AlwaysInSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="SPIKE", confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed})",
            )

        open_  = df["open"].astype(float).values
        high   = df["high"].astype(float).values
        low    = df["low"].astype(float).values
        close_ = df["close"].astype(float)

        atr = calc_atr(df)
        if atr <= 0:
            return AlwaysInSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="SPIKE", confidence=0, reason="ATR invalide",
            )

        ma      = close_.rolling(self.ma_period).mean()
        ma_val  = float(ma.iloc[-1])
        close_v = float(close_.iloc[-1])

        # Déterminer la direction du spike potentiel depuis la barre courante
        # On tente bullish puis bearish
        bull_count = self._count_spike_bars(open_, high, low, close_.values, atr, bullish=True)
        bear_count = self._count_spike_bars(open_, high, low, close_.values, atr, bullish=False)

        if bull_count >= self.min_spike_bars and close_v > ma_val:
            direction   = "buy"
            spike_count = bull_count
        elif bear_count >= self.min_spike_bars and close_v < ma_val:
            direction   = "sell"
            spike_count = bear_count
        else:
            best = max(bull_count, bear_count)
            return AlwaysInSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="SPIKE", confidence=0,
                reason=(
                    f"Pas de spike ({max(bull_count, bear_count)}/{self.min_spike_bars} barres)"
                    + (f" | prix du mauvais côté MA{self.ma_period}" if best >= self.min_spike_bars else "")
                ),
            )

        # SL : extrême du spike dans le sens opposé + buffer
        entry = close_v
        if direction == "buy":
            spike_low = float(low[-spike_count:].min())
            sl        = spike_low - atr * self.sl_atr_mult
            sl_dist   = entry - sl
        else:
            spike_high = float(high[-spike_count:].max())
            sl         = spike_high + atr * self.sl_atr_mult
            sl_dist    = sl - entry

        if sl_dist <= 0:
            return AlwaysInSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="SPIKE", confidence=0, reason="Géométrie SL invalide",
            )

        tp = (
            entry + sl_dist * self.rr if direction == "buy"
            else entry - sl_dist * self.rr
        )

        # Confluences
        confluence = [
            f"Spike institutionnel {direction.upper()} — "
            f"{spike_count} Trend Bars consécutives (≥{self.spike_min_body_pct:.0%} corps)",
            f"Prix {'au-dessus' if direction == 'buy' else 'en-dessous'} de la MA{self.ma_period}"
            f" ({ma_val:.5f}) — Always-In actif",
        ]
        # Volume spike (optionnel)
        if "volume" in df.columns:
            vol     = df["volume"].astype(float)
            avg_vol = float(vol.rolling(20).mean().iloc[-1])
            cur_vol = float(vol.iloc[-1])
            if avg_vol > 0 and cur_vol > avg_vol * 1.5:
                confluence.append(f"Volume spike × {cur_vol / avg_vol:.1f} — institutionnel confirmé")

        # Confiance proportionnelle au nombre de barres du spike
        confidence = min(0.95, 0.55 + (spike_count - self.min_spike_bars) * 0.08)

        return AlwaysInSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=f"SPIKE_{'BULL' if direction == 'buy' else 'BEAR'}",
            confidence=round(confidence, 3),
            confluence=confluence,
            reason=(
                f"Always-In Spike {direction.upper()} | "
                f"{spike_count} barres | MA{self.ma_period}={ma_val:.5f}"
            ),
            spike_bars=spike_count,
            ma_value=round(ma_val, 5),
        )
