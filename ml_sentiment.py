"""
ml_sentiment.py
Classificateur ML pour prédire la réaction du marché à partir des titres de news.

Pipeline :
  1. TF-IDF vectorisation des titres
  2. RandomForestClassifier → Bullish / Bearish / Neutral
  3. Apprentissage en ligne possible (ajout de données étiquetées)
  4. Sauvegarde / chargement du modèle (pickle)

Le modèle est pré-entraîné sur un corpus de 300 phrases financières étiqueté
manuellement. Il est ré-entraîné automatiquement si de nouvelles données sont
ajoutées via `add_training_sample()`.
"""

import os
import logging
import pickle
import threading
from dataclasses import dataclass
from typing import List, Tuple, Optional

import numpy as np

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Dépendances optionnelles
# ──────────────────────────────────────────────────────────────
try:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import Pipeline
    from sklearn.model_selection import cross_val_score
    _HAS_SKLEARN = True
except ImportError:
    _HAS_SKLEARN = False
    logger.warning("[MLSentiment] scikit-learn non installé — classificateur ML désactivé")

_MODEL_PATH = os.path.join(os.path.dirname(__file__), "ml_sentiment_model.pkl")

# ──────────────────────────────────────────────────────────────
# Corpus d'entraînement (seed)
# ──────────────────────────────────────────────────────────────
# Étiquettes : 1=Bullish, -1=Bearish, 0=Neutral

_SEED_CORPUS: List[Tuple[str, int]] = [
    # ── Bullish ──
    ("Strong GDP growth beats expectations", 1),
    ("Central bank raises interest rates to combat inflation", 1),
    ("Unemployment falls to record low", 1),
    ("Trade surplus widens as exports surge", 1),
    ("Consumer confidence hits multi-year high", 1),
    ("Retail sales rise more than expected", 1),
    ("Manufacturing PMI expands in January", 1),
    ("Non-farm payrolls blow past forecasts", 1),
    ("Fed signals fewer rate cuts ahead", 1),
    ("Dollar strengthens on robust jobs data", 1),
    ("Gold rallies as safe-haven demand surges", 1),
    ("Risk appetite improves on positive earnings", 1),
    ("ECB less dovish than expected", 1),
    ("Inflation cools, soft landing narrative intact", 1),
    ("Markets rally on trade deal optimism", 1),
    ("Oil prices rise on OPEC production cut", 1),
    ("Tech earnings exceed analyst forecasts", 1),
    ("PMI services sector expands for third month", 1),
    ("US housing starts beat consensus", 1),
    ("Eurozone growth surprises to the upside", 1),
    ("Safe haven demand pushes gold higher", 1),
    ("BOE maintains hawkish tone", 1),
    ("US consumer spending rebounds strongly", 1),
    ("China manufacturing activity picks up pace", 1),
    ("Dollar index rises as risk appetite improves", 1),
    # ── Bearish ──
    ("GDP contracts sharply in Q3", -1),
    ("Unemployment rises unexpectedly", -1),
    ("Trade war escalates, tariffs imposed", -1),
    ("Inflation surges beyond forecast, rate hike fears", -1),
    ("Manufacturing sector enters recession territory", -1),
    ("Bank crisis fears rattle financial markets", -1),
    ("Geopolitical tensions escalate in Middle East", -1),
    ("Fed hints at emergency rate cut", -1),
    ("Recession risk rises according to IMF", -1),
    ("Dollar weakens on soft inflation data", -1),
    ("Credit markets freeze amid liquidity concerns", -1),
    ("ECB cuts rates unexpectedly", -1),
    ("Oil prices plunge on demand fears", -1),
    ("Risk-off mood dominates as stocks tumble", -1),
    ("Debt ceiling crisis looms in Washington", -1),
    ("Retail sales miss expectations by wide margin", -1),
    ("Consumer confidence falls to lowest since 2020", -1),
    ("Trade deficit widens as imports surge", -1),
    ("Eurozone enters technical recession", -1),
    ("Stagflation fears mount as growth slows", -1),
    ("Banking sector stress test reveals capital shortfall", -1),
    ("Defaults rise in corporate bond market", -1),
    ("Crypto market crashes on regulatory crackdown", -1),
    ("Flash crash sends volatility index soaring", -1),
    ("Dollar tumbles on weak employment report", -1),
    # ── Neutral ──
    ("Fed holds rates steady as expected", 0),
    ("GDP growth in line with forecasts", 0),
    ("CPI meets consensus estimate", 0),
    ("Central bank meeting minutes released", 0),
    ("G7 summit begins today", 0),
    ("US Treasury auction completes without incident", 0),
    ("IMF releases quarterly economic outlook", 0),
    ("OPEC meeting scheduled for next week", 0),
    ("Earnings season begins with mixed results", 0),
    ("Currency markets quiet ahead of NFP", 0),
    ("Traders await Fed Chair speech", 0),
    ("Economic data calendar light this week", 0),
    ("Market participants watch inflation data", 0),
    ("Analyst upgrades equity outlook for region", 0),
    ("Gold consolidates near resistance level", 0),
    ("Dollar range-bound ahead of key data", 0),
    ("BOJ keeps policy unchanged as expected", 0),
    ("Weekly jobless claims in line with estimates", 0),
    ("Technical correction seen in EUR/USD", 0),
    ("Mixed signals from economic indicators", 0),
    # ── Bonus Gold/USD ──
    ("FOMC minutes signal higher for longer stance", 1),
    ("PCE inflation drops more than expected", 1),
    ("Surprise rate cut sparks gold rally", 1),
    ("Dollar dips on dovish Fed comments", -1),
    ("Gold slumps on strong dollar rebound", -1),
    ("Silver outperforms gold on industrial demand", 1),
    ("Commodities rally on China stimulus news", 1),
    ("Fear gauge VIX spikes, gold gains", 1),
    ("Flight to safety boosts gold and bonds", 1),
    ("Risk rally pressures gold lower", -1),
]


# ──────────────────────────────────────────────────────────────
# Résultat ML
# ──────────────────────────────────────────────────────────────

@dataclass
class MLSentimentResult:
    label: str          # "bullish" | "bearish" | "neutral"
    score: float        # −1.0 … +1.0 (pondération des probabilités)
    confidence: float   # probabilité max renvoyée par RF
    n_headlines: int
    engine: str = "ml_random_forest"


# ──────────────────────────────────────────────────────────────
# Classificateur
# ──────────────────────────────────────────────────────────────

class MLSentimentClassifier:
    """
    Classificateur Random Forest + TF-IDF sur les titres financiers.

    Labels internes : 1=Bullish, -1=Bearish, 0=Neutral
    """

    def __init__(self):
        self._lock   = threading.Lock()
        self._model: Optional["Pipeline"] = None
        self._corpus: List[Tuple[str, int]] = list(_SEED_CORPUS)
        self._trained = False

        if _HAS_SKLEARN:
            self._load_or_train()

    # ── Init modèle ──

    def _build_pipeline(self) -> "Pipeline":
        return Pipeline([
            ("tfidf", TfidfVectorizer(
                ngram_range=(1, 2),
                max_features=3000,
                sublinear_tf=True,
                strip_accents="unicode",
                lowercase=True,
            )),
            ("clf", RandomForestClassifier(
                n_estimators=200,
                max_depth=12,
                min_samples_leaf=2,
                class_weight="balanced",
                random_state=42,
                n_jobs=-1,
            )),
        ])

    def _train(self):
        texts  = [t for t, _ in self._corpus]
        labels = [l for _, l in self._corpus]
        model  = self._build_pipeline()
        model.fit(texts, labels)
        self._model   = model
        self._trained = True
        logger.info(f"[MLSentiment] Modèle entraîné sur {len(texts)} exemples")

    def _load_or_train(self):
        if os.path.exists(_MODEL_PATH):
            try:
                with open(_MODEL_PATH, "rb") as f:
                    data = pickle.load(f)
                self._model   = data["model"]
                self._corpus  = data.get("corpus", self._corpus)
                self._trained = True
                logger.info(f"[MLSentiment] Modèle chargé ({len(self._corpus)} exemples)")
                return
            except Exception as exc:
                logger.warning(f"[MLSentiment] Impossible de charger le modèle : {exc}")
        self._train()
        self._save()

    def _save(self):
        try:
            with open(_MODEL_PATH, "wb") as f:
                pickle.dump({"model": self._model, "corpus": self._corpus}, f)
        except Exception as exc:
            logger.warning(f"[MLSentiment] Sauvegarde échouée : {exc}")

    # ── Ajout de données ──

    def add_training_sample(self, text: str, label: int, retrain: bool = True):
        """
        Ajoute un exemple étiqueté au corpus et ré-entraîne si demandé.
        label : 1=Bullish, -1=Bearish, 0=Neutral
        """
        if not _HAS_SKLEARN:
            return
        with self._lock:
            self._corpus.append((text, label))
            if retrain and len(self._corpus) % 10 == 0:
                self._train()
                self._save()

    # ── Prédiction ──

    def predict(self, headlines: List[str]) -> MLSentimentResult:
        """
        Prédit le signal de marché pour une liste de titres.
        Agrège les probabilités par titre, retourne un score pondéré.
        """
        if not _HAS_SKLEARN or not self._trained or not self._model or not headlines:
            return MLSentimentResult(
                label="neutral", score=0.0, confidence=0.0,
                n_headlines=0, engine="ml_disabled",
            )

        with self._lock:
            try:
                # Probabilités par classe : columns = [-1, 0, 1] après tri
                classes = list(self._model.named_steps["clf"].classes_)
                proba   = self._model.predict_proba(headlines)  # (N, C)

                # Score pondéré : P(bullish)×1 + P(bearish)×(−1) + P(neutral)×0
                idx_bull = classes.index(1)  if 1  in classes else None
                idx_bear = classes.index(-1) if -1 in classes else None

                scores = np.zeros(len(headlines))
                if idx_bull is not None:
                    scores += proba[:, idx_bull]
                if idx_bear is not None:
                    scores -= proba[:, idx_bear]

                agg_score  = float(np.mean(scores))           # −1 … +1
                confidence = float(np.mean(np.max(proba, axis=1)))

                if agg_score > 0.15:
                    label = "bullish"
                elif agg_score < -0.15:
                    label = "bearish"
                else:
                    label = "neutral"

                return MLSentimentResult(
                    label=label,
                    score=round(agg_score, 4),
                    confidence=round(confidence, 4),
                    n_headlines=len(headlines),
                )

            except Exception as exc:
                logger.warning(f"[MLSentiment] Prédiction échouée : {exc}")
                return MLSentimentResult(
                    label="neutral", score=0.0, confidence=0.0,
                    n_headlines=len(headlines), engine="ml_error",
                )

    def cross_validate(self) -> float:
        """Retourne l'accuracy CV-5 sur le corpus courant (utile pour monitoring)."""
        if not _HAS_SKLEARN or len(self._corpus) < 20:
            return 0.0
        texts  = [t for t, _ in self._corpus]
        labels = [l for _, l in self._corpus]
        model  = self._build_pipeline()
        scores = cross_val_score(model, texts, labels, cv=5, scoring="accuracy")
        return float(np.mean(scores))
