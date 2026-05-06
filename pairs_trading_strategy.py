"""
pairs_trading_strategy.py
Stratégie de Trading de Paires (Statistical Arbitrage)
- Test de cointégration (Engle-Granger via statsmodels, fallback corrélation)
- Calcul du hedge ratio via OLS
- Z-Score du spread sur fenêtre glissante
- Entrée quand |z-score| > z_entry, sortie quand |z-score| < z_exit
- Génère deux signaux opposés simultanément (un par paire)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
import logging

logger = logging.getLogger(__name__)


@dataclass
class PairsSignal:
    valid: bool
    direction: str          # "buy" | "sell" — direction pour CETTE paire
    entry: float
    stop_loss: float
    take_profit: float
    setup_type: str
    confluence: List[str]
    confidence: float
    z_score: float = 0.0
    hedge_ratio: float = 1.0
    reason: str = ""


class PairsTradingStrategy:
    """
    Trading de paires via cointégration et Z-Score du spread.

    Logique :
    - spread = prix1 − hedge_ratio × prix2
    - z_score = (spread − μ_spread) / σ_spread
    - z > +z_entry → pair1 surperformante → SELL pair1, BUY pair2
    - z < −z_entry → pair1 sous-performante → BUY pair1, SELL pair2
    - z revient vers 0 → positions fermées (géré par SL/TP ATR-based)
    """

    def __init__(
        self,
        z_entry: float = 2.0,
        z_exit:  float = 0.5,
        window:  int   = 60,
        rr:      float = 1.5,
    ):
        self.z_entry = z_entry
        self.z_exit  = z_exit
        self.window  = window
        self.rr      = rr

    # ──────────────────────────────────────────
    # CALCULS STATISTIQUES
    # ──────────────────────────────────────────

    def _cointegration_test(
        self, p1: np.ndarray, p2: np.ndarray
    ) -> Tuple[bool, float]:
        """
        Test de cointégration Engle-Granger.
        Fallback sur corrélation si statsmodels indisponible.
        """
        try:
            from statsmodels.tsa.stattools import coint
            _, pvalue, _ = coint(p1, p2)
            return pvalue < 0.05, float(pvalue)
        except ImportError:
            logger.info("[Pairs] statsmodels absent — fallback corrélation")
            corr = float(np.corrcoef(p1, p2)[0, 1])
            # Corrélation > 0.85 ≈ cointégration approximative
            pvalue_proxy = max(0.0, 1.0 - abs(corr))
            return abs(corr) > 0.85, pvalue_proxy

    def _hedge_ratio(self, p1: np.ndarray, p2: np.ndarray) -> float:
        """
        Hedge ratio via OLS : p1 = α + β·p2.
        Fallback : ratio des moyennes.
        """
        try:
            import statsmodels.api as sm
            X = sm.add_constant(p2)
            model = sm.OLS(p1, X).fit()
            return float(model.params[1])
        except (ImportError, Exception):
            return float(np.mean(p1) / (np.mean(p2) + 1e-10))

    def _zscore(self, spread: np.ndarray) -> float:
        """Z-Score du dernier point sur la fenêtre glissante."""
        n = min(self.window, len(spread))
        recent = spread[-n:]
        mu, sigma = np.mean(recent), np.std(recent)
        if sigma < 1e-10:
            return 0.0
        return float((spread[-1] - mu) / sigma)

    @staticmethod
    def _approx_atr(prices: np.ndarray, lookback: int = 20) -> float:
        """ATR simplifié (écart-type des différences de prix)."""
        diffs = np.abs(np.diff(prices[-lookback:]))
        atr = float(np.mean(diffs) * 2) if len(diffs) > 0 else 0.0
        return max(atr, float(np.mean(prices[-5:])) * 0.001)

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(
        self,
        df1: pd.DataFrame, pair1: str,
        df2: pd.DataFrame, pair2: str,
    ) -> Tuple[PairsSignal, PairsSignal]:
        """
        Génère un signal SELL/BUY pour pair1 et son opposé pour pair2.
        Retourne (signal_pair1, signal_pair2).
        """

        def _invalid(reason: str) -> PairsSignal:
            return PairsSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="", confluence=[], confidence=0, reason=reason,
            )

        # Synchroniser sur la longueur minimale
        n = min(len(df1), len(df2), 200)
        if n < self.window + 10:
            r = f"Données insuffisantes pour pairs trading ({n} < {self.window + 10} barres)"
            return _invalid(r), _invalid(r)

        p1 = df1['close'].values[-n:]
        p2 = df2['close'].values[-n:]

        # ─── Test de cointégration ───
        is_coint, pvalue = self._cointegration_test(p1, p2)
        if not is_coint:
            r = (
                f"{pair1}/{pair2} non cointégrées (p={pvalue:.3f} > 0.05). "
                f"Choisissez deux actifs corrélés (ex: XAUUSD/XAGUSD, EURUSD/GBPUSD)."
            )
            return _invalid(r), _invalid(r)

        # ─── Hedge ratio & spread ───
        hr     = self._hedge_ratio(p1, p2)
        spread = p1 - hr * p2
        z      = self._zscore(spread)

        logger.info(
            f"[Pairs] {pair1}/{pair2} | coint p={pvalue:.3f} | "
            f"hedge={hr:.4f} | z-score={z:.2f}"
        )

        if abs(z) < self.z_entry:
            r = (
                f"Z-Score {z:.2f} insuffisant pour entrée "
                f"(seuil ±{self.z_entry}) — spread dans la norme"
            )
            return _invalid(r), _invalid(r)

        # ─── Confluences communes ───
        confluence = [
            f"Cointégration {pair1}/{pair2} confirmée (p={pvalue:.3f})",
            f"Hedge ratio = {hr:.4f}",
            f"Z-Score spread = {z:.2f} (seuil ±{self.z_entry})",
        ]

        close1 = float(p1[-1])
        close2 = float(p2[-1])
        atr1   = self._approx_atr(p1)
        atr2   = self._approx_atr(p2)

        # ─── Direction selon le signe du z-score ───
        if z > self.z_entry:
            # pair1 surperformante → SELL pair1, BUY pair2
            dir1, dir2 = "sell", "buy"
            sl1  = close1 + atr1 * 2.0
            tp1  = close1 - atr1 * 2.0 * self.rr
            sl2  = close2 - atr2 * 2.0
            tp2  = close2 + atr2 * 2.0 * self.rr
            confluence.append(
                f"{pair1} surperformante → SHORT {pair1} / LONG {pair2}"
            )
        else:
            # pair1 sous-performante → BUY pair1, SELL pair2
            dir1, dir2 = "buy", "sell"
            sl1  = close1 - atr1 * 2.0
            tp1  = close1 + atr1 * 2.0 * self.rr
            sl2  = close2 + atr2 * 2.0
            tp2  = close2 - atr2 * 2.0 * self.rr
            confluence.append(
                f"{pair1} sous-performante → LONG {pair1} / SHORT {pair2}"
            )

        # Confiance proportionnelle à l'éloignement du z-score du seuil
        excess     = abs(z) - self.z_entry
        confidence = min(1.0, 0.40 + excess / self.z_entry * 0.40)

        sig1 = PairsSignal(
            valid=True, direction=dir1,
            entry=round(close1, 5),
            stop_loss=round(sl1, 5),
            take_profit=round(tp1, 5),
            setup_type="PAIRS_TRADE",
            confluence=confluence[:],
            confidence=confidence,
            z_score=z,
            hedge_ratio=hr,
            reason=f"Pairs Trade {dir1.upper()} {pair1} | z={z:.2f} | RR={self.rr}",
        )

        sig2 = PairsSignal(
            valid=True, direction=dir2,
            entry=round(close2, 5),
            stop_loss=round(sl2, 5),
            take_profit=round(tp2, 5),
            setup_type="PAIRS_TRADE",
            confluence=confluence[:],
            confidence=confidence,
            z_score=-z,
            hedge_ratio=round(1.0 / (hr + 1e-10), 4),
            reason=f"Pairs Trade {dir2.upper()} {pair2} | z={-z:.2f} | RR={self.rr}",
        )

        return sig1, sig2
