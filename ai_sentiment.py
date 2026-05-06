"""
ai_sentiment.py
Analyse de sentiment avancée par IA : FinBERT (local) + Grok (API fallback).

Ordre de priorité :
  1. FinBERT (transformers HuggingFace) — local, gratuit, spécialisé finance
  2. Grok xAI (grok-3-mini)             — cloud, API compatible OpenAI, accès X natif
  3. Dégradation gracieuse              — retourne neutral si les deux échouent

Grok remplace OpenAI :
  - API 100% compatible (même SDK openai, seul base_url change)
  - Accès natif aux posts X/Twitter (live search intégré)
  - Tier gratuit généreux, moins cher que GPT-4
  - Variable d'environnement : GROK_API_KEY

Fonctionnalités :
  - Pondération temporelle exponentielle (récent = poids élevé)
  - Gestion du biais et du sarcasme (heuristiques)
  - Score normalisé −1.0 … +1.0 avec confiance
"""

import os
import math
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Dict

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Dépendances optionnelles
# ──────────────────────────────────────────────────────────────
try:
    from transformers import pipeline as hf_pipeline
    _HAS_TRANSFORMERS = True
except ImportError:
    _HAS_TRANSFORMERS = False
    logger.info("[AISentiment] transformers non installé — FinBERT désactivé")

# Détection backend disponible : TensorFlow prioritaire, PyTorch en fallback
_TF_BACKEND = False
_PT_BACKEND = False
try:
    import tensorflow as _tf  # noqa
    _TF_BACKEND = True
except ImportError:
    pass
if not _TF_BACKEND:
    try:
        import torch as _torch  # noqa
        _PT_BACKEND = True
    except ImportError:
        pass

# SDK openai utilisé pour Grok (API compatible)
try:
    import openai as _openai_sdk
    _HAS_OPENAI_SDK = True
except ImportError:
    _HAS_OPENAI_SDK = False
    logger.info("[AISentiment] openai SDK non installé — Grok désactivé")

# ──────────────────────────────────────────────────────────────
# Constantes Grok
# ──────────────────────────────────────────────────────────────
_GROK_BASE_URL     = "https://api.x.ai/v1"
_GROK_MODEL_FAST   = "grok-3-mini"   # rapide, économique
_GROK_MODEL_FULL   = "grok-3"        # plus puissant (optionnel)

# ──────────────────────────────────────────────────────────────
# Structures de données
# ──────────────────────────────────────────────────────────────

@dataclass
class TimedHeadline:
    text:      str
    timestamp: datetime
    weight:    float = 1.0


@dataclass
class AISentimentResult:
    score:      float        # −1.0 … +1.0
    label:      str          # "bullish" | "bearish" | "neutral"
    confidence: float        # 0.0 … 1.0
    engine:     str          # "finbert" | "grok" | "degraded"
    n_items:    int
    bias_flags: List[str] = field(default_factory=list)
    detail:     Dict[str, float] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────
# Heuristiques biais / sarcasme
# ──────────────────────────────────────────────────────────────

_SARCASM_MARKERS = [
    "oh great", "yeah right", "brilliant move", "what could go wrong",
    "sure that will work", "because that worked so well", "wow amazing",
]

_NEGATION_PAIRS = [
    ("not bullish", -1), ("not bearish", 1),
    ("failed to rally", -1), ("failed to drop", 1),
    ("disappoints", -1), ("misses estimates", -1),
    ("beats estimates", 1), ("exceeds expectations", 1),
]


def _detect_bias(text: str) -> List[str]:
    flags = []
    lower = text.lower()
    for marker in _SARCASM_MARKERS:
        if marker in lower:
            flags.append(f"sarcasme: '{marker}'")
    for phrase, _ in _NEGATION_PAIRS:
        if phrase in lower:
            flags.append(f"négation: '{phrase}'")
    bull = {"rally", "surge", "rise", "gain", "up", "strong", "bull"}
    bear = {"fall", "drop", "plunge", "loss", "down", "weak", "bear"}
    words = set(lower.split())
    if bull & words and bear & words:
        flags.append("signal ambigu (mots haussiers et baissiers)")
    return flags


def _apply_negation_correction(text: str, raw_score: float) -> float:
    lower = text.lower()
    for phrase, direction in _NEGATION_PAIRS:
        if phrase in lower:
            raw_score = raw_score * 0.7 + direction * 0.3
    return max(-1.0, min(1.0, raw_score))


# ──────────────────────────────────────────────────────────────
# Pondération temporelle exponentielle
# ──────────────────────────────────────────────────────────────

def _time_weight(ts: datetime, half_life_hours: float = 6.0) -> float:
    now = datetime.now(tz=timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    age_h = max(0.0, (now - ts).total_seconds() / 3600.0)
    return math.exp(-math.log(2) * age_h / half_life_hours)


# ──────────────────────────────────────────────────────────────
# FinBERT (local) — TensorFlow prioritaire, PyTorch fallback
# ──────────────────────────────────────────────────────────────

_finbert_pipeline = None
_finbert_loaded   = False
_finbert_backend  = "none"


def _load_finbert():
    global _finbert_pipeline, _finbert_loaded, _finbert_backend
    if _finbert_loaded:
        return
    if not _HAS_TRANSFORMERS:
        _finbert_loaded = True
        return

    model_id = "ProsusAI/finbert"

    if _TF_BACKEND:
        try:
            from transformers import BertTokenizer, TFBertForSequenceClassification
            import tensorflow as tf

            _tok   = BertTokenizer.from_pretrained(model_id)
            _model = TFBertForSequenceClassification.from_pretrained(model_id, num_labels=3)

            def _tf_infer(texts):
                inputs = _tok(texts, padding=True, truncation=True,
                              return_tensors="tf", max_length=512)
                proba  = tf.nn.softmax(_model(**inputs).logits, axis=-1).numpy()
                return proba  # (N, 3) — 0=positive, 1=negative, 2=neutral

            _finbert_pipeline = _tf_infer
            _finbert_backend  = "tensorflow"
            logger.info("[AISentiment] FinBERT chargé (TensorFlow)")
            _finbert_loaded = True
            return
        except Exception as exc:
            logger.warning(f"[AISentiment] FinBERT TF échoué : {exc}")

    if not _TF_BACKEND or _PT_BACKEND:
        try:
            _finbert_pipeline = hf_pipeline(
                "text-classification", model=model_id, tokenizer=model_id,
                top_k=None, device=-1, truncation=True, max_length=512,
            )
            _finbert_backend = "pytorch"
            logger.info("[AISentiment] FinBERT chargé (PyTorch)")
        except Exception as exc:
            logger.warning(f"[AISentiment] FinBERT PyTorch échoué : {exc}")

    _finbert_loaded = True


_FINBERT_STR = {"positive": 1.0, "negative": -1.0, "neutral": 0.0}
_FINBERT_IDX = {0: 1.0, 1: -1.0, 2: 0.0}


def _score_finbert(text: str) -> Optional[float]:
    _load_finbert()
    if _finbert_pipeline is None:
        return None
    try:
        if _finbert_backend == "tensorflow":
            proba = _finbert_pipeline([text[:512]])[0]
            return float(sum(_FINBERT_IDX[i] * float(proba[i]) for i in range(len(proba))))
        else:
            results = _finbert_pipeline(text[:512])
            items   = results[0] if isinstance(results[0], list) else results
            return float(sum(_FINBERT_STR.get(r["label"].lower(), 0.0) * r["score"] for r in items))
    except Exception as exc:
        logger.debug(f"[FinBERT] '{text[:40]}': {exc}")
        return None


# ──────────────────────────────────────────────────────────────
# Grok xAI — remplace OpenAI (même SDK, base_url différente)
# ──────────────────────────────────────────────────────────────

_GROK_SYSTEM_PROMPT = """You are an expert financial market analyst.
Analyze the sentiment of the following financial news headlines and return a JSON object:
{
  "score": <float from -10 (very bearish) to +10 (very bullish)>,
  "label": <"bullish" | "bearish" | "neutral">,
  "confidence": <float 0 to 1>,
  "reasoning": <brief explanation, max 20 words>
}
Only output valid JSON, no other text."""


def _score_grok(
    headlines: List[str],
    api_key:   str,
    model:     str = _GROK_MODEL_FAST,
) -> Optional[float]:
    """
    Envoie un batch de titres à Grok (xAI) et retourne un score −1…+1.

    Utilise l'API compatible OpenAI de xAI :
      base_url = https://api.x.ai/v1
      model    = grok-3-mini  (fast) ou grok-3 (full)
    """
    if not _HAS_OPENAI_SDK or not api_key:
        return None

    import json as _json

    batch = "\n".join(f"- {h}" for h in headlines[:20])
    try:
        client = _openai_sdk.OpenAI(
            api_key=api_key,
            base_url=_GROK_BASE_URL,
        )
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _GROK_SYSTEM_PROMPT},
                {"role": "user",   "content": batch},
            ],
            temperature=0.1,
            max_tokens=200,
            response_format={"type": "json_object"},
        )
        raw  = resp.choices[0].message.content or "{}"
        data = _json.loads(raw)
        raw_score = float(data.get("score", 0)) / 10.0   # −10…+10 → −1…+1
        return max(-1.0, min(1.0, raw_score))

    except Exception as exc:
        logger.warning(f"[AISentiment] Grok échoué : {exc}")
        return None


# ──────────────────────────────────────────────────────────────
# Interface publique
# ──────────────────────────────────────────────────────────────

class AISentimentAnalyzer:
    """
    Analyseur de sentiment multicouche (FinBERT → Grok → dégradé).

    Variables d'environnement :
      GROK_API_KEY             — clé API xAI (https://console.x.ai)
      GROK_MODEL               — modèle à utiliser (défaut : grok-3-mini)
      SENTIMENT_HALF_LIFE_HOURS — demi-vie pondération temporelle (défaut : 6)
    """

    def __init__(self):
        self.grok_api_key  = os.getenv("GROK_API_KEY", "")
        self.grok_model    = os.getenv("GROK_MODEL", _GROK_MODEL_FAST)
        self.half_life_h   = float(os.getenv("SENTIMENT_HALF_LIFE_HOURS", "6"))

    def analyze(
        self,
        headlines:  List[str],
        timestamps: Optional[List[datetime]] = None,
        pair:       str = "",
    ) -> AISentimentResult:
        """
        Analyse une liste de titres avec pondération temporelle.

        headlines  : textes bruts (news, posts X, événements)
        timestamps : horodatages UTC — None = poids uniforme
        pair       : symbole (pour les logs)
        """
        if not headlines:
            return AISentimentResult(
                score=0.0, label="neutral", confidence=0.0,
                engine="degraded", n_items=0,
            )

        now = datetime.now(tz=timezone.utc)
        if timestamps is None or len(timestamps) != len(headlines):
            timestamps = [now] * len(headlines)

        weights = [_time_weight(ts, self.half_life_h) for ts in timestamps]
        total_w = sum(weights) or 1.0

        all_bias_flags: List[str] = []
        for h in headlines:
            all_bias_flags.extend(_detect_bias(h))

        # ── Couche 1 : FinBERT (local, par titre) ──
        finbert_scores = []
        for h, w in zip(headlines, weights):
            s = _score_finbert(h)
            if s is not None:
                s = _apply_negation_correction(h, s)
                finbert_scores.append((s, w))

        if finbert_scores:
            agg        = sum(s * w for s, w in finbert_scores) / total_w
            agg        = max(-1.0, min(1.0, agg))
            confidence = min(1.0, len(finbert_scores) / max(len(headlines), 1) * 0.9 + 0.1)
            return AISentimentResult(
                score=round(agg, 4), label=_label(agg),
                confidence=round(confidence, 3),
                engine=f"finbert/{_finbert_backend}",
                n_items=len(finbert_scores),
                bias_flags=all_bias_flags[:5],
                detail={"finbert_items": len(finbert_scores)},
            )

        # ── Couche 2 : Grok xAI (cloud fallback) ──
        if self.grok_api_key:
            grok_score = _score_grok(headlines, self.grok_api_key, self.grok_model)
            if grok_score is not None:
                return AISentimentResult(
                    score=round(grok_score, 4), label=_label(grok_score),
                    confidence=0.72,
                    engine=self.grok_model,
                    n_items=len(headlines),
                    bias_flags=all_bias_flags[:5],
                )

        # ── Dégradation ──
        return AISentimentResult(
            score=0.0, label="neutral", confidence=0.0,
            engine="degraded", n_items=len(headlines),
            bias_flags=all_bias_flags[:5],
        )

    def confidence_modifier(self, trade_direction: str, result: AISentimentResult) -> float:
        """Multiplicateur de confiance [0.50 – 1.25] selon alignement direction/sentiment."""
        if result.confidence < 0.3:
            return 0.85
        direction_score = 1 if trade_direction == "buy" else -1
        sentiment_score = result.score
        if abs(sentiment_score) < 0.10:
            return 1.00
        if direction_score * sentiment_score > 0:
            return min(1.25, 1.0 + abs(sentiment_score) * 0.25)
        return max(0.50, 1.0 - abs(sentiment_score) * 0.50)


def _label(score: float) -> str:
    if score > 0.12:
        return "bullish"
    if score < -0.12:
        return "bearish"
    return "neutral"
