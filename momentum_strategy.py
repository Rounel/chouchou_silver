"""
momentum_strategy.py
Stratégie Momentum / Suivi de Tendance (Trend Following)
- Croisement SMA ou ALMA (Arnaud Legoux Moving Average) court / long
- Confirmation MACD et histogramme
- Confirmation RSI momentum
- SL/TP basé sur ATR

ALMA (Arnaud Legoux Moving Average) :
  Moyenne pondérée gaussienne centrée sur le dernier prix — moins de lag
  que la SMA, moins réactive au bruit que l'EMA standard.
  Paramètres : offset (0-1, biais vers récent) et sigma (largeur gaussienne).
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


def _calc_adx(df: pd.DataFrame, period: int = 14) -> float:
    """ADX(period) — force de la tendance. >25 = tendance établie."""
    if len(df) < period * 2:
        return 0.0
    h = df["high"].values
    l = df["low"].values
    c = df["close"].values
    n = len(h)
    atr_vals, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        atr_vals.append(max(h[i] - l[i], abs(h[i] - c[i-1]), abs(l[i] - c[i-1])))
        up   = h[i] - h[i-1]
        down = l[i-1] - l[i]
        plus_dm.append(up   if up > down and up > 0   else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
    atr_s    = pd.Series(atr_vals).ewm(alpha=1/period, adjust=False).mean()
    plus_di  = 100 * pd.Series(plus_dm).ewm(alpha=1/period, adjust=False).mean() / (atr_s + 1e-10)
    minus_di = 100 * pd.Series(minus_dm).ewm(alpha=1/period, adjust=False).mean() / (atr_s + 1e-10)
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)
    adx = float(dx.ewm(alpha=1/period, adjust=False).mean().iloc[-1])
    return adx if not np.isnan(adx) else 0.0


@dataclass
class MomentumSignal:
    valid: bool
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    reason: str = ""


# ──────────────────────────────────────────────────────────────
# ALMA — Arnaud Legoux Moving Average
# ──────────────────────────────────────────────────────────────

def alma(series: pd.Series, window: int = 50, offset: float = 0.85, sigma: float = 6.0) -> pd.Series:
    """
    Calcule l'ALMA sur une Series pandas.

    Paramètres :
        window : longueur de la fenêtre (barres)
        offset : position du centre gaussien [0=début, 1=fin de fenêtre]
                 0.85 = biais vers le prix récent (recommandé)
        sigma  : largeur de la distribution — plus grand → plus lisse (moins réactif)
                 6 = compromis lag/bruit optimal

    Complexité : O(n × window) — acceptable jusqu'à window=200.
    """
    m = offset * (window - 1)
    s = window / sigma
    k = np.arange(window)
    weights = np.exp(-((k - m) ** 2) / (2 * s ** 2))
    weights /= weights.sum()

    result = series.rolling(window).apply(lambda x: float(np.dot(x, weights)), raw=True)
    return result


# ──────────────────────────────────────────────────────────────
# HMA — Hull Moving Average (Strauss : moins de lag que SMA/EMA)
# ──────────────────────────────────────────────────────────────

def hma(series: pd.Series, window: int) -> pd.Series:
    """
    Hull Moving Average : réduit le lag tout en conservant la douceur.

    Formule : WMA( 2×WMA(n/2) − WMA(n), √n )

    Par rapport à l'EMA / SMA :
      - Réagit plus vite aux retournements (utile en scalping)
      - Moins de bruit que l'EMA sur données M1/M5
    """
    half  = max(2, window // 2)
    sqrtn = max(2, int(np.sqrt(window)))

    def _wma(s: pd.Series, n: int) -> pd.Series:
        w = np.arange(1, n + 1, dtype=float)
        return s.rolling(n).apply(lambda x: float(np.dot(x, w) / w.sum()), raw=True)

    wma_half = _wma(series, half)
    wma_full = _wma(series, window)
    raw      = 2.0 * wma_half - wma_full
    return _wma(raw, sqrtn)


class MomentumStrategy:
    """
    Trend Following basé sur croisement SMA / ALMA / HMA + confirmation MACD + RSI.

    use_alma=True  → ALMA (gaussienne pondérée, lag réduit)
    use_hma=True   → HMA (Hull, lag minimal, scalping)
    use_alma=False et use_hma=False → SMA classique (Golden/Death Cross)

    Si use_hma=True, il prend priorité sur use_alma.

    Entrée sur croisement ou tendance établie avec momentum confirmé.
    SL = 2 ATR, TP = SL × rr.
    """

    def __init__(
        self,
        short_window: int   = 50,
        long_window:  int   = 200,
        rr:           float = 2.5,
        use_alma:     bool  = True,
        alma_offset:  float = 0.85,
        alma_sigma:   float = 6.0,
        use_hma:      bool  = False,   # HMA activé → priorité sur ALMA
    ):
        self.short_window = short_window
        self.long_window  = long_window
        self.rr           = rr
        self.use_alma     = use_alma
        self.alma_offset  = alma_offset
        self.alma_sigma   = alma_sigma
        self.use_hma      = use_hma

    # ──────────────────────────────────────────
    # CALCULS INTERNES
    # ──────────────────────────────────────────

    def _ma(self, series: pd.Series, window: int) -> pd.Series:
        """HMA > ALMA > SMA selon la configuration."""
        if self.use_hma:
            return hma(series, window=window)
        if self.use_alma:
            return alma(series, window=window, offset=self.alma_offset, sigma=self.alma_sigma)
        return series.rolling(window).mean()

    @staticmethod
    def _macd(closes: np.ndarray, fast=12, slow=26, signal=9):
        s = pd.Series(closes)
        ema_fast   = s.ewm(span=fast,   adjust=False).mean()
        ema_slow   = s.ewm(span=slow,   adjust=False).mean()
        macd_line  = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram  = macd_line - signal_line
        return macd_line.values, signal_line.values, histogram.values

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

    def generate_signal(self, df: pd.DataFrame, pair: str) -> MomentumSignal:
        needed = self.long_window + 30
        if len(df) < needed:
            return MomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed} barres)",
            )

        closes  = df['close'].values
        close_s = pd.Series(closes)

        # ─── Moyennes mobiles (HMA > ALMA > SMA) ───
        ma_tag = "HMA" if self.use_hma else ("ALMA" if self.use_alma else "SMA")
        ma_s_series = self._ma(close_s, self.short_window)
        ma_l_series = self._ma(close_s, self.long_window)

        sma_s = ma_s_series.values
        sma_l = ma_l_series.values

        s_now, s_prev = sma_s[-1], sma_s[-2]
        l_now, l_prev = sma_l[-1], sma_l[-2]

        if np.isnan(s_now) or np.isnan(l_now):
            return MomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"{ma_tag} non calculée (données insuffisantes)",
            )

        # ─── MACD ───
        macd_line, sig_line, histo = self._macd(closes)
        macd_now, sig_now = macd_line[-1], sig_line[-1]
        hist_now, hist_prev = histo[-1], histo[-2]

        # ─── RSI ───
        rsi = self._rsi(closes)

        # ─── ATR ───
        atr = calc_atr(df)

        # ─── Gate ADX (filtrer les ranges déguisés en tendance) ───
        if getattr(config, "MOMENTUM_ADX_ENABLED", False):
            adx_period = getattr(config, "MOMENTUM_ADX_PERIOD", 14)
            adx_thr    = getattr(config, "MOMENTUM_ADX_THRESHOLD", 25.0)
            adx_val    = _calc_adx(df, period=adx_period)
            if adx_val < adx_thr:
                return MomentumSignal(
                    valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                    setup_type="", confluence=[], confidence=0,
                    reason=f"ADX({adx_period})={adx_val:.1f} < {adx_thr} — pas de tendance établie",
                )

        # ─── Détection du signal ───
        crossover_up = s_now > l_now and s_prev <= l_prev
        crossover_dn = s_now < l_now and s_prev >= l_prev

        # Tendance établie avec séparation significative (0.1%)
        gap_pct       = abs(s_now - l_now) / (l_now + 1e-10)
        trend_up      = s_now > l_now and gap_pct > 0.001
        trend_dn      = s_now < l_now and gap_pct > 0.001

        confluence = []
        direction  = None

        # ── Achat ──
        if crossover_up:
            direction = "buy"
            confluence.append(
                f"Croisement haussier {ma_tag}{self.short_window} > {ma_tag}{self.long_window}"
            )
        elif trend_up and hist_now > 0 and rsi > 50:
            direction = "buy"
            confluence.append(
                f"Tendance haussière {ma_tag}{self.short_window}/{self.long_window} "
                f"(+{gap_pct*100:.2f}%)"
            )

        # ── Vente ──
        elif crossover_dn:
            direction = "sell"
            confluence.append(
                f"Croisement baissier {ma_tag}{self.short_window} < {ma_tag}{self.long_window}"
            )
        elif trend_dn and hist_now < 0 and rsi < 50:
            direction = "sell"
            confluence.append(
                f"Tendance baissière {ma_tag}{self.short_window}/{self.long_window} "
                f"(-{gap_pct*100:.2f}%)"
            )

        if direction is None:
            return MomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=(
                    f"Pas de croisement / tendance confirmée "
                    f"(SMA{self.short_window}={s_now:.5f} SMA{self.long_window}={l_now:.5f} "
                    f"RSI={rsi:.1f})"
                ),
            )

        # ─── Gate RSI max pour BUY (éviter surachat sur signal momentum haussier) ───
        rsi_max_buy = getattr(config, "MOMENTUM_RSI_MAX_BUY", 65.0)
        if direction == "buy" and rsi > rsi_max_buy:
            return MomentumSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0,
                reason=f"RSI={rsi:.1f} > {rsi_max_buy} — surachat, pas d'entrée momentum BUY",
            )

        # ─── Confluences supplémentaires ───
        if direction == "buy":
            if macd_now > sig_now:
                confluence.append(f"MACD au-dessus de sa ligne signal ({macd_now:.5f})")
            if hist_now > 0 and hist_now > hist_prev:
                confluence.append("Histogramme MACD croissant")
            if 45 < rsi < rsi_max_buy:
                confluence.append(f"RSI en zone momentum haussier ({rsi:.1f})")
        else:
            if macd_now < sig_now:
                confluence.append(f"MACD sous sa ligne signal ({macd_now:.5f})")
            if hist_now < 0 and hist_now < hist_prev:
                confluence.append("Histogramme MACD décroissant")
            if 28 < rsi < 55:
                confluence.append(f"RSI en zone momentum baissier ({rsi:.1f})")

        # ─── SL / TP ───
        entry = float(closes[-1])
        sl_dist = atr * 2.0
        if direction == "buy":
            sl = entry - sl_dist
            tp = entry + sl_dist * self.rr
        else:
            sl = entry + sl_dist
            tp = entry - sl_dist * self.rr

        if self.use_hma:
            confluence.append(f"HMA({self.short_window}) — lag minimal (Hull)")
        elif self.use_alma:
            confluence.append(f"ALMA({self.short_window},{self.alma_offset},{self.alma_sigma}) — lag réduit")

        confidence = min(1.0, len(confluence) * 0.26)
        setup_tag  = f"{'ALMA' if self.use_alma else 'SMA'}_CROSSOVER"

        return MomentumSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=setup_tag,
            confluence=confluence,
            confidence=confidence,
            reason=f"Momentum {direction.upper()} | {setup_tag} | {len(confluence)} confluences | RR={self.rr}",
        )
