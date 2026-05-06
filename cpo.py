"""
cpo.py
Conditional Parameter Optimization (CPO) — Strauss / Chan.

Principe :
  Au lieu d'un QUANT_TP_PCT fixe, un modèle GradientBoosting prédit
  le TP% optimal pour CHAQUE trade selon les conditions de marché actuelles.

  Conditions de marché → ML → TP% optimal prédit
  ┌──────────────────────────────────────────────────────────┐
  │  Features (7 dimensions) :                               │
  │    - BB z-score  : position prix relative aux bandes     │
  │    - ATR%        : volatilité normalisée                 │
  │    - RSI(14)     : momentum normalisé [0,1]              │
  │    - HV(20)      : volatilité historique annualisée      │
  │    - sin/cos h   : heure UTC encodée cycliquement        │
  │    - sin/cos dow : jour de la semaine                    │
  └──────────────────────────────────────────────────────────┘

Entraînement :
  Sur trades_journal.csv : déduit le TP% "optimal réalisé" de chaque trade
  clos (PnL positif → TP atteint, PnL négatif → SL touché).

Inférence :
  Appelé avant chaque exécution de trade pour remplacer QUANT_TP_PCT.
  Le résultat est plafonné entre CPO_TP_MIN_PCT et CPO_TP_MAX_PCT.

Usage :
    cpo = CPOptimizer()
    cpo.load()                           # charge le modèle persisté
    tp = cpo.predict_tp(df, entry, sl)   # TP% prédit pour ce trade
"""

import os
import math
import pickle
import logging
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Optional

import config
from gold_seasonality import GoldSeasonality, _calc_tdm

_seas = GoldSeasonality()

logger = logging.getLogger(__name__)


class CPOptimizer:
    """
    Prédit dynamiquement le TP% optimal selon les conditions de marché.

    Le modèle est un GradientBoostingRegressor entraîné sur l'historique
    des trades (trades_journal.csv).  Il est rechargé automatiquement si
    un fichier pkl existe, et ré-entraînable via `train()`.
    """

    def __init__(
        self,
        model_path:  str   = None,
        min_samples: int   = None,
        tp_min_pct:  float = None,
        tp_max_pct:  float = None,
        bb_window:   int   = None,
        bb_std:      float = None,
    ):
        self.model_path  = model_path  or config.CPO_MODEL_PATH
        self.min_samples = min_samples or config.CPO_MIN_SAMPLES
        self.tp_min_pct  = tp_min_pct  or config.CPO_TP_MIN_PCT
        self.tp_max_pct  = tp_max_pct  or config.CPO_TP_MAX_PCT
        self.bb_window   = bb_window   or config.CPO_BB_WINDOW
        self.bb_std      = bb_std      or config.CPO_BB_STD

        self._model      = None
        self._scaler     = None
        self._trained    = False
        self._n_samples  = 0
        self._r2: float  = 0.0
        self._mse: float = 0.0
        self._trained_at: Optional[datetime] = None

    # ──────────────────────────────────────────
    # EXTRACTION DES FEATURES DE MARCHÉ
    # ──────────────────────────────────────────

    def _extract_features(
        self,
        df: pd.DataFrame,
        ts: Optional[datetime] = None,
        pair: str = "XAUUSD",
    ) -> Optional[np.ndarray]:
        """
        Construit le vecteur de features (11 dimensions) à partir du DataFrame OHLCV.

        Dimensions :
          0  bb_z       — Bollinger Band z-score [-3, +3]
          1  atr_pct    — ATR normalisé
          2  rsi_n      — RSI(14) normalisé [0, 1]
          3  hv         — Volatilité historique HV(20)
          4  hr_sin     — heure UTC sin
          5  hr_cos     — heure UTC cos
          6  month_sin  — mois sin (saisonnalité annuelle)
          7  month_cos  — mois cos
          8  dow_n      — jour de la semaine normalisé [0, 1]
          9  tdm_n      — TDM normalisé [0, 1] (1-23 → 0-1)
          10 seas_score — score saisonnalité composite [-1, +1]

        Retourne None si les données sont insuffisantes.
        """
        needed = max(self.bb_window, 14) + 5
        if df is None or len(df) < needed:
            return None

        close = df["close"].astype(float)
        price = float(close.iloc[-1])

        # ── Bollinger Band z-score ──
        bb_ma  = close.rolling(self.bb_window).mean()
        bb_std = close.rolling(self.bb_window).std()
        ma_val  = float(bb_ma.iloc[-1])
        std_val = float(bb_std.iloc[-1])
        bb_z    = (price - ma_val) / (std_val + 1e-10) if std_val > 0 else 0.0
        bb_z    = float(np.clip(bb_z, -3.0, 3.0))

        # ── ATR normalisé ──
        if "high" in df.columns and "low" in df.columns:
            h = df["high"].astype(float).values
            l = df["low"].astype(float).values
            c = close.values
            tr = np.maximum(h[1:] - l[1:],
                 np.maximum(np.abs(h[1:] - c[:-1]),
                            np.abs(l[1:] - c[:-1])))
            atr = float(pd.Series(tr).ewm(span=14, adjust=False).mean().iloc[-1])
        else:
            atr = float(close.diff().abs().rolling(14).mean().iloc[-1])
        atr_pct = atr / (price + 1e-10)

        # ── RSI(14) normalisé [0, 1] ──
        delta = close.diff()
        gain  = delta.clip(lower=0).ewm(com=13, adjust=False).mean()
        loss  = (-delta.clip(upper=0)).ewm(com=13, adjust=False).mean()
        rs    = gain / loss.replace(0, np.nan)
        rsi   = float((100 - 100 / (1 + rs)).iloc[-1])
        rsi_n = float(np.clip(rsi, 0, 100)) / 100.0

        # ── Volatilité historique HV(20) annualisée ──
        if len(close) >= 21:
            rets = np.diff(np.log(close.values[-21:] + 1e-10))
            hv   = float(np.std(rets) * np.sqrt(252))
        else:
            hv = 0.15
        hv = float(np.clip(hv, 0.01, 3.0))

        # ── Encodage cyclique heure ──
        now = ts or datetime.now(timezone.utc)
        hr_sin  = math.sin(2 * math.pi * now.hour / 24)
        hr_cos  = math.cos(2 * math.pi * now.hour / 24)

        # ── Features saisonnières (Strauss CPO §4) ──
        month_sin  = math.sin(2 * math.pi * now.month / 12)
        month_cos  = math.cos(2 * math.pi * now.month / 12)
        dow_n      = now.weekday() / 6.0                     # [0, 1]
        tdm_val    = _calc_tdm(now)
        tdm_n      = min(tdm_val, 23) / 23.0                 # [0, 1]
        seas_score = float(_seas.get_score(pair, now))       # [-1, +1]

        return np.array(
            [bb_z, atr_pct, rsi_n, hv, hr_sin, hr_cos,
             month_sin, month_cos, dow_n, tdm_n, seas_score],
            dtype=float,
        )

    # ──────────────────────────────────────────
    # ENTRAÎNEMENT
    # ──────────────────────────────────────────

    def train(self, trades_csv: str = "trades_journal.csv") -> tuple[bool, str]:
        """
        Entraîne le modèle CPO sur l'historique des trades fermés.

        La cible d'apprentissage est le TP% "réalisé optimal" :
          • trade gagnant (pnl > 0) : tp_pct = abs(tp - entry) / entry
          • trade perdant (pnl < 0) : tp_pct = abs(tp - entry) / entry
            (le TP n'a pas été atteint — signal pour un TP plus conservateur)

        Retourne (success, message).
        """
        try:
            from sklearn.ensemble import GradientBoostingRegressor
            from sklearn.preprocessing import StandardScaler
        except ImportError:
            return False, "scikit-learn requis. pip install scikit-learn"

        if not os.path.exists(trades_csv):
            return False, f"Journal introuvable : {trades_csv}"

        try:
            df = pd.read_csv(trades_csv)
        except Exception as e:
            return False, f"Erreur lecture CSV : {e}"

        needed_cols = {"entry", "take_profit", "stop_loss", "pnl"}
        if not needed_cols.issubset(df.columns):
            missing = needed_cols - set(df.columns)
            return False, f"Colonnes manquantes : {missing}"

        df["pnl"]  = pd.to_numeric(df["pnl"], errors="coerce").fillna(0)
        df["entry"] = pd.to_numeric(df["entry"], errors="coerce")
        df["take_profit"] = pd.to_numeric(df["take_profit"], errors="coerce")
        df["stop_loss"]   = pd.to_numeric(df["stop_loss"],   errors="coerce")
        df = df.dropna(subset=["entry", "take_profit", "stop_loss"])
        df = df[df["entry"] > 0]
        df = df[df["pnl"] != 0]   # exclure trades ouverts

        if len(df) < self.min_samples:
            return (
                False,
                f"Données insuffisantes : {len(df)} trades "
                f"(minimum {self.min_samples})"
            )

        X_rows, y_rows = [], []
        for _, row in df.iterrows():
            try:
                entry = float(row["entry"])
                tp    = float(row["take_profit"])
                sl    = float(row["stop_loss"])
                pnl   = float(row["pnl"])

                # TP% comme fraction du prix d'entrée
                tp_pct = abs(tp - entry) / entry

                # Clamp dans la plage de sécurité
                tp_pct = float(np.clip(tp_pct, self.tp_min_pct / 100, self.tp_max_pct / 100))

                # Features approximées depuis le journal
                sl_pct = abs(sl - entry) / entry
                ts = None
                if "open_time" in row and row["open_time"]:
                    try:
                        ts = pd.to_datetime(row["open_time"]).to_pydatetime()
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                    except Exception:
                        pass

                now = ts or datetime.now(timezone.utc)
                hr_sin     = math.sin(2 * math.pi * now.hour / 24)
                hr_cos     = math.cos(2 * math.pi * now.hour / 24)
                month_sin  = math.sin(2 * math.pi * now.month / 12)
                month_cos  = math.cos(2 * math.pi * now.month / 12)
                dow_n      = now.weekday() / 6.0
                tdm_n      = min(_calc_tdm(now), 23) / 23.0
                pair_str   = str(row.get("pair", "XAUUSD"))
                seas_score = float(_seas.get_score(pair_str, now))

                # Features journal (proxy) : sl_pct comme volatilité, RSI si dispo
                rsi_val = float(row.get("rsi", 50) or 50) / 100.0
                feat = np.array([
                    0.0,                        # bb_z inconnu depuis journal
                    sl_pct,                     # proxy ATR%
                    rsi_val,                    # RSI si disponible dans journal
                    max(0.05, sl_pct * 20),     # proxy HV
                    hr_sin, hr_cos,
                    month_sin, month_cos,
                    dow_n, tdm_n, seas_score,
                ], dtype=float)

                # Pondération : trades gagnants = poids 1.5 (signal plus fiable)
                w = 1.5 if pnl > 0 else 0.8
                X_rows.append(feat)
                y_rows.append(tp_pct)

            except Exception as e:
                logger.debug(f"[CPO] Ligne ignorée : {e}")

        if len(X_rows) < self.min_samples:
            return False, f"Seulement {len(X_rows)} lignes valides."

        X = np.array(X_rows)
        y = np.array(y_rows)

        scaler   = StandardScaler()
        X_scaled = scaler.fit_transform(X)

        model = GradientBoostingRegressor(
            n_estimators=200,
            max_depth=4,
            learning_rate=0.05,
            subsample=0.8,
            min_samples_leaf=5,
            random_state=42,
        )
        model.fit(X_scaled, y)

        from sklearn.metrics import mean_squared_error
        y_pred = model.predict(X_scaled)
        r2  = float(model.score(X_scaled, y))
        mse = float(mean_squared_error(y, y_pred))

        self._model      = model
        self._scaler     = scaler
        self._trained    = True
        self._n_samples  = len(X)
        self._r2         = r2
        self._mse        = mse
        self._trained_at = datetime.now(timezone.utc)

        self.save()

        # Score R² pour évaluer la qualité (log)
        logger.info(f"[CPO] Entraîné sur {len(X)} trades | R²={r2:.3f}")
        return (
            True,
            f"CPO entraîné : {len(X)} trades | R²={r2:.3f} | "
            f"TP moyen prédit = {float(np.mean(model.predict(X_scaled)))*100:.2f}%"
        )

    # ──────────────────────────────────────────
    # PRÉDICTION
    # ──────────────────────────────────────────

    def predict_tp(
        self,
        df: pd.DataFrame,
        entry: float,
        stop_loss: float,
        ts: Optional[datetime] = None,
        pair: str = "XAUUSD",
    ) -> float:
        """
        Prédit le TP% optimal pour les conditions de marché actuelles.

        Retourne QUANT_TP_PCT si le modèle n'est pas entraîné (fallback sûr).
        La valeur est toujours clampée entre CPO_TP_MIN_PCT et CPO_TP_MAX_PCT.
        """
        if not self._trained or self._model is None:
            return config.QUANT_TP_PCT

        try:
            feat = self._extract_features(df, ts, pair=pair)
            if feat is None:
                return config.QUANT_TP_PCT

            X = self._scaler.transform(feat.reshape(1, -1))
            tp_frac = float(self._model.predict(X)[0])

            # Convertir fraction → % du capital (la target est fraction du prix)
            # Normaliser par rapport au capital implicitement via SL
            sl_dist_pct = abs(entry - stop_loss) / (entry + 1e-10) * 100
            tp_pct = float(np.clip(tp_frac * 100, self.tp_min_pct, self.tp_max_pct))

            logger.debug(f"[CPO] TP prédit = {tp_pct:.3f}% (sl_dist={sl_dist_pct:.3f}%)")
            return tp_pct

        except Exception as e:
            logger.debug(f"[CPO] Erreur prédiction : {e}")
            return config.QUANT_TP_PCT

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
                    "tp_min":     self.tp_min_pct,
                    "tp_max":     self.tp_max_pct,
                    "r2":         self._r2,
                    "mse":        self._mse,
                    "trained_at": self._trained_at,
                }, f)
            logger.info(f"[CPO] Modèle sauvegardé → {self.model_path}")
        except Exception as e:
            logger.error(f"[CPO] Erreur sauvegarde : {e}")

    def load(self) -> bool:
        if not os.path.exists(self.model_path):
            return False
        try:
            with open(self.model_path, "rb") as f:
                data = pickle.load(f)
            self._model      = data["model"]
            self._scaler     = data["scaler"]
            self._n_samples  = data.get("n_samples", 0)
            self._r2         = data.get("r2", 0.0)
            self._mse        = data.get("mse", 0.0)
            self._trained_at = data.get("trained_at")
            self._trained    = True
            logger.info(f"[CPO] Modèle chargé ({self._n_samples} trades)")
            return True
        except Exception as e:
            logger.warning(f"[CPO] Erreur chargement : {e}")
            return False

    def status(self) -> str:
        if not self._trained:
            return (
                "CPO non entraîné. "
                f"Requires >= {self.min_samples} trades dans trades_journal.csv. "
                "Utilisez /cpo retrain."
            )
        return (
            f"CPO actif | {self._n_samples} trades | "
            f"TP range [{self.tp_min_pct}-{self.tp_max_pct}%]"
        )
