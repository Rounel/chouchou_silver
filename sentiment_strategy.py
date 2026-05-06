"""
sentiment_strategy.py
Analyse de Sentiment multicouche — filtre et confirmateur de signaux.

Couches (ordre de priorité) :
  1. AISentimentAnalyzer  — FinBERT (local) ou GPT-4 (API)
  2. MLSentimentClassifier — RandomForest + TF-IDF
  3. TextBlob              — analyse de polarité
  4. Dictionnaire de mots-clés financiers FR/EN (fallback toujours disponible)

Fusion :
  - Pondération exponentielle temporelle (recent = poids élevé)
  - Vote pondéré entre couches disponibles
  - Biais et sarcasme détectés par ai_sentiment
  - Ne bloque jamais un trade seul : réduit/augmente seulement la confiance

Règle fondamentale : le sentiment VALIDE, il ne trade pas seul.
"""

import math
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Imports optionnels (couches avancées)
# ──────────────────────────────────────────────────────────────
try:
    from ai_sentiment import AISentimentAnalyzer, AISentimentResult
    _ai_analyzer = AISentimentAnalyzer()
    _HAS_AI = True
except Exception:
    _HAS_AI = False
    _ai_analyzer = None

try:
    from ml_sentiment import MLSentimentClassifier, MLSentimentResult
    _ml_classifier = MLSentimentClassifier()
    _HAS_ML = True
except Exception:
    _HAS_ML = False
    _ml_classifier = None

# VADER (NLTK) — spécialisé réseaux sociaux et textes courts
try:
    import nltk as _nltk
    from nltk.sentiment import SentimentIntensityAnalyzer as _SIA
    try:
        _vader = _SIA()
    except LookupError:
        _nltk.download("vader_lexicon", quiet=True)
        _vader = _SIA()
    _HAS_VADER = True
except Exception:
    _HAS_VADER = False
    _vader = None


# ──────────────────────────────────────────────────────────────
# Structures de données
# ──────────────────────────────────────────────────────────────

@dataclass
class SentimentResult:
    score:           float              # −1.0 … +1.0
    signal:          str                # "BUY" | "SELL" | "HOLD"
    headlines_count: int
    summary:         str
    engine:          str                # moteur(s) utilisé(s)
    confidence:      float = 0.0        # 0.0 … 1.0
    bias_flags:      List[str] = field(default_factory=list)
    layer_scores:    dict = field(default_factory=dict)  # détail par couche


# ──────────────────────────────────────────────────────────────
# Pondération temporelle (partagée)
# ──────────────────────────────────────────────────────────────

def _time_weight(ts: datetime, half_life_hours: float = 6.0) -> float:
    now = datetime.now(tz=timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    age_h = max(0.0, (now - ts).total_seconds() / 3600.0)
    return math.exp(-math.log(2) * age_h / half_life_hours)


# ──────────────────────────────────────────────────────────────
# Classe principale
# ──────────────────────────────────────────────────────────────

class SentimentStrategy:
    """
    Filtre de sentiment multi-couches.

    Règle : le sentiment réduit ou augmente la confiance du signal
    technique, il ne génère jamais un signal de trading à lui seul.
    """

    BUY_THRESHOLD  =  0.08
    SELL_THRESHOLD = -0.08

    # Poids des couches (somme = 1.0)
    _LAYER_WEIGHTS = {
        "ai":       0.45,
        "ml":       0.25,
        "vader":    0.15,   # VADER spécialisé réseaux sociaux
        "textblob": 0.10,
        "keywords": 0.05,
    }

    # Dictionnaire de mots-clés financiers (fallback toujours dispo)
    _BULLISH = {
        "rally", "surge", "gains", "rises", "bullish", "record", "high",
        "growth", "strong", "positive", "beat", "outperform", "breakout",
        "recovery", "rebound", "upgrade", "expansion", "optimism", "hawkish",
        "hausse", "montée", "haussier", "progression", "rebond",
        "croissance", "fort", "positif", "reprise",
    }
    _BEARISH = {
        "crash", "falls", "drops", "slumps", "bearish", "loss", "miss",
        "weak", "negative", "underperform", "breakdown", "selloff",
        "recession", "downgrade", "contraction", "concern", "risk", "dovish",
        "baisse", "chute", "baissier", "recul", "effondrement",
        "faible", "négatif", "récession", "risque",
    }

    def __init__(
        self,
        buy_threshold:  float = BUY_THRESHOLD,
        sell_threshold: float = SELL_THRESHOLD,
        enabled:        bool  = True,
        half_life_hours: float = 6.0,
    ):
        self.buy_threshold   = buy_threshold
        self.sell_threshold  = sell_threshold
        self.enabled         = enabled
        self.half_life_hours = half_life_hours
        self._has_textblob   = self._check_textblob()

    # ──────────────────────────────────────────
    # Couche 3 : VADER (NLTK) — réseaux sociaux
    # ──────────────────────────────────────────

    def _score_vader(self, text: str) -> Optional[float]:
        """
        Score VADER compound : −1.0 … +1.0.
        Spécialisé pour les textes courts (tweets, titres), gère les majuscules,
        les émoticônes et la ponctuation de façon nativement optimisée.
        """
        if not _HAS_VADER or _vader is None:
            return None
        try:
            return float(_vader.polarity_scores(text)["compound"])
        except Exception:
            return None

    # ──────────────────────────────────────────
    # Couche 4 : TextBlob
    # ──────────────────────────────────────────

    @staticmethod
    def _check_textblob() -> bool:
        try:
            from textblob import TextBlob  # noqa
            return True
        except ImportError:
            return False

    def _score_textblob(self, text: str) -> Optional[float]:
        if not self._has_textblob:
            return None
        try:
            from textblob import TextBlob
            return float(TextBlob(text).sentiment.polarity)
        except Exception:
            return None

    # ──────────────────────────────────────────
    # Couche 5 : Mots-clés (fallback toujours dispo)
    # ──────────────────────────────────────────

    def _score_keywords(self, text: str) -> float:
        words = set(text.lower().split())
        bull  = len(words & self._BULLISH)
        bear  = len(words & self._BEARISH)
        total = bull + bear
        return (bull - bear) / total if total else 0.0

    def score_text(self, text: str) -> float:
        """Score brut pour un seul titre (VADER → TextBlob → keywords)."""
        s = self._score_vader(text)
        if s is not None:
            return s
        s = self._score_textblob(text)
        return s if s is not None else self._score_keywords(text)

    # ──────────────────────────────────────────
    # Pondération temporelle sur liste de textes
    # ──────────────────────────────────────────

    def _weighted_basic_score(
        self,
        headlines: List[str],
        timestamps: Optional[List[datetime]],
    ) -> Tuple[float, str]:
        """
        Score agrégé VADER + TextBlob + Keywords avec pondération temporelle.
        Retourne (score, label_du_moteur_principal_utilisé).
        """
        now = datetime.now(tz=timezone.utc)
        if timestamps is None or len(timestamps) != len(headlines):
            timestamps = [now] * len(headlines)

        vd_pairs: List[Tuple[float, float]] = []
        tb_pairs: List[Tuple[float, float]] = []
        kw_pairs: List[Tuple[float, float]] = []
        weights: List[float] = []

        for h, ts in zip(headlines, timestamps):
            w = _time_weight(ts, self.half_life_hours)
            weights.append(w)
            kw_pairs.append((self._score_keywords(h), w))

            vd = self._score_vader(h)
            if vd is not None:
                vd_pairs.append((vd, w))

            tb = self._score_textblob(h)
            if tb is not None:
                tb_pairs.append((tb, w))

        total_w = sum(weights) or 1.0

        def _agg(pairs):
            return sum(s * w for s, w in pairs) / total_w if pairs else None

        vd_agg = _agg(vd_pairs)
        tb_agg = _agg(tb_pairs)
        kw_agg = _agg(kw_pairs)

        # Fusion pondérée des couches disponibles
        num, den, engines = 0.0, 0.0, []
        if vd_agg is not None:
            w = self._LAYER_WEIGHTS["vader"]
            num += vd_agg * w;  den += w;  engines.append("vader")
        if tb_agg is not None:
            w = self._LAYER_WEIGHTS["textblob"]
            num += tb_agg * w;  den += w;  engines.append("textblob")
        w = self._LAYER_WEIGHTS["keywords"]
        num += kw_agg * w;  den += w;  engines.append("keywords")

        final = (num / den) if den > 0 else kw_agg
        engine_label = engines[0] if engines else "keywords"

        return round(float(final), 4), engine_label

    # ──────────────────────────────────────────
    # ANALYSE AGRÉGÉE MULTI-COUCHES
    # ──────────────────────────────────────────

    def analyze(
        self,
        headlines:  List[str],
        pair:       str = "",
        timestamps: Optional[List[datetime]] = None,
    ) -> SentimentResult:
        """
        Analyse une liste de titres et retourne un résultat agrégé.

        headlines  : titres de news / événements
        pair       : paire concernée (pour les logs)
        timestamps : horodatages UTC des titres (pour pondération temporelle)
        """
        if not self.enabled:
            return SentimentResult(
                score=0.0, signal="HOLD", headlines_count=0,
                summary="Sentiment désactivé", engine="disabled",
            )

        if not headlines:
            return SentimentResult(
                score=0.0, signal="HOLD", headlines_count=0,
                summary="Aucun titre — sentiment neutre", engine="empty",
            )

        layer_scores:  dict       = {}
        layer_weights: dict       = {}
        all_bias_flags: List[str] = []
        engines_used:  List[str]  = []

        # ── Couche 1 : IA (FinBERT / GPT) ──
        ai_score: Optional[float] = None
        ai_conf  = 0.0
        if _HAS_AI and _ai_analyzer is not None:
            try:
                ai_res   = _ai_analyzer.analyze(headlines, timestamps, pair)
                ai_score = ai_res.score
                ai_conf  = ai_res.confidence
                all_bias_flags.extend(ai_res.bias_flags)
                layer_scores["ai"]   = ai_score
                layer_weights["ai"]  = self._LAYER_WEIGHTS["ai"] * (0.5 + 0.5 * ai_conf)
                engines_used.append(ai_res.engine)
            except Exception as exc:
                logger.debug(f"[Sentiment] Couche AI échouée : {exc}")

        # ── Couche 2 : ML (RandomForest) ──
        ml_score: Optional[float] = None
        if _HAS_ML and _ml_classifier is not None:
            try:
                ml_res   = _ml_classifier.predict(headlines)
                ml_score = ml_res.score
                layer_scores["ml"]  = ml_score
                layer_weights["ml"] = self._LAYER_WEIGHTS["ml"] * (0.5 + 0.5 * ml_res.confidence)
                engines_used.append("random_forest")
            except Exception as exc:
                logger.debug(f"[Sentiment] Couche ML échouée : {exc}")

        # ── Couches 3 & 4 : TextBlob + Keywords ──
        basic_score, basic_engine = self._weighted_basic_score(headlines, timestamps)
        layer_scores["basic"]  = basic_score
        layer_weights["basic"] = (
            self._LAYER_WEIGHTS["textblob"] if basic_engine == "textblob"
            else self._LAYER_WEIGHTS["keywords"]
        )
        engines_used.append(basic_engine)

        # ── Fusion pondérée ──
        total_score  = 0.0
        total_weight = 0.0

        if ai_score is not None:
            w = layer_weights.get("ai", 0)
            total_score  += ai_score * w
            total_weight += w

        if ml_score is not None:
            w = layer_weights.get("ml", 0)
            total_score  += ml_score * w
            total_weight += w

        w = layer_weights.get("basic", 0)
        total_score  += basic_score * w
        total_weight += w

        agg = (total_score / total_weight) if total_weight > 0 else basic_score
        agg = max(-1.0, min(1.0, agg))

        # ── Signal ──
        if agg > self.buy_threshold:
            signal = "BUY"
        elif agg < self.sell_threshold:
            signal = "SELL"
        else:
            signal = "HOLD"

        # ── Confiance agrégée ──
        n_layers  = sum(1 for v in [ai_score, ml_score, basic_score] if v is not None)
        confidence = round(min(1.0, 0.30 + n_layers * 0.20 + abs(agg) * 0.20), 3)

        engine_str = " + ".join(engines_used) if engines_used else "keywords"
        summary    = (
            f"Sentiment {pair}: score={agg:+.3f} | {signal} "
            f"| {len(headlines)} titre(s) | [{engine_str}]"
        )
        logger.info(f"[Sentiment] {summary}")

        return SentimentResult(
            score=round(agg, 4),
            signal=signal,
            headlines_count=len(headlines),
            summary=summary,
            engine=engine_str,
            confidence=confidence,
            bias_flags=all_bias_flags[:5],
            layer_scores=layer_scores,
        )

    # ──────────────────────────────────────────
    # FILTRE DE COHÉRENCE
    # ──────────────────────────────────────────

    def is_aligned(self, direction: str, result: SentimentResult) -> bool:
        """
        Vérifie si le sentiment est aligné avec la direction du trade.
        HOLD = neutre → ne bloque pas.
        """
        if result.signal == "HOLD":
            return True
        if direction == "buy"  and result.signal == "BUY":
            return True
        if direction == "sell" and result.signal == "SELL":
            return True
        return False

    def confidence_modifier(self, direction: str, result: SentimentResult) -> float:
        """
        Retourne un multiplicateur de confiance [0.45 — 1.25].

        Aligné fort   → ×1.25
        Aligné faible → ×1.10
        Neutre        → ×1.00
        Opposé faible → ×0.75
        Opposé fort   → ×0.45
        """
        if result.signal == "HOLD" or not self.enabled:
            return 1.0

        aligned = self.is_aligned(direction, result)
        strength = abs(result.score)  # 0.0 … 1.0

        if aligned:
            return min(1.25, 1.0 + strength * 0.35)
        else:
            return max(0.45, 1.0 - strength * 0.65)
