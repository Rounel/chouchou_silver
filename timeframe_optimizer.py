"""
timeframe_optimizer.py
Routage optimal du timeframe selon le régime de marché détecté.

Basé sur la matrice institutionnelle :
  Directionnels (trend)  → D1/H4 pour filtrer les manipulations intraday
  Non-directionnels      → H1/M30 pour capter les oscillations de range
  Accumulation/Distrib.  → D1/W1 pour le déploiement des mains fortes
  Participation          → H4/H1 pour confirmer les BOS et suivre le momentum
  Volatilité/Sentiment   → D1 pour l'analyse macro sur 21 jours
  SMC Flux (FVG/OB)      → M15/M10 pour l'exécution chirurgicale

Activé par TIMEFRAME_OPTIMIZER_ENABLED = True.
"""

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

import config

if TYPE_CHECKING:
    from market_regime import RegimeState

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Matrice régime → timeframes
# ──────────────────────────────────────────────────────────────

_REGIME_TIMEFRAME_MAP: dict = {
    # Directionnels
    "bullish_trend":     ("D1",  "H4"),
    "bearish_trend":     ("D1",  "H4"),
    # Non-directionnels
    "trading_range":     ("H1",  "M30"),
    "consolidation":     ("H1",  "M30"),
    # Cycles structurels SMC
    "accumulation":      ("D1",  "W1"),
    "distribution":      ("D1",  "W1"),
    "participation":     ("H4",  "H1"),
    # Volatilité / Sentiment
    "risk_on":           ("D1",  "H4"),
    "risk_off":          ("D1",  "H4"),
    "crisis":            ("D1",  "H4"),
    "steady_state":      ("H1",  "M30"),
    # SMC Flux
    "imbalance_bullish": ("M15", "M10"),
    "imbalance_bearish": ("M15", "M10"),
    "efficient_market":  ("M15", "M10"),
    # Régimes legacy (base 5)
    "panic":             ("D1",  "H4"),
    "range":             ("H1",  "M30"),
}

# Hiérarchie de compatibilité (TF courant → TF acceptables)
_TF_HIERARCHY: list = ["M1", "M5", "M10", "M15", "M30", "H1", "H4", "D1", "W1", "MN"]


# ──────────────────────────────────────────────────────────────
# Dataclass
# ──────────────────────────────────────────────────────────────

@dataclass
class TimeframeRecommendation:
    optimal_timeframe: str    # TF principal pour l'analyse structurelle
    filter_timeframe:  str    # TF de confirmation supérieure (HTF)
    regime_name:       str
    confidence:        float  # confiance du régime (0.0-1.0)


# ──────────────────────────────────────────────────────────────
# RegimeTimeframeRouter
# ──────────────────────────────────────────────────────────────

class RegimeTimeframeRouter:
    """
    Mappe un RegimeState vers le timeframe optimal et le timeframe de filtre.

    Intégration dans bot.py :
        router = RegimeTimeframeRouter()
        rec = router.route(regime)
        if not router.is_compatible(current_tf, regime):
            logger.warning(f"TF {current_tf} sous-optimal pour régime {regime.name}")
    """

    def route(self, regime: "RegimeState") -> TimeframeRecommendation:
        """
        Retourne la recommandation de timeframe pour le régime donné.
        Utilise preferred_timeframe du RegimeState si disponible,
        sinon consulte _REGIME_TIMEFRAME_MAP.
        """
        if not getattr(config, "TIMEFRAME_OPTIMIZER_ENABLED", False):
            return TimeframeRecommendation(
                optimal_timeframe="H1",
                filter_timeframe="H4",
                regime_name=regime.name,
                confidence=regime.confidence,
            )

        # Priorité : preferred_timeframe du régime (si REGIME_PREFERRED_TF_ENABLED)
        pref = getattr(regime, "preferred_timeframe", None)
        if pref and getattr(config, "REGIME_PREFERRED_TF_ENABLED", False):
            # Calculer le filtre HTF naturel
            filter_tf = self._next_higher_tf(pref)
            return TimeframeRecommendation(
                optimal_timeframe=pref,
                filter_timeframe=filter_tf,
                regime_name=regime.name,
                confidence=regime.confidence,
            )

        # Fallback vers la matrice statique
        pair = _REGIME_TIMEFRAME_MAP.get(regime.name, ("H1", "H4"))
        rec  = TimeframeRecommendation(
            optimal_timeframe=pair[0],
            filter_timeframe=pair[1],
            regime_name=regime.name,
            confidence=regime.confidence,
        )
        logger.debug(
            f"[TFOptimizer] {regime.name} → optimal={rec.optimal_timeframe} "
            f"filter={rec.filter_timeframe} conf={regime.confidence:.2f}"
        )
        return rec

    def is_compatible(
        self,
        current_tf: str,
        regime: "RegimeState",
    ) -> bool:
        """
        Retourne True si le TF courant est compatible avec la recommandation.
        Compatibilité souple : le TF courant peut être le TF optimal ou un TF
        inférieur d'au plus 2 niveaux.
        """
        if not getattr(config, "TIMEFRAME_OPTIMIZER_ENABLED", False):
            return True

        rec = self.route(regime)
        opt_idx = self._tf_rank(rec.optimal_timeframe)
        cur_idx = self._tf_rank(current_tf)

        # Compatible si : TF courant est ≤ optimal (exécution ok) ou = optimal
        # Incompatible si : TF courant est trop haut (perdrait la précision)
        # Tolérance : 2 niveaux de différence maximum
        compatible = abs(opt_idx - cur_idx) <= 2
        if not compatible:
            logger.debug(
                f"[TFOptimizer] TF incompatible : current={current_tf} "
                f"optimal={rec.optimal_timeframe} (régime={regime.name})"
            )
        return compatible

    @staticmethod
    def _tf_rank(tf: str) -> int:
        """Retourne l'indice de rang du TF dans la hiérarchie (plus bas = plus court)."""
        try:
            return _TF_HIERARCHY.index(tf)
        except ValueError:
            return 5  # H1 par défaut

    @staticmethod
    def _next_higher_tf(tf: str) -> str:
        """Retourne le TF immédiatement supérieur dans la hiérarchie."""
        try:
            idx = _TF_HIERARCHY.index(tf)
            return _TF_HIERARCHY[min(idx + 2, len(_TF_HIERARCHY) - 1)]
        except ValueError:
            return "H4"
