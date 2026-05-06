"""
options_model.py
Modèle Black-Scholes, Grecs, Volatilité Historique, GARCH(1,1)

Rôle dans le bot SPOT (Forex/Gold/Crypto) :
  ┌─────────────────────────────────────────────────────────┐
  │  Pas d'exécution d'options réelles                      │
  │  → Couche analytique enrichissant les signaux SPOT       │
  │                                                          │
  │  Black-Scholes → Straddle ATM = zone de mouvement attendu│
  │  GARCH(1,1)    → Vol forecast → taille de position      │
  │  Grecs Delta/Gamma → trailing stop dynamique            │
  │  VIX term struct → régime marché (Contango/Backwardation)│
  └─────────────────────────────────────────────────────────┘

Dépendances optionnelles :
  scipy : Black-Scholes exact         (fallback : approximation analytique)
  arch  : GARCH(1,1)                  (fallback : EWMA λ=0.94)
"""

import logging
from dataclasses import dataclass
from typing import Optional, Dict
import time

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# STRUCTURES DE DONNÉES
# ─────────────────────────────────────────────────────────────

@dataclass
class BSGreeks:
    """Résultat Black-Scholes + Grecs complets."""
    price:       float
    delta:       float   # Δ — sensibilité au prix
    gamma:       float   # Γ — convexité du delta
    vega:        float   # V — sensibilité à la vol (par 1% de vol)
    theta:       float   # Θ — érosion temporelle (par jour)
    rho:         float   # ρ — sensibilité aux taux
    intrinsic:   float   # Valeur intrinsèque
    time_value:  float   # Valeur temps
    moneyness:   str     # "ITM" | "ATM" | "OTM"


@dataclass
class StraddleAnalysis:
    """Analyse d'un straddle ATM synthétique — zone de mouvement attendu."""
    breakeven_up:       float   # Prix au-dessus duquel le straddle est profitable
    breakeven_down:     float   # Prix en-dessous duquel il est profitable
    expected_move:      float   # Mouvement absolu attendu
    expected_move_pct:  float   # Mouvement en % du spot
    straddle_cost:      float   # Coût total (call + put)
    gamma:              float   # Gamma ATM
    vega:               float   # Vega ATM


@dataclass
class VolatilityRegime:
    """Régime de volatilité complet pour guider le trading."""
    hv_current:      float   # Volatilité Historique actuelle (annualisée %)
    hv_avg:          float   # HV moyenne historique
    garch_forecast:  float   # Prévision GARCH 5j (annualisée %)
    term_structure:  str     # "contango" | "backwardation" | "flat"
    regime:          str     # "low_vol" | "normal_vol" | "high_vol" | "vol_spike"
    vol_percentile:  float   # Percentile de la vol actuelle (0-100)
    expanding:       bool    # True si la volatilité augmente
    sigma_daily:     float   # Volatilité quotidienne (pour sizing)


# ─────────────────────────────────────────────────────────────
# MODÈLE PRINCIPAL
# ─────────────────────────────────────────────────────────────

class OptionsModel:
    """
    Moteur analytique Black-Scholes + GARCH pour le trading spot.

    Toutes les méthodes ont des fallbacks robustes si scipy/arch sont absents.
    Mise en cache du GARCH (coûteux) sur 1 heure.
    """

    def __init__(self, risk_free_rate: float = 0.05):
        self.r            = risk_free_rate
        self._scipy       = self._probe("scipy.stats", "norm")
        self._arch        = self._probe("arch", "arch_model")
        self._garch_cache: Dict[str, tuple] = {}   # key → (timestamp, result)
        self._cache_ttl   = 3600                    # 1 heure

    @staticmethod
    def _probe(module: str, attr: str) -> bool:
        try:
            import importlib
            m = importlib.import_module(module)
            getattr(m, attr)
            return True
        except (ImportError, AttributeError):
            logger.info(f"[Options] {module} absent — fallback activé")
            return False

    # ──────────────────────────────────────────
    # BLACK-SCHOLES + GRECS
    # ──────────────────────────────────────────

    def black_scholes_greeks(
        self,
        S:           float,
        K:           float,
        T:           float,    # années
        sigma:       float,    # volatilité décimale annualisée
        option_type: str = "call",
    ) -> Optional[BSGreeks]:
        """
        Calcul Black-Scholes exact (scipy) ou approché (Taylor 1er ordre).

        S     : prix spot
        K     : strike (utiliser S pour ATM)
        T     : durée en années (ex. 30/365)
        sigma : vol implicite annualisée (ex. 0.20 = 20%)
        """
        if T <= 1e-10 or sigma <= 1e-10 or S <= 0 or K <= 0:
            return None

        if self._scipy:
            return self._bs_scipy(S, K, T, sigma, option_type)
        return self._bs_approx(S, K, T, sigma, option_type)

    def _bs_scipy(self, S, K, T, sigma, option_type) -> BSGreeks:
        from scipy.stats import norm
        sq_T = np.sqrt(T)
        d1   = (np.log(S / K) + (self.r + 0.5 * sigma ** 2) * T) / (sigma * sq_T)
        d2   = d1 - sigma * sq_T
        disc = np.exp(-self.r * T)

        pdf_d1 = norm.pdf(d1)

        if option_type == "call":
            price     = S * norm.cdf(d1) - K * disc * norm.cdf(d2)
            delta     = norm.cdf(d1)
            theta_day = (-(S * pdf_d1 * sigma) / (2 * sq_T)
                         - self.r * K * disc * norm.cdf(d2)) / 365
            rho       =  K * T * disc * norm.cdf(d2)  / 100
            intrinsic = max(S - K, 0.0)
        else:
            price     = K * disc * norm.cdf(-d2) - S * norm.cdf(-d1)
            delta     = -norm.cdf(-d1)
            theta_day = (-(S * pdf_d1 * sigma) / (2 * sq_T)
                         + self.r * K * disc * norm.cdf(-d2)) / 365
            rho       = -K * T * disc * norm.cdf(-d2) / 100
            intrinsic = max(K - S, 0.0)

        gamma = pdf_d1 / (S * sigma * sq_T)
        vega  = S * pdf_d1 * sq_T / 100   # par 1% de vol

        m = S / K
        moneyness = "ATM" if 0.985 < m < 1.015 else (
            "ITM" if (option_type == "call" and m > 1.015) or
                     (option_type == "put"  and m < 0.985) else "OTM"
        )

        return BSGreeks(
            price=round(price, 5), delta=round(delta, 4),
            gamma=round(gamma, 7), vega=round(vega, 5),
            theta=round(theta_day, 5), rho=round(rho, 5),
            intrinsic=round(intrinsic, 5),
            time_value=round(price - intrinsic, 5),
            moneyness=moneyness,
        )

    def _bs_approx(self, S, K, T, sigma, option_type) -> BSGreeks:
        """Approximation analytique quand scipy est absent."""
        sq_T      = np.sqrt(T)
        move      = sigma * sq_T * S            # mouvement 1σ
        intrinsic = max(S - K, 0.0) if option_type == "call" else max(K - S, 0.0)
        # Prix approximé (formule Brenner-Subrahmanyam pour ATM)
        price = 0.4 * sigma * sq_T * S if abs(S - K) < S * 0.05 else max(intrinsic, move * 0.1)
        delta = 0.5 if abs(S - K) < S * 0.02 else (0.7 if (option_type == "call" and S > K) else 0.3)
        gamma = 1.0 / (S * sigma * sq_T + 1e-10) * 0.4
        vega  = S * sq_T / 100

        return BSGreeks(
            price=round(price, 5), delta=round(delta, 4),
            gamma=round(gamma, 7), vega=round(vega, 5),
            theta=round(-price / (365 * T + 1e-10), 5), rho=0.0,
            intrinsic=round(intrinsic, 5),
            time_value=round(price - intrinsic, 5),
            moneyness="ATM" if abs(S - K) < S * 0.02 else "OTM",
        )

    # ──────────────────────────────────────────
    # VOLATILITÉ HISTORIQUE
    # ──────────────────────────────────────────

    @staticmethod
    def historical_volatility(closes: pd.Series, window: int = 20) -> pd.Series:
        """HV annualisée = σ(log-returns) × √252 × 100 (en %)."""
        log_ret = np.log(closes / closes.shift(1))
        return log_ret.rolling(window).std() * np.sqrt(252) * 100

    # ──────────────────────────────────────────
    # GARCH(1,1) FORECAST
    # ──────────────────────────────────────────

    def garch_forecast(
        self,
        returns: np.ndarray,
        horizon: int = 5,
        cache_key: str = "",
    ) -> np.ndarray:
        """
        Prévision GARCH(1,1) annualisée (%).

        Utilise un cache 1h pour éviter de relancer le fit à chaque barre.
        Fallback EWMA(λ=0.94) si arch est absent ou si le fit échoue.
        """
        if cache_key:
            cached = self._garch_cache.get(cache_key)
            if cached and (time.time() - cached[0]) < self._cache_ttl:
                return cached[1]

        if self._arch:
            result = self._garch_arch(returns, horizon)
        else:
            result = self._ewma_forecast(returns, horizon)

        if cache_key:
            self._garch_cache[cache_key] = (time.time(), result)

        return result

    def _garch_arch(self, returns: np.ndarray, horizon: int) -> np.ndarray:
        try:
            from arch import arch_model
            pct = returns * 100
            model   = arch_model(pct, vol="Garch", p=1, q=1, rescale=False)
            results = model.fit(disp="off", show_warning=False)
            var_fcast = results.forecast(horizon=horizon).variance.values[-1]
            # Variance en %² → vol annualisée en décimal
            return np.sqrt(np.maximum(var_fcast, 0) * 252) / 100
        except Exception as e:
            logger.debug(f"[GARCH] arch échoué ({e}) — fallback EWMA")
            return self._ewma_forecast(returns, horizon)

    @staticmethod
    def _ewma_forecast(returns: np.ndarray, horizon: int) -> np.ndarray:
        """EWMA(λ=0.94) — modèle RiskMetrics, robuste et rapide."""
        lam = 0.94
        var = float(np.var(returns[-20:])) if len(returns) >= 20 else 1e-4
        forecasts = []
        last_ret  = returns[-1] if len(returns) > 0 else 0.0
        for _ in range(horizon):
            var = lam * var + (1 - lam) * last_ret ** 2
            forecasts.append(var)
        return np.array([np.sqrt(v * 252) for v in forecasts])  # annualisé décimal

    # ──────────────────────────────────────────
    # STRADDLE ATM SYNTHÉTIQUE
    # ──────────────────────────────────────────

    def straddle_atm(self, S: float, sigma: float, T: float) -> StraddleAnalysis:
        """
        Straddle ATM synthétique = call ATM + put ATM.

        Les niveaux breakeven correspondent aux zones où un gros mouvement spot
        devient probable — utilisés comme targets ou filtres de signal.

        sigma : vol annualisée décimale
        T     : durée en années
        """
        call = self.black_scholes_greeks(S, S, T, sigma, "call")
        put  = self.black_scholes_greeks(S, S, T, sigma, "put")

        if call and put:
            cost = call.price + put.price
            gam  = call.gamma
            veg  = call.vega
        else:
            # Approximation : mouvement 1σ annualisé projeté sur T
            cost = 0.4 * sigma * np.sqrt(T) * S
            gam  = 0.4 / (S * sigma * np.sqrt(T) + 1e-10)
            veg  = S * np.sqrt(T) / 100

        return StraddleAnalysis(
            breakeven_up=round(S + cost, 5),
            breakeven_down=round(S - cost, 5),
            expected_move=round(cost, 5),
            expected_move_pct=round(cost / S * 100, 3),
            straddle_cost=round(cost, 5),
            gamma=round(gam, 7),
            vega=round(veg, 5),
        )

    # ──────────────────────────────────────────
    # RÉGIME DE VOLATILITÉ
    # ──────────────────────────────────────────

    def analyze_vol_regime(
        self,
        df: pd.DataFrame,
        cache_key: str = "",
    ) -> VolatilityRegime:
        """
        Analyse complète du régime de volatilité à partir de données OHLCV.

        Combine :
        - HV 20 barres (actuelle + moyenne historique)
        - GARCH 5 jours (avec cache 1h)
        - Term structure court/long terme (VIX-like)
        - Percentile de la vol dans sa distribution historique
        """
        closes  = df["close"]
        returns = np.log(closes / closes.shift(1)).dropna().values

        # ── Volatilité Historique ──
        hv_series = self.historical_volatility(closes, 20)
        hv_current = float(hv_series.dropna().iloc[-1]) if len(hv_series.dropna()) > 0 else 20.0
        hv_avg     = float(hv_series.dropna().mean()) if len(hv_series.dropna()) > 0 else 20.0

        # ── Percentile ──
        hv_hist   = hv_series.dropna()
        vol_pct   = (
            float(np.searchsorted(np.sort(hv_hist.values), hv_current)
                  / len(hv_hist) * 100)
            if len(hv_hist) > 10 else 50.0
        )

        # ── GARCH forecast ──
        if len(returns) >= 30:
            fcast   = self.garch_forecast(returns, horizon=5, cache_key=cache_key)
            garch_f = float(np.mean(fcast)) * 100   # → en %
        else:
            garch_f = hv_current

        # ── Term structure (VIX-like) : HV5 vs HV20 ──
        hv5  = float(self.historical_volatility(closes, 5).dropna().iloc[-1]) if len(closes) > 10 else hv_current
        hv20 = hv_current
        if np.isnan(hv5): hv5 = hv_current

        ratio = hv5 / (hv20 + 1e-10)
        if   ratio > 1.15: term_struct = "backwardation"   # vol court > long → stress
        elif ratio < 0.85: term_struct = "contango"         # vol court < long → calme
        else:              term_struct = "flat"

        # ── Classification du régime ──
        if   vol_pct > 90: regime = "vol_spike"
        elif vol_pct > 70: regime = "high_vol"
        elif vol_pct < 20: regime = "low_vol"
        else:              regime = "normal_vol"

        expanding    = garch_f > hv_current
        sigma_daily  = hv_current / (100 * np.sqrt(252))   # vol journalière décimale

        return VolatilityRegime(
            hv_current=round(hv_current, 2),
            hv_avg=round(hv_avg, 2),
            garch_forecast=round(garch_f, 2),
            term_structure=term_struct,
            regime=regime,
            vol_percentile=round(vol_pct, 1),
            expanding=expanding,
            sigma_daily=round(sigma_daily, 6),
        )

    # ──────────────────────────────────────────
    # TRAILING STOP BASÉ SUR GAMMA
    # ──────────────────────────────────────────

    def gamma_trailing_stop(
        self,
        entry:       float,
        current:     float,
        direction:   str,
        vol_regime:  VolatilityRegime,
        base_atr:    float,
    ) -> float:
        """
        Trailing stop dynamique inspiré du Gamma des options.

        Logique :
          - High vol (gamma élevé près ATM) → stop plus serré (on sécurise)
          - Low vol → stop plus large (le marché respire peu)
          - GARCH expansion → réduire la distance du stop
          - GARCH contraction → élargir légèrement

        Retourne le nouveau niveau de SL absolu.
        """
        # Facteur de vol : normalise le régime [0.7, 1.3]
        vol_factor = vol_regime.hv_current / max(vol_regime.hv_avg, 1.0)
        vol_factor = max(0.7, min(1.3, vol_factor))

        # GARCH : expansion → serrer le stop
        garch_ratio = vol_regime.garch_forecast / max(vol_regime.hv_current, 1.0)
        garch_adj   = 1.0 / max(garch_ratio, 0.5)   # expansion → ratio < 1 → serrer

        # ATR ajusté
        trailing_dist = base_atr * vol_factor * garch_adj * 1.5

        if direction == "buy":
            new_sl = current - trailing_dist
        else:
            new_sl = current + trailing_dist

        return round(new_sl, 5)

    # ──────────────────────────────────────────
    # FORMATAGE TELEGRAM
    # ──────────────────────────────────────────

    def format_vol_report(
        self,
        pair:        str,
        regime:      VolatilityRegime,
        greeks:      Optional[BSGreeks],
        straddle:    Optional[StraddleAnalysis],
    ) -> str:
        regime_map = {
            "low_vol":    "😴 Faible",
            "normal_vol": "📊 Normal",
            "high_vol":   "⚡ Élevé",
            "vol_spike":  "🔥 Spike",
        }
        ts_map = {
            "contango":      "📉 Contango (marché serein — vol CT < LT)",
            "backwardation": "📈 Backwardation (stress — vol CT > LT)",
            "flat":          "➡️ Flat (structure normale)",
        }
        garch_trend = "↑ expansion" if regime.expanding else "↓ contraction"

        greeks_block = ""
        if greeks:
            greeks_block = (
                f"\n{'─' * 30}\n"
                f"*Grecs ATM synthétiques (call 30j) :*\n"
                f"  Δ Delta  : `{greeks.delta:+.4f}`\n"
                f"  Γ Gamma  : `{greeks.gamma:.2e}`\n"
                f"  V Vega   : `{greeks.vega:+.5f}` / 1% vol\n"
                f"  Θ Theta  : `{greeks.theta:+.5f}` / jour\n"
                f"  Prix opt : `{greeks.price:.5f}`\n"
            )

        straddle_block = ""
        if straddle:
            straddle_block = (
                f"\n{'─' * 30}\n"
                f"*Zone Straddle ATM (mouvement attendu) :*\n"
                f"  ↑ Breakeven haut : `{straddle.breakeven_up:.5f}`\n"
                f"  ↓ Breakeven bas  : `{straddle.breakeven_down:.5f}`\n"
                f"  📏 ± `{straddle.expected_move_pct:.2f}%` du spot\n"
                f"  _Breakout au-delà → signal momentum fort_\n"
            )

        return (
            f"📉 *Analyse Volatilité — {pair}*\n"
            f"{'─' * 30}\n"
            f"{regime_map.get(regime.regime, '📊')} Régime : `{regime.regime.replace('_', ' ').title()}`\n"
            f"📊 HV actuelle : `{regime.hv_current:.1f}%` (moy: `{regime.hv_avg:.1f}%`)\n"
            f"🔮 GARCH 5j : `{regime.garch_forecast:.1f}%` ({garch_trend})\n"
            f"📐 Percentile vol : `{regime.vol_percentile:.0f}e`\n"
            f"🏗 Term Structure : {ts_map.get(regime.term_structure, '➡️ Flat')}\n"
            f"📅 σ journalière : `{regime.sigma_daily * 100:.3f}%`"
            f"{greeks_block}"
            f"{straddle_block}"
        )
