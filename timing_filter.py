"""
timing_filter.py
Filtrage temporel selon la méthodologie Strauss (Green Book) :
  - Kill Zones ICT (London Open, NY Open, London/NY Overlap, Asian)
  - RSI 50% neutrality gate
  - Saisonnalité intraday par paire et session
  - Confirmation multi-timeframe (MTF)
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd

import config
from gold_seasonality import GoldSeasonality

logger = logging.getLogger(__name__)

# Instance partagée (singleton léger)
_seasonality = GoldSeasonality(
    monthly_weight=config.SEASONAL_MONTHLY_W,
    dow_weight    =config.SEASONAL_DOW_W,
    tdm_weight    =config.SEASONAL_TDM_W,
)


# ──────────────────────────────────────────────────────────────
# KILL ZONES (heures UTC)
# ──────────────────────────────────────────────────────────────

KILL_ZONES = {
    "asian":    (23, 2),   # 23h00 → 02h00 UTC  (wrap-around minuit)
    "london":   (7,  9),   # 07h00 → 09h00 UTC
    "ny":       (13, 15),  # 13h00 → 15h00 UTC
    "overlap":  (13, 16),  # 13h00 → 16h00 UTC  (London / NY)
}

# Paires forex principales : pertinentes par session
_SESSION_PAIRS = {
    "asian":   {"USDJPY", "AUDUSD", "NZDUSD", "EURJPY", "GBPJPY"},
    "london":  {"EURUSD", "GBPUSD", "EURGBP", "USDCHF", "EURJPY"},
    "ny":      {"EURUSD", "GBPUSD", "USDCAD", "USDCHF", "USDJPY"},
    "overlap": {"EURUSD", "GBPUSD", "EURJPY", "GBPJPY", "USDCAD"},
}

# Matières premières / autres : pas de filtre de session strict
_SESSION_AGNOSTIC = {"XAUUSD", "XAGUSD", "BTCUSD", "ETHUSD", "US30", "NAS100", "SPX500"}


# ──────────────────────────────────────────────────────────────
# BIAIS DIRECTIONNEL INTRADAY  (heure UTC → score [-1, +1])
# Positif  = biais haussier    Négatif = biais baissier
# 0.0      = neutre            Non nul = bonus/malus de confiance
#
# Sources : Strauss Green Book §7 + études de saisonnalité ICT.
# Ces valeurs sont des approximations statistiques — le GA peut
# les affiner via l'optimiseur si TIMING_OPTIMIZE_BIAS=True.
# ──────────────────────────────────────────────────────────────

_INTRADAY_BIAS: dict[str, dict[int, float]] = {
    # EURUSD : fort biais haussier sur l'overlap London/NY (13-16h)
    "EURUSD": {
        7: 0.15, 8: 0.20, 9: 0.10,
        13: 0.25, 14: 0.30, 15: 0.20, 16: 0.10,
        20: -0.10, 21: -0.15,
    },
    # GBPUSD : volatile au London Open
    "GBPUSD": {
        7: 0.20, 8: 0.25, 9: 0.15,
        13: 0.20, 14: 0.25, 15: 0.15,
        21: -0.10,
    },
    # USDJPY : fort en session asiatique et NY Open
    "USDJPY": {
        0: 0.15, 1: 0.10, 2: 0.05,
        13: 0.20, 14: 0.20, 15: 0.10,
        8: -0.10,
    },
    # Or : biais haussier sur overlap, prudence en dead zone
    "XAUUSD": {
        7: 0.10, 8: 0.15,
        13: 0.20, 14: 0.25, 15: 0.15,
        22: -0.10, 23: -0.05,
    },
    # Argent : similaire à l'or mais plus volatil
    "XAGUSD": {
        7: 0.10, 8: 0.15,
        13: 0.25, 14: 0.30, 15: 0.20,
        22: -0.10,
    },
    # Indices US : London/NY overlap très actif
    "US30":   {13: 0.20, 14: 0.25, 15: 0.20, 16: 0.10},
    "NAS100": {13: 0.20, 14: 0.30, 15: 0.20, 16: 0.15},
    "SPX500": {13: 0.15, 14: 0.25, 15: 0.20},
}

# Biais par défaut si la paire n'est pas listée
_DEFAULT_BIAS: dict[int, float] = {
    7: 0.10, 8: 0.10, 13: 0.15, 14: 0.15, 15: 0.10,
}


# ──────────────────────────────────────────────────────────────
# CLASSE PRINCIPALE
# ──────────────────────────────────────────────────────────────

class TimingFilter:
    """
    Filtre temporel Strauss :
      • Kill Zones ICT
      • Biais de saisonnalité intraday
      • RSI 50% neutrality gate
      • Confirmation multi-timeframe (MTF)
    """

    def __init__(
        self,
        kill_zone_enabled: bool = True,
        rsi50_gate_enabled: bool = True,
        min_bias: float = 0.0,
    ):
        self.kill_zone_enabled = kill_zone_enabled
        self.rsi50_gate_enabled = rsi50_gate_enabled
        self.min_bias = min_bias   # si > 0, rejette les heures à biais nul/négatif

    # ──────────────────────────────────────────
    # DEAD ZONE (nadir de liquidité intraday)
    # ──────────────────────────────────────────

    @staticmethod
    def is_dead_zone(
        pair: str,
        dt: Optional[datetime] = None,
        dead_zone_hours: "list | None" = None,
    ) -> bool:
        """
        Retourne True si l'heure est dans la dead zone (nadir de liquidité).

        La dead zone (10h-13h UTC) correspond au creux intraday de la courbe
        en U de la liquidité — volume faible, price action non fiable sur M1/M5.

        Crypto et indices US sont exemptés (liquidité non-dépendante des sessions).
        """
        if dead_zone_hours is None:
            dead_zone_hours = config.DEAD_ZONE_HOURS_UTC

        # Crypto et indices US : pas de dead zone (liquidité continue)
        _exempt = {"BTCUSD", "ETHUSD", "SOLUSD", "US30", "NAS100", "US500", "SPX500",
                   "XAUUSD", "XAGUSD"}
        if pair.upper() in _exempt:
            return False

        # H-SMC : paires agnostiques (métaux + crypto) ignorent la dead zone —
        # la liquidité institutionnelle sur ces actifs est permanente
        if config.SMC_HYPER_MODE and pair.upper() in config.SMC_SESSION_AGNOSTIC:
            return False

        if dt is None:
            dt = datetime.now(timezone.utc)
        h = dt.hour

        for start, end in dead_zone_hours:
            if start <= h < end:
                return True
        return False

    # ──────────────────────────────────────────
    # SCHEDULE PAR PAIRE
    # ──────────────────────────────────────────

    @staticmethod
    def is_in_pair_schedule(
        pair: str,
        dt: Optional[datetime] = None,
    ) -> bool:
        """
        Vérifie que l'heure courante est dans la plage autorisée pour cette paire.

        Utilise PAIR_SCHEDULE si la paire est listée, sinon SCHEDULE_DEFAULT_PERIODS.
        Retourne True si le schedule n'est pas configuré (pas de filtre).
        """
        if dt is None:
            dt = datetime.now(timezone.utc)
        h = dt.hour

        periods = config.PAIR_SCHEDULE.get(pair.upper(), config.SCHEDULE_DEFAULT_PERIODS)
        if not periods:
            return True   # pas de restriction configurée

        for start, end in periods:
            if start <= end:
                if start <= h < end:
                    return True
            else:   # wrap-around minuit
                if h >= start or h < end:
                    return True
        return False

    # ──────────────────────────────────────────
    # SESSION
    # ──────────────────────────────────────────

    @staticmethod
    def get_session(dt: Optional[datetime] = None) -> str:
        """
        Retourne la session active : 'overlap' | 'london' | 'ny' |
        'asian' | 'dead'.
        Priorité : overlap > london > ny > asian > dead.
        """
        if dt is None:
            dt = datetime.now(timezone.utc)
        h = dt.hour

        def _in(start, end):
            if start <= end:
                return start <= h < end
            return h >= start or h < end     # wrap-around (ex: 23-02)

        if _in(*KILL_ZONES["overlap"]):
            return "overlap"
        if _in(*KILL_ZONES["london"]):
            return "london"
        if _in(*KILL_ZONES["ny"]):
            return "ny"
        if _in(*KILL_ZONES["asian"]):
            return "asian"
        return "dead"

    # ──────────────────────────────────────────
    # KILL ZONE
    # ──────────────────────────────────────────

    def is_kill_zone(
        self,
        pair: str,
        dt: Optional[datetime] = None,
        session: Optional[str] = None,
    ) -> bool:
        """
        Retourne True si le moment courant est dans une Kill Zone
        pertinente pour la paire donnée.

        Les paires agnostiques (XAUUSD, indices…) sont toujours
        considérées dans une Kill Zone active dès lors qu'une
        session majeure est ouverte.
        """
        if not self.kill_zone_enabled:
            return True   # filtre désactivé → toujours OK

        sess = session or self.get_session(dt)

        if sess == "dead":
            pair_up = pair.upper()
            if pair_up in _SESSION_AGNOSTIC and dt is not None:
                # Fenêtre résiduelle post-London (09:00-09:20 UTC)
                # L'impulsion institutionnelle reste active quelques minutes après la clôture.
                london_close_h, london_close_m = 9, 0
                minutes_since_london = (dt.hour - london_close_h) * 60 + (dt.minute - london_close_m)
                if 0 <= minutes_since_london <= config.TIMING_RESIDUAL_WINDOW_MIN:
                    logger.debug(
                        f"[Timing] {pair_up} fenêtre résiduelle London "
                        f"(+{minutes_since_london}min) — autorisé"
                    )
                    return True
                # Fenêtre résiduelle pre-NY (12:40-13:00 UTC)
                minutes_to_ny = (13 - dt.hour) * 60 - dt.minute
                if 0 <= minutes_to_ny <= config.TIMING_RESIDUAL_WINDOW_MIN:
                    logger.debug(
                        f"[Timing] {pair_up} fenêtre pré-NY "
                        f"(-{minutes_to_ny}min) — autorisé"
                    )
                    return True
            return False

        # Paire agnostique : toujours OK en session active
        if pair.upper() in _SESSION_AGNOSTIC:
            return True

        # Paire forex : vérifier si elle appartient à cette session
        relevant_pairs = _SESSION_PAIRS.get(sess, set())
        pair_up = pair.upper()
        # Accepter aussi les paires non listées (données insuffisantes)
        if not relevant_pairs or pair_up in relevant_pairs:
            return True

        # Paire forex non pertinente pour cette session
        logger.debug(f"[Timing] {pair} hors Kill Zone pour session={sess}")
        return False

    # ──────────────────────────────────────────
    # BIAIS INTRADAY
    # ──────────────────────────────────────────

    def intraday_bias(
        self,
        pair: str,
        hour_utc: Optional[int] = None,
        dt: Optional[datetime] = None,
    ) -> float:
        """
        Retourne le biais directionnel statistique pour cette paire
        à cette heure UTC. Plage : [-1.0, +1.0].
        0.0 = neutre.
        """
        if hour_utc is None:
            if dt is None:
                dt = datetime.now(timezone.utc)
            hour_utc = dt.hour

        bias_map = _INTRADAY_BIAS.get(pair.upper(), _DEFAULT_BIAS)
        return bias_map.get(hour_utc, 0.0)

    def confidence_multiplier(
        self,
        pair: str,
        direction: str,
        hour_utc: Optional[int] = None,
        dt: Optional[datetime] = None,
    ) -> float:
        """
        Multiplie la confiance d'un signal selon le biais intraday.
        Retourne un facteur entre 0.5 et 1.5.

        • biais aligné avec direction  → facteur > 1.0
        • biais neutre                 → facteur = 1.0
        • biais contraire             → facteur < 1.0
        """
        bias = self.intraday_bias(pair, hour_utc=hour_utc, dt=dt)

        # Normalise selon la direction
        aligned = bias if direction == "buy" else -bias

        # Transforme [-1, +1] → [0.5, 1.5]
        factor = 1.0 + 0.5 * aligned
        return max(0.5, min(1.5, factor))

    # ──────────────────────────────────────────
    # RSI 50% NEUTRALITY GATE
    # ──────────────────────────────────────────

    @staticmethod
    def rsi50_gate(
        rsi_series: "pd.Series | list | np.ndarray",
        direction: str,
        lookback: int = 3,
    ) -> bool:
        """
        Vérifie que le RSI a CROISÉ le seuil 50 dans la direction du trade
        au cours des `lookback` dernières barres.

        • BUY  : RSI doit être passé de < 50 à ≥ 50
        • SELL : RSI doit être passé de > 50 à ≤ 50

        Si la série est trop courte, retourne True (pas de filtre).
        """
        if isinstance(rsi_series, (list, np.ndarray)):
            arr = list(rsi_series)
        else:
            arr = list(rsi_series.values)

        if len(arr) < lookback + 1:
            return True   # données insuffisantes — on laisse passer

        recent = arr[-(lookback + 1):]

        if direction == "buy":
            # Au moins une transition < 50 → ≥ 50
            for i in range(len(recent) - 1):
                if recent[i] < 50 and recent[i + 1] >= 50:
                    return True
            # Ou RSI déjà au-dessus de 50 et montant
            if recent[-1] > 50 and recent[-1] > recent[-2]:
                return True
        else:  # sell
            for i in range(len(recent) - 1):
                if recent[i] > 50 and recent[i + 1] <= 50:
                    return True
            if recent[-1] < 50 and recent[-1] < recent[-2]:
                return True

        return False

    # ──────────────────────────────────────────
    # CONFIRMATION MTF
    # ──────────────────────────────────────────

    @staticmethod
    def mtf_confirm(
        htf_direction: str,
        ltf_df: "pd.DataFrame",
        ema_fast: int = 9,
        ema_slow: int = 21,
    ) -> bool:
        """
        Confirmation multi-timeframe : vérifie que le lower timeframe
        est aligné avec la direction du signal higher timeframe.

        Critères LTF :
          • EMA fast > EMA slow  (buy) ou EMA fast < EMA slow (sell)
          • Close au-dessus (buy) ou en-dessous (sell) de l'EMA slow

        Retourne True si confirmé ou si ltf_df insuffisant.
        """
        if ltf_df is None or len(ltf_df) < ema_slow + 5:
            return True   # pas de données → pas de filtre

        close = ltf_df["close"]
        ema_f = close.ewm(span=ema_fast, adjust=False).mean().iloc[-1]
        ema_s = close.ewm(span=ema_slow, adjust=False).mean().iloc[-1]
        price = close.iloc[-1]

        if htf_direction == "buy":
            return ema_f > ema_s and price > ema_s
        else:
            return ema_f < ema_s and price < ema_s

    # ──────────────────────────────────────────
    # PULLBACK EMA50 (Strauss — entrée en continuation)
    # ──────────────────────────────────────────

    @staticmethod
    def ema50_pullback_gate(
        df: "pd.DataFrame",
        direction: str,
        ema_period: int = 50,
        proximity_pct: float = 0.002,
    ) -> bool:
        """
        Valide que le prix se trouve dans un rayon de `proximity_pct`
        de l'EMA(`ema_period`) — optimal pour les entrées en continuation.

        Logique :
          • prix dans la zone pullback EMA → entrée temporellement optimale
          • prix loin de l'EMA (extension) → attendre le retour

        Retourne True si dans la zone OU si données insuffisantes.
        """
        if df is None or len(df) < ema_period + 5:
            return True
        close = df["close"]
        ema = float(close.ewm(span=ema_period, adjust=False).mean().iloc[-1])
        if ema == 0:
            return True
        proximity = abs(float(close.iloc[-1]) - ema) / ema
        return proximity <= proximity_pct

    # ──────────────────────────────────────────
    # CANDLE CONFIRMATION (anti faux-départ)
    # ──────────────────────────────────────────

    @staticmethod
    def candle_confirm_gate(
        df: "pd.DataFrame",
        direction: str,
        n_bars: int = 1,
    ) -> bool:
        """
        Confirmation N bougies directionnelles après le signal.

        Vérifie que les `n_bars` dernières bougies (closes) progressent
        dans la direction du signal :
          BUY  : close[i] > close[i-1]  pour chaque i dans les n_bars dernières barres
          SELL : close[i] < close[i-1]

        Une seule bougie contre-directionnelle invalide la confirmation.
        Retourne True si confirmé ou si données insuffisantes.
        """
        if df is None or len(df) < n_bars + 2:
            return True
        closes = df["close"].values
        for i in range(1, n_bars + 1):
            if direction == "buy":
                if closes[-i] <= closes[-(i + 1)]:
                    return False
            else:
                if closes[-i] >= closes[-(i + 1)]:
                    return False
        return True

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE UNIQUE
    # ──────────────────────────────────────────

    def allow_trade(
        self,
        pair: str,
        direction: str,
        rsi_series: "pd.Series | list | np.ndarray | None" = None,
        ltf_df: "pd.DataFrame | None" = None,
        df: "pd.DataFrame | None" = None,
        dt: Optional[datetime] = None,
        mtf_enabled: bool = False,
        ema50_pullback_enabled: bool = False,
        ema50_period: int = 50,
        ema50_proximity_pct: float = 0.002,
        candle_confirm_enabled: bool = False,
        candle_confirm_bars: int = 1,
        seasonal_enabled: bool = False,
        seasonal_hard_block: bool = False,
        seasonal_hard_block_thr: float = -0.30,
        seasonal_decompose_enabled: bool = False,
        pair_schedule_enabled: bool = False,
        dead_zone_enabled: bool = False,
        market_structure: str = "",
    ) -> tuple[bool, float]:
        """
        Agrège tous les filtres et retourne :
          (allowed: bool, confidence_factor: float)

        • allowed         = True si tous les filtres actifs sont passés
        • confidence_factor = multiplicateur composé [0.4, 2.0]

        market_structure : structure détectée par MarketAnalyzer
          ("trending" | "ranging" | "volatile" | "")
          - En dead zone + market_structure fournie : mode QUANT (réduit confiance,
            ne bloque pas — re-route vers mean reversion basse conviction)
          - En ranging : RSI50 gate suspendu (porte contre-productive hors tendance)

        Ordre des vérifications :
          0. Dead zone intraday (nadir liquidité 10-13 UTC)
          0b. Schedule par paire (plage horaire paire-spécifique)
          1. Kill Zone
          2. RSI 50 gate (suspendu si market_structure == "ranging")
          3. MTF confirmation (optionnel)
          4. Pullback EMA50 (optionnel — continuation)
          5. Candle confirmation (optionnel — anti faux-départ)
          6. Saisonnalité or (optionnel — hard block ou modifier)
          7. Calcul du multiplicateur de confiance intraday
        """
        if dt is None:
            dt = datetime.now(timezone.utc)

        sess = self.get_session(dt)
        hour = dt.hour

        # 0. Dead zone intraday
        if dead_zone_enabled and config.DEAD_ZONE_ENABLED:
            if self.is_dead_zone(pair, dt, config.DEAD_ZONE_HOURS_UTC):
                if market_structure:
                    # Mode QUANT : on ne bloque pas, on réduit la confiance et on
                    # signale un re-routage vers une stratégie basse conviction.
                    # La dead zone reste liquide pour les paires agnostiques —
                    # on laisse passer avec un facteur dégradé plutôt que de rejeter.
                    logger.info(
                        f"[Timing] {pair} dead zone ({hour:02d}h UTC) — "
                        f"mode QUANT actif (structure={market_structure}), "
                        f"confiance reduite (x0.60)"
                    )
                    # On court-circuite les autres portes temporelles et on rend
                    # la main avec un facteur réduit ; les filtres de qualité de
                    # signal (RSI50, MTF, EMA50, seasonal) restent applicables.
                    quant_factor = 0.60
                    # Saisonnalité — seul filtre de qualité maintenu en dead zone
                    if seasonal_enabled and config.SEASONAL_ENABLED:
                        seas_score = _seasonality.get_score(pair, dt)
                        if seasonal_hard_block and config.SEASONAL_HARD_BLOCK:
                            if not _seasonality.is_favorable(
                                pair, direction, dt,
                                threshold=seasonal_hard_block_thr,
                            ):
                                logger.info(
                                    f"[Timing] {pair} {direction} rejeté — "
                                    f"saisonnalite defavorable en dead zone "
                                    f"(score={seas_score:+.3f})"
                                )
                                return False, 1.0
                        seas_mod = _seasonality.confidence_modifier(direction, seas_score)
                        quant_factor = round(float(np.clip(quant_factor * seas_mod, 0.4, 1.0)), 3)
                    return True, quant_factor
                else:
                    logger.debug(
                        f"[Timing] {pair} rejeté — dead zone "
                        f"({hour:02d}h UTC, nadir liquidite)"
                    )
                    return False, 1.0

        # 0b. Schedule par paire
        if pair_schedule_enabled:
            if not self.is_in_pair_schedule(pair, dt):
                logger.debug(
                    f"[Timing] {pair} rejeté — hors plage schedule "
                    f"paire ({hour:02d}h UTC)"
                )
                return False, 1.0

        # 1. Kill Zone
        if not self.is_kill_zone(pair, dt=dt, session=sess):
            logger.debug(f"[Timing] {pair} rejeté — hors Kill Zone ({sess})")
            return False, 1.0

        # 2. RSI 50 gate
        # Suspendu en ranging : le RSI oscille autour de 50 sans jamais le croiser
        # franchement — la porte bloque systématiquement les meilleurs setups range.
        rsi50_active = self.rsi50_gate_enabled and market_structure != "ranging"
        if rsi50_active and rsi_series is not None:
            if not self.rsi50_gate(rsi_series, direction):
                logger.debug(
                    f"[Timing] {pair} {direction} rejeté — RSI 50 gate"
                    + (f" (structure={market_structure})" if market_structure else "")
                )
                return False, 1.0
        elif self.rsi50_gate_enabled and market_structure == "ranging":
            logger.debug(
                f"[Timing] {pair} {direction} — RSI 50 gate suspendu (ranging)"
            )

        # 3. MTF confirmation
        if mtf_enabled and ltf_df is not None:
            if not self.mtf_confirm(direction, ltf_df):
                logger.debug(f"[Timing] {pair} {direction} rejeté — MTF non confirmé")
                return False, 1.0

        # 4. Pullback EMA50 (Strauss — entrées continuation)
        if ema50_pullback_enabled and df is not None:
            if not self.ema50_pullback_gate(df, direction, ema50_period, ema50_proximity_pct):
                logger.debug(
                    f"[Timing] {pair} {direction} rejeté — "
                    f"hors zone pullback EMA{ema50_period} (>{ema50_proximity_pct*100:.1f}%)"
                )
                return False, 1.0

        # 5. Candle confirmation (anti faux-départ)
        if candle_confirm_enabled and df is not None:
            if not self.candle_confirm_gate(df, direction, candle_confirm_bars):
                logger.debug(
                    f"[Timing] {pair} {direction} rejeté — "
                    f"confirmation {candle_confirm_bars} bougies non validée"
                )
                return False, 1.0

        # 6. Saisonnalité (or et autres paires)
        seasonal_factor = 1.0
        if seasonal_enabled and config.SEASONAL_ENABLED:
            # Composante décomposée (optionnelle, coûteuse)
            decomp_score = 0.0
            if seasonal_decompose_enabled and config.SEASONAL_DECOMPOSE_ENABLED and df is not None:
                decomp_score = _seasonality.decompose_score(df, period=config.SEASONAL_DECOMPOSE_PERIOD)

            seas_score = _seasonality.get_score(pair, dt)
            # Fusionner avec la composante décomposée (si disponible)
            if decomp_score != 0.0:
                seas_score = 0.7 * seas_score + 0.3 * decomp_score
                seas_score = float(np.clip(seas_score, -1.0, 1.0))

            if seasonal_hard_block and config.SEASONAL_HARD_BLOCK:
                if not _seasonality.is_favorable(pair, direction, dt,
                                                  threshold=seasonal_hard_block_thr):
                    logger.info(
                        f"[Timing] {pair} {direction} rejeté — "
                        f"saisonnalité défavorable (score={seas_score:+.3f} < "
                        f"{seasonal_hard_block_thr})"
                    )
                    return False, 1.0

            seasonal_factor = _seasonality.confidence_modifier(direction, seas_score)
            logger.debug(
                f"[Timing] {pair} saisonnalité score={seas_score:+.3f} "
                f"→ factor={seasonal_factor:.3f}"
            )

        # 7. Biais intraday (min_bias check)
        bias = self.intraday_bias(pair, hour_utc=hour)
        aligned_bias = bias if direction == "buy" else -bias
        if self.min_bias > 0 and aligned_bias < -self.min_bias:
            logger.debug(f"[Timing] {pair} {direction} rejeté — biais contraire ({aligned_bias:.2f})")
            return False, 1.0

        intraday_factor = self.confidence_multiplier(pair, direction, hour_utc=hour)
        # Combiner les deux facteurs multiplicatifs, plafonné à 2.0
        combined_factor = round(float(np.clip(intraday_factor * seasonal_factor, 0.4, 2.0)), 3)
        return True, combined_factor
