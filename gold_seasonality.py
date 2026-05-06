"""
gold_seasonality.py
Saisonnalité statistique de l'or (XAUUSD) — Strauss / Larry Williams / Bisette.

Trois niveaux de biais encodés depuis 15+ années de données :
  1. Mensuel    — cycles annuels (demande asiatique, fiscalité US, jours fériés)
  2. Jour/sem   — effet mardi de Larry Williams + vendredi d'unwinding
  3. TDM        — Trading Day of Month (début et fin de mois institutionnels)

API principale :
    seas = GoldSeasonality()
    score  = seas.get_score("XAUUSD", dt)            # float [-1, +1]
    factor = seas.confidence_modifier("buy", score)   # float [0.4, 1.4]
    ok     = seas.is_favorable("XAUUSD", "buy", dt)   # bool (hard gate optionnel)

Optionnel — décomposition statsmodels :
    score_decomp = seas.decompose_score(df, period=252)
    # Retourne la composante saisonnière normalisée à la date courante.
    # Nécessite statsmodels et ≥ 2×period barres.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, date, timezone
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

import config

if TYPE_CHECKING:
    from intermarket_analysis import IntermarketContext

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# BIAIS MENSUEL (annuel)
# Sources : analyses quantitatives 15 ans XAUUSD (2009-2024)
# Valeurs : score directionnel [-1, +1]
# Positif  = biais haussier statistique
# Négatif  = biais baissier statistique
# ──────────────────────────────────────────────────────────────

_MONTHLY_BIAS: dict[int, float] = {
    1:  +0.35,  # Janvier  : effet janvier, flux Asie / Moyen-Orient, Fed pivot hope
    2:  +0.30,  # Février  : demande indienne (saison des mariages), Nouvel An chinois
    3:  -0.10,  # Mars     : consolidation post-Q1, profit taking
    4:  -0.15,  # Avril    : deadline fiscale US (tax-season selling)
    5:  +0.05,  # Mai      : neutre / légèrement haussier
    6:  -0.05,  # Juin     : doldrums estivaux, faible liquidité
    7:  +0.15,  # Juillet  : début rallye estival, achats banques centrales
    8:  +0.40,  # Août     : pic rallye estival, demand asiatique (Diwali prep), Jackson Hole
    9:  -0.35,  # Septembre: "Fall Crash" — liquidation fin T3, réalloc. portefeuilles
    10: -0.25,  # Octobre  : continuation baissière, volatilité événementielle
    11: +0.25,  # Novembre : Diwali buying, rebond post-correction, year-end hedging
    12: +0.10,  # Décembre : mixte — window dressing vs tax-loss harvesting
}

# Biais par défaut pour les autres paires (plus faible signal)
_DEFAULT_MONTHLY_BIAS: dict[int, float] = {
    1: +0.10, 2: +0.10, 3: -0.05, 4: -0.05, 5: 0.0,
    6: -0.05, 7: +0.05, 8: +0.10, 9: -0.10, 10: -0.10,
    11: +0.05, 12: 0.0,
}


# ──────────────────────────────────────────────────────────────
# BIAIS JOUR DE LA SEMAINE (DOW)
# Larry Williams : l'or monte statistiquement le mardi (52 % des cas)
# Vendredi : unwinding avant week-end = biais baissier
# ──────────────────────────────────────────────────────────────

_DOW_BIAS: dict[int, float] = {
    0: -0.05,  # Lundi    : ouverture incertaine, gap risk
    1: +0.15,  # Mardi    : Larry Williams Tuesday effect (+52 % historique)
    2: +0.05,  # Mercredi : neutre / légèrement positif
    3:  0.00,  # Jeudi    : neutre
    4: -0.10,  # Vendredi : position unwinding, week-end gap risk
    5:  0.00,  # Samedi   : marché fermé
    6:  0.00,  # Dimanche : pre-open, léger positive bias Asian
}


# ──────────────────────────────────────────────────────────────
# BIAIS TDM (Trading Day of Month)
# Début de mois : afflux institutionnels (fonds, 401k, etc.)
# Fin de mois   : rebalancement, window dressing
# ──────────────────────────────────────────────────────────────

def _tdm_bias(tdm: int) -> float:
    """
    Retourne le biais TDM pour l'or.

    tdm : numéro du jour de trading dans le mois (1 = premier jour ouvré)
    """
    if tdm <= 3:
        return +0.20   # Début de mois : afflux institutionnels
    if tdm <= 7:
        return +0.08   # Early month : flows partiellement déployés
    if tdm <= 14:
        return  0.00   # Mid-month : neutre
    if tdm <= 18:
        return -0.05   # Mid-late : revue portefeuilles
    if tdm <= 21:
        return +0.05   # Pre-fin de mois
    return +0.20       # TDM ≥ 22 : fin de mois — rebalancement et window dressing


def _calc_tdm(dt: datetime) -> int:
    """
    Calcule le Trading Day of Month (TDM) à partir d'une date.
    Compte les jours ouvrés (lundi-vendredi) depuis le 1er du mois.
    """
    d = dt.date() if isinstance(dt, datetime) else dt
    count = 0
    for day in range(1, d.day + 1):
        candidate = date(d.year, d.month, day)
        if candidate.weekday() < 5:   # 0-4 = lundi-vendredi
            count += 1
    return max(1, count)


# ──────────────────────────────────────────────────────────────
# CLASSE PRINCIPALE
# ──────────────────────────────────────────────────────────────

class GoldSeasonality:
    """
    Score de saisonnalité composite pour l'or et autres actifs.

    Le score combine trois couches pondérées :
      monthly_weight × biais_mensuel
    + dow_weight     × biais_jour_semaine
    + tdm_weight     × biais_TDM

    Résultat normalisé dans [-1, +1].
    """

    # Paires pour lesquelles le biais XAUUSD s'applique pleinement
    GOLD_PAIRS = {"XAUUSD", "XAGUSD", "GC", "SI"}

    def __init__(
        self,
        monthly_weight: float = 0.55,   # Poids biais mensuel (dominant)
        dow_weight:     float = 0.25,   # Poids jour de la semaine
        tdm_weight:     float = 0.20,   # Poids TDM
    ):
        w_sum = monthly_weight + dow_weight + tdm_weight
        self.monthly_weight = monthly_weight / w_sum
        self.dow_weight     = dow_weight     / w_sum
        self.tdm_weight     = tdm_weight     / w_sum

    # ──────────────────────────────────────────
    # SCORE COMPOSITE
    # ──────────────────────────────────────────

    def get_score(
        self,
        pair: str,
        dt: Optional[datetime] = None,
    ) -> float:
        """
        Retourne le score de saisonnalité ∈ [-1, +1] pour la paire et la date.

        Positif  → biais haussier saisonnier
        Négatif  → biais baissier saisonnier
        Proche 0 → pas de biais statistique clair
        """
        if dt is None:
            dt = datetime.now(timezone.utc)

        is_gold = pair.upper() in self.GOLD_PAIRS

        monthly = (
            _MONTHLY_BIAS.get(dt.month, 0.0) if is_gold
            else _DEFAULT_MONTHLY_BIAS.get(dt.month, 0.0)
        )
        dow    = _DOW_BIAS.get(dt.weekday(), 0.0) if is_gold else 0.0
        tdm    = _tdm_bias(_calc_tdm(dt)) if is_gold else 0.0

        score = (
            self.monthly_weight * monthly
            + self.dow_weight   * dow
            + self.tdm_weight   * tdm
        )

        # Normaliser dans [-1, +1]
        score = float(np.clip(score, -1.0, 1.0))
        logger.debug(
            f"[Seasonal] {pair} {dt.strftime('%Y-%m-%d %a TDM?')} | "
            f"monthly={monthly:+.2f} dow={dow:+.2f} tdm={tdm:+.2f} "
            f"→ score={score:+.3f}"
        )
        return score

    def get_components(
        self,
        pair: str,
        dt: Optional[datetime] = None,
    ) -> dict:
        """
        Retourne les composantes détaillées du score (pour logs / debug).
        """
        if dt is None:
            dt = datetime.now(timezone.utc)
        is_gold = pair.upper() in self.GOLD_PAIRS
        tdm_val = _calc_tdm(dt)
        return {
            "month":          dt.month,
            "month_name":     dt.strftime("%B"),
            "dow":            dt.weekday(),
            "dow_name":       dt.strftime("%A"),
            "tdm":            tdm_val,
            "monthly_bias":   _MONTHLY_BIAS.get(dt.month, 0.0) if is_gold else 0.0,
            "dow_bias":       _DOW_BIAS.get(dt.weekday(), 0.0) if is_gold else 0.0,
            "tdm_bias":       _tdm_bias(tdm_val) if is_gold else 0.0,
            "score":          self.get_score(pair, dt),
        }

    # ──────────────────────────────────────────
    # MODIFICATEUR DE CONFIANCE
    # ──────────────────────────────────────────

    def confidence_modifier(
        self,
        direction: str,
        score: float,
        intermarket_ctx: "Optional[IntermarketContext]" = None,
    ) -> float:
        """
        Convertit un score saisonnier en multiplicateur de confiance [0.40, 1.40].

        • Score aligné fort  (|score| > 0.25) → ×1.25 – ×1.40
        • Score aligné faible                 → ×1.05 – ×1.20
        • Score neutre       (|score| < 0.05) → ×1.00
        • Score opposé faible                 → ×0.75 – ×0.90
        • Score opposé fort  (|score| > 0.25) → ×0.40 – ×0.60

        Si intermarket_ctx fourni et SEASONAL_INTERMARKET_ENABLED : nudge macro ±0.2×gold_bias_weight.
        """
        aligned_score = score if direction == "buy" else -score

        if aligned_score > 0:
            factor = 1.0 + min(0.40, aligned_score * 1.2)
        else:
            factor = 1.0 + max(-0.60, aligned_score * 1.5)

        if (
            intermarket_ctx is not None
            and getattr(intermarket_ctx, "available", False)
            and getattr(config, "SEASONAL_INTERMARKET_ENABLED", False)
        ):
            macro_bias = getattr(intermarket_ctx, "gold_bias_weight", 0.0)
            aligned_macro = macro_bias if direction == "buy" else -macro_bias
            factor += aligned_macro * 0.2

        return round(float(np.clip(factor, 0.40, 1.40)), 3)

    # ──────────────────────────────────────────
    # GATE (vérification binaire)
    # ──────────────────────────────────────────

    def is_favorable(
        self,
        pair: str,
        direction: str,
        dt: Optional[datetime] = None,
        threshold: float = -0.30,
    ) -> bool:
        """
        Retourne True si la saisonnalité n'est pas fortement défavorable.

        Utilisé comme hard gate (rejet) seulement si le score aligné
        tombe en-dessous du seuil (ex: -0.30 = biais fort dans l'autre sens).

        threshold=-0.30 : rejette seulement les périodes historiquement très
        défavorables (ex: BUY en septembre/octobre sur l'or).
        """
        score = self.get_score(pair, dt)
        aligned = score if direction == "buy" else -score
        return aligned >= threshold

    # ──────────────────────────────────────────
    # CORRÉLATION MACRO OR (Module 10)
    # ──────────────────────────────────────────

    def get_correlation_bias(
        self,
        pair: str,
        intermarket_ctx: "Optional[IntermarketContext]",
        dt: Optional[datetime] = None,
    ) -> float:
        """
        Score composite [-1, +1] combinant saisonnalité + contexte intermarket.

        Dégradation gracieuse si ctx absent ou SEASONAL_INTERMARKET_ENABLED=False.
        Pondération macro : DXY×(-0.4) + yield×(-0.3) + risk×(+0.3).
        """
        base = self.get_score(pair, dt)

        if not getattr(config, "SEASONAL_INTERMARKET_ENABLED", False):
            return base
        if intermarket_ctx is None or not getattr(intermarket_ctx, "available", False):
            return base

        # DXY inverse : baissier DXY → positif pour l'or
        dxy_trend = getattr(intermarket_ctx, "dxy_trend", "neutral")
        if dxy_trend == "bearish":
            dxy_contrib = +0.4
        elif dxy_trend == "bullish":
            dxy_contrib = -0.4
        else:
            dxy_contrib = 0.0

        # Yield spread
        yield_bias = getattr(intermarket_ctx, "yield_spread_bias", "neutral")
        if yield_bias == "gold_positive":
            yield_contrib = +0.3
        elif yield_bias == "gold_negative":
            yield_contrib = -0.3
        else:
            yield_contrib = 0.0

        # Risk sentiment : risk_off → refuge vers l'or
        risk = getattr(intermarket_ctx, "risk_sentiment", "neutral")
        if risk == "risk_off":
            risk_contrib = +0.3
        elif risk == "risk_on":
            risk_contrib = -0.1
        else:
            risk_contrib = 0.0

        macro_score = dxy_contrib * 0.4 + yield_contrib * 0.3 + risk_contrib * 0.3
        combined = base * 0.5 + macro_score * 0.5
        return round(float(np.clip(combined, -1.0, 1.0)), 4)

    def central_bank_accumulation_score(
        self,
        df_monthly: "Optional[pd.DataFrame]" = None,
    ) -> float:
        """
        Proxy d'accumulation banque centrale : momentum mensuel glissant sur 3 mois.

        Retourne 0.0 si SEASONAL_CB_ACCUMULATION_ENABLED=False ou données insuffisantes.
        Résultat ∈ [-1, +1].
        """
        if not getattr(config, "SEASONAL_CB_ACCUMULATION_ENABLED", False):
            return 0.0
        if df_monthly is None or len(df_monthly) < 3:
            return 0.0

        closes = df_monthly["close"].astype(float).values
        ret = (closes[-1] - closes[-3]) / (abs(closes[-3]) + 1e-10)
        return round(float(np.clip(ret * 5.0, -1.0, 1.0)), 4)

    def opportunity_cost_filter(
        self,
        direction: str,
        intermarket_ctx: "Optional[IntermarketContext]",
    ) -> bool:
        """
        Filtre coût d'opportunité : bloque BUY si spread de taux défavorable à l'or.

        Retourne True (autorisé) si :
          - SEASONAL_OPP_COST_FILTER_ENABLED = False
          - intermarket_ctx absent ou unavailable
          - direction != "buy"
          - yield_spread_bias != "gold_negative"
        Retourne False (bloque) uniquement si BUY avec yield_spread_bias="gold_negative".
        """
        if not getattr(config, "SEASONAL_OPP_COST_FILTER_ENABLED", False):
            return True
        if intermarket_ctx is None or not getattr(intermarket_ctx, "available", False):
            return True

        yield_bias = getattr(intermarket_ctx, "yield_spread_bias", "neutral")
        if direction == "buy" and yield_bias == "gold_negative":
            logger.debug("[Seasonal] opportunity_cost_filter : BUY bloqué (yield_spread_bias=gold_negative)")
            return False
        return True

    # ──────────────────────────────────────────
    # DÉCOMPOSITION SAISONNIÈRE (statsmodels)
    # ──────────────────────────────────────────

    @staticmethod
    def decompose_score(
        df: pd.DataFrame,
        period: int = 252,
        model: str = "multiplicative",
    ) -> float:
        """
        Décompose la série de closes avec statsmodels seasonal_decompose
        et retourne la composante saisonnière normalisée à la dernière barre.

        Modèle multiplicatif recommandé pour l'or (volatilité proportionnelle
        au niveau de prix — Strauss §4.2).

        Retourne un score ∈ [-1, +1] : la composante saisonnière normalisée
        par rapport à sa plage historique (min-max scaling).

        Retourne 0.0 si données insuffisantes ou statsmodels absent.
        """
        needed = period * 2
        if df is None or len(df) < needed:
            return 0.0

        try:
            from statsmodels.tsa.seasonal import seasonal_decompose as _sd
        except ImportError:
            logger.debug("[Seasonal] statsmodels absent — decompose désactivé")
            return 0.0

        try:
            closes = df["close"].astype(float).dropna()
            if closes.min() <= 0:
                model = "additive"   # Multiplicatif impossible si prix ≤ 0

            result = _sd(closes, model=model, period=period, extrapolate_trend="freq")
            seasonal = result.seasonal.dropna()

            if len(seasonal) == 0:
                return 0.0

            s_min = float(seasonal.min())
            s_max = float(seasonal.max())
            s_range = s_max - s_min

            if s_range < 1e-10:
                return 0.0

            # Normaliser dans [-1, +1]
            last_val = float(seasonal.iloc[-1])
            normalized = 2.0 * (last_val - s_min) / s_range - 1.0
            return float(np.clip(normalized, -1.0, 1.0))

        except Exception as e:
            logger.debug(f"[Seasonal] Erreur decompose : {e}")
            return 0.0

    # ──────────────────────────────────────────
    # RAPPORT TEXTUEL
    # ──────────────────────────────────────────

    def report(self, pair: str, dt: Optional[datetime] = None) -> str:
        """Retourne un résumé lisible du contexte saisonnier."""
        if dt is None:
            dt = datetime.now(timezone.utc)
        c = self.get_components(pair, dt)
        score = c["score"]
        bias_str = (
            "Fortement haussier" if score > 0.25 else
            "Legèrement haussier" if score > 0.05 else
            "Neutre" if score > -0.05 else
            "Légèrement baissier" if score > -0.25 else
            "Fortement baissier"
        )
        return (
            f"Saisonnalité {pair} — {dt.strftime('%Y-%m-%d')} | "
            f"Mois: {c['month_name']} ({c['monthly_bias']:+.2f}) | "
            f"Jour: {c['dow_name']} ({c['dow_bias']:+.2f}) | "
            f"TDM={c['tdm']} ({c['tdm_bias']:+.2f}) | "
            f"Score={score:+.3f} [{bias_str}]"
        )
