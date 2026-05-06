"""
silver_correlation_engine.py
SilverCorrelationBot_v18.0

Quantitative core for trading XAGUSD from XAUUSD lead-lag signals.
It validates that gold and silver are synchronized before the bot converts
the gold Fractal SMC signal into a silver execution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd


@dataclass
class SilverCorrelationDecision:
    tradable: bool
    pearson: float
    coint_pvalue: float
    adf_pvalue: float
    hedge_ratio: float
    z_score: float
    fair_silver: float
    direction_bias: str
    reason: str
    confluence: list[str] = field(default_factory=list)


class SilverCorrelationEngine:
    """Pearson + Engle-Granger + spread Z-score validator for XAU/XAG."""

    def __init__(
        self,
        corr_window: int = 20,
        stat_window: int = 120,
        min_corr: float = 0.85,
        max_coint_pvalue: float = 0.05,
        z_entry: float = 2.0,
        strict_zscore: bool = False,
    ):
        self.corr_window = corr_window
        self.stat_window = stat_window
        self.min_corr = min_corr
        self.max_coint_pvalue = max_coint_pvalue
        self.z_entry = z_entry
        self.strict_zscore = strict_zscore

    def evaluate(
        self,
        gold_df: pd.DataFrame,
        silver_df: pd.DataFrame,
        gold_signal_direction: Optional[str] = None,
    ) -> SilverCorrelationDecision:
        gold, silver = self._aligned_closes(gold_df, silver_df)
        n = min(len(gold), len(silver), self.stat_window)
        min_required = max(self.corr_window + 2, 40)
        if n < min_required:
            return self._invalid(f"donnees insuffisantes XAU/XAG ({n} < {min_required})")

        gold = gold[-n:]
        silver = silver[-n:]

        pearson = self._pearson_returns(gold, silver)
        hedge_ratio, intercept = self._hedge_ratio(gold, silver)
        fair_silver_series = intercept + hedge_ratio * gold
        spread = silver - fair_silver_series
        z_score = self._zscore(spread)
        coint_pvalue, adf_pvalue = self._cointegration_pvalues(gold, silver, spread)

        confluence = [
            f"Pearson XAU/XAG={pearson:.2f}",
            f"Coint p={coint_pvalue:.3f}",
            f"ADF spread p={adf_pvalue:.3f}",
            f"Z-score spread={z_score:.2f}",
            f"Hedge ratio silver~gold={hedge_ratio:.5f}",
        ]

        if pearson < self.min_corr:
            return self._decision(False, pearson, coint_pvalue, adf_pvalue, hedge_ratio, z_score,
                                  float(fair_silver_series[-1]), "",
                                  f"correlation insuffisante ({pearson:.2f} < {self.min_corr:.2f})",
                                  confluence)
        if coint_pvalue > self.max_coint_pvalue and adf_pvalue > self.max_coint_pvalue:
            return self._decision(False, pearson, coint_pvalue, adf_pvalue, hedge_ratio, z_score,
                                  float(fair_silver_series[-1]), "",
                                  f"spread non stationnaire (coint={coint_pvalue:.3f}, adf={adf_pvalue:.3f})",
                                  confluence)

        signal_dir = (gold_signal_direction or "").lower()
        if z_score <= -self.z_entry:
            bias = "buy"
            confluence.append("XAGUSD sous-evalue vs XAUUSD -> BUY silver")
        elif z_score >= self.z_entry:
            bias = "sell"
            confluence.append("XAGUSD surevalue vs XAUUSD -> SELL silver")
        else:
            bias = signal_dir
            confluence.append("Spread non extreme -> suivi lead-lag du signal or")

        if self.strict_zscore and abs(z_score) < self.z_entry:
            return self._decision(False, pearson, coint_pvalue, adf_pvalue, hedge_ratio, z_score,
                                  float(fair_silver_series[-1]), bias,
                                  f"z-score insuffisant ({z_score:.2f}, seuil +/-{self.z_entry:.2f})",
                                  confluence)

        if signal_dir in ("buy", "sell") and bias in ("buy", "sell") and signal_dir != bias:
            return self._decision(False, pearson, coint_pvalue, adf_pvalue, hedge_ratio, z_score,
                                  float(fair_silver_series[-1]), bias,
                                  f"signal or {signal_dir} contredit le biais relatif {bias}",
                                  confluence)

        return self._decision(True, pearson, coint_pvalue, adf_pvalue, hedge_ratio, z_score,
                              float(fair_silver_series[-1]), bias,
                              "correlation/coint OK, lead-lag exploitable",
                              confluence)

    @staticmethod
    def _aligned_closes(gold_df: pd.DataFrame, silver_df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        gold = gold_df["close"].astype(float).to_numpy()
        silver = silver_df["close"].astype(float).to_numpy()
        n = min(len(gold), len(silver))
        return gold[-n:], silver[-n:]

    def _pearson_returns(self, gold: np.ndarray, silver: np.ndarray) -> float:
        n = min(len(gold), len(silver), self.corr_window + 1)
        g_ret = np.diff(np.log(np.maximum(gold[-n:], 1e-12)))
        s_ret = np.diff(np.log(np.maximum(silver[-n:], 1e-12)))
        if len(g_ret) < 2 or np.std(g_ret) < 1e-12 or np.std(s_ret) < 1e-12:
            return 0.0
        return float(np.corrcoef(g_ret, s_ret)[0, 1])

    @staticmethod
    def _hedge_ratio(gold: np.ndarray, silver: np.ndarray) -> tuple[float, float]:
        try:
            x = np.column_stack([gold, np.ones(len(gold))])
            beta, intercept = np.linalg.lstsq(x, silver, rcond=None)[0]
            return float(beta), float(intercept)
        except Exception:
            beta = float(np.mean(silver) / (np.mean(gold) + 1e-12))
            return beta, 0.0

    @staticmethod
    def _zscore(spread: np.ndarray) -> float:
        sigma = float(np.std(spread))
        if sigma < 1e-12:
            return 0.0
        return float((spread[-1] - np.mean(spread)) / sigma)

    @staticmethod
    def _cointegration_pvalues(gold: np.ndarray, silver: np.ndarray, spread: np.ndarray) -> tuple[float, float]:
        coint_pvalue = 1.0
        adf_pvalue = 1.0
        try:
            from statsmodels.tsa.stattools import adfuller, coint

            _, coint_pvalue, _ = coint(silver, gold)
            adf_pvalue = float(adfuller(spread, autolag="AIC")[1])
            if not np.isfinite(coint_pvalue):
                coint_pvalue = 1.0
            if not np.isfinite(adf_pvalue):
                adf_pvalue = 1.0
        except Exception:
            corr = abs(float(np.corrcoef(np.diff(gold), np.diff(silver))[0, 1]))
            if not np.isfinite(corr):
                corr = 0.0
            proxy = max(0.0, 1.0 - corr)
            coint_pvalue = proxy
            adf_pvalue = proxy
        return float(coint_pvalue), float(adf_pvalue)

    def _invalid(self, reason: str) -> SilverCorrelationDecision:
        return SilverCorrelationDecision(
            tradable=False,
            pearson=0.0,
            coint_pvalue=1.0,
            adf_pvalue=1.0,
            hedge_ratio=0.0,
            z_score=0.0,
            fair_silver=0.0,
            direction_bias="",
            reason=reason,
            confluence=[],
        )

    @staticmethod
    def _decision(
        tradable: bool,
        pearson: float,
        coint_pvalue: float,
        adf_pvalue: float,
        hedge_ratio: float,
        z_score: float,
        fair_silver: float,
        direction_bias: str,
        reason: str,
        confluence: list[str],
    ) -> SilverCorrelationDecision:
        return SilverCorrelationDecision(
            tradable=tradable,
            pearson=pearson,
            coint_pvalue=coint_pvalue,
            adf_pvalue=adf_pvalue,
            hedge_ratio=hedge_ratio,
            z_score=z_score,
            fair_silver=fair_silver,
            direction_bias=direction_bias,
            reason=reason,
            confluence=confluence,
        )
