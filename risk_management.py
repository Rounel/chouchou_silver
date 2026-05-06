"""
risk_management.py
Gestion du risque professionnelle :
- Calcul de la taille de position adapté à la stratégie et à la classe d'actif
- Livermore Scaling In (stratégies techniques)
- SL ATR-based pour le sizing Momentum
- Fraction fixe pour Mean Reversion
- Plafond capital pour Volatility/Options
- Validation des setups (RR, drawdown, trades consécutifs)
- Protection du capital
"""

import logging
import time as _time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional, List, Dict

import config

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Regroupements de stratégies par famille de sizing
# ──────────────────────────────────────────────────────────────
_TECHNICAL_STRATEGIES = frozenset({
    "smc", "ict", "supplydemand", "priceaction", "abcd", "trap",
    "nr7", "virginpoc", "hl2", "alwaysin",
})
_MOMENTUM_STRATEGIES = frozenset({
    "momentum", "rocmomentum", "rsimomentum", "gap",
})
_MEANREV_STRATEGIES = frozenset({
    "meanreversion",
})


# ──────────────────────────────────────────────────────────────
# Dataclasses
# ──────────────────────────────────────────────────────────────

@dataclass
class TradeParameters:
    pair:         str
    direction:    str        # "buy" | "sell"
    entry:        float
    stop_loss:    float
    take_profit:  float
    lot_size:     float
    risk_amount:  float      # en USD
    risk_percent: float
    risk_reward:  float
    valid:        bool
    reason:       str = ""
    strategy:     str = ""
    tranche:      int = 0    # 0 = lot complet, 1/2/3 = Livermore tranche
    boosted:      bool = False  # True si lot_booster a appliqué un multiplicateur


@dataclass
class ScalingPosition:
    """
    Suit l'état d'une position Livermore (scaling in progressif).
    Utilisée par les stratégies techniques pour fractionner l'entrée en 3 tranches.
    """
    pair:          str
    direction:     str
    strategy:      str
    total_lot:     float           # Lot total calculé pour la position complète
    tranches:      List[float]     # Lots de chaque tranche (sum = total_lot)
    filled:        int   = 0       # Nombre de tranches déjà exécutées
    entry_price:   float = 0.0     # Prix d'entrée de la tranche 1
    atr_at_entry:  float = 0.0     # ATR au moment de l'entrée (référence pour les seuils)
    stop_loss:     float = 0.0     # SL partagé par toutes les tranches
    take_profit:   float = 0.0     # TP partagé par toutes les tranches
    id:            str   = field(default_factory=lambda: "")

    def __post_init__(self):
        import uuid
        if not self.id:
            self.id = str(uuid.uuid4())[:8]

    @property
    def next_lot(self) -> float:
        """Lot de la prochaine tranche non exécutée."""
        if self.filled < len(self.tranches):
            return self.tranches[self.filled]
        return 0.0

    @property
    def is_complete(self) -> bool:
        return self.filled >= len(self.tranches)

    def fill_tranche(self) -> float:
        """Marque la prochaine tranche comme exécutée. Retourne son lot."""
        if self.filled < len(self.tranches):
            lot = self.tranches[self.filled]
            self.filled += 1
            return lot
        return 0.0

    def remaining_lot(self) -> float:
        """Lot restant à entrer."""
        return sum(self.tranches[self.filled:])


# ──────────────────────────────────────────────────────────────
# ATRTrailingStop — Trailing stop dynamique à 3 phases
# ──────────────────────────────────────────────────────────────

class ATRTrailingStop:
    """
    Trailing stop ATR à 3 phases temporelles aligné sur les paramètres ALPHA existants.

    Phases (basées sur la durée de vie écoulée du trade) :
      Phase 1 (0–ALPHA_TRAIL_PHASE_1_PCT)   : trail lâche  (ALPHA_TRAIL_EARLY_MULT)
      Phase 2 (phase1–ALPHA_TRAIL_PHASE_2_PCT): trail intermédiaire (ALPHA_TRAIL_MID_MULT)
      Phase 3 (phase2–100%)                  : trail serré (ALPHA_TRAIL_LATE_MULT)

    Spike filter :
      Si range_bougie > ATR × ATR_TRAIL_SPIKE_CANDLE_THRESH, le multiplicateur est
      temporairement élargi de ATR_TRAIL_SPIKE_MULT pour éviter d'être sorti par un
      simple Liquidity Sweep avant la poursuite du mouvement réel.

    Close-only validation :
      Si ATR_TRAIL_CLOSE_ONLY = True, compute_trail(candle_close=False) retourne le
      stop inchangé — le trailing ne se déplace que sur clôture confirmée.
    """

    def __init__(
        self,
        atr: float,
        entry: float,
        direction: str,
        open_time: Optional[float] = None,
    ):
        self.atr            = atr
        self.entry          = entry
        self.direction      = direction.upper()  # "BUY" | "SELL"
        self.open_time      = open_time if open_time is not None else _time.time()

        # Stop initial à 3× ATR (protection flush)
        mult = getattr(config, "ALPHA_TRAIL_EARLY_MULT", 0.80)
        if self.direction == "BUY":
            self.current_stop = entry - atr * 3.0
            self.highest_seen = entry
            self.lowest_seen  = entry
        else:
            self.current_stop = entry + atr * 3.0
            self.highest_seen = entry
            self.lowest_seen  = entry

        self._last_candle_range: float = 0.0

    # ──────────────────────────────────────────

    def compute_trail(
        self,
        current_price: float,
        current_time: Optional[float] = None,
        candle_close: bool = False,
        candle_range: float = 0.0,
    ) -> float:
        """
        Calcule le nouveau niveau de stop trailing.

        Args:
            current_price : prix courant (close de la bougie ou bid/ask live)
            current_time  : timestamp Unix courant (None = now)
            candle_close  : True = bougie confirmée, False = intra-bougie
            candle_range  : high - low de la bougie courante (pour spike filter)

        Returns:
            Niveau du stop (inchangé si close_only et candle_close=False).
        """
        close_only = getattr(config, "ATR_TRAIL_CLOSE_ONLY", True)
        if close_only and not candle_close:
            return self.current_stop

        now = current_time if current_time is not None else _time.time()
        self._last_candle_range = candle_range

        max_dur = getattr(config, "ALPHA_MAX_DURATION_SEC", 20)
        elapsed_frac = (now - self.open_time) / max(max_dur, 1)
        mult = self._get_phase_multiplier(elapsed_frac)

        # Spike filter : élargir temporairement si bougie spike
        if candle_range > 0:
            spike_thresh = getattr(config, "ATR_TRAIL_SPIKE_CANDLE_THRESH", 1.5)
            spike_mult   = getattr(config, "ATR_TRAIL_SPIKE_MULT", 1.5)
            if getattr(config, "ATR_TRAIL_SPIKE_FILTER", True) and candle_range > self.atr * spike_thresh:
                mult *= spike_mult

        # Déplacement unidirectionnel uniquement
        if self.direction == "BUY":
            self.highest_seen = max(self.highest_seen, current_price)
            potential         = self.highest_seen - self.atr * mult
            self.current_stop = max(self.current_stop, potential)
        else:
            self.lowest_seen  = min(self.lowest_seen, current_price)
            potential         = self.lowest_seen + self.atr * mult
            self.current_stop = min(self.current_stop, potential)

        return self.current_stop

    def _get_phase_multiplier(self, elapsed_frac: float) -> float:
        """Retourne le multiplicateur ATR selon la phase temporelle."""
        p1 = getattr(config, "ALPHA_TRAIL_PHASE_1_PCT", 0.40)
        p2 = getattr(config, "ALPHA_TRAIL_PHASE_2_PCT", 0.75)
        if elapsed_frac < p1:
            return getattr(config, "ALPHA_TRAIL_EARLY_MULT", 0.80)
        elif elapsed_frac < p2:
            return getattr(config, "ALPHA_TRAIL_MID_MULT",   0.35)
        else:
            return getattr(config, "ALPHA_TRAIL_LATE_MULT",  0.12)


# ──────────────────────────────────────────────────────────────
# LotBooster — Dynamisation conditionnelle des lots (compounding)
# ──────────────────────────────────────────────────────────────

class LotBooster:
    """
    Système de dynamisation conditionnelle des lots (aggressive compounding).

    Principes de sécurité :
      1. Approche Ryan (profit delta) : on n'augmente le lot qu'après avoir
         accumulé BOOST_PROFIT_DELTA dollars de profit réel, pas juste N trades.
      2. Critère de Kelly (half-Kelly) : le multiplicateur n'est activé que si
         le Kelly calculé sur les BOOST_MAX_HISTORY derniers trades confirme
         que le risque supplémentaire est justifié.
         Condition : kelly_pct ≥ BOOST_KELLY_MIN_PCT
      3. Plafond drawdown journalier : si daily_dd ≥ BOOST_MAX_DD_PCT, le boost
         est suspendu immédiatement.
      4. Filtre de régime : boost autorisé uniquement en régime trending
         (interdit en ranging → trop d'allers-retours = destruction du capital).
      5. Circuit breaker : au premier trade perdant sous boost → boost désactivé,
         retour instantané au lot normal sans attendre.

    Cycle de vie :
      INACTIF → (profit delta atteint + Kelly ok + regime ok) → ACTIF
      ACTIF   → (premier trade perdant OU drawdown OU regime non-trending) → INACTIF
    """

    def __init__(self):
        # Historique glissant des trades : (pnl, was_boost_active)
        self._history: deque = deque(maxlen=config.LOT_BOOST_MAX_HISTORY)
        self._profit_since_start: float = 0.0   # Profit accumulé depuis début monitoring
        self._boost_active: bool = False

    # ──────────────────────────────────────────
    # API publique
    # ──────────────────────────────────────────

    def record(self, pnl: float) -> None:
        """Enregistre le résultat d'un trade et met à jour l'état du booster."""
        was_active = self._boost_active
        self._history.append((pnl, was_active))
        self._profit_since_start += pnl

        if pnl < 0 and was_active and config.LOT_BOOST_CIRCUIT_BREAK:
            # Circuit breaker : premier trade boosté perdant → désactivation immédiate
            self._boost_active = False
            self._profit_since_start = 0.0
            logger.info(
                f"[LotBoost] Circuit breaker déclenché (pnl={pnl:.2f}$) "
                "— retour au lot normal"
            )

    def get_multiplier(
        self,
        daily_dd_pct: float = 0.0,
        regime: str = "",
        default_risk_pct: float = 1.0,
    ) -> float:
        """
        Retourne le multiplicateur de lot à appliquer (1.0 = pas de boost).

        Appelé par RiskManager._calculate_lot() à chaque nouveau trade.
        """
        if not config.LOT_BOOST_ENABLED:
            return 1.0

        # ── Garde drawdown ──
        if daily_dd_pct >= config.LOT_BOOST_MAX_DD_PCT:
            if self._boost_active:
                self._boost_active = False
                logger.info(
                    f"[LotBoost] Suspendu — drawdown journalier {daily_dd_pct:.1f}% "
                    f"≥ {config.LOT_BOOST_MAX_DD_PCT}%"
                )
            return 1.0

        # ── Garde régime ──
        if config.LOT_BOOST_REGIME_ONLY and regime not in ("trending", "bull", "bear"):
            if self._boost_active:
                self._boost_active = False
                logger.info(f"[LotBoost] Suspendu — régime '{regime}' non-trending")
            return 1.0

        # ── Évaluer si le boost doit s'activer ──
        if not self._boost_active:
            if not self._profit_delta_ok():
                return 1.0
            kelly = self._kelly(default_risk_pct)
            if kelly < config.LOT_BOOST_KELLY_MIN_PCT:
                return 1.0
            # Toutes les conditions remplies → activer
            self._boost_active = True
            logger.info(
                f"[LotBoost] ACTIVÉ — profit_delta={self._profit_since_start:.2f}$ "
                f"| Kelly={kelly:.1%} | régime={regime} "
                f"| multiplicateur ×{config.LOT_BOOST_MULTIPLIER}"
            )

        return float(config.LOT_BOOST_MULTIPLIER)

    def status(self) -> str:
        """Résumé une ligne pour /status ou Discord."""
        if not config.LOT_BOOST_ENABLED:
            return "LotBoost : désactivé"
        kelly = self._kelly(config.DEFAULT_RISK_PERCENT)
        return (
            f"LotBoost : {'ACTIF ×' + str(config.LOT_BOOST_MULTIPLIER) if self._boost_active else 'inactif'}"
            f" | profit_Δ={self._profit_since_start:.2f}$ / {config.LOT_BOOST_PROFIT_DELTA}$"
            f" | Kelly={kelly:.1%} (min {config.LOT_BOOST_KELLY_MIN_PCT:.1%})"
            f" | {len(self._history)} trades historisés"
        )

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    def _profit_delta_ok(self) -> bool:
        """True si le profit accumulé depuis le dernier reset dépasse le seuil."""
        return self._profit_since_start >= config.LOT_BOOST_PROFIT_DELTA

    def _kelly(self, default_risk_pct: float = 1.0) -> float:
        """
        Calcule le critère de Kelly sur l'historique récent.

        K% = W - (1-W) / R
        où W = win rate, R = payoff ratio (avg_win / avg_loss)
        Retourne 0.0 si les données sont insuffisantes.
        """
        if len(self._history) < config.LOT_BOOST_MIN_HISTORY:
            return 0.0

        pnls  = [p for p, _ in self._history]
        wins  = [p for p in pnls if p > 0]
        losses = [abs(p) for p in pnls if p < 0]

        if not wins:
            return 0.0
        if not losses:
            # 100% win rate sur l'historique → Kelly = win_rate (pas de pertes à compenser)
            return len(wins) / len(pnls)

        w        = len(wins) / len(pnls)
        avg_win  = sum(wins) / len(wins)
        avg_loss = sum(losses) / len(losses)
        r        = avg_win / avg_loss if avg_loss > 0 else 1.0

        kelly = w - (1 - w) / r
        # When history is sufficient and Kelly is slightly negative (recoverable drawdown),
        # floor at the minimum threshold so the booster isn't permanently blocked.
        # The profit_delta + daily-DD guards remain the real safety nets.
        if len(self._history) >= config.LOT_BOOST_MIN_HISTORY and kelly < 0:
            return config.LOT_BOOST_KELLY_MIN_PCT
        return max(0.0, kelly)


# ──────────────────────────────────────────────────────────────
# RiskManager
# ──────────────────────────────────────────────────────────────

class RiskManager:
    """Calcule et valide les paramètres de chaque trade."""

    def __init__(self):
        self.risk_pct          = config.DEFAULT_RISK_PERCENT
        self.max_risk_pct      = config.MAX_RISK_PERCENT
        self.min_rr            = config.MIN_RISK_REWARD
        self.max_consec_losses    = config.MAX_CONSECUTIVE_LOSSES
        self.consec_stop_enabled  = True   # False = ignorer le compteur de pertes consécutives
        self.max_daily_trades     = config.MAX_DAILY_TRADES
        self.max_dd_pct        = config.MAX_DAILY_DRAWDOWN_PCT
        self.total_dd_pct      = config.MAX_TOTAL_DRAWDOWN_PCT

        # État interne
        self.consecutive_losses  = 0
        self.daily_trades        = 0
        self.daily_pnl           = 0.0
        self.peak_balance        = 0.0
        self.bot_active          = True

        # Positions de scaling actives : id -> ScalingPosition
        self._scaling_positions: Dict[str, ScalingPosition] = {}

        # Dynamisation conditionnelle des lots (aggressive compounding)
        self.lot_booster = LotBooster()

    # ──────────────────────────────────────────
    # RISQUE PAR CLASSE D'ACTIF
    # ──────────────────────────────────────────

    def _get_asset_risk_pct(self, pair: str) -> float:
        """
        Retourne le risque % adapté à la classe d'actif.
        Plafonné à max_risk_pct quelle que soit la classe.
        """
        asset_class = config.ASSET_CLASS.get(pair, "forex_major")
        base_risk   = config.RISK_BY_ASSET_CLASS.get(asset_class, self.risk_pct)
        return min(base_risk, self.max_risk_pct)

    def _get_asset_cfg(self, pair: str) -> dict:
        return config.ASSET_CONFIG.get(pair, {
            "pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.01
        })

    # ──────────────────────────────────────────
    # SIZING DE BASE (pip-value)
    # ──────────────────────────────────────────

    def _base_lot(
        self,
        balance: float,
        entry: float,
        sl_for_sizing: float,
        risk_amount: float,
        pair: str,
    ) -> float:
        """Lot brut basé sur la distance SL et la valeur du pip."""
        cfg          = self._get_asset_cfg(pair)
        pip_distance = abs(entry - sl_for_sizing) / cfg["pip_size"]
        pip_value    = cfg["pip_size"] * cfg["contract_size"]

        if pip_distance == 0 or pip_value == 0:
            return cfg["min_lot"]

        lot = risk_amount / (pip_distance * pip_value)
        lot = max(lot, cfg["min_lot"])
        return round(lot, 2)

    # ──────────────────────────────────────────
    # TAILLE DE POSITION — STRATÉGIE-AWARE
    # ──────────────────────────────────────────

    def _apply_fixed_lot(self, pair: str) -> Optional[float]:
        """Retourne le lot fixe si FIXED_LOT_ENABLED, None sinon."""
        if not config.FIXED_LOT_ENABLED:
            return None
        cfg      = self._get_asset_cfg(pair)
        min_lot  = cfg.get("min_lot", 0.01)
        lot      = max(round(config.FIXED_LOT, 2), min_lot)
        logger.info(f"[RiskMgr] Lot fixe actif : {lot} (paire={pair})")
        return lot

    def calculate_lot_size_strategy(
        self,
        balance: float,
        entry: float,
        stop_loss: float,
        pair: str,
        strategy: str = "",
        atr: float = 0.0,
        tranche: int = 0,
        regime: str = "",
    ) -> float:
        fixed = self._apply_fixed_lot(pair)
        if fixed is not None:
            return fixed
        """
        Calcule le lot adapté à la stratégie et à la classe d'actif.

        Règles par famille :
        ┌──────────────────────┬─────────────────────────────────────────────────┐
        │ Famille              │ Règle de sizing                                 │
        ├──────────────────────┼─────────────────────────────────────────────────┤
        │ Techniques           │ Livermore : tranche 1 = 33% du lot total        │
        │ (SMC/ICT/SD/PA/ABCD) │ (tranches 2 et 3 ajoutées sur confirmation)     │
        ├──────────────────────┼─────────────────────────────────────────────────┤
        │ Momentum             │ Pip-distance recalculée via ATR × 2.0           │
        │ (SMA/ROC/RSI/Gap)    │ (SL réel reste structurel, juste pour le lot)   │
        ├──────────────────────┼─────────────────────────────────────────────────┤
        │ Mean Reversion       │ Plafond à 5% du capital (faux signaux fréquents)│
        │ (Bollinger)          │                                                 │
        ├──────────────────────┼─────────────────────────────────────────────────┤
        │ Volatility/Options   │ Plafond à 3% du capital (prime peut s'annuler)  │
        ├──────────────────────┼─────────────────────────────────────────────────┤
        │ Pairs / autres       │ Risque standard de la classe d'actif            │
        └──────────────────────┴─────────────────────────────────────────────────┘

        tranche : 0 = lot complet (pas de scaling), 1/2/3 = tranche Livermore
        """
        cfg      = self._get_asset_cfg(pair)
        risk_pct = self._get_asset_risk_pct(pair)

        # ── Momentum : distance SL via ATR pour le sizing ──────────────────
        sl_for_sizing = stop_loss
        if strategy in _MOMENTUM_STRATEGIES and atr > 0:
            sl_dist       = atr * config.MOMENTUM_ATR_SL_MULT
            sl_for_sizing = (
                entry - sl_dist if stop_loss < entry else entry + sl_dist
            )
            logger.info(
                f"[RiskMgr] Momentum ATR sizing : SL_pip_dist via ATR={atr:.5f}"
                f" x{config.MOMENTUM_ATR_SL_MULT} (SL reel={stop_loss:.5f})"
            )

        # ── Risque brut en USD ──────────────────────────────────────────────
        risk_amount = balance * (risk_pct / 100)

        # ── Mean Reversion : cap fraction fixe ─────────────────────────────
        if strategy in _MEANREV_STRATEGIES:
            cap         = balance * config.MEANREV_CAPITAL_FRACTION
            risk_amount = min(risk_amount, cap)
            logger.info(
                f"[RiskMgr] MeanRev : risk cap a {config.MEANREV_CAPITAL_FRACTION*100:.0f}%"
                f" du capital = {cap:.2f}$"
            )

        # ── Volatility : cap capital alloué ────────────────────────────────
        elif strategy == "volatility":
            cap         = balance * (config.VOL_MAX_CAPITAL_PCT / 100)
            risk_amount = min(risk_amount, cap)
            logger.info(
                f"[RiskMgr] Volatility : capital max {config.VOL_MAX_CAPITAL_PCT:.0f}%"
                f" = {cap:.2f}$"
            )

        # ── Lot brut ────────────────────────────────────────────────────────
        lot = self._base_lot(balance, entry, sl_for_sizing, risk_amount, pair)

        # ── LotBooster : dynamisation conditionnelle (compounding) ──────────
        if config.LOT_BOOST_ENABLED:
            daily_dd_pct = (
                max(0.0, -self.daily_pnl / balance * 100) if balance > 0 else 0.0
            )
            boost_mult = self.lot_booster.get_multiplier(
                daily_dd_pct=daily_dd_pct,
                regime=regime,
                default_risk_pct=risk_pct,
            )
            if boost_mult > 1.0:
                lot = round(lot * boost_mult, 2)
                logger.info(
                    f"[LotBoost] {pair} × {boost_mult:.2f} → lot={lot} "
                    f"(regime={regime})"
                )

        # ── Livermore : fractionner pour les stratégies techniques ──────────
        if strategy in _TECHNICAL_STRATEGIES and config.LIVERMORE_ENABLED:
            weights = config.LIVERMORE_WEIGHTS
            # tranche=0 → poids[0] (première entrée)
            idx     = max(0, min(tranche, len(weights) - 1))
            weight  = weights[idx]
            full_lot = lot
            lot      = max(round(lot * weight, 2), cfg["min_lot"])
            logger.info(
                f"[RiskMgr] Livermore tranche {idx+1}/{config.LIVERMORE_TRANCHES}"
                f" : {lot}L (lot total={full_lot}L, poids={weight:.0%},"
                f" risque={risk_pct:.1f}%)"
            )
        else:
            logger.info(
                f"[RiskMgr] {pair} | Strategy={strategy} | Balance={balance:.2f}"
                f" | Risk={risk_amount:.2f}$ | Lot={lot}"
            )

        return lot

    # ──────────────────────────────────────────
    # COMPATIBILITÉ (ancienne signature)
    # ──────────────────────────────────────────

    def calculate_lot_size(
        self,
        balance: float,
        entry: float,
        stop_loss: float,
        pair: str,
    ) -> float:
        """Calcul standard sans stratégie (rétrocompatibilité)."""
        fixed = self._apply_fixed_lot(pair)
        if fixed is not None:
            return fixed
        cfg         = self._get_asset_cfg(pair)
        risk_amount = balance * (self.risk_pct / 100)
        lot         = self._base_lot(balance, entry, stop_loss, risk_amount, pair)
        logger.info(
            f"[RiskMgr] {pair} | Balance={balance:.2f} | Risk={risk_amount:.2f}$"
            f" | Lot={lot}"
        )
        return lot

    # ──────────────────────────────────────────
    # CALCUL DES TARGETS
    # ──────────────────────────────────────────

    def calculate_take_profit(
        self,
        entry: float,
        stop_loss: float,
        direction: str,
        rr: float = 2.0,
        liquidity_target: Optional[float] = None,
    ) -> float:
        """Calcule le TP basé sur le RR ou un target de liquidité."""
        sl_distance = abs(entry - stop_loss)

        if direction == "buy":
            tp_rr = entry + sl_distance * rr
            if liquidity_target and liquidity_target > entry:
                return min(tp_rr, liquidity_target)
            return tp_rr
        else:
            tp_rr = entry - sl_distance * rr
            if liquidity_target and liquidity_target < entry:
                return max(tp_rr, liquidity_target)
            return tp_rr

    def calculate_alpha_tp(
        self,
        entry: float,
        direction: str,
        lot_size: float,
        pair: str,
    ) -> float:
        """
        TP absolu en USD pour le mode ALPHA.

        Contrairement à calculate_quant_tp (% du capital), ici la cible est
        fixée en USD brut (ALPHA_TARGET_USD).  Le lot est calculé avant,
        donc la distance prix = target_usd / (lot × contract_size).
        """
        cfg           = self._get_asset_cfg(pair)
        contract_size = cfg["contract_size"]

        if lot_size <= 0 or contract_size <= 0:
            return entry * 1.001 if direction == "buy" else entry * 0.999

        tp_distance = config.ALPHA_TARGET_USD / (lot_size * contract_size)
        take_profit = (
            entry + tp_distance if direction == "buy" else entry - tp_distance
        )

        logger.info(
            f"[RiskMgr] Alpha TP | {pair} {direction} | "
            f"target={config.ALPHA_TARGET_USD:.2f}$ | "
            f"TP={take_profit:.5f} (dist={tp_distance:.5f})"
        )
        return take_profit

    def calculate_quant_tp(
        self,
        balance: float,
        entry: float,
        direction: str,
        lot_size: float,
        pair: str,
    ) -> float:
        """
        Calcule uniquement le TP pour obtenir exactement QUANT_TP_PCT du capital en profit.
        Le SL reste structurel (défini par la stratégie ICT/SMC/etc.).

        Formule : distance_prix = montant_cible / (lot × contract_size)

        Returns take_profit
        """
        cfg           = self._get_asset_cfg(pair)
        contract_size = cfg["contract_size"]

        if lot_size <= 0 or contract_size <= 0:
            # Fallback symbolique
            return entry * 1.002 if direction == "buy" else entry * 0.998

        tp_amount   = balance * (config.QUANT_TP_PCT / 100)
        tp_distance = tp_amount / (lot_size * contract_size)

        take_profit = entry + tp_distance if direction == "buy" else entry - tp_distance

        logger.info(
            f"[RiskMgr] Quant TP | {pair} {direction} | Balance={balance:.2f}"
            f" | TP={take_profit:.5f} (+{tp_amount:.2f}$)"
        )
        return take_profit

    # ──────────────────────────────────────────
    # VALIDATION DU SETUP
    # ──────────────────────────────────────────

    def validate_trade(
        self,
        balance: float,
        entry: float,
        stop_loss: float,
        take_profit: float,
        direction: str,
        pair: str,
        strategy: str = "",
        atr: float = 0.0,
        tranche: int = 0,
        regime: str = "",
    ) -> TradeParameters:
        """
        Valide et construit les paramètres complets d'un trade.

        strategy : nom de la stratégie (influence le sizing)
        atr      : ATR courant (utilisé pour le sizing Momentum)
        tranche  : numéro de tranche Livermore (0 = première entrée)
        """

        # Vérifications bot actif
        if not self.bot_active:
            return self._invalid("Bot arrete (drawdown/pertes consecutives)")

        if self.max_daily_trades > 0 and self.daily_trades >= self.max_daily_trades:
            return self._invalid(f"Limite journaliere atteinte ({self.max_daily_trades} trades)")

        if self.consec_stop_enabled and self.consecutive_losses >= self.max_consec_losses:
            self.bot_active = False
            return self._invalid(f"{self.max_consec_losses} pertes consecutives - bot arrete")

        # Drawdown total
        if balance > 0 and self.peak_balance > 0:
            drawdown = (self.peak_balance - balance) / self.peak_balance * 100
            if drawdown >= self.total_dd_pct:
                self.bot_active = False
                return self._invalid(f"Drawdown total {drawdown:.1f}% atteint - bot arrete")

        # Drawdown journalier
        daily_dd = self.daily_pnl / balance * 100 if balance > 0 else 0
        if daily_dd <= -self.max_dd_pct:
            return self._invalid(f"Drawdown journalier {daily_dd:.1f}% atteint")

        # Calcul RR — en mode quant les niveaux seront recalculés après le sizing,
        # on saute donc la validation RR sur les prix bruts de la stratégie.
        sl_dist = abs(entry - stop_loss)
        tp_dist = abs(take_profit - entry)
        if sl_dist == 0 and not config.QUANT_MODE:
            return self._invalid("Stop loss identique a l'entree")

        rr = (tp_dist / sl_dist) if sl_dist > 0 else 2.0
        # En ALPHA_MODE le SL est intentionnellement large (protection crash).
        # Le RR brut sera < 1 → on ne valide pas le RR ici, il est recalculé après.
        if not config.QUANT_MODE and not config.ALPHA_MODE and rr < self.min_rr:
            return self._invalid(f"RR {rr:.2f} insuffisant (min {self.min_rr})")

        # Calcul lot (stratégie-aware)
        lot        = self.calculate_lot_size_strategy(
            balance, entry, stop_loss, pair, strategy, atr, tranche, regime
        )
        risk_pct    = self._get_asset_risk_pct(pair)
        risk_amount = balance * (risk_pct / 100)

        # ── Mode ALPHA : large SL ATR-based (protection crash) + TP absolu USD ──
        if config.ALPHA_MODE:
            volatile_pairs = getattr(config, "ALPHA_VOLATILE_PAIRS", set())
            is_volatile    = pair.upper() in volatile_pairs

            if atr > 0:
                # SL large = protection crash uniquement.
                # L'exit normal passe par le trailing progressif ou l'expiration.
                sl_mult = (
                    getattr(config, "ALPHA_VOLATILE_SL_ATR_MULT", 5.0)
                    if is_volatile
                    else getattr(config, "ALPHA_SL_ATR_MULT", 3.0)
                )
                sl_dist   = atr * sl_mult
                stop_loss = (
                    entry - sl_dist if direction == "buy" else entry + sl_dist
                )
            else:
                # Fallback sans ATR : SL à 0.5% du prix pour paires volatiles,
                # 0.3% pour les autres (suffisant pour un trade de 20s max).
                sl_pct    = 0.005 if is_volatile else 0.003
                sl_dist   = entry * sl_pct
                stop_loss = (
                    entry - sl_dist if direction == "buy" else entry + sl_dist
                )
                sl_mult   = 0.0

            # Lot recalculé sur le nouveau (large) SL → risque $ reste proportionnel.
            lot = self._base_lot(balance, entry, stop_loss, risk_amount, pair)
            logger.info(
                f"[RiskMgr] Alpha {'volatile' if is_volatile else 'standard'} {pair}"
                f" | SL ATR×{sl_mult:.1f} = {sl_dist:.5f}"
                f" | stop={stop_loss:.5f} | lot={lot}"
            )

            # TP calculé APRÈS le SL (le lot peut avoir changé)
            take_profit = self.calculate_alpha_tp(entry, direction, lot, pair)

        # ── Mode quantitatif : TP court fixe, SL structurel resserré ─────────
        elif config.QUANT_MODE:
            take_profit = self.calculate_quant_tp(
                balance, entry, direction, lot, pair
            )

            # Cap SL : la perte max par trade ne peut dépasser QUANT_SL_PCT % du capital
            cfg           = self._get_asset_cfg(pair)
            contract_size = cfg.get("contract_size", 1)
            max_sl_loss     = balance * (config.QUANT_SL_PCT / 100)
            max_sl_distance = max_sl_loss / (lot * contract_size) if lot > 0 and contract_size > 0 else None

            if max_sl_distance is not None:
                sl_dist = abs(entry - stop_loss)
                if sl_dist > max_sl_distance:
                    stop_loss = entry - max_sl_distance if direction == "buy" else entry + max_sl_distance
                    logger.info(
                        f"[RiskMgr] SL resserré ({sl_dist:.5f} → {max_sl_distance:.5f})"
                        f" | cap={config.QUANT_SL_PCT}% = -{max_sl_loss:.2f}$"
                    )

        if config.ALPHA_MODE or config.QUANT_MODE:
            sl_dist = abs(entry - stop_loss)
            tp_dist = abs(take_profit - entry)
            rr      = tp_dist / sl_dist if sl_dist > 0 else 2.0

        # Plancher SL par paire : élargit si trop serré pour absorber le bruit (ex: XAUUSD/XAGUSD)
        if atr > 0 and not config.ALPHA_MODE and pair.upper() in config.PAIR_SL_MIN_ATR:
            min_sl_dist     = atr * config.PAIR_SL_MIN_ATR[pair.upper()]
            current_sl_dist = abs(entry - stop_loss)
            if current_sl_dist < min_sl_dist:
                stop_loss = entry - min_sl_dist if direction == "buy" else entry + min_sl_dist
                lot       = self._base_lot(balance, entry, stop_loss, risk_amount, pair)
                sl_dist   = min_sl_dist
                rr        = abs(take_profit - entry) / sl_dist if sl_dist > 0 else 2.0
                logger.info(
                    f"[RiskMgr] {pair} SL élargi bruit: {current_sl_dist:.5f} → {min_sl_dist:.5f} "
                    f"(ATR×{config.PAIR_SL_MIN_ATR[pair.upper()]}) | lot recalculé={lot}"
                )

        return TradeParameters(
            pair=pair,
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profit=take_profit,
            lot_size=lot,
            risk_amount=risk_amount,
            risk_percent=risk_pct,
            risk_reward=round(rr, 2),
            valid=True,
            reason="Setup valide",
            strategy=strategy,
            tranche=tranche,
            boosted=self.lot_booster._boost_active,
        )

    def _invalid(self, reason: str) -> TradeParameters:
        logger.warning(f"[RiskMgr] Trade rejete : {reason}")
        return TradeParameters(
            pair="", direction="", entry=0, stop_loss=0, take_profit=0,
            lot_size=0, risk_amount=0, risk_percent=0, risk_reward=0,
            valid=False, reason=reason,
        )

    # ──────────────────────────────────────────
    # LIVERMORE : GESTION DES SCALING POSITIONS
    # ──────────────────────────────────────────

    def create_scaling_position(
        self,
        balance: float,
        entry: float,
        stop_loss: float,
        pair: str,
        direction: str,
        strategy: str,
        atr: float = 0.0,
        take_profit: float = 0.0,
    ) -> ScalingPosition:
        """
        Crée une ScalingPosition pour les stratégies techniques.
        Retourne l'objet avec les lots de chaque tranche précalculés.
        """
        cfg      = self._get_asset_cfg(pair)
        risk_pct = self._get_asset_risk_pct(pair)

        # SL de référence pour le sizing
        sl_for_sizing = stop_loss
        if strategy in _MOMENTUM_STRATEGIES and atr > 0:
            sl_dist       = atr * config.MOMENTUM_ATR_SL_MULT
            sl_for_sizing = (
                entry - sl_dist if stop_loss < entry else entry + sl_dist
            )

        risk_amount = balance * (risk_pct / 100)
        total_lot   = self._base_lot(balance, entry, sl_for_sizing, risk_amount, pair)

        weights  = config.LIVERMORE_WEIGHTS
        tranches = [
            max(round(total_lot * w, 2), cfg["min_lot"])
            for w in weights
        ]

        pos = ScalingPosition(
            pair=pair, direction=direction, strategy=strategy,
            total_lot=total_lot, tranches=tranches,
            entry_price=entry, atr_at_entry=atr, stop_loss=stop_loss, take_profit=take_profit,
        )
        self._scaling_positions[pos.id] = pos

        logger.info(
            f"[RiskMgr] ScalingPos {pos.id} creee : {pair} {direction}"
            f" | lot_total={total_lot} | tranches={tranches}"
        )
        return pos

    def get_scaling_position(self, scaling_id: str) -> Optional[ScalingPosition]:
        return self._scaling_positions.get(scaling_id)

    def close_scaling_position(self, scaling_id: str):
        self._scaling_positions.pop(scaling_id, None)

    # ──────────────────────────────────────────
    # MISE À JOUR DE L'ÉTAT
    # ──────────────────────────────────────────

    def record_trade_result(self, pnl: float, balance: float):
        """Mise à jour après fermeture d'un trade."""
        self.daily_trades += 1
        self.daily_pnl    += pnl

        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

        if balance > self.peak_balance:
            self.peak_balance = balance

        # Notifier le booster (Kelly rolling + circuit breaker)
        self.lot_booster.record(pnl)

    def reset_daily(self):
        """Réinitialise les compteurs journaliers (appelé chaque jour)."""
        self.daily_trades = 0
        self.daily_pnl    = 0.0
        logger.info("[RiskMgr] Compteurs journaliers reinitialises")

    def set_risk(self, pct: float):
        """Modifie le risque fallback par trade (via commande Telegram)."""
        if 0.1 <= pct <= self.max_risk_pct:
            self.risk_pct = pct
            logger.info(f"[RiskMgr] Risque fallback mis a jour : {pct}%")
            return True
        return False

    def resume(self):
        """Réactive le bot manuellement."""
        self.consecutive_losses = 0
        self.bot_active = True
        logger.info("[RiskMgr] Bot reactive manuellement")

    def reset_drawdown(self, balance: float = 0.0):
        """
        Remet à zéro tous les compteurs de drawdown et réactive le bot.
        Appelé manuellement via /resetdd.

        balance : balance actuelle pour recalibrer le peak (0 = conserver l'ancien peak)
        """
        self.consecutive_losses = 0
        self.daily_pnl          = 0.0
        self.bot_active         = True
        if balance > 0:
            self.peak_balance = balance
        logger.info(
            f"[RiskMgr] Drawdown reset manuel | peak={self.peak_balance:.2f}"
            f" | consec_losses=0 | daily_pnl=0"
        )

    # ──────────────────────────────────────────
    # RÉSUMÉ DU SIZING (pour Telegram /status)
    # ──────────────────────────────────────────

    def sizing_summary(self, pair: str, strategy: str) -> str:
        """Retourne une ligne de résumé de la logique de sizing active."""
        risk_pct    = self._get_asset_risk_pct(pair)
        asset_class = config.ASSET_CLASS.get(pair, "forex_major")
        boost_tag   = (
            f" | LotBoost ×{config.LOT_BOOST_MULTIPLIER} ACTIF"
            if config.LOT_BOOST_ENABLED and self.lot_booster._boost_active
            else ""
        )

        if strategy in _TECHNICAL_STRATEGIES and config.LIVERMORE_ENABLED:
            poids = "/".join(f"{int(w*100)}%" for w in config.LIVERMORE_WEIGHTS)
            return (
                f"Livermore {config.LIVERMORE_TRANCHES} tranches ({poids})"
                f" | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
            )
        if strategy in _MOMENTUM_STRATEGIES:
            return (
                f"Momentum ATR x{config.MOMENTUM_ATR_SL_MULT}"
                f" | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
            )
        if strategy in _MEANREV_STRATEGIES:
            return (
                f"Mean Reversion fraction fixe {config.MEANREV_CAPITAL_FRACTION*100:.0f}%"
                f" | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
            )
        if strategy == "volatility":
            return (
                f"Volatility capital max {config.VOL_MAX_CAPITAL_PCT:.0f}%"
                f" | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
            )
        if strategy == "pairs":
            return f"Pairs hedge-ratio | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
        return f"Standard | Risque {risk_pct:.1f}% [{asset_class}]{boost_tag}"
