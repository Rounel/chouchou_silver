"""
market_analysis.py
Analyse des conditions de marché : tendance, range, volatilité, momentum.
Calcul des indicateurs techniques (EMA, RSI, ATR, Volume).
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional, Tuple
import logging

import config

logger = logging.getLogger(__name__)


def calc_atr(df: pd.DataFrame, period: int = 14) -> float:
    """
    ATR(period) — dernière valeur, lissage EMA (Wilder).
    Référence unique pour toutes les stratégies — évite les implémentations divergentes.
    Retourne 0.0 en cas de données insuffisantes ou d'erreur.
    """
    try:
        h = df["high"].values.astype(float)
        l = df["low"].values.astype(float)
        c = df["close"].values.astype(float)
        tr = np.maximum(h[1:] - l[1:],
             np.maximum(np.abs(h[1:] - c[:-1]),
                        np.abs(l[1:] - c[:-1])))
        v = pd.Series(tr).ewm(span=period, adjust=False).mean().iloc[-1]
        return float(v) if not np.isnan(v) else float(np.mean(tr[-period:]))
    except Exception:
        return 0.0


@dataclass
class MarketCondition:
    trend: str          # "bullish" | "bearish" | "neutral"
    structure: str      # "trending" | "ranging" | "volatile"
    momentum: str       # "strong" | "weak" | "neutral"
    volatility: float   # ATR value
    regime: str         # miroir de structure — "trending" | "ranging" | "volatile"
    bias: str           # "long" | "short" | "none"
    ema_slope_pct: float = 0.0  # pente EMA_FAST partagée — évite un recalcul dans _normalize


@dataclass
class Indicators:
    ema_fast:       float
    ema_slow:       float
    rsi:            float
    atr:            float
    volume_avg:     float
    current_volume: float
    higher_highs:   bool
    lower_lows:     bool
    above_ema_slow: bool   # close > EMA_SLOW (tendance longue)
    macd_line:      float = 0.0   # MACD(12,26) — ligne principale
    macd_signal:    float = 0.0   # Ligne signal(9)
    macd_hist:      float = 0.0   # Histogramme MACD (momentum)
    hma_fast:       float = 0.0   # HMA courte (scalping lag-free)
    kama:           float = 0.0   # KAMA — MA adaptative (réduit bruit M1)
    vwap:           float = 0.0   # VWAP intraday (référence institutionnelle)
    ema_slope_pct:  float = 0.0   # Pente EMA_FAST sur EMA_SLOPE_LOOKBACK barres (%)


class MarketAnalyzer:
    """Analyse complète du marché pour guider les stratégies."""

    def __init__(self):
        self.ema_fast  = config.EMA_FAST
        self.ema_slow  = config.EMA_SLOW
        self.rsi_period = config.RSI_PERIOD
        self.atr_period = config.ATR_PERIOD

    # ──────────────────────────────────────────
    # INDICATEURS
    # ──────────────────────────────────────────

    def calculate_ema(self, series: pd.Series, period: int) -> pd.Series:
        return series.ewm(span=period, adjust=False).mean()

    def calculate_rsi(self, series: pd.Series) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(com=self.rsi_period - 1, adjust=False).mean()
        avg_loss = loss.ewm(com=self.rsi_period - 1, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def calculate_atr(self, df: pd.DataFrame) -> pd.Series:
        high, low, close = df['high'], df['low'], df['close']
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.ewm(span=self.atr_period, adjust=False).mean()

    @staticmethod
    def _calc_macd(
        close: pd.Series,
        fast: int = 12, slow: int = 26, signal: int = 9,
    ) -> tuple:
        """Retourne (macd_line, signal_line, histogram) — dernière valeur de chaque."""
        ema_f   = close.ewm(span=fast,   adjust=False).mean()
        ema_s   = close.ewm(span=slow,   adjust=False).mean()
        macd    = ema_f - ema_s
        sig     = macd.ewm(span=signal, adjust=False).mean()
        hist    = macd - sig
        return float(macd.iloc[-1]), float(sig.iloc[-1]), float(hist.iloc[-1])

    @staticmethod
    def calculate_kama(close: pd.Series, period: int = 10,
                       fast_sc: int = 2, slow_sc: int = 30) -> pd.Series:
        fast_k = 2.0 / (fast_sc + 1)
        slow_k = 2.0 / (slow_sc + 1)
        arr = close.values.astype(float)
        n   = len(arr)
        kama = np.full(n, np.nan)
        if period - 1 >= n:
            return pd.Series(kama, index=close.index)
        kama[period - 1] = arr[period - 1]
        # Vectoriser le noise (somme glissante des |diff|) via cumsum — O(n) au lieu de O(n²)
        abs_d     = np.abs(np.diff(arr))                          # longueur n-1
        noise_cs  = np.concatenate([[0.0], np.cumsum(abs_d)])     # longueur n
        for t in range(period, n):
            direction = abs(arr[t] - arr[t - period])
            noise     = noise_cs[t] - noise_cs[t - period]
            er  = direction / noise if noise > 1e-10 else 0.0
            sc  = (er * (fast_k - slow_k) + slow_k) ** 2
            kama[t] = kama[t - 1] + sc * (arr[t] - kama[t - 1])
        return pd.Series(kama, index=close.index)

    @staticmethod
    def calculate_vwap(df: pd.DataFrame) -> float:
        """VWAP intraday — fenêtre glissante depuis l'ouverture de session courante.
        Utilise config.VWAP_LOOKBACK_BARS barres (défaut 240 = 4h M1) pour éviter
        un cumul multi-sessions qui perd sa signification institutionnelle."""
        if "volume" not in df.columns:
            return 0.0
        lb = int(getattr(config, "VWAP_LOOKBACK_BARS", 240))
        window    = df.tail(lb) if lb > 0 and len(df) > lb else df
        tp        = (window["high"] + window["low"] + window["close"]) / 3
        vol       = window["volume"].astype(float)
        total_vol = vol.sum()
        return float((tp * vol).sum() / total_vol) if total_vol > 0 else 0.0

    @staticmethod
    def _calc_hma(close: pd.Series, window: int) -> float:
        """HMA(window) — dernière valeur. Retourne NaN si données insuffisantes."""
        half  = max(2, window // 2)
        sqrtn = max(2, int(np.sqrt(window)))

        def _wma(s, n):
            w = np.arange(1, n + 1, dtype=float)
            return s.rolling(n).apply(lambda x: float(np.dot(x, w) / w.sum()), raw=True)

        raw = 2.0 * _wma(close, half) - _wma(close, window)
        result = _wma(raw, sqrtn)
        v = result.iloc[-1]
        return float(v) if not np.isnan(v) else float(close.iloc[-1])

    def get_indicators(self, df: pd.DataFrame) -> Indicators:
        """Calcule tous les indicateurs sur un DataFrame OHLCV."""
        close = df['close']
        ema_fast_series = self.calculate_ema(close, self.ema_fast)  # calculée une seule fois
        ema_fast        = float(ema_fast_series.iloc[-1])
        ema_slow        = self.calculate_ema(close, self.ema_slow).iloc[-1]
        rsi      = self.calculate_rsi(close).iloc[-1]
        atr      = self.calculate_atr(df).iloc[-1]

        vol = df['volume'] if 'volume' in df.columns else pd.Series([1]*len(df))
        vol_avg = vol.rolling(20).mean().iloc[-1]
        cur_vol = vol.iloc[-1]

        # Structure
        highs = df['high'].values
        lows  = df['low'].values
        hh = highs[-1] > highs[-2] > highs[-3]
        ll = lows[-1] < lows[-2] < lows[-3]

        # MACD global
        macd_line, macd_sig, macd_hist = (0.0, 0.0, 0.0)
        if len(df) >= 35:
            macd_line, macd_sig, macd_hist = self._calc_macd(close)

        # HMA courte (scalping)
        hma_fast = 0.0
        if len(df) >= self.ema_fast + 5:
            hma_fast = self._calc_hma(close, self.ema_fast)

        # KAMA
        kama_val = 0.0
        if len(df) >= config.KAMA_PERIOD + 5:
            kama_series = self.calculate_kama(close, config.KAMA_PERIOD,
                                              config.KAMA_FAST_SC, config.KAMA_SLOW_SC)
            v = kama_series.iloc[-1]
            kama_val = float(v) if not np.isnan(v) else 0.0

        # VWAP
        vwap_val = self.calculate_vwap(df)

        # Pente EMA_FAST sur les dernières barres (en %) — réutilise ema_fast_series déjà calculée
        ema_slope = 0.0
        lb_slope = config.EMA_SLOPE_LOOKBACK
        if len(ema_fast_series) > lb_slope:
            slope_start = float(ema_fast_series.iloc[-(lb_slope + 1)])
            slope_end   = float(ema_fast_series.iloc[-1])
            if slope_start > 0:
                ema_slope = (slope_end - slope_start) / slope_start * 100

        return Indicators(
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            rsi=rsi,
            atr=atr,
            volume_avg=vol_avg,
            current_volume=cur_vol,
            higher_highs=hh,
            lower_lows=ll,
            above_ema_slow=close.iloc[-1] > ema_slow,
            macd_line=macd_line,
            macd_signal=macd_sig,
            macd_hist=macd_hist,
            hma_fast=hma_fast,
            kama=kama_val,
            vwap=vwap_val,
            ema_slope_pct=round(ema_slope, 4),
        )

    # ──────────────────────────────────────────
    # CONDITION DE MARCHÉ
    # ──────────────────────────────────────────

    def analyze(self, df: pd.DataFrame) -> MarketCondition:
        """Analyse globale : tendance, range, volatilité, momentum, biais."""
        ind = self.get_indicators(df)
        close = df['close'].iloc[-1]

        # Tendance
        if ind.ema_fast > ind.ema_slow and ind.higher_highs:
            trend = "bullish"
        elif ind.ema_fast < ind.ema_slow and ind.lower_lows:
            trend = "bearish"
        else:
            trend = "neutral"

        # Structure (seuils configurables)
        atr_pct = ind.atr / close * 100
        if atr_pct > config.MARKET_STRUCTURE_VOLATILE_ATR_PCT:
            structure = "volatile"
        elif abs(ind.ema_fast - ind.ema_slow) / ind.ema_slow * 100 < config.MARKET_STRUCTURE_RANGING_EMA_PCT:
            structure = "ranging"
        else:
            structure = "trending"

        # Momentum : RSI + confirmation MACD (indépendant de la direction de tendance)
        macd_bull = ind.macd_hist > 0
        macd_bear = ind.macd_hist < 0
        if ind.rsi > 60 and macd_bull:
            momentum = "strong"    # Élan haussier confirmé
        elif ind.rsi < 40 and macd_bear:
            momentum = "strong"    # Élan baissier confirmé
        elif 40 <= ind.rsi <= 60:
            momentum = "neutral"
        else:
            momentum = "weak"      # RSI extrême mais MACD non aligné

        # Biais directionnel
        if trend == "bullish" and ind.rsi < config.RSI_OB:
            bias = "long"
        elif trend == "bearish" and ind.rsi > config.RSI_OS:
            bias = "short"
        else:
            bias = "none"

        regime = structure  # miroir complet : ranging | trending | volatile

        return MarketCondition(
            trend=trend,
            structure=structure,
            momentum=momentum,
            volatility=ind.atr,
            regime=regime,
            bias=bias,
            ema_slope_pct=ind.ema_slope_pct,
        )

    # ──────────────────────────────────────────
    # SWING HIGH / LOW (structure price action)
    # ──────────────────────────────────────────

    @staticmethod
    def compute_ema_slope_pct(
        df: pd.DataFrame,
        ema_period: int,
        lookback: int,
    ) -> float:
        """
        Calcule la pente de l'EMA(ema_period) sur les `lookback` dernières barres.
        Retourne la variation en % : positif = haussier, négatif = baissier.
        Utile pour détecter les phases de range déguisées (pente proche de 0).
        """
        close = df["close"].astype(float)
        if len(close) <= lookback:
            return 0.0
        ema = close.ewm(span=ema_period, adjust=False).mean()
        start = float(ema.iloc[-(lookback + 1)])
        end   = float(ema.iloc[-1])
        return (end - start) / start * 100 if start > 0 else 0.0

    def find_swing_highs(self, df: pd.DataFrame, lookback: int = 5) -> list:
        highs = df['high'].values
        swing_highs = []
        for i in range(lookback, len(highs) - lookback):
            if all(highs[i] > highs[i-j] for j in range(1, lookback+1)) and \
               all(highs[i] > highs[i+j] for j in range(1, lookback+1)):
                swing_highs.append((i, highs[i]))
        return swing_highs

    def find_swing_lows(self, df: pd.DataFrame, lookback: int = 5) -> list:
        lows = df['low'].values
        swing_lows = []
        for i in range(lookback, len(lows) - lookback):
            if all(lows[i] < lows[i-j] for j in range(1, lookback+1)) and \
               all(lows[i] < lows[i+j] for j in range(1, lookback+1)):
                swing_lows.append((i, lows[i]))
        return swing_lows

    def detect_bos_choch(self, df: pd.DataFrame) -> Tuple[Optional[str], Optional[float]]:
        """
        Détecte Break of Structure (BOS) ou Change of Character (CHOCH).
        Retourne (type, niveau) ou (None, None).
        """
        swing_highs = self.find_swing_highs(df)
        swing_lows  = self.find_swing_lows(df)
        close = df['close'].values

        if len(swing_highs) >= 2 and len(swing_lows) >= 2:
            last_high = swing_highs[-1][1]
            prev_high = swing_highs[-2][1]
            last_low  = swing_lows[-1][1]
            prev_low  = swing_lows[-2][1]
            cur = close[-1]

            # BOS haussier
            if cur > last_high > prev_high:
                return ("BOS_BULLISH", last_high)
            # BOS baissier
            if cur < last_low < prev_low:
                return ("BOS_BEARISH", last_low)
            # CHOCH haussier (inversion)
            if last_low > prev_low and cur > last_high:
                return ("CHOCH_BULLISH", last_high)
            # CHOCH baissier
            if last_high < prev_high and cur < last_low:
                return ("CHOCH_BEARISH", last_low)

        return (None, None)


# ──────────────────────────────────────────────────────────────
# WILL-TELL (Larry Williams — Vélocité de Swing)
# ──────────────────────────────────────────────────────────────

class WillTellIndicator:
    """
    Indicateur Will-Tell de Larry Williams.
    Mesure la vélocité des swings sur les 3 dernières barres via deux distances :
      Dist A : High(t-3) − Low(t)      → pression vendeuse maximale sur la fenêtre
      Dist B : High(t-1) − Low(t-3)   → élan acheteur résiduel par rapport au départ
    Valeur retenue = max(A, B).

    Usage dans TRADO :
      - Filtre ROCMOMENTUM : si le ROC signale une tendance mais Will-Tell < 0.5×ATR
        → swing sans profondeur institutionnelle, signal rejeté (→ supplydemand).
      - Déclencheur Specialist's Trap : si Will-Tell > THRESHOLD×ATR et le prix
        échoue à faire un nouveau sommet → épuisement de swing, activer trap.
    """

    def compute(self, df: pd.DataFrame) -> pd.Series:
        """Vecteur Will-Tell sur tout le DataFrame (vectorisé, sans boucle)."""
        dist_a = df['high'].shift(3) - df['low']
        dist_b = df['high'].shift(1) - df['low'].shift(3)
        return pd.concat([dist_a, dist_b], axis=1).max(axis=1)

    def analyze_signal(self, df: pd.DataFrame) -> dict:
        """
        Traduit le Will-Tell en biais directionnel.

        Retourne :
          wt_value        : valeur courante du Will-Tell
          is_volatile     : True si wt_value > WILL_TELL_THRESHOLD_ATR × ATR
          confluence_label: étiquette lisible si is_volatile, sinon None
        """
        if len(df) < 5:
            return {"wt_value": 0.0, "is_volatile": False, "confluence_label": None}

        wt_values = self.compute(df)
        atr       = calc_atr(df)

        wt_val    = float(wt_values.iloc[-1]) if not pd.isna(wt_values.iloc[-1]) else 0.0
        threshold = atr * config.WILL_TELL_THRESHOLD_ATR
        is_extreme = wt_val > threshold

        return {
            "wt_value":         wt_val,
            "is_volatile":      is_extreme,
            "confluence_label": "✅ Will-Tell Swing Strength" if is_extreme else None,
        }
