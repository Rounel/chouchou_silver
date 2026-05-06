"""
meta_labeling.py
Couche IA Corrective — Meta-Labeling (inspiré de Lopez de Prado, 2018)

Principe :
  Le modèle primaire génère un signal directionnel (BUY/SELL).
  Le meta-labeler est un classifieur secondaire (Random Forest) qui prédit
  la PROBABILITÉ QUE CE SIGNAL SOIT PROFITABLE (PoP) dans les conditions actuelles.

  Signal primaire → valid ?
       ↓ oui
  Meta-Labeler → PoP ≥ seuil ?
       ↓ oui
  Exécuter le trade   ← filtre les signaux à faible probabilité de succès

Features utilisées (15 dimensions) :
  - Signal   : direction, confidence, sl_pct, tp_pct, rr_ratio
  - Marché   : RSI(14), ATR normalisé, volatilité historique, tendance EMA
  - Contexte : stratégie encodée, classe d'actif encodée
  - Temps    : sin/cos heure UTC, sin/cos jour de la semaine

Entraînement :
  Le modèle s'entraîne sur trades_journal.csv (historique des trades réels).
  Un minimum de MIN_TRAINING_SAMPLES trades est requis.
  Ré-entraînement disponible via /ml retrain.
"""

import csv as _csv_mod
import os
import pickle
import logging
import numpy as np
import pandas as pd
from typing import Optional
from datetime import datetime, timezone

# Schéma complet du journal (19 colonnes depuis la dernière migration)
_JOURNAL_COLS = [
    "id", "pair", "direction", "entry", "stop_loss", "take_profit",
    "lot_size", "open_time", "close_time", "close_price",
    "pnl", "strategy", "setup_type",
    "session", "regime", "atr_entry",
    "timetp_triggered", "timesl_triggered", "close_reason",
]


def _load_journal_robust(path: str) -> pd.DataFrame:
    """
    Lit trades_journal.csv en tolérant les anciennes lignes à 13 colonnes
    et les nouvelles à 19 colonnes. Les champs manquants sont remplis avec ''.
    """
    n = len(_JOURNAL_COLS)
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = _csv_mod.reader(f)
        next(reader)  # sauter la ligne d'en-tête (quelle que soit sa longueur)
        for line in reader:
            padded = (line + [""] * n)[:n]
            rows.append(padded)
    return pd.DataFrame(rows, columns=_JOURNAL_COLS)

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────
# ENCODAGES CATÉGORIELS
# ─────────────────────────────────────────────────────────────────

_STRATEGY_CODES = {
    "smc": 0, "ict": 1, "supplydemand": 2, "priceaction": 3,
    "momentum": 4, "meanreversion": 5, "rsimomentum": 6, "rocmomentum": 7,
    "volatility": 8, "abcd": 9, "gap": 10, "pairs": 11, "auto": 12,
}
_PAIR_CLASS_CODES = {
    "forex_major": 0, "forex_cross": 1, "commodity": 2,
    "energy": 3, "crypto": 4, "index": 5,
}
_N_STRAT  = max(_STRATEGY_CODES.values())
_N_CLASS  = max(_PAIR_CLASS_CODES.values())


class MetaLabeler:
    """
    Classifieur secondaire (Random Forest) : Probabilité de Profit (PoP).

    Utilisation :
        ml = MetaLabeler(threshold=0.55)
        ml.load()                                        # ou ml.train(csv_path)
        pop = ml.predict_pop(direction, confidence, ...)
        if ml.should_trade(pop):
            execute_trade()
    """

    MIN_TRAINING_SAMPLES = 30

    def __init__(
        self,
        threshold:  float = 0.55,
        model_path: str   = "ml_metalabel_model.pkl",
    ):
        self.threshold  = threshold
        self.model_path = model_path
        self._model     = None
        self._scaler    = None
        self._trained   = False
        self._n_samples = 0
        self._auc       = 0.0
        self._accuracy: float = 0.0
        self._precision: float = 0.0
        self._recall: float = 0.0
        self._f1: float = 0.0
        self._trained_at: Optional[datetime] = None

    # ──────────────────────────────────────────
    # EXTRACTION DES FEATURES DE MARCHÉ
    # ──────────────────────────────────────────

    @staticmethod
    def _market_features(df: pd.DataFrame) -> dict:
        """RSI, ATR normalisé, HV, tendance EMA50/200."""
        closes = df["close"].values
        highs  = df["high"].values
        lows   = df["low"].values
        close  = float(closes[-1])

        # RSI(14)
        s     = pd.Series(closes)
        delta = s.diff()
        gain  = delta.clip(lower=0).ewm(com=13, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=13, adjust=False).mean()
        rs    = gain / loss.replace(0, np.nan)
        rsi   = float((100 - 100 / (1 + rs)).iloc[-1])
        rsi   = rsi if not np.isnan(rsi) else 50.0

        # ATR normalisé
        if len(df) > 14:
            tr      = np.maximum(highs[1:] - lows[1:],
                       np.maximum(np.abs(highs[1:] - closes[:-1]),
                                  np.abs(lows[1:] - closes[:-1])))
            atr     = float(pd.Series(tr).ewm(span=14, adjust=False).mean().iloc[-1])
            atr_pct = atr / (close + 1e-10)
        else:
            atr_pct = 0.01

        # Volatilité historique (20 barres)
        if len(closes) >= 21:
            rets = np.diff(np.log(closes[-21:] + 1e-10))
            hv   = float(np.std(rets) * np.sqrt(252))
        else:
            hv = 0.15

        # Tendance : spread EMA50/EMA200 normalisé
        if len(closes) >= 200:
            ema50  = float(s.ewm(span=50,  adjust=False).mean().iloc[-1])
            ema200 = float(s.ewm(span=200, adjust=False).mean().iloc[-1])
            trend  = (ema50 - ema200) / (close + 1e-10)
        else:
            trend = 0.0

        return {"rsi": rsi, "atr_pct": atr_pct, "hv": hv, "trend": trend, "close": close}

    # ──────────────────────────────────────────
    # CONSTRUCTION DU VECTEUR DE FEATURES
    # ──────────────────────────────────────────

    def _features(
        self,
        direction:   str,
        confidence:  float,
        entry:       float,
        stop_loss:   float,
        take_profit: float,
        strategy:    str,
        pair_class:  str,
        market:      dict,
        ts:          Optional[datetime] = None,
    ) -> np.ndarray:
        """Construit le vecteur de 15 features."""
        close    = market["close"]
        dir_enc  = 1.0 if direction == "buy" else -1.0
        sl_pct   = abs(entry - stop_loss)   / (close + 1e-10)
        tp_pct   = abs(entry - take_profit) / (close + 1e-10)
        rr_ratio = tp_pct / (sl_pct + 1e-10)

        strat_enc = _STRATEGY_CODES.get(strategy, 0) / (_N_STRAT + 1e-10)
        class_enc = _PAIR_CLASS_CODES.get(pair_class, 0) / (_N_CLASS + 1e-10)

        now      = ts or datetime.now(timezone.utc)
        hr_sin   = np.sin(2 * np.pi * now.hour / 24)
        hr_cos   = np.cos(2 * np.pi * now.hour / 24)
        dow_sin  = np.sin(2 * np.pi * now.weekday() / 7)
        dow_cos  = np.cos(2 * np.pi * now.weekday() / 7)

        return np.array([
            dir_enc,
            confidence,
            sl_pct,
            tp_pct,
            rr_ratio,
            market["rsi"] / 100.0,
            market["atr_pct"],
            market["hv"],
            market["trend"],
            strat_enc,
            class_enc,
            hr_sin, hr_cos,
            dow_sin, dow_cos,
        ], dtype=float)

    # ──────────────────────────────────────────
    # ENTRAÎNEMENT
    # ──────────────────────────────────────────

    def train(self, trades_csv_path: str = "trades_journal.csv") -> tuple:
        """
        Entraîne le meta-labeler sur l'historique des trades fermés.

        Retourne (success: bool, message: str).
        """
        try:
            from sklearn.ensemble import RandomForestClassifier
            from sklearn.preprocessing import StandardScaler
            from sklearn.model_selection import cross_val_score
        except ImportError:
            return False, "❌ scikit-learn requis. Installez-le : `pip install scikit-learn`"

        if not os.path.exists(trades_csv_path):
            return False, f"❌ Journal introuvable : `{trades_csv_path}`"

        try:
            df = _load_journal_robust(trades_csv_path)
        except Exception as e:
            return False, f"❌ Erreur lecture CSV : {e}"

        # Colonnes requises
        required = {"direction", "entry", "stop_loss", "take_profit", "strategy", "pnl"}
        if not required.issubset(df.columns):
            missing = required - set(df.columns)
            return False, f"❌ Colonnes manquantes dans le journal : {missing}"

        # Dériver le résultat depuis le PnL
        df["pnl"] = pd.to_numeric(df["pnl"], errors="coerce").fillna(0)
        df         = df[df["pnl"] != 0].copy()    # exclure trades ouverts/nuls

        if len(df) < self.MIN_TRAINING_SAMPLES:
            return (
                False,
                f"❌ Données insuffisantes : `{len(df)}` trades fermés "
                f"(minimum `{self.MIN_TRAINING_SAMPLES}`)"
            )

        try:
            import config as _cfg
        except ImportError:
            _cfg = None

        X_rows, y_rows = [], []

        for _, row in df.iterrows():
            try:
                entry = float(row.get("entry", 0) or 0)
                sl    = float(row.get("stop_loss",  0) or 0)
                tp    = float(row.get("take_profit",0) or 0)
                pnl   = float(row.get("pnl", 0) or 0)
                conf  = float(row.get("confidence", 0.5) or 0.5)
                strat = str(row.get("strategy", "auto"))
                pair  = str(row.get("pair", "EURUSD"))
                direction = str(row.get("direction", "buy"))

                pair_class = "forex_major"
                if _cfg and hasattr(_cfg, "ASSET_CLASS"):
                    pair_class = _cfg.ASSET_CLASS.get(pair, "forex_major")

                # Features marché approximées depuis les colonnes du journal
                sl_pct = abs(entry - sl) / (entry + 1e-10)
                market = {
                    "rsi":     float(row.get("rsi",   50) or 50),
                    "atr_pct": sl_pct,
                    "hv":      max(0.05, min(1.0, abs(pnl) / (entry + 1e-10))),
                    "trend":   0.0,
                    "close":   entry,
                }

                ts = None
                if "open_time" in row and row["open_time"]:
                    try:
                        ts = pd.to_datetime(row["open_time"]).to_pydatetime()
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                    except Exception:
                        ts = None

                feat = self._features(
                    direction   = direction,
                    confidence  = conf,
                    entry       = entry,
                    stop_loss   = sl,
                    take_profit = tp,
                    strategy    = strat,
                    pair_class  = pair_class,
                    market      = market,
                    ts          = ts,
                )
                X_rows.append(feat)
                y_rows.append(1 if pnl > 0 else 0)
            except Exception as e:
                logger.debug(f"[MetaLabeler] Ligne ignorée : {e}")

        if len(X_rows) < self.MIN_TRAINING_SAMPLES:
            return False, f"❌ Seulement `{len(X_rows)}` lignes valides après parsing."

        X = np.array(X_rows)
        y = np.array(y_rows)

        scaler   = StandardScaler()
        X_scaled = scaler.fit_transform(X)

        model = RandomForestClassifier(
            n_estimators=200,
            max_depth=6,
            min_samples_leaf=5,
            class_weight="balanced",
            random_state=42,
        )
        model.fit(X_scaled, y)

        # Validation croisée (3 folds si ≥ 60 trades)
        auc = 0.0
        if len(X) >= 60:
            try:
                cv_scores = cross_val_score(model, X_scaled, y, cv=3, scoring="roc_auc")
                auc       = float(np.mean(cv_scores))
            except Exception:
                pass

        from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score
        y_pred = model.predict(X_scaled)
        self._model     = model
        self._scaler    = scaler
        self._trained   = True
        self._n_samples = len(X)
        self._auc       = auc
        self._accuracy  = float(accuracy_score(y, y_pred))
        self._precision = float(precision_score(y, y_pred, zero_division=0))
        self._recall    = float(recall_score(y, y_pred, zero_division=0))
        self._f1        = float(f1_score(y, y_pred, zero_division=0))
        self._trained_at = datetime.now(timezone.utc)

        self.save()
        win_rate = int(np.mean(y) * 100)
        msg = (
            f"✅ Meta-Labeler entraîné\n"
            f"📊 Trades : `{len(X)}` | Wins : `{win_rate}%`\n"
            f"📐 AUC ROC : `{auc:.3f}`\n"
            f"🎯 Seuil PoP : `{self.threshold}`"
        )
        logger.info(f"[MetaLabeler] {msg.replace('`','')}")
        return True, msg

    # ──────────────────────────────────────────
    # PRÉDICTION
    # ──────────────────────────────────────────

    def predict_pop(
        self,
        direction:   str,
        confidence:  float,
        entry:       float,
        stop_loss:   float,
        take_profit: float,
        strategy:    str,
        pair:        str,
        df:          Optional[pd.DataFrame] = None,
        ts:          Optional[datetime]     = None,
    ) -> float:
        """
        Retourne la Probabilité de Profit (PoP) ∈ [0, 1].
        Retourne 0.5 (neutre) si le modèle n'est pas entraîné.
        """
        if not self._trained or self._model is None:
            return 0.5

        try:
            import config as _cfg
            pair_class = _cfg.ASSET_CLASS.get(pair, "forex_major")
        except Exception:
            pair_class = "forex_major"

        try:
            if df is not None and len(df) >= 14:
                market = self._market_features(df)
            else:
                sl_pct = abs(entry - stop_loss) / (entry + 1e-10)
                market = {
                    "rsi": 50.0, "atr_pct": sl_pct,
                    "hv":  0.15, "trend":   0.0, "close": entry,
                }

            feat = self._features(
                direction   = direction,
                confidence  = confidence,
                entry       = entry,
                stop_loss   = stop_loss,
                take_profit = take_profit,
                strategy    = strategy,
                pair_class  = pair_class,
                market      = market,
                ts          = ts,
            )
            X   = self._scaler.transform(feat.reshape(1, -1))
            pop = float(self._model.predict_proba(X)[0][1])
            return round(pop, 3)
        except Exception as e:
            logger.debug(f"[MetaLabeler] Erreur prédiction : {e}")
            return 0.5

    def should_trade(self, pop: float) -> bool:
        """Retourne True si la PoP dépasse le seuil configuré."""
        return pop >= self.threshold

    # ──────────────────────────────────────────
    # PERSISTANCE
    # ──────────────────────────────────────────

    def save(self) -> None:
        try:
            with open(self.model_path, "wb") as f:
                pickle.dump({
                    "model":      self._model,
                    "scaler":     self._scaler,
                    "n_samples":  self._n_samples,
                    "threshold":  self.threshold,
                    "auc":        self._auc,
                    "accuracy":   self._accuracy,
                    "precision":  self._precision,
                    "recall":     self._recall,
                    "f1":         self._f1,
                    "trained_at": self._trained_at,
                }, f)
            logger.info(f"[MetaLabeler] Sauvegardé → {self.model_path}")
        except Exception as e:
            logger.error(f"[MetaLabeler] Erreur sauvegarde : {e}")

    def load(self) -> bool:
        if not os.path.exists(self.model_path):
            return False
        try:
            with open(self.model_path, "rb") as f:
                data = pickle.load(f)
            self._model      = data["model"]
            self._scaler     = data["scaler"]
            self._n_samples  = data.get("n_samples", 0)
            self._auc        = data.get("auc", 0.0)
            self._accuracy   = data.get("accuracy", 0.0)
            self._precision  = data.get("precision", 0.0)
            self._recall     = data.get("recall", 0.0)
            self._f1         = data.get("f1", 0.0)
            self._trained_at = data.get("trained_at")
            self._trained    = True
            logger.info(
                f"[MetaLabeler] Chargé ({self._n_samples} trades, AUC={self._auc:.3f})"
            )
            return True
        except Exception as e:
            logger.warning(f"[MetaLabeler] Erreur chargement : {e}")
            return False

    def status(self) -> str:
        if not self._trained:
            return (
                "❌ *Meta-Labeler non entraîné*\n"
                f"Utilisez `/ml retrain` après avoir accumulé "
                f"≥ {self.MIN_TRAINING_SAMPLES} trades dans `trades_journal.csv`"
            )
        win_icon = "✅" if self._auc >= 0.6 else ("⚠️" if self._auc >= 0.5 else "❌")
        return (
            f"🧠 *Meta-Labeler — Statut*\n"
            f"{'─' * 28}\n"
            f"✅ Modèle entraîné\n"
            f"📊 Trades d'entraînement : `{self._n_samples}`\n"
            f"{win_icon} AUC ROC : `{self._auc:.3f}`\n"
            f"🎯 Seuil PoP : `{self.threshold}`\n"
            f"{'─' * 28}\n"
            f"_AUC > 0.6 = signal prédictif | < 0.5 = bruit aléatoire_"
        )
