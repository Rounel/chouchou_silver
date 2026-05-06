"""
intermarket_analysis.py
Analyse intermarchés et spread engine pour la stratégie MultiLayerSMC.

Modules :
  IntermarketAnalysisEngine — corrélations macro (DXY, SPX, US10Y) via MT5
  IntermarketSpreadEngine   — pair trading, arbitrage statistique, hedging

Source de données : MT5 uniquement (USDX, US500, US10YIELD).
Dégradation gracieuse : si un symbole est absent → IntermarketContext(available=False).
Cache TTL configurable (INTERMARKET_CACHE_TTL).
"""

import logging
import time
import math
from dataclasses import dataclass
from typing import Optional, Tuple, List

import numpy as np
import pandas as pd

import config

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Dataclasses
# ──────────────────────────────────────────────────────────────

@dataclass
class IntermarketContext:
    risk_sentiment:    str    # "risk_on" | "risk_off" | "neutral"
    dxy_trend:         str    # "bullish" | "bearish" | "neutral"
    yield_spread_bias: str    # "gold_positive" | "gold_negative" | "neutral"
    gold_bias_weight:  float  # -1.0 à +1.0 (positif = favorable aux longs or)
    spx_trend:         str    # "bullish" | "bearish" | "neutral"
    data_age_seconds:  float  # âge des données depuis le dernier fetch
    available:         bool   # False si toutes les données sont indisponibles


# Contexte neutre utilisé comme fallback
_NEUTRAL_CONTEXT = IntermarketContext(
    risk_sentiment="neutral",
    dxy_trend="neutral",
    yield_spread_bias="neutral",
    gold_bias_weight=0.0,
    spx_trend="neutral",
    data_age_seconds=0.0,
    available=False,
)


# ──────────────────────────────────────────────────────────────
# IntermarketAnalysisEngine
# ──────────────────────────────────────────────────────────────

class IntermarketAnalysisEngine:
    """
    Analyse macro via les données MT5 des indices globaux.

    Intégration dans bot.py :
        engine = IntermarketAnalysisEngine()
        ctx = engine.fetch_context(mt5_client)  # une fois par cycle
        # passer ctx à StrategyEngine.analyze()

    Si INTERMARKET_ENABLED = False, fetch_context() retourne immédiatement
    un contexte neutre (available=False).
    """

    # Symboles MT5 configurables
    _MT5_SYMBOLS: dict = {}

    def __init__(self):
        self._cache:      dict  = {}   # symbol -> pd.DataFrame
        self._cache_time: dict  = {}   # symbol -> timestamp float
        self._last_ctx:   Optional[IntermarketContext] = None
        self._last_fetch: float = 0.0

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def fetch_context(self, mt5_client=None) -> IntermarketContext:
        """
        Retourne un IntermarketContext mis à jour.
        Respecte le cache TTL pour éviter les appels redondants.
        """
        if not getattr(config, "INTERMARKET_ENABLED", False):
            return _NEUTRAL_CONTEXT

        ttl  = getattr(config, "INTERMARKET_CACHE_TTL", 300)
        now  = time.time()
        age  = now - self._last_fetch

        if self._last_ctx is not None and age < ttl:
            ctx_fresh = IntermarketContext(
                **{**self._last_ctx.__dict__, "data_age_seconds": round(age, 1)}
            )
            return ctx_fresh

        ctx = self._build_context(mt5_client)
        self._last_ctx   = ctx
        self._last_fetch = now
        return ctx

    # ──────────────────────────────────────────
    # CONSTRUCTION DU CONTEXTE
    # ──────────────────────────────────────────

    def _build_context(self, mt5_client) -> IntermarketContext:
        sym_dxy   = getattr(config, "INTERMARKET_MT5_SYMBOL_DXY",   "USDX")
        sym_spx   = getattr(config, "INTERMARKET_MT5_SYMBOL_SPX",   "US500")
        sym_yield = getattr(config, "INTERMARKET_MT5_SYMBOL_US10Y", "US10YIELD")

        df_dxy   = self._fetch_mt5(sym_dxy,   mt5_client)
        df_spx   = self._fetch_mt5(sym_spx,   mt5_client)
        df_yield = self._fetch_mt5(sym_yield, mt5_client)

        available = any(df is not None for df in (df_dxy, df_spx, df_yield))
        if not available:
            logger.warning("[Intermarket] Aucune donnée MT5 disponible — contexte neutre")
            return _NEUTRAL_CONTEXT

        dxy_trend   = self._analyze_dxy(df_dxy)   if df_dxy   is not None else "neutral"
        spx_trend   = self._analyze_spx(df_spx)   if df_spx   is not None else "neutral"
        yield_bias  = self._compute_yield_bias(df_yield) if df_yield is not None else "neutral"

        # ATR% proxy DXY pour la volatilité risque
        dxy_atr_pct = self._atr_pct(df_dxy) if df_dxy is not None else 0.0
        risk_sent   = self._compute_risk_sentiment(spx_trend, dxy_trend, dxy_atr_pct)
        gold_bias   = self._compute_gold_bias(dxy_trend, yield_bias, risk_sent)

        ctx = IntermarketContext(
            risk_sentiment=risk_sent,
            dxy_trend=dxy_trend,
            yield_spread_bias=yield_bias,
            gold_bias_weight=round(gold_bias, 3),
            spx_trend=spx_trend,
            data_age_seconds=0.0,
            available=True,
        )
        logger.info(
            f"[Intermarket] ctx: risk={risk_sent} dxy={dxy_trend} "
            f"yield={yield_bias} gold_bias={gold_bias:+.3f} spx={spx_trend}"
        )
        return ctx

    # ──────────────────────────────────────────
    # FETCH MT5
    # ──────────────────────────────────────────

    def _fetch_mt5(self, symbol: str, client) -> Optional[pd.DataFrame]:
        """Récupère les N dernières barres D1 via MT5. Fallback silencieux."""
        if client is None:
            return None
        ttl     = getattr(config, "INTERMARKET_CACHE_TTL", 300)
        now     = time.time()
        cached  = self._cache.get(symbol)
        if cached is not None and (now - self._cache_time.get(symbol, 0)) < ttl:
            return cached

        try:
            bars = client.copy_rates_from_pos(symbol, client.TIMEFRAME_D1, 0, 50)
            if bars is None or len(bars) == 0:
                logger.debug(f"[Intermarket] Symbole MT5 indisponible : {symbol}")
                return None
            df = pd.DataFrame(bars)
            df.columns = [c.lower() for c in df.columns]
            if "time" in df.columns:
                df["time"] = pd.to_datetime(df["time"], unit="s")
            self._cache[symbol]      = df
            self._cache_time[symbol] = now
            return df
        except Exception as exc:
            logger.debug(f"[Intermarket] Erreur fetch {symbol}: {exc}")
            return None

    # ──────────────────────────────────────────
    # ANALYSEURS
    # ──────────────────────────────────────────

    def _analyze_dxy(self, df: pd.DataFrame) -> str:
        """Slope EMA(20) sur 5 barres → bullish / bearish / neutral."""
        if df is None or len(df) < 22:
            return "neutral"
        closes = df["close"].values.astype(float)
        ema20  = pd.Series(closes).ewm(span=20, adjust=False).mean().values
        slope  = (ema20[-1] - ema20[-6]) / (ema20[-6] + 1e-10) if len(ema20) >= 6 else 0.0
        if slope > 0.002:
            return "bullish"
        if slope < -0.002:
            return "bearish"
        return "neutral"

    def _analyze_spx(self, df: pd.DataFrame) -> str:
        """Tendance SPX via EMA(20) slope + ATR proxy."""
        if df is None or len(df) < 22:
            return "neutral"
        closes = df["close"].values.astype(float)
        ema20  = pd.Series(closes).ewm(span=20, adjust=False).mean().values
        slope  = (ema20[-1] - ema20[-6]) / (ema20[-6] + 1e-10) if len(ema20) >= 6 else 0.0
        if slope > 0.003:
            return "bullish"
        if slope < -0.003:
            return "bearish"
        return "neutral"

    def _compute_yield_bias(self, df: pd.DataFrame) -> str:
        """
        Slope des rendements US10Y sur 20 barres :
          hausse → gold_negative (coût d'opportunité augmente)
          baisse → gold_positive
        """
        if df is None or len(df) < 22:
            return "neutral"
        closes = df["close"].values.astype(float)
        ema20  = pd.Series(closes).ewm(span=20, adjust=False).mean().values
        slope  = (ema20[-1] - ema20[-6]) / (ema20[-6] + 1e-10) if len(ema20) >= 6 else 0.0
        if slope > 0.001:
            return "gold_negative"
        if slope < -0.001:
            return "gold_positive"
        return "neutral"

    def _compute_risk_sentiment(
        self,
        spx_trend: str,
        dxy_trend: str,
        dxy_atr_pct: float,
    ) -> str:
        """
        SPX haussier + DXY neutre/baissier → risk_on
        SPX baissier + DXY haussier → risk_off
        """
        if spx_trend == "bullish" and dxy_trend != "bullish":
            return "risk_on"
        if spx_trend == "bearish" and dxy_trend == "bullish":
            return "risk_off"
        if spx_trend == "bearish" and dxy_atr_pct > 0.005:
            return "risk_off"
        return "neutral"

    def _compute_gold_bias(
        self,
        dxy_trend: str,
        yield_bias: str,
        risk_sentiment: str,
    ) -> float:
        """
        Biais composite pour l'or [-1.0, +1.0] :
          DXY inverse    → poids -0.4 (DXY haussier = or baissier)
          Yield bias     → poids -0.3 (yields en hausse = or baissier)
          Risk sentiment → poids +0.3 (risk_off = or haussier)
        """
        dxy_score = {"bullish": -1.0, "bearish": +1.0, "neutral": 0.0}.get(dxy_trend, 0.0)
        yld_score = {"gold_positive": +1.0, "gold_negative": -1.0, "neutral": 0.0}.get(yield_bias, 0.0)
        rsk_score = {"risk_off": +1.0, "risk_on": -0.5, "neutral": 0.0}.get(risk_sentiment, 0.0)

        bias = dxy_score * 0.4 + yld_score * 0.3 + rsk_score * 0.3
        return max(-1.0, min(1.0, bias))

    def _atr_pct(self, df: pd.DataFrame, period: int = 14) -> float:
        """ATR% proxy pour mesurer la volatilité d'un actif."""
        if df is None or len(df) < period + 1:
            return 0.0
        closes = df["close"].values.astype(float)
        highs  = df["high"].values.astype(float) if "high" in df.columns else closes
        lows   = df["low"].values.astype(float)  if "low"  in df.columns else closes
        prev_c = np.concatenate([[closes[0]], closes[:-1]])
        tr     = np.maximum(highs - lows, np.maximum(
            np.abs(highs - prev_c), np.abs(lows - prev_c)
        ))
        atr = float(np.mean(tr[-period:]))
        return atr / closes[-1] if closes[-1] > 0 else 0.0

    def rolling_correlation(
        self,
        df_a: pd.DataFrame,
        df_b: pd.DataFrame,
        window: int = 0,
    ) -> float:
        """
        Corrélation de Pearson glissante entre les returns de deux actifs.
        Retourne 0.0 si données insuffisantes.
        """
        w = window if window > 0 else getattr(config, "INTERMARKET_CORRELATION_WINDOW", 20)
        if df_a is None or df_b is None:
            return 0.0
        try:
            closes_a = df_a["close"].values.astype(float)[-w - 1:]
            closes_b = df_b["close"].values.astype(float)[-w - 1:]
            min_len  = min(len(closes_a), len(closes_b))
            if min_len < 5:
                return 0.0
            ret_a = np.diff(closes_a[-min_len:]) / (closes_a[-min_len:-1] + 1e-10)
            ret_b = np.diff(closes_b[-min_len:]) / (closes_b[-min_len:-1] + 1e-10)
            if len(ret_a) < 4:
                return 0.0
            mu_a = float(np.mean(ret_a))
            mu_b = float(np.mean(ret_b))
            cov  = float(np.mean((ret_a - mu_a) * (ret_b - mu_b)))
            std_a = float(np.std(ret_a))
            std_b = float(np.std(ret_b))
            if std_a * std_b < 1e-12:
                return 0.0
            return cov / (std_a * std_b)
        except Exception:
            return 0.0


# ──────────────────────────────────────────────────────────────
# IntermarketSpreadEngine (Module 11)
# ──────────────────────────────────────────────────────────────

class IntermarketSpreadEngine:
    """
    Pair Trading, arbitrage statistique et détection de signal de hedging.

    Intégration dans strategy_engine.py (run_pairs) :
        spread_engine = IntermarketSpreadEngine()
        opp = spread_engine.detect_mean_reversion_opportunity(...)
        hedge = spread_engine.detect_hedge_signal(ctx, pair, direction)
    """

    # Groupes de paires corrélées (pair_a, pair_b)
    PAIR_GROUPS: dict = {
        "oceanian": ("AUDUSD", "NZDUSD"),
        "european": ("EURUSD", "GBPUSD"),
        "usd_safe":  ("USDCHF", "USDJPY"),
    }

    # Setups de hedging : si la paire principale est dans un bias incertain,
    # suggérer des couvertures simultanées
    _HEDGE_SETUPS: dict = {
        "gbp_hedge_sell": {
            "trigger_pair": "GBPUSD",
            "trigger_direction": "sell",
            "hedge_pairs": ("GBPAUD", "GBPCHF"),
            "hedge_direction": "sell",
            "description": "GBP baissier incertain — couverture risk-on (AUD) + risk-off (CHF)",
        },
        "gbp_hedge_buy": {
            "trigger_pair": "GBPUSD",
            "trigger_direction": "buy",
            "hedge_pairs": ("GBPAUD", "GBPCHF"),
            "hedge_direction": "buy",
            "description": "GBP haussier incertain — hedge symétrique",
        },
    }

    def compute_spread_correlation(
        self,
        df_a: pd.DataFrame,
        df_b: pd.DataFrame,
        window: int = 0,
    ) -> float:
        """Corrélation de Pearson des returns sur `window` barres."""
        w = window if window > 0 else getattr(config, "SPREAD_CORR_WINDOW", 60)
        if df_a is None or df_b is None:
            return 0.0
        try:
            n  = min(len(df_a), len(df_b), w + 1)
            ca = df_a["close"].values.astype(float)[-n:]
            cb = df_b["close"].values.astype(float)[-n:]
            ra = np.diff(ca) / (ca[:-1] + 1e-10)
            rb = np.diff(cb) / (cb[:-1] + 1e-10)
            if len(ra) < 5:
                return 0.0
            mu_a, mu_b = np.mean(ra), np.mean(rb)
            cov        = float(np.mean((ra - mu_a) * (rb - mu_b)))
            std_a, std_b = float(np.std(ra)), float(np.std(rb))
            return cov / (std_a * std_b) if std_a * std_b > 1e-12 else 0.0
        except Exception:
            return 0.0

    def detect_mean_reversion_opportunity(
        self,
        df_a: pd.DataFrame,
        df_b: pd.DataFrame,
        pair_a: str,
        pair_b: str,
        bos_h4_detected: bool = False,
    ) -> Optional[dict]:
        """
        Détecte une opportunité de mean-reversion entre deux actifs co-intégrés.

        Algorithme :
          1. Spread = log(price_a) - log(price_b)
          2. Z-score du spread sur la fenêtre SPREAD_CORR_WINDOW
          3. Si |z| > SPREAD_Z_THRESHOLD ET pas de BOS H4 → signal mean-reversion

        Returns:
            {"direction": "buy_a_sell_b" | "sell_a_buy_b", "z_score": float, ...}
            ou None si aucune opportunité.
        """
        if not getattr(config, "SPREAD_ENGINE_ENABLED", False):
            return None
        if bos_h4_detected and getattr(config, "SPREAD_BOS_REQUIRED", True):
            return None
        if df_a is None or df_b is None:
            return None

        w = getattr(config, "SPREAD_CORR_WINDOW", 60)
        z_thr = getattr(config, "SPREAD_Z_THRESHOLD", 2.0)

        try:
            n  = min(len(df_a), len(df_b), w + 10)
            ca = df_a["close"].values.astype(float)[-n:]
            cb = df_b["close"].values.astype(float)[-n:]
            if len(ca) < 20:
                return None

            spread = np.log(ca + 1e-10) - np.log(cb + 1e-10)
            mu     = float(np.mean(spread[-w:]))
            sigma  = float(np.std(spread[-w:]))
            if sigma < 1e-10:
                return None

            z = (spread[-1] - mu) / sigma

            if abs(z) < z_thr:
                return None

            direction = "sell_a_buy_b" if z > z_thr else "buy_a_sell_b"
            logger.info(
                f"[SpreadEngine] Opportunité {pair_a}/{pair_b} "
                f"z={z:+.2f} → {direction}"
            )
            return {
                "pair_a":     pair_a,
                "pair_b":     pair_b,
                "direction":  direction,
                "z_score":    round(float(z), 3),
                "spread_mu":  round(mu, 6),
                "spread_std": round(sigma, 6),
            }
        except Exception as exc:
            logger.debug(f"[SpreadEngine] Erreur z-score {pair_a}/{pair_b}: {exc}")
            return None

    def detect_hedge_signal(
        self,
        intermarket_ctx: Optional[IntermarketContext],
        pair: str,
        signal_direction: str,
    ) -> Optional[List[str]]:
        """
        Suggère des paires de couverture quand le sentiment global est incertain.

        Returns:
            Liste de suggestions ["GBPAUD sell", "GBPCHF sell"] ou None.
        """
        if not getattr(config, "SPREAD_HEDGE_ENABLED", False):
            return None
        if intermarket_ctx is None or intermarket_ctx.risk_sentiment != "neutral":
            return None

        for setup_id, setup in self._HEDGE_SETUPS.items():
            if (setup["trigger_pair"]      == pair
                    and setup["trigger_direction"] == signal_direction.lower()):
                hedges = [
                    f"{hp} {setup['hedge_direction']}"
                    for hp in setup["hedge_pairs"]
                ]
                logger.info(
                    f"[SpreadEngine] Hedge suggéré pour {pair} {signal_direction}: "
                    f"{hedges} — {setup['description']}"
                )
                return hedges
        return None
