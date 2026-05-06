"""
market_regime.py
Détection du régime de marché (Théorie de Dow + régimes de volatilité E. Chan).
Trois méthodes disponibles : GMM (défaut), HMM, règles techniques pures.

Régimes reconnus (taxonomie de base — 5 régimes) :
  participation  — tendance forte, institutionnels actifs, SMC/ICT optimal
  accumulation   — début de trend, mains fortes discrètes, Supply/Demand zones
  distribution   — euphorie/retournement, faux signaux fréquents, tailles -30%
  panic          — capitulation, irrationnel, circuit breaker ou contrariant
  range          — oscillation latérale (~2/3 du temps), Mean Reversion optimal

Taxonomie étendue (REGIME_EXTENDED_TAXONOMY = True — 14 régimes) :
  Directionnels  : bullish_trend, bearish_trend
  Non-directionnel: trading_range, consolidation
  Cycles SMC     : accumulation, participation, distribution (affinés)
  Volatilité     : risk_on, risk_off, crisis, steady_state
  SMC Flux       : imbalance_bullish, imbalance_bearish, efficient_market
"""

import logging
import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional

import config

logger = logging.getLogger(__name__)


@dataclass
class RegimeState:
    name:               str            # nom du régime
    volatility:         str            # low | medium | high
    confidence:         float          # 0.0 - 1.0
    tp_mult:            float = 1.0    # Multiplicateur sur la distance TP
    sl_mult:            float = 1.0    # Multiplicateur sur la distance SL
    size_mult:          float = 1.0    # Multiplicateur taille de position
    strategy_override:  Optional[str] = None  # None = circuit breaker
    preferred_timeframe: Optional[str] = None  # TF optimal pour ce régime
    description:        str = ""


# ─────────────────────────────────────────────────────────────────
# Profils de base (5 régimes — toujours disponibles)
# ─────────────────────────────────────────────────────────────────
_REGIME_PROFILES: dict = {
    "participation": RegimeState(
        name="participation", volatility="medium",
        confidence=0.0, tp_mult=1.2, sl_mult=1.0, size_mult=1.0,
        strategy_override="ict", preferred_timeframe="H4",
        description="Tendance institutionnelle — pullback EMA50, SMC/ICT",
    ),
    "accumulation": RegimeState(
        name="accumulation", volatility="low",
        confidence=0.0, tp_mult=0.8, sl_mult=0.8, size_mult=0.8,
        strategy_override="supplydemand", preferred_timeframe="D1",
        description="Mains fortes se positionnent — zones de demande fraiches",
    ),
    "distribution": RegimeState(
        name="distribution", volatility="medium",
        confidence=0.0, tp_mult=0.9, sl_mult=1.1, size_mult=0.7,
        strategy_override="supplydemand", preferred_timeframe="D1",
        description="Euphorie/retournement — exposition -30%, divergences RSI",
    ),
    "panic": RegimeState(
        name="panic", volatility="high",
        confidence=0.0, tp_mult=1.5, sl_mult=1.5, size_mult=0.3,
        strategy_override=None, preferred_timeframe="D1",
        description="Capitulation irrationnelle — circuit breaker ou contrarian",
    ),
    "range": RegimeState(
        name="range", volatility="low",
        confidence=0.0, tp_mult=0.7, sl_mult=0.7, size_mult=0.9,
        strategy_override="meanreversion", preferred_timeframe="H1",
        description="Oscillation laterale — Mean Reversion, cibles courtes",
    ),
}

# ─────────────────────────────────────────────────────────────────
# Profils étendus (9 régimes supplémentaires — taxonomie institutionnelle)
# Actifs uniquement si REGIME_EXTENDED_TAXONOMY = True
# ─────────────────────────────────────────────────────────────────
_REGIME_PROFILES_EXTENDED: dict = {
    # ── Directionnels ───────────────────────────────────────────
    "bullish_trend": RegimeState(
        name="bullish_trend", volatility="medium",
        confidence=0.0, tp_mult=1.3, sl_mult=0.9, size_mult=1.1,
        strategy_override="ict", preferred_timeframe="D1",
        description="Tendance haussière confirmée (HH/HL) — momentum fort, ICT/SMC",
    ),
    "bearish_trend": RegimeState(
        name="bearish_trend", volatility="medium",
        confidence=0.0, tp_mult=1.3, sl_mult=0.9, size_mult=1.1,
        strategy_override="smc", preferred_timeframe="H4",
        description="Tendance baissière confirmée (LL/LH) — SMC distribution",
    ),
    # ── Non-directionnels ───────────────────────────────────────
    "trading_range": RegimeState(
        name="trading_range", volatility="low",
        confidence=0.0, tp_mult=0.7, sl_mult=0.7, size_mult=0.9,
        strategy_override="meanreversion", preferred_timeframe="H1",
        description="Range lateral ~2/3 du temps — oscillateurs, support/résistance",
    ),
    "consolidation": RegimeState(
        name="consolidation", volatility="low",
        confidence=0.0, tp_mult=0.6, sl_mult=0.6, size_mult=0.8,
        strategy_override="nr7", preferred_timeframe="M30",
        description="Compression de volatilité — NR7, Inside Bars, breakout imminent",
    ),
    # ── Volatilité / Sentiment ───────────────────────────────────
    "risk_on": RegimeState(
        name="risk_on", volatility="medium",
        confidence=0.0, tp_mult=1.2, sl_mult=1.0, size_mult=1.0,
        strategy_override="momentum", preferred_timeframe="D1",
        description="Appétit risque — favoriser AUD/NZD/actions, réduire JPY/CHF",
    ),
    "risk_off": RegimeState(
        name="risk_off", volatility="medium",
        confidence=0.0, tp_mult=1.1, sl_mult=1.1, size_mult=0.8,
        strategy_override="smc", preferred_timeframe="D1",
        description="Aversion risque — flux vers or/CHF/JPY, réduire actifs cycliques",
    ),
    "crisis": RegimeState(
        name="crisis", volatility="high",
        confidence=0.0, tp_mult=1.5, sl_mult=1.5, size_mult=0.2,
        strategy_override=None, preferred_timeframe="D1",
        description="Crise / cygne noir — circuit breaker absolu, tailles minimales",
    ),
    "steady_state": RegimeState(
        name="steady_state", volatility="low",
        confidence=0.0, tp_mult=0.9, sl_mult=0.9, size_mult=0.9,
        strategy_override="meanreversion", preferred_timeframe="H1",
        description="Progression lente et constante — algorithmes de suivi moins agressifs",
    ),
    # ── SMC Flux ────────────────────────────────────────────────
    "imbalance_bullish": RegimeState(
        name="imbalance_bullish", volatility="medium",
        confidence=0.0, tp_mult=1.4, sl_mult=1.0, size_mult=1.0,
        strategy_override="smc", preferred_timeframe="M15",
        description="Déséquilibre haussier — FVG + OB bull, exécution chirurgicale M15",
    ),
    "imbalance_bearish": RegimeState(
        name="imbalance_bearish", volatility="medium",
        confidence=0.0, tp_mult=1.4, sl_mult=1.0, size_mult=1.0,
        strategy_override="smc", preferred_timeframe="M15",
        description="Déséquilibre baissier — FVG + OB bear, exécution chirurgicale M15",
    ),
    "efficient_market": RegimeState(
        name="efficient_market", volatility="low",
        confidence=0.0, tp_mult=0.8, sl_mult=0.8, size_mult=0.7,
        strategy_override="hft", preferred_timeframe="M15",
        description="Marché efficient — peu d'inefficiences, HFT/market making uniquement",
    ),
}


def _get_all_profiles() -> dict:
    """Retourne les profils actifs selon la config (base ou étendue)."""
    if getattr(config, "REGIME_EXTENDED_TAXONOMY", False):
        combined = dict(_REGIME_PROFILES)
        combined.update(_REGIME_PROFILES_EXTENDED)
        return combined
    return _REGIME_PROFILES


class MarketRegimeDetector:
    """
    Détecte le régime de marché courant à partir de données OHLCV.

    Méthodes:
      gmm   — Gaussian Mixture Model (sklearn, recommandé)
      hmm   — Hidden Markov Model (hmmlearn, optionnel)
      rules — Règles techniques pures (fallback, aucune dépendance)

    Si REGIME_EXTENDED_TAXONOMY = True : taxonomie 14 régimes institutionnels.
    Sinon : 5 régimes Dow classiques (comportement inchangé).
    """

    REGIMES = list(_REGIME_PROFILES.keys())

    def __init__(
        self,
        method:       str = "gmm",
        n_components: int = 5,
        lookback:     int = 200,
    ):
        self.method       = method
        self.n_components = n_components
        self.lookback     = lookback
        # Hystérésis par paire : confirme un changement de régime sur N barres consécutives
        self._last_regime:    dict = {}   # pair -> nom régime confirmé
        self._pending:        dict = {}   # pair -> (nom_régime_candidat, count)
        self._HYSTERESIS_BARS: int = 2   # barres consécutives avant d'accepter un changement
        # Cache GMM — re-entraîné toutes les _GMM_RETRAIN_EVERY barres valides
        self._gmm_model:       Optional[object] = None
        self._gmm_scaler:      Optional[object] = None
        self._gmm_trained_len: int = 0
        self._GMM_RETRAIN_EVERY: int = 30

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def detect(self, df: pd.DataFrame, pair: str = "") -> RegimeState:
        """
        Détecte le régime de marché courant.
        Retourne un RegimeState avec multiplicateurs TP/SL/size et override stratégie.
        """
        if df is None or len(df) < 30:
            return self._make_state("range", 0.3)

        try:
            if self.method == "gmm":
                state = self._detect_gmm(df, pair)
            elif self.method == "hmm":
                state = self._detect_hmm(df, pair)
            else:
                state = self._detect_rules(df, pair)
        except Exception as exc:
            logger.warning(f"[Regime] Erreur detection ({pair}): {exc}")
            state = self._detect_rules(df, pair)

        last = self._last_regime.get(pair)

        if state.name == last:
            # Régime stable — réinitialiser le compteur de transition
            self._pending.pop(pair, None)
        elif last is None:
            # Première détection pour cette paire — accepter immédiatement
            self._last_regime[pair] = state.name
            logger.info(f"[Regime] {pair} régime initial : {state.name} (conf={state.confidence:.0%})")
        else:
            # Candidat différent du régime confirmé — compter les barres consécutives
            cand, count = self._pending.get(pair, (state.name, 0))
            if state.name == cand:
                count += 1
            else:
                count = 1
            self._pending[pair] = (state.name, count)

            if count >= self._HYSTERESIS_BARS:
                logger.info(
                    f"[Regime] {pair} regime change : {last} -> {state.name} "
                    f"(conf={state.confidence:.0%}, confirmé {count} barres)"
                )
                self._last_regime[pair] = state.name
                self._pending.pop(pair, None)
            else:
                logger.debug(
                    f"[Regime] {pair} transition non confirmée : {state.name} "
                    f"({count}/{self._HYSTERESIS_BARS}) — maintien {last}"
                )
                # Retourner le régime confirmé avec confidence atténuée
                return self._make_state(last, state.confidence * 0.75)

        return state

    # ──────────────────────────────────────────
    # EXTRACTION DES FEATURES
    # ──────────────────────────────────────────

    def _extract_features(self, df: pd.DataFrame) -> np.ndarray:
        """
        Calcule 5 features par barre :
          [atr_pct, return_std_21, rsi_norm, ema_slope_norm, bb_width_pct]

        Toutes normalisées — invariantes par rapport au niveau de prix.
        """
        closes = df["close"].values.astype(float)
        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        period = min(21, len(closes) - 1)

        # 1. ATR(21) / close
        prev_c = np.concatenate([[closes[0]], closes[:-1]])
        tr     = np.maximum(highs - lows, np.maximum(
            np.abs(highs - prev_c), np.abs(lows - prev_c)
        ))
        atr_pct = pd.Series(tr / (closes + 1e-10)).rolling(period).mean().values

        # 2. Ecart-type des rendements (21 barres)
        returns = np.concatenate([[0.0], np.diff(closes) / (closes[:-1] + 1e-10)])
        ret_std = pd.Series(returns).rolling(period).std().values

        # 3. RSI(21) normalise [-1, +1]
        gains  = np.where(returns > 0, returns, 0.0)
        losses = np.where(returns < 0, -returns, 0.0)
        avg_g  = pd.Series(gains).rolling(period).mean().values
        avg_l  = pd.Series(losses).rolling(period).mean().values
        rs     = np.where(avg_l > 1e-10, avg_g / (avg_l + 1e-10), 100.0)
        rsi    = 100.0 - 100.0 / (1.0 + rs)
        rsi_norm = (rsi - 50.0) / 50.0

        # 4. Pente EMA(21) normalisée (variation sur 5 barres / prix)
        ema21      = pd.Series(closes).ewm(span=period, adjust=False).mean().values
        ema_slope  = np.concatenate(
            [[0.0] * 5, (ema21[5:] - ema21[:-5]) / (ema21[:-5] * 5.0 + 1e-10)]
        )
        ema_slope_norm = np.clip(ema_slope * 100.0, -1.0, 1.0)

        # 5. Largeur bandes de Bollinger(20,2) / close
        bb_mid   = pd.Series(closes).rolling(20).mean().values
        bb_std   = pd.Series(closes).rolling(20).std().values
        bb_width = np.where(bb_mid > 1e-10, (4.0 * bb_std) / bb_mid, 0.0)

        features = np.column_stack(
            [atr_pct, ret_std, rsi_norm, ema_slope_norm, bb_width]
        )
        return np.nan_to_num(features, nan=0.0, posinf=0.0, neginf=0.0)

    # ──────────────────────────────────────────
    # GMM
    # ──────────────────────────────────────────

    def _detect_gmm(self, df: pd.DataFrame, pair: str) -> RegimeState:
        """Détection par Gaussian Mixture Model (sklearn)."""
        try:
            from sklearn.mixture import GaussianMixture
            from sklearn.preprocessing import StandardScaler
        except ImportError:
            logger.debug("[Regime] sklearn absent — fallback rules")
            return self._detect_rules(df, pair)

        window = df.tail(self.lookback)
        if len(window) < 40:
            return self._detect_rules(df, pair)

        features     = self._extract_features(window)
        valid        = ~np.any(np.isnan(features), axis=1)
        feat_clean   = features[valid]
        if len(feat_clean) < 20:
            return self._detect_rules(df, pair)

        needs_fit = (
            self._gmm_model is None
            or len(feat_clean) - self._gmm_trained_len >= self._GMM_RETRAIN_EVERY
        )
        if needs_fit:
            n_comp = min(self.n_components, len(feat_clean) // 4)
            scaler = StandardScaler()
            X      = scaler.fit_transform(feat_clean)
            try:
                gmm = GaussianMixture(
                    n_components=n_comp,
                    covariance_type="full",
                    random_state=42,
                    max_iter=200,
                    n_init=3,
                )
                gmm.fit(X)
            except Exception as exc:
                logger.debug(f"[Regime] GMM fit echoue: {exc}")
                return self._detect_rules(df, pair)
            self._gmm_model       = gmm
            self._gmm_scaler      = scaler
            self._gmm_trained_len = len(feat_clean)
            logger.debug(f"[Regime] GMM re-entraîné ({pair}, n={len(feat_clean)} barres)")
        else:
            gmm    = self._gmm_model
            scaler = self._gmm_scaler
            X      = scaler.transform(feat_clean)

        # Dernière barre
        last_feat  = features[-1].reshape(1, -1)
        last_norm  = scaler.transform(last_feat)
        cluster_id = int(gmm.predict(last_norm)[0])
        confidence = float(gmm.predict_proba(last_norm)[0, cluster_id])

        # Mapper les centroids (espace original) aux régimes
        centroids_orig = scaler.inverse_transform(gmm.means_)
        cluster_map    = self._label_clusters(centroids_orig)
        regime_name    = cluster_map.get(cluster_id, "range")

        logger.debug(
            f"[Regime] GMM {pair} cluster={cluster_id} -> {regime_name} "
            f"conf={confidence:.2f}"
        )
        return self._make_state(regime_name, confidence)

    def _label_clusters(self, centroids: np.ndarray) -> dict:
        """
        Associe chaque index de cluster à un nom de régime.
        Features: [atr_pct, ret_std, rsi_norm, ema_slope_norm, bb_width]

        Avec REGIME_EXTENDED_TAXONOMY=True, les 5 clusters GMM sont mappés vers
        les 14 régimes via des combinaisons de features (bb_width, slope, rsi).
        Le nombre de clusters GMM reste 5 pour éviter l'overfitting.
        """
        vol   = centroids[:, 0] + centroids[:, 1]        # volatilite composite
        ranks = np.argsort(np.argsort(vol)).astype(float) # rang 0..n-1
        n     = max(len(centroids) - 1, 1)
        labels = {}
        extended = getattr(config, "REGIME_EXTENDED_TAXONOMY", False)

        for i, centroid in enumerate(centroids):
            rel      = ranks[i] / n          # position relative [0..1]
            slope    = centroid[3]           # pente EMA normalisee
            rsi_n    = centroid[2]           # RSI normalise [-1, +1]
            bb_width = centroid[4]           # BB width

            if not extended:
                # Taxonomie classique 5 régimes (comportement original)
                if rel >= 0.85:
                    labels[i] = "panic"
                elif rel >= 0.60:
                    labels[i] = "participation" if (slope > 0.05 and rsi_n > 0.0) else "distribution"
                elif rel >= 0.35:
                    if slope > 0.02:
                        labels[i] = "participation"
                    elif slope < -0.02 or rsi_n < -0.10:
                        labels[i] = "distribution"
                    else:
                        labels[i] = "range"
                elif rel >= 0.15:
                    labels[i] = "accumulation" if abs(slope) > 0.01 else "range"
                else:
                    labels[i] = "range"
            else:
                # Taxonomie étendue 14 régimes
                if rel >= 0.90:
                    # Volatilité extrême + RSI extrême → crise
                    labels[i] = "crisis" if abs(rsi_n) > 0.6 else "panic"
                elif rel >= 0.70:
                    # Haute volatilité → tendances directionnelles
                    if slope > 0.05 and rsi_n > 0.10:
                        labels[i] = "bullish_trend"
                    elif slope < -0.05 and rsi_n < -0.10:
                        labels[i] = "bearish_trend"
                    elif rsi_n > 0.15:
                        labels[i] = "risk_on"
                    elif rsi_n < -0.15:
                        labels[i] = "risk_off"
                    else:
                        labels[i] = "participation"
                elif rel >= 0.45:
                    # Volatilité moyenne
                    if slope > 0.03 and rsi_n > 0.05:
                        labels[i] = "participation"
                    elif slope < -0.03 and rsi_n < -0.05:
                        labels[i] = "distribution"
                    elif bb_width < 0.006 and abs(slope) < 0.02:
                        # FVG / imbalance : compression soudaine dans une tendance
                        labels[i] = "imbalance_bullish" if slope >= 0 else "imbalance_bearish"
                    else:
                        labels[i] = "steady_state"
                elif rel >= 0.20:
                    # Faible volatilité
                    if bb_width < 0.005 and abs(slope) < 0.01:
                        labels[i] = "consolidation"
                    elif abs(slope) > 0.01:
                        labels[i] = "accumulation"
                    else:
                        labels[i] = "trading_range"
                else:
                    # Très faible volatilité
                    if bb_width < 0.003:
                        labels[i] = "efficient_market"
                    else:
                        labels[i] = "trading_range"

        return labels

    # ──────────────────────────────────────────
    # HMM (optionnel — pip install hmmlearn)
    # ──────────────────────────────────────────

    def _detect_hmm(self, df: pd.DataFrame, pair: str) -> RegimeState:
        """Détection par Hidden Markov Model (hmmlearn)."""
        try:
            from hmmlearn.hmm import GaussianHMM
        except ImportError:
            logger.debug("[Regime] hmmlearn absent — fallback GMM")
            return self._detect_gmm(df, pair)

        window = df.tail(self.lookback)
        if len(window) < 40:
            return self._detect_rules(df, pair)

        features   = self._extract_features(window)
        valid      = ~np.any(np.isnan(features), axis=1)
        feat_clean = features[valid]
        if len(feat_clean) < 20:
            return self._detect_rules(df, pair)

        n_states = min(3, len(feat_clean) // 15)
        try:
            model = GaussianHMM(
                n_components=n_states,
                covariance_type="diag",
                n_iter=100,
                random_state=42,
            )
            model.fit(feat_clean)
            states = model.predict(feat_clean)
        except Exception as exc:
            logger.debug(f"[Regime] HMM fit echoue: {exc}")
            return self._detect_gmm(df, pair)

        current_state = int(states[-1])
        # Confidence : probabilité postérieure de l'état courant sur la séquence complète.
        # predict_proba(feat_clean) exploite le contexte séquentiel HMM (forward-backward).
        # score_samples avec 1 seule observation perdrait ce contexte.
        posteriors    = model.predict_proba(feat_clean)   # (n_samples, n_states)
        confidence    = float(posteriors[-1, current_state]) if posteriors.shape[1] > current_state else 0.5
        confidence    = min(1.0, max(0.0, confidence))

        # Mapper par volatilite croissante
        vol_scores   = model.means_[:, 0] + model.means_[:, 1]
        sorted_states = np.argsort(vol_scores)
        regime_map = {}
        if n_states == 3:
            regime_map = {
                int(sorted_states[0]): "range",
                int(sorted_states[1]): "participation",
                int(sorted_states[2]): "panic",
            }
        elif n_states == 2:
            regime_map = {
                int(sorted_states[0]): "range",
                int(sorted_states[1]): "participation",
            }
        else:
            regime_map = {0: "range"}

        regime_name = regime_map.get(current_state, "range")
        logger.debug(
            f"[Regime] HMM {pair} state={current_state} -> {regime_name} "
            f"conf={confidence:.2f}"
        )
        return self._make_state(regime_name, confidence)

    # ──────────────────────────────────────────
    # RÈGLES TECHNIQUES (fallback sans ML)
    # ──────────────────────────────────────────

    def _detect_rules(self, df: pd.DataFrame, pair: str = "") -> RegimeState:
        """
        Détection par indicateurs techniques purs.
        Aucune dépendance externe — utilisé comme fallback.
        """
        if df is None or len(df) < 25:
            return self._make_state("range", 0.3)

        closes = df["close"].values.astype(float)
        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        p      = min(21, len(closes) - 1)

        # ATR(p)
        prev_c  = np.concatenate([[closes[0]], closes[:-1]])
        tr      = np.maximum(highs - lows, np.maximum(
            np.abs(highs - prev_c), np.abs(lows - prev_c)
        ))
        atr     = float(np.mean(tr[-p:]))
        atr_pct = atr / closes[-1] if closes[-1] > 0 else 0.0

        # RSI(p)
        rets  = np.diff(closes) / (closes[:-1] + 1e-10)
        avg_g = float(np.mean(np.maximum(rets[-p:], 0)))
        avg_l = float(np.mean(np.maximum(-rets[-p:], 0)))
        if avg_l > 1e-10:
            rsi = 100.0 - 100.0 / (1.0 + avg_g / avg_l)
        elif avg_g > 0:
            rsi = 100.0
        else:
            rsi = 50.0

        # Pente EMA(p)
        ema21  = pd.Series(closes).ewm(span=p, adjust=False).mean().values
        slope  = (ema21[-1] - ema21[-5]) / (ema21[-5] * 5.0 + 1e-10) if len(ema21) >= 6 else 0.0
        slope_n = float(np.clip(slope * 100.0, -1.0, 1.0))

        # BB width
        bb_mid   = float(np.mean(closes[-20:]))
        bb_std   = float(np.std(closes[-20:]))
        bb_width = (4.0 * bb_std) / (bb_mid + 1e-10)

        # Seuils volatilite (configurables via config)
        vol_high = config.REGIME_RULES_VOL_HIGH
        vol_low  = config.REGIME_RULES_VOL_LOW

        extended = getattr(config, "REGIME_EXTENDED_TAXONOMY", False)

        if atr_pct > vol_high * 1.5 and (rsi < 28 or rsi > 72):
            regime = "crisis" if (extended and abs(rsi - 50) > 35) else "panic"
            conf   = min(0.85, atr_pct / (vol_high * 1.5) * 0.7)
        elif extended and atr_pct > vol_high * 1.2 and slope_n > 0.07 and rsi > 55:
            regime = "bullish_trend"
            conf   = min(0.80, (rsi - 50.0) / 25.0)
        elif extended and atr_pct > vol_high * 1.2 and slope_n < -0.07 and rsi < 45:
            regime = "bearish_trend"
            conf   = min(0.80, (50.0 - rsi) / 25.0)
        elif atr_pct > vol_high and slope_n > 0.05 and rsi > 52:
            regime = "participation"
            conf   = min(0.80, (rsi - 50.0) / 30.0)
        elif atr_pct > vol_high and slope_n < -0.05 and rsi < 48:
            regime = "distribution"
            conf   = min(0.75, (50.0 - rsi) / 30.0)
        elif extended and rsi > 60 and slope_n > 0.02:
            regime = "risk_on"
            conf   = 0.55
        elif extended and rsi < 40 and slope_n < -0.02:
            regime = "risk_off"
            conf   = 0.55
        elif atr_pct < vol_low and abs(slope_n) > 0.02:
            regime = "accumulation"
            conf   = 0.55
        elif extended and bb_width < 0.004 and abs(slope_n) < 0.01:
            regime = "consolidation"
            conf   = 0.65
        elif bb_width < 0.008 and abs(slope_n) < 0.03:
            regime = "range" if not extended else "trading_range"
            conf   = 0.65
        elif extended and bb_width < 0.006 and atr_pct < vol_low * 0.8:
            regime = "efficient_market"
            conf   = 0.50
        elif extended and abs(slope_n) < 0.01 and vol_low <= atr_pct <= vol_high:
            regime = "steady_state"
            conf   = 0.50
        elif extended and slope_n > 0.01 and bb_width < 0.007:
            regime = "imbalance_bullish"
            conf   = 0.55
        elif extended and slope_n < -0.01 and bb_width < 0.007:
            regime = "imbalance_bearish"
            conf   = 0.55
        else:
            regime = "participation" if slope_n > 0 else ("range" if not extended else "trading_range")
            conf   = 0.45

        logger.debug(
            f"[Regime] Rules {pair} -> {regime} "
            f"(atr={atr_pct:.4f} rsi={rsi:.1f} slope={slope_n:.3f} conf={conf:.2f})"
        )
        return self._make_state(regime, conf)

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    def _make_state(self, regime_name: str, confidence: float) -> RegimeState:
        """Construit un RegimeState à partir du profil par défaut + confiance."""
        profiles = _get_all_profiles()
        base     = profiles.get(regime_name, _REGIME_PROFILES["range"])
        incl_tf  = getattr(config, "REGIME_PREFERRED_TF_ENABLED", False)
        return RegimeState(
            name=base.name,
            volatility=base.volatility,
            confidence=round(float(confidence), 3),
            tp_mult=base.tp_mult,
            sl_mult=base.sl_mult,
            size_mult=base.size_mult,
            strategy_override=base.strategy_override,
            preferred_timeframe=base.preferred_timeframe if incl_tf else None,
            description=base.description,
        )

    def report(self, regime: RegimeState, pair: str = "") -> str:
        """Rapport lisible du régime courant (ASCII-safe pour Windows cp1252)."""
        vol_tag = {"low": "[vert]", "medium": "[jaune]", "high": "[rouge]"}.get(
            regime.volatility, "[?]"
        )
        strat = regime.strategy_override if regime.strategy_override else "circuit_breaker"
        return (
            f"[Regime {pair}] {vol_tag} {regime.name.upper()} "
            f"(conf={regime.confidence:.0%}) | "
            f"TP x{regime.tp_mult:.1f}  SL x{regime.sl_mult:.1f}  "
            f"Size x{regime.size_mult:.1f} | strategie -> {strat} | "
            f"{regime.description}"
        )
