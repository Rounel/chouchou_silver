"""
hft_strategy.py
Stratégie HFT Micro-Scalping pour TRADO.

Trois modes :
  - momentum_ignition : détecte les micro-impulsions institutionnelles (volume + corps
    directionnels, Heikin-Ashi) et entre dans la direction, exit rapide dès épuisement.
  - market_making     : capture du spread bid-ask implicite en phase de basse volatilité.
  - statarb           : arbitrage statistique court terme via Z-Score sur closes récents.

Filtres anti-bruit :
  - Heikin-Ashi (réduction des faux signaux sur M1)
  - RSI 50 Gate directionnel (principe Strauss)
  - Volume spike confirmation (flux institutionnel)

Kill switches automatiques :
  - Drawdown journalier > HFT_KILL_DAILY_DD_PCT
  - N pertes consécutives > HFT_KILL_CONSEC_LOSSES

Vectorisation NumPy pour la vitesse maximale.
"""

import numpy as np
import pandas as pd
import logging
from dataclasses import dataclass, field
from typing import List, Optional

import config

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# Dataclass de signal HFT
# ──────────────────────────────────────────────────────────

@dataclass
class HFTSignal:
    valid:        bool
    direction:    str          # "buy" | "sell" | ""
    entry:        float
    stop_loss:    float
    take_profit:  float
    confidence:   float
    confluence:   List[str]
    setup_type:   str
    reason:       str
    slippage_est: float = 0.0  # Coût de slippage estimé (en unités de prix)
    spread_pct:   float = 0.0  # Spread courant estimé (%)


# ──────────────────────────────────────────────────────────
# Stratégie principale
# ──────────────────────────────────────────────────────────

class HFTStrategy:
    """
    Moteur HFT micro-scalping — trois modes, filtres anti-bruit, kill switches.

    Compatible avec strategy_engine._dispatch / _normalize :
    generate_signal(df, pair) → HFTSignal  (même interface que StalkingStrategy).
    """

    def __init__(
        self,
        mode:               str   = "momentum_ignition",
        max_spread_pct:     float = 0.0004,
        target_spread:      float = 0.0001,
        ha_filter:          bool  = True,
        rsi50_gate:         bool  = True,
        slippage_factor:    float = 0.5,
        kill_daily_dd_pct:  float = 1.0,
        kill_consec_losses: int   = 5,
        volume_confirm:     bool  = True,
        volume_mult:        float = 1.3,
        rsi_period:         int   = 8,
        atr_sl_mult:        float = 0.2,
        atr_tp_mult:        float = 0.3,
        min_body_pct:         float = 0.55,
        ha_no_shadow_filter:  bool  = False,
        kama_enabled:         bool  = False,
        kama_period:          int   = 10,
    ):
        self.mode                 = mode
        self.max_spread_pct       = max_spread_pct
        self.target_spread        = target_spread
        self.ha_filter            = ha_filter
        self.rsi50_gate           = rsi50_gate
        self.slippage_factor      = slippage_factor
        self.kill_daily_dd_pct    = kill_daily_dd_pct
        self.kill_consec_losses   = kill_consec_losses
        self.volume_confirm       = volume_confirm
        self.volume_mult          = volume_mult
        self.rsi_period           = rsi_period
        self.atr_sl_mult          = atr_sl_mult
        self.atr_tp_mult          = atr_tp_mult
        self.min_body_pct         = min_body_pct
        self.ha_no_shadow_filter  = ha_no_shadow_filter
        self.kama_enabled         = kama_enabled
        self.kama_period          = kama_period

        # ── État interne kill switches ──
        self._daily_loss_pct:  float = 0.0
        self._consec_losses:   int   = 0
        self._kill_triggered:  bool  = False

    # ──────────────────────────────────────────
    # API PRINCIPALE
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str, h1_bias: str = "") -> HFTSignal:
        """Analyse le DataFrame OHLCV et retourne un HFTSignal."""

        def _no(reason: str) -> HFTSignal:
            return HFTSignal(
                valid=False, direction="", entry=0.0, stop_loss=0.0, take_profit=0.0,
                confidence=0.0, confluence=[], setup_type=self.mode, reason=reason,
            )

        min_bars = max(30, self.rsi_period + 5)
        if len(df) < min_bars:
            return _no(f"Données insuffisantes ({len(df)} < {min_bars})")

        # ── Kill switches ──
        if self._kill_triggered:
            return _no("Kill switch actif — HFT suspendu (drawdown ou pertes consécutives)")

        # ── Extraction NumPy (vectorisation) ──
        close  = df["close"].values.astype(np.float64)
        high   = df["high"].values.astype(np.float64)
        low    = df["low"].values.astype(np.float64)
        open_  = df["open"].values.astype(np.float64)
        volume = (
            df["volume"].values.astype(np.float64)
            if "volume" in df.columns else None
        )

        atr = self._atr_vec(high, low, close)
        if atr == 0.0:
            return _no("ATR nul — données invalides")

        # ── Spread implicite estimé (proxy OHLCV) ──
        # Proxy : 10% du range moyen des 5 dernières barres divisé par le close
        spread_est = float(np.mean(high[-5:] - low[-5:])) / close[-1] * 0.10
        if spread_est > self.max_spread_pct:
            return _no(
                f"Spread estimé {spread_est:.5f} > max {self.max_spread_pct:.5f} "
                f"— coût excessif pour HFT"
            )

        # ── Filtre spread dynamique (optionnel) ──
        if getattr(config, "HFT_SPREAD_DYNAMIC_FILTER", False):
            spread_window = getattr(config, "HFT_SPREAD_FILTER_WINDOW", 20)
            if len(high) >= spread_window:
                ranges = high[-spread_window:] - low[-spread_window:]
                avg_range = float(np.mean(ranges))
                cur_range = float(high[-1] - low[-1])
                if avg_range > 0 and cur_range > avg_range * 1.5:
                    return _no(
                        f"Spread dynamique élargi ({cur_range:.5f} > {avg_range * 1.5:.5f}) "
                        f"— liquidité faible, HFT annulé"
                    )

        # ── Routing selon le mode ──
        if self.mode == "momentum_ignition":
            return self._momentum_ignition(
                open_, high, low, close, volume, atr, spread_est, pair, h1_bias
            )
        if self.mode == "market_making":
            return self._market_making(close, high, low, atr, spread_est, pair)
        if self.mode == "statarb":
            return self._statarb(close, atr, spread_est, pair)

        return _no(f"Mode HFT inconnu : {self.mode}")

    # ──────────────────────────────────────────
    # MODE 1 : MOMENTUM IGNITION
    # Détecte une micro-impulsion institutionnelle et entre dans sa direction.
    # ──────────────────────────────────────────

    def _momentum_ignition(
        self,
        open_: np.ndarray, high: np.ndarray, low: np.ndarray,
        close: np.ndarray, volume: Optional[np.ndarray],
        atr: float, spread_est: float, pair: str, h1_bias: str = "",
    ) -> HFTSignal:

        def _no(reason: str) -> HFTSignal:
            return HFTSignal(
                valid=False, direction="", entry=0.0, stop_loss=0.0, take_profit=0.0,
                confidence=0.0, confluence=[], setup_type="momentum_ignition", reason=reason,
            )

        confluence: List[str] = []

        # ── 1. Heikin-Ashi — filtre bruit M1 ──
        ha_close, ha_open, ha_high, ha_low = self._ha_vec(open_, high, low, close)

        if self.ha_filter:
            ha_bull  = ha_close[-1] > ha_open[-1]
            ha_bull1 = ha_close[-2] > ha_open[-2]
            ha_bull2 = ha_close[-3] > ha_open[-3]
            votes = int(ha_bull) + int(ha_bull1) + int(ha_bull2)

            if votes == 3:
                ha_dir = "buy"
                confluence.append("HA 3/3 haussier")
            elif votes == 0:
                ha_dir = "sell"
                confluence.append("HA 3/3 baissier")
            else:
                return _no(f"HA mixte ({votes}/3) — direction ambiguë")
        else:
            ha_dir = "buy" if close[-1] > close[-2] else "sell"

        # ── 1b. Filtre biais H1 (Stalking MTF) ──
        # Rejette l'entrée si le biais institutionnel H1 contredit la direction HA.
        if h1_bias and h1_bias != "neutral":
            expected = "buy" if h1_bias == "bullish" else "sell"
            if ha_dir != expected:
                return _no(
                    f"Biais H1 {h1_bias} incompatible avec HA ({ha_dir}) "
                    f"— alignement MTF requis"
                )
            confluence.append(f"Biais H1 {h1_bias} ✓")

        # ── 1c. No-Shadow HA (pression directionnelle "pure") ──
        # Pour un BUY : pas de mèche basse sur la barre HA courante.
        # Pour un SELL : pas de mèche haute.
        if self.ha_no_shadow_filter:
            tol = atr * 0.05   # tolérance : 5% de l'ATR
            if ha_dir == "buy":
                lower_shadow = float(ha_open[-1] - ha_low[-1])
                if lower_shadow > tol:
                    return _no(
                        f"HA No-Shadow BUY rejeté : mèche basse {lower_shadow:.5f} "
                        f"> tolérance {tol:.5f} — pression imparfaite"
                    )
                confluence.append("HA No-Shadow BUY (pression pure)")
            else:
                upper_shadow = float(ha_high[-1] - ha_open[-1])
                if upper_shadow > tol:
                    return _no(
                        f"HA No-Shadow SELL rejeté : mèche haute {upper_shadow:.5f} "
                        f"> tolérance {tol:.5f} — pression imparfaite"
                    )
                confluence.append("HA No-Shadow SELL (pression pure)")

        # ── 2. RSI 50 Gate ──
        rsi = self._rsi_vec(close, self.rsi_period)
        if self.rsi50_gate:
            if ha_dir == "buy" and rsi < 50.0:
                return _no(f"RSI50 gate : BUY bloqué (RSI={rsi:.1f} < 50)")
            if ha_dir == "sell" and rsi > 50.0:
                return _no(f"RSI50 gate : SELL bloqué (RSI={rsi:.1f} > 50)")
            confluence.append(f"RSI={rsi:.1f}")

        # ── 3. Corps de la barre d'entrée (Momentum Bar) ──
        bar_range = high[-1] - low[-1]
        body      = abs(close[-1] - open_[-1])
        body_pct  = body / bar_range if bar_range > 0 else 0.0

        if body_pct < self.min_body_pct:
            return _no(
                f"Corps barre {body_pct:.0%} < {self.min_body_pct:.0%} "
                f"— barre non directionnelle"
            )

        bar_bull = close[-1] > open_[-1]
        if (ha_dir == "buy" and not bar_bull) or (ha_dir == "sell" and bar_bull):
            return _no(f"Corps barre opposé à la direction HA ({ha_dir})")

        confluence.append(f"Corps fort {body_pct:.0%}")

        # ── 4. Volume spike — flux institutionnel ──
        if self.volume_confirm and volume is not None and len(volume) >= 20:
            vol_ma = float(np.mean(volume[-20:]))
            if vol_ma > 0:
                vol_ratio = volume[-1] / vol_ma
                if vol_ratio >= self.volume_mult:
                    confluence.append(f"Vol spike {vol_ratio:.1f}x")
                else:
                    return _no(
                        f"Volume {vol_ratio:.2f}x < {self.volume_mult}x "
                        f"— pas de flux institutionnel"
                    )

        # ── 5. Vitesse de prix (price velocity micro) ──
        # Si KAMA activé : lisse les closes M1 avant le calcul de vélocité
        # (le KAMA s'aplatit en range → filtre les oscillations non directionnelles).
        if self.kama_enabled and len(close) >= self.kama_period + 4:
            velocity_series = self._kama_vec(close, self.kama_period)
        else:
            velocity_series = close

        if len(velocity_series) >= 4:
            velocity = (velocity_series[-1] - velocity_series[-4]) / velocity_series[-4] * 100.0
        else:
            velocity = 0.0

        if ha_dir == "buy" and velocity <= 0.0:
            return _no(f"Vitesse prix négative sur BUY ({velocity:+.3f}%) — signal avorté")
        if ha_dir == "sell" and velocity >= 0.0:
            return _no(f"Vitesse prix positive sur SELL ({velocity:+.3f}%) — signal avorté")

        confluence.append(f"Vitesse {velocity:+.3f}%")

        # ── 6. Slippage modeling ──
        slippage_est = close[-1] * spread_est * self.slippage_factor
        min_tp_dist  = slippage_est * 2.0  # aller-retour minimum rentable

        # ── 7. SL / TP micro ──
        entry   = float(close[-1])
        sl_dist = max(atr * self.atr_sl_mult, slippage_est * 1.5)
        tp_dist = max(atr * self.atr_tp_mult, min_tp_dist * 1.2)

        if tp_dist <= min_tp_dist:
            return _no(
                f"TP ({tp_dist:.5f}) insuffisant vs slippage ({slippage_est:.5f})"
            )

        if ha_dir == "buy":
            sl = entry - sl_dist
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist
            tp = entry - tp_dist

        rr = tp_dist / sl_dist if sl_dist > 0 else 0.0

        if rr < 1.2:
            return _no(f"RR={rr:.2f} < 1.2 — micro-scalping HFT non rentable")

        # ── 8. Confiance ──
        base       = 0.45
        n_factors  = len(confluence)
        rsi_bonus  = 0.05 if abs(rsi - 50) > 15 else 0.0
        spread_pen = (spread_est / self.max_spread_pct) * 0.05
        confidence = round(
            min(0.88, max(0.30, base + n_factors * 0.06 + rsi_bonus - spread_pen)), 3
        )

        logger.debug(
            f"[HFT] {pair} momentum_ignition | {ha_dir} | "
            f"conf={confidence:.2f} RR={rr:.2f} slip={slippage_est:.5f}"
        )

        return HFTSignal(
            valid=True,
            direction=ha_dir,
            entry=entry,
            stop_loss=sl,
            take_profit=tp,
            confidence=confidence,
            confluence=confluence,
            setup_type="momentum_ignition",
            reason="",
            slippage_est=slippage_est,
            spread_pct=spread_est,
        )

    # ──────────────────────────────────────────
    # MODE 2 : MARKET MAKING (simulé sur barres)
    # Capture du spread en phase de basse volatilité.
    # ──────────────────────────────────────────

    def _market_making(
        self,
        close: np.ndarray, high: np.ndarray, low: np.ndarray,
        atr: float, spread_est: float, pair: str,
    ) -> HFTSignal:

        def _no(reason: str) -> HFTSignal:
            return HFTSignal(
                valid=False, direction="", entry=0.0, stop_loss=0.0, take_profit=0.0,
                confidence=0.0, confluence=[], setup_type="market_making", reason=reason,
            )

        confluence: List[str] = []

        # Le market making est rentable uniquement en basse volatilité
        recent_range = float(np.mean(high[-10:] - low[-10:]))
        atr_ratio    = recent_range / (atr + 1e-10)

        if atr_ratio > 0.55:
            return _no(
                f"Volatilité trop haute pour market making "
                f"(range={atr_ratio:.2f}×ATR > 0.55×)"
            )

        # Profit après coûts
        half_spread  = close[-1] * spread_est / 2.0
        slippage_est = close[-1] * spread_est * self.slippage_factor
        net_profit   = half_spread - slippage_est

        if net_profit <= 0:
            return _no(
                f"Profit net négatif après slippage "
                f"({half_spread:.6f} - {slippage_est:.6f} = {net_profit:.6f})"
            )

        # Direction : vers le centre du range récent (mean reversion micro)
        upper     = float(np.max(high[-20:]))
        lower     = float(np.min(low[-20:]))
        mid_range = (upper + lower) / 2.0

        dev_pct = (close[-1] - mid_range) / (mid_range + 1e-10)

        if dev_pct > 0.0005:    # prix >0.05% au-dessus du milieu
            direction = "sell"
            confluence.append(f"Prix {dev_pct*100:+.3f}% au-dessus du mid-range")
        elif dev_pct < -0.0005: # prix >0.05% en dessous du milieu
            direction = "buy"
            confluence.append(f"Prix {dev_pct*100:+.3f}% en dessous du mid-range")
        else:
            return _no("Prix au centre du range — pas d'avantage market making")

        confluence.append(f"Spread net {net_profit:.6f}")
        confluence.append(f"Volatilité {atr_ratio:.2f}×ATR (faible)")

        entry   = float(close[-1])
        sl_dist = atr * self.atr_sl_mult
        tp_dist = max(net_profit * 3.0, atr * self.atr_tp_mult * 0.6)

        if direction == "buy":
            sl = entry - sl_dist
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist
            tp = entry - tp_dist

        # Confiance inversement proportionnelle à la volatilité
        confidence = round(min(0.78, max(0.30, 0.50 + 0.20 * (0.55 - atr_ratio))), 3)

        logger.debug(
            f"[HFT] {pair} market_making | {direction} | "
            f"conf={confidence:.2f} net={net_profit:.6f}"
        )

        return HFTSignal(
            valid=True,
            direction=direction,
            entry=entry,
            stop_loss=sl,
            take_profit=tp,
            confidence=confidence,
            confluence=confluence,
            setup_type="market_making",
            reason="",
            slippage_est=slippage_est,
            spread_pct=spread_est,
        )

    # ──────────────────────────────────────────
    # MODE 3 : STATARB (Z-Score court terme)
    # Arbitrage statistique : retour à la moyenne sur anomalie de prix.
    # ──────────────────────────────────────────

    def _statarb(
        self,
        close: np.ndarray, atr: float, spread_est: float, pair: str,
    ) -> HFTSignal:

        def _no(reason: str) -> HFTSignal:
            return HFTSignal(
                valid=False, direction="", entry=0.0, stop_loss=0.0, take_profit=0.0,
                confidence=0.0, confluence=[], setup_type="statarb", reason=reason,
            )

        window = getattr(config, "HFT_STATARB_WINDOW", 10)   # était 20 hardcodé
        if len(close) < window + 3:
            return _no(f"Données insuffisantes pour StatArb ({len(close)} < {window+3})")

        prices = close[-(window + 1):-1]
        mean_p = float(np.mean(prices))
        std_p  = float(np.std(prices))

        if std_p < 1e-10:
            return _no("Écart-type nul — marché figé")

        z_score = (close[-1] - mean_p) / std_p

        z_entry = 1.8    # Seuil d'entrée (anomalie significative)
        confluence: List[str] = []

        if z_score > z_entry:
            direction = "sell"   # Surachat micro → retour vers la moyenne
            confluence.append(f"Z-Score +{z_score:.2f} (surachat court terme)")
        elif z_score < -z_entry:
            direction = "buy"    # Survente micro → retour vers la moyenne
            confluence.append(f"Z-Score {z_score:.2f} (survente court terme)")
        else:
            return _no(f"Z-Score {z_score:+.2f} — pas d'anomalie statistique (seuil ±{z_entry})")

        entry    = float(close[-1])
        tp       = mean_p               # Cible = retour à la moyenne
        tp_dist  = abs(tp - entry)
        sl_dist  = atr * self.atr_sl_mult * 1.5  # SL légèrement plus large

        slippage_est = entry * spread_est * self.slippage_factor

        if tp_dist < slippage_est * 2.5:
            return _no(
                f"TP trop proche pour couvrir slippage "
                f"({tp_dist:.5f} < {slippage_est*2.5:.5f})"
            )

        if direction == "buy":
            sl = entry - sl_dist
        else:
            sl = entry + sl_dist

        rr = tp_dist / sl_dist if sl_dist > 0 else 0.0
        confluence.append(f"Cible retour moyenne {mean_p:.5f}")
        confluence.append(f"Std={std_p:.5f} | RR={rr:.2f}")

        # Confiance croissante avec l'anomalie Z-Score
        z_excess   = abs(z_score) - z_entry
        confidence = round(min(0.82, max(0.30, 0.45 + z_excess * 0.07)), 3)

        logger.debug(
            f"[HFT] {pair} statarb | {direction} | "
            f"z={z_score:+.2f} conf={confidence:.2f} RR={rr:.2f}"
        )

        return HFTSignal(
            valid=True,
            direction=direction,
            entry=entry,
            stop_loss=sl,
            take_profit=tp,
            confidence=confidence,
            confluence=confluence,
            setup_type="statarb",
            reason="",
            slippage_est=slippage_est,
            spread_pct=spread_est,
        )

    # ──────────────────────────────────────────
    # UTILITAIRES VECTORISÉS NumPy
    # ──────────────────────────────────────────

    @staticmethod
    def _ha_vec(
        open_: np.ndarray, high: np.ndarray,
        low: np.ndarray, close: np.ndarray,
    ):
        """Calcule les bougies Heikin-Ashi — pur NumPy, pas de boucle Python."""
        ha_close          = (open_ + high + low + close) / 4.0
        ha_open           = np.empty_like(open_)
        ha_open[0]        = (open_[0] + close[0]) / 2.0
        # Calcul itératif inévitable (chaque ha_open[i] dépend du précédent)
        for i in range(1, len(open_)):
            ha_open[i] = (ha_open[i - 1] + ha_close[i - 1]) / 2.0
        ha_high = np.maximum(high, np.maximum(ha_open, ha_close))
        ha_low  = np.minimum(low,  np.minimum(ha_open, ha_close))
        return ha_close, ha_open, ha_high, ha_low

    @staticmethod
    def _kama_vec(close: np.ndarray, period: int = 10, fast: int = 2, slow: int = 30) -> np.ndarray:
        """
        Kaufman Adaptive Moving Average (vectorisé NumPy).

        Le KAMA s'incline uniquement quand le rendement directionnel (efficiency ratio)
        est élevé par rapport à la volatilité totale — il s'aplatit en range.
        Utile pour filtrer le bruit M1 avant le calcul de vélocité.

        fast  : période rapide (SC élevé = réactif)
        slow  : période lente  (SC faible = filtrant)
        """
        n = len(close)
        kama = close.copy()
        sc_fast = 2.0 / (fast + 1)
        sc_slow = 2.0 / (slow + 1)
        for i in range(period, n):
            direction  = abs(close[i] - close[i - period])
            volatility = np.sum(np.abs(np.diff(close[i - period:i + 1])))
            er  = direction / volatility if volatility > 1e-12 else 0.0
            sc  = (er * (sc_fast - sc_slow) + sc_slow) ** 2
            kama[i] = kama[i - 1] + sc * (close[i] - kama[i - 1])
        return kama

    @staticmethod
    def _rsi_vec(close: np.ndarray, period: int) -> float:
        """RSI pur NumPy (plus rapide que pandas.ewm sur fenêtre courte)."""
        if len(close) < period + 2:
            return 50.0
        deltas    = np.diff(close[-(period + 2):])
        gains     = np.where(deltas > 0.0, deltas, 0.0)
        losses    = np.where(deltas < 0.0, -deltas, 0.0)
        avg_gain  = np.mean(gains)
        avg_loss  = np.mean(losses)
        if avg_loss < 1e-14:
            return 100.0
        rs = avg_gain / avg_loss
        return float(100.0 - 100.0 / (1.0 + rs))

    @staticmethod
    def _atr_vec(
        high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14
    ) -> float:
        """ATR pur NumPy."""
        if len(close) < period + 1:
            return float(np.mean(high[-5:] - low[-5:])) if len(high) >= 5 else 0.0
        tr = np.maximum(
            high[1:] - low[1:],
            np.maximum(
                np.abs(high[1:] - close[:-1]),
                np.abs(low[1:]  - close[:-1]),
            ),
        )
        return float(np.mean(tr[-period:]))

    # ──────────────────────────────────────────
    # KILL SWITCHES
    # ──────────────────────────────────────────

    def update_kill_switch(self, trade_result_pct: float) -> bool:
        """
        Met à jour les kill switches après chaque trade.
        trade_result_pct : PnL en % du capital (positif = gain).
        Retourne True si un kill switch vient d'être déclenché.
        """
        if trade_result_pct < 0:
            self._daily_loss_pct += abs(trade_result_pct)
            self._consec_losses  += 1
        else:
            self._consec_losses = 0

        triggered_now = False

        if (
            not self._kill_triggered
            and self._daily_loss_pct >= self.kill_daily_dd_pct
        ):
            self._kill_triggered = True
            triggered_now = True
            logger.warning(
                f"[HFT] Kill switch DD journalier : "
                f"{self._daily_loss_pct:.2f}% >= {self.kill_daily_dd_pct:.2f}%"
            )

        if (
            not self._kill_triggered
            and self._consec_losses >= self.kill_consec_losses
        ):
            self._kill_triggered = True
            triggered_now = True
            logger.warning(
                f"[HFT] Kill switch pertes consécutives : "
                f"{self._consec_losses} >= {self.kill_consec_losses}"
            )

        return triggered_now

    def reset_kill_switch(self):
        """Réinitialise tous les kill switches (commande manuelle /hft reset)."""
        self._kill_triggered = False
        self._daily_loss_pct = 0.0
        self._consec_losses  = 0
        logger.info("[HFT] Kill switches réinitialisés manuellement.")

    def reset_daily(self):
        """Reset journalier automatique — appelé par bot.py à minuit UTC."""
        old_kill = self._kill_triggered
        self._daily_loss_pct = 0.0
        # Ne réinitialise le kill que si déclenché par DD (pas par pertes consécutives)
        if self._kill_triggered and self._consec_losses < self.kill_consec_losses:
            self._kill_triggered = False
            logger.info("[HFT] Kill switch DD journalier réinitialisé (nouveau jour).")
        elif old_kill and not self._kill_triggered:
            logger.info("[HFT] Reset journalier HFT effectué.")

    @property
    def kill_status(self) -> dict:
        """Retourne l'état des kill switches pour affichage Discord."""
        return {
            "triggered":       self._kill_triggered,
            "daily_loss_pct":  self._daily_loss_pct,
            "consec_losses":   self._consec_losses,
            "dd_limit":        self.kill_daily_dd_pct,
            "losses_limit":    self.kill_consec_losses,
        }
