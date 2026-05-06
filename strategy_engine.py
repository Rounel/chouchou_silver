"""
strategy_engine.py
Orchestrateur des stratégies.
Sélectionne et exécute la stratégie selon le mode et les conditions de marché.
Intègre 10 stratégies : SMC, ICT, Supply/Demand, Price Action,
Momentum (SMA), Mean Reversion (BB), RSI Momentum, ROC Momentum,
Volatility (Options math), Pairs Trading.
Couche sentiment multicouche : FinBERT → ML → TextBlob → Keywords.
NewsScraper intégré pour l'alimentation automatique des titres.
"""

import pandas as pd
import numpy as np
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Any, List, Tuple, Dict, TYPE_CHECKING

import config

if TYPE_CHECKING:
    from intermarket_analysis import IntermarketContext
    from bias_exploitation import BiasContext
from market_analysis import MarketAnalyzer, MarketCondition, WillTellIndicator, calc_atr
from smc_strategy import SMCStrategy
from ict_strategy import ICTStrategy
from supply_demand_strategy import SupplyDemandStrategy
from price_action_strategy import PriceActionStrategy
from momentum_strategy import MomentumStrategy
from mean_reversion_strategy import MeanReversionStrategy
from rsi_momentum_strategy import RSIMomentumStrategy
from roc_momentum_strategy import ROCMomentumStrategy
from volatility_strategy import VolatilityStrategy
from pairs_trading_strategy import PairsTradingStrategy, PairsSignal
from sentiment_strategy import SentimentStrategy, SentimentResult
from options_model import OptionsModel, VolatilityRegime
from abcd_strategy import ABCDStrategy
from gap_strategy import GapStrategy
from trap_strategy import TrapStrategy
from nr7_strategy import NR7Strategy
from virgin_poc_strategy import VirginPOCStrategy
from brooks_strategy import BrooksBarFilter, HL2Strategy, AlwaysInStrategy
from stalking_strategy import StalkingStrategy, StalkingSignal
from measured_move import MeasuredMoveEngine
from hft_strategy import HFTStrategy, HFTSignal
from panic_detector import PanicDetector, PanicState
from mtf_smc_strategy import MTFSMCEngine, MTFSMCSignal
from fractal_smc_strategy import FractalSMCEngine, FractalSMCSignal

try:
    from bias_exploitation import BiasExploitationSystem
    _HAS_BIAS_SYSTEM = True
except Exception:
    BiasExploitationSystem = None  # type: ignore
    _HAS_BIAS_SYSTEM = False

try:
    from order_book_analytics import OrderBookAnalytics
    _HAS_OB_ANALYTICS = True
except Exception:
    OrderBookAnalytics = None  # type: ignore
    _HAS_OB_ANALYTICS = False

try:
    from setup_scanner import SetupScanner
    _HAS_SETUP_SCANNER = True
except Exception:
    SetupScanner = None  # type: ignore
    _HAS_SETUP_SCANNER = False

try:
    from news_scraper import NewsScraper, NewsItem
    _scraper = NewsScraper()
    _HAS_SCRAPER = True
except Exception:
    _HAS_SCRAPER = False
    _scraper = None

logger = logging.getLogger(__name__)

# Stratégie de repli quand la sélection primaire ne génère pas de signal
_AUTO_FALLBACK: dict = {
    "momentum":      "rocmomentum",
    "rocmomentum":   "rsimomentum",
    "meanreversion": "rsimomentum",
    "rsimomentum":   "meanreversion",
    "smc":           "momentum",      # Pas d'OB proche → exploiter le flux global
    "ict":           "smc",
    "supplydemand":  "priceaction",
    "priceaction":   "smc",
    "volatility":    "meanreversion",
    "abcd":          "rocmomentum",
    "gap":           "momentum",
    "trap":          "priceaction",
    "nr7":           "meanreversion",
    "virginpoc":     "priceaction",
    "hl2":           "priceaction",
    "alwaysin":      "momentum",
    "stalking":      "alwaysin",   # NR7+Brooks H1 sans signal → spike institutionnel
    "hft":           "alwaysin",   # HFT sans signal → spike institutionnel
    "fractal_smc":   "smc",        # Fractal sans signal → SMC classique
}

# Second niveau de repli quand le premier fallback échoue aussi
_AUTO_FALLBACK_2: dict = {
    "momentum":      "meanreversion",   # Flow faible → rebonds BB
    "rocmomentum":   "meanreversion",
    "rsimomentum":   "rocmomentum",
    "meanreversion": "rocmomentum",     # BB sans signal → momentum directionnel
    "smc":           "priceaction",     # Ni OB ni momentum → PA pure
    "ict":           "momentum",
    "supplydemand":  "momentum",
    "priceaction":   "momentum",        # Ni SMC ni PA → momentum directionnel
    "volatility":    "gap",
    "abcd":          "meanreversion",
    "nr7":           "trap",            # Compression NR7 + pas de signal → breakout trap
    "virginpoc":     "smc",
    "hl2":           "momentum",
    "alwaysin":      "rocmomentum",
    "stalking":      "smc",        # Deuxième repli : structure institutionnelle pure
    "hft":           "momentum",   # HFT second repli : momentum directionnel
}


class FailedMoveRecycler:
    """
    Recycleur de signaux rejetés — couche post-cascade du circuit Perpetual Liquidity.

    Transforme les rejets techniques en opportunités de contre-pied en classifiant
    la cause du rejet et en activant la stratégie de recyclage la plus adaptée.

    Hiérarchie de classification (ordre de priorité) :
      1. BROOKS       : barre signal invalide → alwaysin (exempt du filtre barre)
      2. BOS/CHOCH    : invalidation de structure SMC/ICT → trap + SIGNAL_INVERT
                        (Specialist's Trap — le BOS raté devient le setup inverse)
      3. SR_REJECTION : faux breakout S/R → trap (direction opposée, sans inversion)
      4. PANIC        : RSI < 22 + Volume > 2.5× → rsimomentum + mode contrarian
                        (achat de capitulation — flux institutionnel de rachat)
      5. SESSION      : recyclage contextuel par session UTC :
                        Asian vol spike  → rsimomentum (spike de range)
                        NY Close RSI plat → hft market_making (capture spread)

    Retourne (primary, fallback, invert_signal) ou None si aucune règle ne s'applique.
    """

    _BROOKS_KEYS = (
        "brooks", "signal_bar", "doji", "indécision", "body pct",
        "corps insuffisant", "bar filter", "filtre barre",
    )
    _BOS_KEYS = (
        "bos_invalid", "choch_invalid", "choch invalidé", "bos invalidé",
        "structure invalidé", "structure rejeté", "closed beyond",
        "clôture au-delà", "below swing", "above swing",
        "change of character", "break of structure failed",
    )
    _SR_KEYS = (
        "false_breakout", "faux breakout", "false break", "sr_rejection",
        "réintègre", "reintegr", "breakout failed", "breakout rejeté",
        "support reject", "résistance reject", "rejection sr",
    )
    _FLAT_RSI_KEYS = (
        "rsi plat", "rsi flat", "rsi neutre", "rsi=50", "rsi 50",
        "no momentum", "pas de momentum", "neutral rsi",
    )

    def classify_rejection(
        self,
        signal:      "StrategySignal",
        condition:   "MarketCondition",
        panic_state: Optional[PanicState],
        tried:       set,
    ) -> Optional[Tuple[str, str, bool]]:
        """
        Retourne (primary, fallback, invert_signal) ou None.
        invert_signal=True → activer SIGNAL_INVERT (Specialist's Trap / contrarian).
        """
        reason = signal.reason.lower()
        h      = datetime.now(timezone.utc).hour

        # 1. Filtre barre Brooks → AlwaysIn (exempt du filtre barre sans conditions)
        if any(k in reason for k in self._BROOKS_KEYS) and "alwaysin" not in tried:
            return "alwaysin", "momentum", False

        # 2. Invalidation BOS/CHOCH → Specialist's Trap + SIGNAL_INVERT
        #    Le BOS raté piège les casseurs → position institutionnelle en sens inverse.
        if any(k in reason for k in self._BOS_KEYS) and "trap" not in tried:
            return "trap", "priceaction", True

        # 3. Faux breakout S/R → Trap (direction opposée, sans inversion)
        if any(k in reason for k in self._SR_KEYS) and "trap" not in tried:
            return "trap", "priceaction", False

        # 4. Panique marché → RSI Momentum contrarian (achat de capitulation)
        if (panic_state is not None and panic_state.is_panic
                and "rsimomentum" not in tried):
            return "rsimomentum", "meanreversion", True

        # 5. Recyclage contextuel par session
        if (h >= 22 or h < 4) and condition.momentum == "strong":
            # Asian Open : vol spike détecté → sortir du market_making vers momentum
            if "rsimomentum" not in tried:
                return "rsimomentum", "meanreversion", False
        if 18 <= h < 21 and any(k in reason for k in self._FLAT_RSI_KEYS):
            # NY Close : RSI plat → HFT market_making (capture de spread en range)
            if "hft" not in tried:
                return "hft", "meanreversion", False

        return None


class TradoSessionRouter:
    """
    Routage dynamique basé sur l'heure UTC, la paire, et la classe d'actif.

    ─── Mode Nexus (NEXUS_ROUTER_ENABLED = True) ──────────────────────────
    Matrice session × paire optimisée pour les cycles de liquidité institutionnels :

      Asian Open  (22-04h) : USDJPY/AUDUSD/NZDUSD → HFT market_making / MeanReversion
                             EURUSD               → HFT / MeanReversion
                             Autres en range      → HFT / MeanReversion
                             Autres               → SupplyDemand / MeanReversion
      London Open (07-10h) : EURUSD/GBPUSD        → ICT (Judas Swing KZ) / Trap
                             Métaux               → SMC / PriceAction
                             Autres forex/indices → ICT / SMC
      London Lunch(10-13h) : EURUSD/EURGBP        → Pairs (StatArb Z-Score) / SupplyDemand
                             Autres               → SupplyDemand / Trap
      NY Overlap  (13-16h) : Métaux + NAS100       → ROCMomentum / AlwaysIn
                             GBPJPY               → AlwaysIn / ROCMomentum
                             Autres               → AlwaysIn / Volatility
      NY Close    (18-21h) : BTCUSD/ETHUSD        → MeanReversion / PriceAction
                             Autres               → fall-through

    Ajuste dynamiquement config.QUANT_MODE, config.QUANT_TP_PCT et
    config.VWAP_FILTER_ENABLED selon la session active.

    ─── Mode standard (NEXUS_ROUTER_ENABLED = False) ──────────────────────
    Comportement original pré-Nexus (Kill Zones / Dead Zone / Asia / NY Close).

    Retourne None → fall-through vers _auto_select standard.
    """

    _METALS       = frozenset(("XAU", "XAG", "GOLD", "SILVER"))
    _ASIAN_PAIRS  = frozenset(("USDJPY", "AUDUSD", "NZDUSD"))
    _LONDON_FX    = frozenset(("EURUSD", "GBPUSD"))
    _LUNCH_PAIRS  = frozenset(("EURUSD", "EURGBP"))
    _VELOCITY_IDX = frozenset(("NAS100",))
    _VELOCITY_FX  = frozenset(("GBPJPY",))
    _CRYPTO_PAIRS = frozenset(("BTCUSD", "ETHUSD"))
    # TP réduit pendant l'Overlap NY : sorties avant corrections macro
    _OVERLAP_QUANT_TP = 0.15

    def get_session_strategy(
        self,
        symbol: str,
        market_cond: "MarketCondition",
    ) -> Optional[Tuple[str, str]]:
        """
        Retourne (primary, fallback) selon la session UTC courante.
        Retourne None → fall-through vers _auto_select standard.
        """
        if not config.SESSION_ROUTER_ENABLED:
            return None

        h         = datetime.now(timezone.utc).hour
        sym_upper = symbol.upper()
        is_metal  = any(m in sym_upper for m in self._METALS)

        # ── Mode HFT Dynamique (Trado Velocity) — priorité absolue ─────────
        # Quand HFT_DYNAMIC_MODE_ENABLED = True, toutes les sessions sont
        # routées vers "hft". Le mode interne (market_making / momentum_ignition /
        # statarb) est sélectionné dans _dispatch_hft selon l'heure UTC.
        if config.HFT_DYNAMIC_MODE_ENABLED:
            if 7 <= h < 10 or 13 <= h < 16:   # Kill Zones → alwaysin si HFT échoue
                return "hft", "alwaysin"
            if 10 <= h < 13:                    # Dead Zone → trap si HFT statarb échoue
                return "hft", "trap"
            if h >= 22 or h < 4:               # Asie → meanreversion si HFT échoue
                return "hft", "meanreversion"
            if 18 <= h < 21:                   # NY Close → rsimomentum si HFT échoue
                return "hft", "rsimomentum"
            return "hft", "alwaysin"           # Hors sessions → HFT par défaut

        # ── Sélection du routing actif ───────────────────────────────────────
        if config.NEXUS_ROUTER_ENABLED:
            return self._nexus_route(h, sym_upper, is_metal, market_cond)
        return self._standard_route(h, sym_upper, is_metal, market_cond)

    # ─────────────────────────────────────────────────────────────────────
    # NEXUS ROUTER — Matrice session × paire (cycles de liquidité institutionnels)
    # ─────────────────────────────────────────────────────────────────────
    def _nexus_route(
        self,
        h: int,
        sym: str,
        is_metal: bool,
        cond: "MarketCondition",
    ) -> Optional[Tuple[str, str]]:

        # ── 1. ASIAN OPEN (22-04h) — Accumulation / Range ───────────────────
        # Filtre : HFT_MIN_BODY_PCT élevé → ignorer les dojis de faible liquidité.
        # QUANT_MODE désactivé : pas d'ICT ni SMC (trop de faux signaux).
        if h >= 22 or h < 4:
            config.QUANT_MODE = False
            if sym in self._ASIAN_PAIRS or sym == "EURUSD":
                # USDJPY/AUDUSD/NZDUSD/EURUSD : spread serré, microstructure HFT
                return "hft", "meanreversion"
            if cond.structure == "ranging":
                return "hft", "meanreversion"
            return "supplydemand", "meanreversion"

        # ── 2. LONDON OPEN (07-10h) — Judas Swing / Kill Zone ICT ──────────
        # Structures chartistes fiables : QUANT_MODE désactivé.
        if 7 <= h < 10:
            config.QUANT_MODE = False
            if sym in self._LONDON_FX:    # EURUSD, GBPUSD : ICT Judas Swing pur
                return "ict", "trap"
            if is_metal:                  # XAUUSD/XAGUSD : corrélation DXY atypique → SMC
                return "smc", "priceaction"
            return "ict", "smc"           # Autres forex / indices

        # ── 3. LONDON LUNCH (10-13h) — Distribution Latérale / StatArb ─────
        # Dead Zone : liquidité basse, faux breakouts fréquents.
        if 10 <= h < 13:
            config.QUANT_MODE = False
            if sym in self._LUNCH_PAIRS:  # EURUSD, EURGBP : Z-Score micro-bruit
                return "pairs", "supplydemand"
            return "supplydemand", "trap"

        # ── 4. NY OVERLAP (13-16h) — Vélocité / Momentum Ignition ──────────
        # Flux institutionnel maximal : QUANT_MODE activé, TP court anti-annonce macro.
        # VWAP_FILTER désactivé : en scalping M1, le VWAP multi-sessions rejette
        # des opportunités de momentum valides pendant l'overlap.
        if 13 <= h < 16:
            config.QUANT_MODE          = True
            config.QUANT_TP_PCT        = self._OVERLAP_QUANT_TP
            config.VWAP_FILTER_ENABLED = False
            if is_metal or sym in self._VELOCITY_IDX:   # XAUUSD, XAGUSD, NAS100
                return "rocmomentum", "alwaysin"
            if sym in self._VELOCITY_FX:                # GBPJPY : vélocité croisée
                return "alwaysin", "rocmomentum"
            return "alwaysin", "volatility"             # Autres forex

        # ── 5. NY CLOSE (18-21h) — Retrait de Liquidité ─────────────────────
        if 18 <= h < 21:
            if sym in self._CRYPTO_PAIRS:   # BTCUSD, ETHUSD : retrait liquidité crypto
                return "meanreversion", "priceaction"
            return None   # Fall-through → routing standard pour les autres paires

        return None

    # ─────────────────────────────────────────────────────────────────────
    # ROUTING STANDARD (comportement original pré-Nexus)
    # ─────────────────────────────────────────────────────────────────────
    def _standard_route(
        self,
        h: int,
        sym: str,
        is_metal: bool,
        cond: "MarketCondition",
    ) -> Optional[Tuple[str, str]]:

        # Kill Zones : London Open (07-10h) + NY Open/Overlap (13-16h)
        if 7 <= h < 10 or 13 <= h < 16:
            if is_metal and cond.momentum == "strong":
                return "rocmomentum", "alwaysin"
            return "smc", "alwaysin"

        # Dead Zone : London Lunch (10-13h)
        if 10 <= h < 13:
            return "supplydemand", "trap"

        # Session Asiatique (22-04h)
        if h >= 22 or h < 4:
            if sym == "EURUSD":
                return "hft", "meanreversion"
            return "supplydemand", "meanreversion"

        # NY Close (18-21h)
        if 18 <= h < 21:
            if sym in ("EURUSD", "BTCUSD"):
                return "hft", "rsimomentum"
            return None

        return None


@dataclass
class StrategySignal:
    valid: bool
    strategy: str
    direction: str             # "buy" | "sell" | "dual" (NR7 double-stop Crabel)
    entry: float
    stop_loss: float
    take_profit: float
    confidence: float
    confluence: list
    setup_type: str
    reason: str
    market_condition: Optional[MarketCondition] = None
    sentiment: Optional[SentimentResult] = None
    atr: float = 0.0          # ATR courant — transmis au RiskManager pour le sizing Momentum
    sl_mode: str = ""         # Mode SL : "no_sl_fractal" | "structural_h1" | "structural_h4" | ...
    # Champs NR7 dual-stop (renseignés uniquement si direction == "dual")
    buy_stop:  Optional[float] = None
    sell_stop: Optional[float] = None
    sl_buy:    Optional[float] = None
    sl_sell:   Optional[float] = None
    tp_buy:    Optional[float] = None
    tp_sell:   Optional[float] = None
    inverted:      bool = False
    invert_reason: str  = ""


class StrategyEngine:
    """Sélectionne et exécute la meilleure stratégie selon les conditions."""

    # Stratégies valides reconnues
    VALID_STRATEGIES = [
        "smc", "ict", "supplydemand", "priceaction",
        "momentum", "meanreversion",
        "rsimomentum", "rocmomentum",
        "volatility",
        "abcd", "gap", "trap",
        "nr7", "virginpoc",
        "hl2", "alwaysin",
        "stalking",
        "hft",
        "mtfsmc",
        "fractal_smc",
        "pairs", "auto",
    ]

    def __init__(self):
        self.analyzer = MarketAnalyzer()

        # ── Stratégies techniques classiques ──
        self.smc = SMCStrategy()
        self.ict = ICTStrategy()
        self.sd  = SupplyDemandStrategy()
        self.pa  = PriceActionStrategy()

        # ── Stratégies quantitatives ──
        self.momentum   = MomentumStrategy(
            short_window=config.EMA_FAST,
            long_window=config.EMA_SLOW,
            rr=config.MIN_RISK_REWARD,
            use_alma=config.USE_ALMA,
            alma_offset=config.ALMA_OFFSET,
            alma_sigma=config.ALMA_SIGMA,
        )
        self.mean_rev   = MeanReversionStrategy(
            window=config.BOLLINGER_WINDOW,
            num_std=config.BOLLINGER_STD,
        )
        self.rsi_mom    = RSIMomentumStrategy(
            period=config.RSI_PERIOD,
            oversold=config.RSI_OS,
            overbought=config.RSI_OB,
            rr=config.MIN_RISK_REWARD,
            rsi50_gate_enabled=config.RSI_50_GATE_ENABLED,
            ema_filter_enabled=config.RSI_EMA_FILTER_ENABLED,
            ema_period=config.EMA_FAST,
        )
        self.roc_mom    = ROCMomentumStrategy(
            window_short=config.ROC_SHORT,
            window_mid=config.ROC_MID,
            window_long=config.ROC_LONG,
            pct_buy=config.ROC_PCT_BUY,
            pct_sell=config.ROC_PCT_SELL,
            rr=config.MIN_RISK_REWARD,
        )
        self.vol_strat   = VolatilityStrategy(
            risk_free_rate=config.RISK_FREE_RATE,
            t_days=config.VOL_OPTION_DAYS,
        )
        self.options_model = self.vol_strat.model   # partage l'instance

        self.pairs_strat = PairsTradingStrategy(
            z_entry=config.PAIRS_Z_ENTRY,
            z_exit=config.PAIRS_Z_EXIT,
            window=config.PAIRS_WINDOW,
        )

        # ── Stratégies techniques avancées ──
        self.abcd_strat = ABCDStrategy(
            swing_lookback=config.ABCD_SWING_LOOKBACK,
            rr=config.MIN_RISK_REWARD,
        )
        self.gap_strat  = GapStrategy(
            mode=config.GAP_MODE,
            min_size_mult=config.GAP_MIN_ATR_MULT,
            rr=config.MIN_RISK_REWARD,
        )
        self.trap_strat = TrapStrategy(
            lookback=config.TRAP_LOOKBACK,
            min_atr_mult=config.TRAP_MIN_ATR_MULT,
            sl_atr_mult=config.TRAP_SL_ATR_MULT,
            rr=config.MIN_RISK_REWARD,
        )
        self.nr7_strat = NR7Strategy(
            nr_period=config.NR7_PERIOD,
            ema_period=config.NR7_EMA_PERIOD,
            sl_atr_mult=config.NR7_SL_ATR_MULT,
            max_range_atr=config.NR7_MAX_RANGE_ATR,
            rr=config.MIN_RISK_REWARD,
        )
        self.vpoc_strat = VirginPOCStrategy(
            session_bars=config.VPOC_SESSION_BARS,
            sessions=config.VPOC_SESSIONS,
            price_bins=config.VPOC_PRICE_BINS,
            proximity_atr=config.VPOC_PROXIMITY_ATR,
            min_distance_atr=config.VPOC_MIN_DISTANCE_ATR,
            sl_atr_mult=config.VPOC_SL_ATR_MULT,
            rr=config.MIN_RISK_REWARD,
        )
        self.hl2_strat = HL2Strategy(
            ema_period=config.HL2_EMA_PERIOD,
            lookback=config.HL2_LOOKBACK,
            pb_min_bars=config.HL2_PB_MIN_BARS,
            pb_max_bars=config.HL2_PB_MAX_BARS,
            sl_atr_mult=config.HL2_SL_ATR_MULT,
            rr=config.MIN_RISK_REWARD,
        )
        self.alwaysin_strat = AlwaysInStrategy(
            ma_period=config.SPIKE_MA_PERIOD,
            min_spike_bars=config.SPIKE_MIN_BARS,
            spike_min_body_pct=config.SPIKE_MIN_BODY_PCT,
            max_overlap_pct=config.SPIKE_MAX_OVERLAP_PCT,
            sl_atr_mult=config.SPIKE_SL_ATR_MULT,
            rr=config.MIN_RISK_REWARD,
        )

        # ── Stalking Ultime (Multi-Timeframe Sniper H1 → M1) ──
        self.stalking_strat = StalkingStrategy(
            ema_fast=config.STALKING_EMA_FAST,
            ema_slow=config.STALKING_EMA_SLOW,
            ema_inst=config.STALKING_EMA_INST,
            rsi_bull_thr=config.STALKING_RSI_BULL_THR,
            rsi_bear_thr=config.STALKING_RSI_BEAR_THR,
            min_htf_layers=config.STALKING_MIN_HTF_LAYERS,
            nr_period=config.STALKING_NR_PERIOD,
            sl_atr_mult=config.STALKING_SL_ATR_MULT,
            max_range_atr=config.STALKING_MAX_RANGE_ATR,
            brooks_min_body=config.STALKING_BROOKS_BODY,
            rr_min=config.STALKING_RR_MIN,
            h1_swing_lookback=config.STALKING_H1_SWING_LB,
            kill_zone_required=config.STALKING_KILL_ZONE_REQ,
        )

        # ── HFT Micro-Scalping ──
        self.hft_strat = HFTStrategy(
            mode                = config.HFT_MODE,
            max_spread_pct      = config.HFT_MAX_SPREAD_PCT,
            target_spread       = config.HFT_TARGET_SPREAD,
            ha_filter           = config.HFT_HA_FILTER,
            rsi50_gate          = config.HFT_RSI50_GATE,
            slippage_factor     = config.HFT_SLIPPAGE_FACTOR,
            kill_daily_dd_pct   = config.HFT_KILL_DAILY_DD_PCT,
            kill_consec_losses  = config.HFT_KILL_CONSEC_LOSSES,
            volume_confirm      = config.HFT_VOLUME_CONFIRM,
            volume_mult         = config.HFT_VOLUME_MULT,
            rsi_period          = config.HFT_RSI_PERIOD,
            atr_sl_mult         = config.HFT_ATR_SL_MULT,
            atr_tp_mult         = config.HFT_ATR_TP_MULT,
            min_body_pct        = config.HFT_MIN_BODY_PCT,
            ha_no_shadow_filter = config.HFT_HA_NO_SHADOW,
            kama_enabled        = config.MTF_KAMA_ENABLED,
            kama_period         = config.MTF_KAMA_PERIOD,
        )

        # ── Measured Move TP Engine ──
        self.mm_engine = MeasuredMoveEngine(
            fib_bc_min=config.MEASURED_MOVE_FIB_BC_MIN,
            fib_bc_max=config.MEASURED_MOVE_FIB_BC_MAX,
            fib_extension=config.MEASURED_MOVE_FIB_EXT,
            pivot_lookback=config.MEASURED_MOVE_PIVOT_LB,
            pivot_prominence_atr=config.MEASURED_MOVE_PIVOT_PROM,
            range_lookback=config.MEASURED_MOVE_RANGE_LB,
            range_max_atr=config.MEASURED_MOVE_RANGE_ATR,
            gap_min_atr=config.MEASURED_MOVE_GAP_ATR,
            round_numbers=config.MEASURED_MOVE_ROUND_NUMBERS,
            rr_min=config.MEASURED_MOVE_RR_MIN,
        )

        # ── Filtre sentiment ──
        self.sentiment = SentimentStrategy(
            enabled=config.SENTIMENT_ENABLED,
        )

        # ── Routage session + filtre Will-Tell ──
        self.session_router = TradoSessionRouter()
        self.will_tell      = WillTellIndicator()

        # ── Multi-Timeframe SMC ──
        self.mtf_smc     = MTFSMCEngine()

        # ── Fractal SMC (Architecture à Biais Directionnel Illimité) ──
        self.fractal_smc = FractalSMCEngine()

        # ── Perpetual Liquidity Engine ──
        self.recycler       = FailedMoveRecycler()
        self.panic_detector = PanicDetector()

        self.active_strategy = config.ACTIVE_STRATEGY
        self.active_mode     = config.ACTIVE_MODE

        # ── Modules institutionnels optionnels (SMC Ultra-Core) ──
        self.bias_system   = BiasExploitationSystem() if _HAS_BIAS_SYSTEM   else None
        self.ob_analytics  = OrderBookAnalytics()     if _HAS_OB_ANALYTICS  else None
        self.setup_scanner = SetupScanner()           if _HAS_SETUP_SCANNER else None

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE PRINCIPAL (1 paire)
    # ──────────────────────────────────────────

    def run(
        self,
        df: pd.DataFrame,
        pair: str,
        headlines: Optional[List[str]] = None,
        news_items: Optional[List["NewsItem"]] = None,
        htf_df: Optional[pd.DataFrame] = None,
        dfs_by_tf: Optional[Dict[str, pd.DataFrame]] = None,
        intermarket_ctx: "Optional[IntermarketContext]" = None,
        daily_dd_pct: float = 0.0,
        daily_pnl: float = 0.0,
    ) -> "StrategySignal":
        """
        Exécute la stratégie active et retourne un signal unifié.
        En mode 'auto', sélectionne la stratégie selon les conditions de marché.

        headlines  : titres bruts (liste de str) — rétrocompatibilité
        news_items : objets NewsItem avec timestamps (priorité sur headlines)
                     Si None et scraper disponible, récupère automatiquement.
        """
        _now = datetime.now(timezone.utc)

        # Blocage total sur heures/jours désastreux (journal : pertes > 13 000 $, PF < 0.1)
        _blocked_hrs = getattr(config, "BLOCKED_HOURS_UTC", set())
        _blocked_dow = getattr(config, "BLOCKED_WEEKDAYS", set())
        if _now.hour in _blocked_hrs or _now.weekday() in _blocked_dow:
            _why = (
                f"heure {_now.hour:02d}h UTC bloquée (BLOCKED_HOURS_UTC)"
                if _now.hour in _blocked_hrs
                else f"jour {_now.strftime('%A')} bloqué (BLOCKED_WEEKDAYS)"
            )
            logger.info(f"[Engine] {pair} — signal bloqué : {_why}")
            return StrategySignal(
                valid=False, strategy="blocked", direction="",
                entry=0, stop_loss=0, take_profit=0,
                confidence=0, confluence=[], setup_type="",
                reason=f"Créneau bloqué : {_why}",
                market_condition=None, atr=0,
            )

        _temporal_invert = (
            config.TEMPORAL_INVERT_ENABLED
            and (
                _now.hour in config.INVERT_HOURS_UTC
                or _now.weekday() in config.INVERT_WEEKDAYS
            )
        )

        condition = self.analyzer.analyze(df)
        logger.info(
            f"[Engine] {pair} | trend={condition.trend} | regime={condition.regime} "
            f"| momentum={condition.momentum} | strategy={self.active_strategy}"
        )

        strategy = self.active_strategy

        # ── Silver Flow : garde entrée pour stratégie manuelle ──
        # Si SILVER_MODE_ENABLED et paire argent en mode non-auto,
        # bloquer toute stratégie hors SILVER_ALLOWED_STRATEGIES.
        if getattr(config, "SILVER_MODE_ENABLED", False) and strategy != "auto":
            from silver_strategy import SilverRouter, is_silver_pair
            if is_silver_pair(pair) and not SilverRouter.is_allowed(strategy):
                _reason = SilverRouter.block_reason(strategy, _now.hour)
                logger.info(f"[Silver] {pair} — {_reason}")
                return StrategySignal(
                    valid=False, strategy=strategy, direction="",
                    entry=0, stop_loss=0, take_profit=0,
                    confidence=0, confluence=[], setup_type="",
                    reason=_reason, market_condition=condition, atr=0,
                )

        # ── Analyse vol (légère — HV uniquement, pas GARCH à chaque barre) ──
        vol_regime = None
        if len(df) >= 40:
            try:
                vol_regime = self.options_model.analyze_vol_regime(df)
            except Exception:
                pass

        # Sauvegarder les variables config mutées par le SessionRouter (isolation par paire)
        _cfg_quant    = config.QUANT_MODE
        _cfg_quant_tp = config.QUANT_TP_PCT
        _cfg_vwap     = config.VWAP_FILTER_ENABLED

        # ── Sélection automatique selon les conditions de marché + vol ──
        if strategy == "auto":
            strategy = self._auto_select(condition, vol_regime, pair=pair, df=df, htf_df=htf_df)

            # ── Sentinelle Silver hors fenêtre ──
            if strategy == "_silver_blocked":
                from silver_strategy import SilverRouter
                _reason = SilverRouter.block_reason("", _now.hour)
                return StrategySignal(
                    valid=False, strategy="silver_blocked", direction="",
                    entry=0, stop_loss=0, take_profit=0,
                    confidence=0, confluence=[], setup_type="",
                    reason=_reason, market_condition=condition, atr=0,
                )

            # ── Filtre Will-Tell (post-sélection) ──
            # Vélocité de swing insuffisante → rejeter momentum en faveur de structure
            # Vélocité extrême + momentum → épuisement de swing probable, activer trap
            if config.WILL_TELL_ENABLED and df is not None and len(df) >= 5:
                wt = self.will_tell.analyze_signal(df)
                if wt["is_volatile"] and strategy in ("rocmomentum", "momentum", "alwaysin"):
                    logger.debug(
                        f"[Engine] Will-Tell extrême ({wt['wt_value']:.5f}) sur {pair} "
                        f"→ trap (épuisement swing)"
                    )
                    strategy = "trap"
                elif (not wt["is_volatile"]
                      and wt["wt_value"] < condition.volatility * 0.5
                      and strategy == "rocmomentum"):
                    logger.debug(
                        f"[Engine] Will-Tell faible ({wt['wt_value']:.5f}) sur {pair} "
                        f"→ supplydemand (profondeur institutionnelle insuffisante)"
                    )
                    strategy = "supplydemand"

            # Filtre DISABLED_STRATEGIES : si la stratégie sélectionnée est bloquée,
            # remonter la chaîne de fallback jusqu'à une alternative autorisée.
            strategy = self._resolve_to_allowed(strategy)
            logger.info(f"[Engine] Auto-sélection → {strategy}")

        elif strategy in config.DISABLED_STRATEGIES:
            # Mode non-auto : stratégie explicitement bloquée → signal invalide immédiat
            logger.warning(f"[Engine] Stratégie `{strategy}` bloquée — signal refusé.")
            return StrategySignal(
                valid=False, strategy=strategy, direction="",
                entry=0, stop_loss=0, take_profit=0,
                confidence=0, confluence=[], setup_type="",
                reason=f"Stratégie `{strategy}` bloquée (/stratblock)",
                market_condition=condition, atr=0,
            )

        # ── Bias Kill Switch (Module 7) ──────────────────────────────────────────
        bias_ctx = None
        if getattr(config, "BIAS_EXPLOITATION_ENABLED", False) and self.bias_system and df is not None:
            try:
                _atr_bias = self._compute_atr(df)
                bias_ctx  = self.bias_system.analyze(
                    df, pair, _atr_bias, daily_pnl=daily_pnl, daily_dd_pct=daily_dd_pct
                )
                if bias_ctx.kill_switch_active:
                    logger.info(
                        f"[Bias] Kill switch actif sur {pair} : {bias_ctx.kill_switch_reason}"
                    )
                    config.QUANT_MODE          = _cfg_quant
                    config.QUANT_TP_PCT        = _cfg_quant_tp
                    config.VWAP_FILTER_ENABLED = _cfg_vwap
                    return StrategySignal(
                        valid=False, strategy=strategy, direction="",
                        entry=0, stop_loss=0, take_profit=0,
                        confidence=0, confluence=[], setup_type="",
                        reason=f"Kill Switch: {bias_ctx.kill_switch_reason}",
                        market_condition=condition, atr=0,
                    )
            except Exception as _be:
                logger.debug(f"[Bias] Analyse échouée pour {pair}: {_be}")

        raw    = self._dispatch(strategy, df, pair, htf_df=htf_df, dfs_by_tf=dfs_by_tf)
        signal = self._normalize(
            raw, strategy, condition, df, pair=pair,
            intermarket_ctx=intermarket_ctx, bias_ctx=bias_ctx,
        )

        # tried est partagé entre cascade et recycler pour éviter les doublons
        tried: set = {strategy}

        # ── CASCADE FALLBACK (boucle fermée — mode auto uniquement) ──
        # Hiérarchie selon l'état du marché : chaque rejet est une information
        # qui redirige vers la stratégie la plus adaptée au régime courant.
        if not signal.valid and self.active_strategy == "auto" and config.CASCADE_FALLBACK_ENABLED:
            rejected_reason = signal.reason
            chain = self._get_cascade_chain(strategy, condition, vol_regime, pair, df)

            for candidate in chain[1:]:   # chain[0] = stratégie primaire déjà essayée
                if len(tried) - 1 >= config.CASCADE_FALLBACK_MAX_DEPTH:
                    break

                # Routing intelligent : rejet Brooks → alwaysin (exempt du filtre)
                effective = self._resolve_cascade_candidate(candidate, rejected_reason, tried)

                # Ignorer les stratégies bloquées
                if effective in config.DISABLED_STRATEGIES:
                    tried.add(effective)
                    continue

                tried.add(effective)

                raw_fb = self._dispatch(effective, df, pair, htf_df=htf_df, dfs_by_tf=dfs_by_tf)
                sig_fb = self._normalize(raw_fb, effective, condition, df, pair=pair)

                if sig_fb.valid:
                    logger.info(
                        f"[Engine] Cascade {strategy} → {effective} "
                        f"(étape {len(tried)-1}/{config.CASCADE_FALLBACK_MAX_DEPTH}) "
                        f"conf={sig_fb.confidence:.2f}"
                    )
                    signal = sig_fb
                    break

                rejected_reason = sig_fb.reason
                if config.CASCADE_LOG_REJECTIONS:
                    logger.debug(
                        f"[Engine] Cascade step {len(tried)-1}: "
                        f"{effective} rejeté — {sig_fb.reason[:70]}"
                    )

        # ── Trap counter-signal sur mouvement échoué (Brooks "Failed Move") ──
        # Si toutes les stratégies ont échoué, la structure de rejet elle-même
        # peut constituer un setup trap dans la direction opposée.
        if (not signal.valid and config.REJECTION_TRAP_ENABLED
                and strategy != "trap" and "trap" not in config.DISABLED_STRATEGIES):
            try:
                raw_trap = self.trap_strat.generate_signal(df, pair)
                sig_trap = self._normalize(raw_trap, "trap", condition, df, pair=pair)
                if sig_trap.valid and sig_trap.confidence >= config.REJECTION_TRAP_MIN_CONF:
                    rejected_dir = signal.direction  # direction du signal rejeté
                    if rejected_dir and sig_trap.direction != rejected_dir:
                        logger.info(
                            f"[Engine] Failed Move {strategy} ({rejected_dir}) → "
                            f"Trap INVERSE ({sig_trap.direction}) conf={sig_trap.confidence:.2f}"
                        )
                    else:
                        logger.info(
                            f"[Engine] Trap détecté après rejet {strategy}: "
                            f"{sig_trap.direction} conf={sig_trap.confidence:.2f}"
                        )
                    signal = sig_trap
                    tried.add("trap")
            except Exception as _e:
                logger.debug(f"[Engine] Trap counter-signal échoué: {_e}")

        # ── PERPETUAL RECYCLER — recyclage ciblé post-cascade ───────────────
        # Dernier maillon du circuit fermé : classifie la cause du rejet pour
        # activer la stratégie de contre-pied la plus précise.
        # Gère SIGNAL_INVERT sur BOS/CHOCH invalidés et sur panique de marché.
        if not signal.valid and config.PERPETUAL_RECYCLER_ENABLED and self.active_strategy == "auto":
            # Évaluation panique (RSI + Volume + Sentiment)
            panic_state: Optional[PanicState] = None
            if config.PANIC_MODE in ("contrarian", "circuit_breaker"):
                _sent_score = signal.sentiment.score if signal.sentiment else None
                try:
                    panic_state = self.panic_detector.check(df, _sent_score)
                    if (panic_state.is_panic
                            and not self.panic_detector.is_active
                            and config.PANIC_MODE == "contrarian"):
                        self.panic_detector.activate_contrarian()
                except Exception as _pe:
                    logger.debug(f"[Recycler] PanicDetector échoué: {_pe}")

            recycle = self.recycler.classify_rejection(signal, condition, panic_state, tried)
            if recycle is not None:
                rc_strat, rc_fallback, do_invert = recycle
                _invert_activated = False
                if do_invert and not config.SIGNAL_INVERT:
                    config.SIGNAL_INVERT = True
                    _invert_activated    = True
                    logger.info(
                        f"[Recycler] SIGNAL_INVERT=True — "
                        f"contre-pied institutionnel ({rc_strat})"
                    )
                try:
                    # Ignorer les stratégies bloquées dans le recycler
                    rc_strat    = self._resolve_to_allowed(rc_strat)
                    rc_fallback = self._resolve_to_allowed(rc_fallback)

                    raw_rc = self._dispatch(rc_strat, df, pair, htf_df=htf_df)
                    sig_rc = self._normalize(raw_rc, rc_strat, condition, df, pair=pair)
                    tried.add(rc_strat)
                    if sig_rc.valid:
                        if config.RECYCLER_LOG:
                            logger.info(
                                f"[Recycler] {strategy} → {rc_strat} "
                                f"(invert={do_invert}) conf={sig_rc.confidence:.2f}"
                            )
                        signal = sig_rc
                    elif rc_fallback != rc_strat and rc_fallback not in tried:
                        # Tentative sur le fallback du recycler
                        raw_rf = self._dispatch(rc_fallback, df, pair, htf_df=htf_df)
                        sig_rf = self._normalize(raw_rf, rc_fallback, condition, df, pair=pair)
                        tried.add(rc_fallback)
                        if sig_rf.valid:
                            if config.RECYCLER_LOG:
                                logger.info(
                                    f"[Recycler] fallback {rc_strat} → {rc_fallback} "
                                    f"conf={sig_rf.confidence:.2f}"
                                )
                            signal = sig_rf
                except Exception as _re:
                    logger.debug(f"[Recycler] Recyclage échoué: {_re}")
                finally:
                    # Réinitialiser SIGNAL_INVERT inconditionnellement — le flag global
                    # ne doit pas rester actif pour les paires suivantes dans la boucle async.
                    if _invert_activated:
                        config.SIGNAL_INVERT = False
                        logger.debug("[Recycler] SIGNAL_INVERT réinitialisé après recyclage")

        # ── Collecte des titres via scraper si non fournis ──
        timestamps: Optional[List[datetime]] = None
        if news_items is not None:
            headlines  = [n.headline  for n in news_items]
            timestamps = [n.timestamp for n in news_items]
        elif headlines is None and _HAS_SCRAPER and config.SENTIMENT_ENABLED:
            try:
                items      = _scraper.fetch(pair, hours_ahead=6)
                headlines  = [n.headline  for n in items]
                timestamps = [n.timestamp for n in items]
            except Exception as exc:
                logger.debug(f"[Engine] Scraper échoué pour {pair}: {exc}")

        # ── Filtre sentiment (optionnel) ──
        if headlines and signal.valid:
            sent     = self.sentiment.analyze(headlines, pair, timestamps)
            modifier = self.sentiment.confidence_modifier(signal.direction, sent)
            signal.confidence = round(
                min(1.0, max(0.0, signal.confidence * modifier)), 3
            )
            signal.sentiment = sent
            if sent.bias_flags:
                signal.confluence.append(
                    f"⚠️ Biais détecté: {sent.bias_flags[0]}"
                )
            if modifier < 0.7:
                signal.confluence.append(
                    f"⚠️ Sentiment opposé ({sent.signal}, score={sent.score:+.2f})"
                )
            elif modifier > 1.1:
                signal.confluence.append(
                    f"✅ Sentiment aligné ({sent.signal}, score={sent.score:+.2f})"
                )

        # ── Inversion temporelle (contrarian sur créneaux historiquement perdants) ──
        # Appliquée uniquement si le signal est valide et directionnel (pas dual NR7).
        if _temporal_invert and signal.valid and signal.direction in ("buy", "sell") and not signal.inverted:
            _day_names = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
            _reason = (
                f"{_now.hour:02d}h UTC" if _now.hour in config.INVERT_HOURS_UTC
                else _day_names[_now.weekday()]
            )
            _orig_dir = signal.direction
            signal.direction = "sell" if _orig_dir == "buy" else "buy"
            # Recalcule SL/TP pour conserver le même RR dans la direction inversée.
            # Un simple swap inverserait le ratio (ex: RR 3:1 → 1:3).
            _risk   = abs(signal.entry - signal.stop_loss)
            _reward = abs(signal.take_profit - signal.entry)
            if _orig_dir == "buy":
                signal.stop_loss   = signal.entry + _risk
                signal.take_profit = signal.entry - _reward
            else:
                signal.stop_loss   = signal.entry - _risk
                signal.take_profit = signal.entry + _reward
            signal.confluence.append(f"↩️ Inversion temporelle ({_reason})")
            signal.inverted = True
            signal.invert_reason = (
                f"temporal_hour:{_now.hour:02d}"
                if _now.hour in config.INVERT_HOURS_UTC
                else f"temporal_day:{_reason}"
            )
            logger.info(
                f"[TemporalInvert] {pair} signal inversé → {signal.direction} "
                f"({_reason})"
            )

        # Restaurer les config mutées par le SessionRouter — chaque paire est isolée
        config.QUANT_MODE          = _cfg_quant
        config.QUANT_TP_PCT        = _cfg_quant_tp
        config.VWAP_FILTER_ENABLED = _cfg_vwap

        return signal

    # ──────────────────────────────────────────
    # TRADING DE PAIRES (2 paires simultanées)
    # ──────────────────────────────────────────

    def run_pairs(
        self,
        df1: pd.DataFrame, pair1: str,
        df2: pd.DataFrame, pair2: str,
    ) -> Tuple[StrategySignal, StrategySignal]:
        """
        Exécute la stratégie de pairs trading sur deux actifs.
        Retourne (signal_pair1, signal_pair2).
        """
        condition1 = self.analyzer.analyze(df1)
        condition2 = self.analyzer.analyze(df2)

        raw1, raw2 = self.pairs_strat.generate_signal(df1, pair1, df2, pair2)

        sig1 = self._normalize_pairs(raw1, condition1, df1)
        sig2 = self._normalize_pairs(raw2, condition2, df2)

        return sig1, sig2

    # ──────────────────────────────────────────
    # INTERNALS
    # ──────────────────────────────────────────

    def _route_crypto_flow(
        self,
        pair: str,
        df: Optional[pd.DataFrame],
        condition: "MarketCondition",
    ) -> Optional[str]:
        """
        Routing chirurgical Crypto-Flow : retourne la stratégie primaire
        selon la paire, avec dégradation ATR pour ADA/DOT/MATIC.

        Retourne None si la paire n'est pas dans la carte → fall-through standard.
        """
        cf_map: dict = getattr(config, "CRYPTO_FLOW_PAIR_STRATEGY", {})
        sym = pair.upper()
        entry = cf_map.get(sym)
        if entry is None:
            return None

        primary, fallback = entry

        # ADA/DOT/MATIC → market_making HFT uniquement si ATR% < seuil
        # Sinon volatilité trop haute → basculer sur le fallback (meanreversion)
        if primary == "hft" and df is not None and len(df) >= 15:
            try:
                atr_val  = calc_atr(df)
                close    = float(df["close"].iloc[-1])
                atr_pct  = atr_val / close * 100.0
                mm_max   = getattr(config, "CRYPTO_FLOW_MM_ATR_MAX", 0.55)
                if atr_pct > mm_max:
                    logger.debug(
                        f"[CryptoFlow] {sym} ATR%={atr_pct:.3f} > {mm_max} "
                        f"→ dégradation hft → {fallback}"
                    )
                    return fallback
            except Exception:
                pass

        logger.debug(f"[CryptoFlow] {sym} → {primary} (fb={fallback})")
        return primary

    def _auto_select(
        self,
        condition:  "MarketCondition",
        vol_regime: Optional["VolatilityRegime"] = None,
        pair:       str = "",
        df:         Optional[pd.DataFrame] = None,
        htf_df=None) -> str:
        """
        Sélection automatique parmi toutes les stratégies disponibles.

        Grille de décision (mode × régime × momentum × paire) :
        ┌──────────┬─────────────┬──────────┬──────────────────────────────┐
        │ Mode     │ Régime      │ Momentum │ Stratégie                    │
        ├──────────┼─────────────┼──────────┼──────────────────────────────┤
        │ any      │ gap session │ —        │ gap                          │
        │ any      │ vol_spike   │ —        │ volatility                   │
        │ any      │ high_vol bw │ —        │ volatility                   │
        │ any      │ low_vol cmp │ —        │ nr7 (fallback: meanreversion)│
        ├──────────┼─────────────┼──────────┼──────────────────────────────┤
        │ scalping │ ranging     │ strong   │ rsimomentum                  │
        │ scalping │ ranging     │ weak     │ meanreversion                │
        │ scalping │ trending    │ strong   │ alwaysin (spike M1)          │
        │ scalping │ trending    │ weak     │ rocmomentum (M1 trop court)  │
        │ scalping │ volatile    │ strong   │ smc                          │
        │ scalping │ volatile    │ weak     │ rsimomentum                  │
        ├──────────┼─────────────┼──────────┼──────────────────────────────┤
        │ intraday │ ranging     │ volatile │ rsimomentum                  │
        │ intraday │ ranging     │ calm     │ meanreversion                │
        │ intraday │ trending    │ strong   │ alwaysin (spike institutionnel│
        │ intraday │ trending    │ weak     │ hl2 (pullback H2/L2)         │
        │ intraday │ volatile    │ strong   │ smc                          │
        │ intraday │ volatile    │ weak     │ priceaction                  │
        ├──────────┼─────────────┼──────────┼──────────────────────────────┤
        │ swing    │ ranging     │ —        │ virginpoc (fallback: priceact)│
        │ swing    │ trending    │ strong   │ smc (metals: momentum)       │
        │ swing    │ trending    │ weak     │ abcd                         │
        │ swing    │ volatile    │ strong   │ ict (metals: smc)            │
        │ swing    │ volatile    │ weak     │ priceaction                  │
        └──────────┴─────────────┴──────────┴──────────────────────────────┘
        Métaux (XAU/XAG) : ICT pur exclu, ABCD et meanreversion favorisés.
        Fallback appliqué dans run() si pas de signal.
        """
        is_metal = any(x in pair.upper() for x in ("XAU", "XAG", "GOLD", "SILVER"))
        mode     = self.active_mode   # "scalping" | "intraday" | "swing"
        strong   = condition.momentum == "strong"

        # ── Priorité 0 : gap de session (toujours en tête) ──
        if df is not None and self._has_price_gap(df):
            return "gap"

        # ── Priorité 1 : régimes de volatilité extrêmes (options math) ──
        if vol_regime is not None:
            if vol_regime.regime == "vol_spike":
                return "volatility"
            if (vol_regime.regime == "high_vol" and vol_regime.expanding
                    and vol_regime.term_structure == "backwardation"):
                return "volatility"
            if vol_regime.regime == "low_vol" and not vol_regime.expanding:
                # Compression détectée → NR7 pour capter l'expansion imminente
                return "nr7"

        # ── Priorité 1.1 : Silver Flow — routing dédié XAGUSD/XAGEUR ──────────
        # Actif si SILVER_MODE_ENABLED. Prend la main avant tout autre router.
        # Hors fenêtre active (07-10h / 13-16h) → retourne "_silver_blocked"
        # pour que analyze() produise un signal invalide sans dispatcher.
        if getattr(config, "SILVER_MODE_ENABLED", False):
            from silver_strategy import SilverRouter
            _sv_strategy, _sv_blocked = SilverRouter.route(pair, condition)
            if _sv_blocked:
                return "_silver_blocked"   # sentinelle interceptée dans analyze()
            if _sv_strategy is not None:
                return _sv_strategy

        # ── Priorité 1.2 : Crypto-Flow — routing chirurgical par actif ──────────
        # Actif uniquement quand le preset "crypto_flow" est chargé.
        # Prend la main AVANT le Session Router (qui est désactivé dans ce preset).
        if getattr(config, "ACTIVE_PRESET", "") == "crypto_flow":
            cf_primary = self._route_crypto_flow(pair, df, condition)
            if cf_primary is not None:
                return cf_primary

        # ── Priorité 1.5 : Session Router — surcharge contextuelle par heure UTC ──
        # Active uniquement si SESSION_ROUTER_ENABLED=True. Retourne None en
        # dehors des fenêtres définies → fall-through vers le routing standard.
        session_result = self.session_router.get_session_strategy(pair, condition)
        if session_result is not None:
            primary, _fallback = session_result
            mode_tag = "nexus" if config.NEXUS_ROUTER_ENABLED else "standard"
            logger.debug(
                f"[Engine] SessionRouter[{mode_tag}] → {primary} "
                f"(fallback={_fallback}, pair={pair}, "
                f"h={datetime.now(timezone.utc).hour}h UTC, "
                f"QUANT={config.QUANT_MODE})"
            )
            return primary

        # ── Priorité 2 : routing mode × régime × momentum × paire ──
        if condition.structure == "ranging":
            if mode == "scalping":
                return "rsimomentum" if strong else "meanreversion"
            if mode == "intraday":
                return "rsimomentum" if strong else "meanreversion"
            # swing : les niveaux institutionnels vierges sont plus significatifs
            return "virginpoc"

        if condition.structure == "trending":
            if mode == "scalping":
                # M1 : Stalking (NR7+Brooks+H1 filtre) si fort et htf_df disponible,
                # sinon Spike (Always-In), sinon momentum quantitatif.
                # H2/L2 n'est pas adapté au M1 (fenêtre trop courte).
                if strong and htf_df is not None:
                    return "stalking"
                return "alwaysin" if strong else "rocmomentum"
            if mode == "intraday":
                # Always-In sur spike fort, H2/L2 sur pullback en intraday (M5-H1)
                return "alwaysin" if strong else "hl2"
            # swing
            if strong:
                return "momentum" if is_metal else "smc"
            return "abcd"

        # Structure volatile (regime=trending mais structure=volatile)
        # → conditions idéales pour les pièges de breakout en intraday/swing
        if mode == "scalping":
            return "smc" if strong else "rsimomentum"
        if mode == "intraday":
            return "smc" if strong else "trap"
        # swing
        if strong:
            return "smc" if is_metal else "ict"
        return "trap"

    def _get_cascade_chain(
        self,
        strategy: str,
        condition: "MarketCondition",
        vol_regime: Optional["VolatilityRegime"],
        pair: str,
        df: Optional[pd.DataFrame],
    ) -> list:
        """
        Retourne la chaîne de cascade selon l'état du marché.

        4 régimes → 4 chaînes fixes (hiérarchie institutionnel → quantitatif) :
          Tendance forte  : ict → smc → alwaysin → momentum
          Tendance faible : smc → rocmomentum → abcd → priceaction
          Range / Calme   : virginpoc → rsimomentum → meanreversion → priceaction
          Volatilité/Trap : volatility → trap → nr7 → meanreversion

        La stratégie primaire (déjà essayée) est placée en tête pour que
        la boucle dans run() la saute (tried = {strategy}).
        """
        strong     = condition.momentum == "strong"
        is_trend   = condition.structure == "trending"
        is_vol     = condition.structure == "volatile"
        vol_spike  = (
            vol_regime is not None
            and vol_regime.regime in ("vol_spike", "high_vol")
        )

        if vol_spike or is_vol:
            base = ["volatility", "trap", "nr7", "meanreversion"]
        elif is_trend and strong:
            base = ["stalking", "ict", "smc", "alwaysin", "momentum"]
        elif is_trend:
            base = ["smc", "rocmomentum", "abcd", "priceaction"]
        else:
            # ranging
            base = ["virginpoc", "rsimomentum", "meanreversion", "priceaction"]

        # Stratégie primaire en tête (sera sautée), reste de la chaîne en derrière
        return [strategy] + [s for s in base if s != strategy]

    @staticmethod
    def _resolve_cascade_candidate(candidate: str, rejection_reason: str, tried: set) -> str:
        """
        Redirige intelligemment vers la stratégie la plus adaptée
        en fonction de la cause du dernier rejet.

        • Rejet Brooks (barre T-1 invalide) → alwaysin (exempt du filtre Brooks)
        • Faux breakout / réintégration S/R → trap (Failed Move = setup inverse)
        • Autres rejets → candidat inchangé.
        """
        reason_lower = rejection_reason.lower()
        # Réutilise les listes de keywords de FailedMoveRecycler — source unique de vérité
        if any(k in reason_lower for k in FailedMoveRecycler._BROOKS_KEYS) and "alwaysin" not in tried:
            return "alwaysin"
        if any(k in reason_lower for k in FailedMoveRecycler._SR_KEYS) and "trap" not in tried:
            return "trap"
        return candidate

    def _dispatch_hft(
        self,
        df: "pd.DataFrame",
        pair: str,
        htf_df: "Optional[pd.DataFrame]",
    ) -> "HFTSignal":
        """
        Dispatch HFT avec injection optionnelle du biais institutionnel H1.

        Si HFT_HTF_BIAS_ENABLED et htf_df disponible, extrait le biais via
        TrendValidatorHTF (même validateur que StalkingStrategy) et le passe
        au moteur HFT pour filtrer les signaux contre-institutionnels.
        """
        # ── Sélection du mode HFT dynamique par session UTC ──
        if config.HFT_DYNAMIC_MODE_ENABLED:
            h = datetime.now(timezone.utc).hour
            m = config.HFT_SESSION_MODE_MAP
            if h >= 22 or h < 4:
                target_mode = m.get("asia",     config.HFT_MODE)
            elif 7 <= h < 10:
                target_mode = m.get("london",   config.HFT_MODE)
            elif 10 <= h < 13:
                target_mode = m.get("lunch",    config.HFT_MODE)
            elif 13 <= h < 16:
                target_mode = m.get("ny",       config.HFT_MODE)
            elif 18 <= h < 21:
                target_mode = m.get("ny_close", config.HFT_MODE)
            else:
                target_mode = m.get("default",  config.HFT_MODE)

            if target_mode != self.hft_strat.mode:
                logger.debug(
                    f"[HFT] Mode dynamique : {self.hft_strat.mode} → {target_mode} "
                    f"(h={h}h UTC)"
                )
                self.hft_strat.mode = target_mode

        # ── Biais H1 institutionnel ──
        h1_bias = ""
        if config.HFT_HTF_BIAS_ENABLED and htf_df is not None and len(htf_df) >= 210:
            try:
                bias, htf_conf = self.stalking_strat.validator.analyze(htf_df)
                h1_bias = bias   # "bullish" | "bearish" | "neutral"
                logger.debug(
                    f"[HFT] Biais H1 extrait : {bias} "
                    f"({len(htf_conf)} couche(s) convergentes)"
                )
            except Exception as exc:
                logger.debug(f"[HFT] Extraction biais H1 échouée : {exc}")
        return self.hft_strat.generate_signal(df, pair, h1_bias=h1_bias)

    def _resolve_to_allowed(self, strategy: str, visited: Optional[set] = None) -> str:
        """
        Retourne `strategy` si elle n'est pas bloquée, sinon remonte la chaîne
        _AUTO_FALLBACK → _AUTO_FALLBACK_2 jusqu'à trouver une stratégie autorisée.
        Si toutes les alternatives sont bloquées, retourne la stratégie originale
        (le signal sera rejeté par _dispatch mais sans crash).
        """
        if not config.DISABLED_STRATEGIES:
            return strategy
        if visited is None:
            visited = set()
        if strategy not in config.DISABLED_STRATEGIES:
            return strategy
        visited.add(strategy)
        for fallback_map in (_AUTO_FALLBACK, _AUTO_FALLBACK_2):
            candidate = fallback_map.get(strategy)
            if candidate and candidate not in visited:
                result = self._resolve_to_allowed(candidate, visited)
                if result not in config.DISABLED_STRATEGIES:
                    logger.debug(
                        f"[Engine] {strategy} bloqué → redirect vers {result}"
                    )
                    return result
        return strategy  # toutes alternatives bloquées — rejet propre dans _normalize

    def _dispatch(self, strategy: str, df: pd.DataFrame, pair: str, htf_df=None, dfs_by_tf=None) -> Any:
        """Dispatche vers la bonne stratégie."""
        dispatch_map = {
            "smc":          lambda: self.smc.generate_signal(df, pair, htf_df=htf_df),
            "ict":          lambda: self.ict.generate_signal(df, pair),
            "supplydemand": lambda: self.sd.generate_signal(df, pair),
            "priceaction":  lambda: self.pa.generate_signal(df, pair, htf_df=htf_df),
            "momentum":     lambda: self.momentum.generate_signal(df, pair),
            "meanreversion":lambda: self.mean_rev.generate_signal(df, pair),
            "rsimomentum":  lambda: self.rsi_mom.generate_signal(df, pair),
            "rocmomentum":  lambda: self.roc_mom.generate_signal(df, pair),
            "volatility":   lambda: self.vol_strat.generate_signal(df, pair),
            "abcd":         lambda: self.abcd_strat.generate_signal(df, pair),
            "gap":          lambda: self.gap_strat.generate_signal(df, pair),
            "trap":         lambda: self.trap_strat.generate_signal(df, pair),
            "nr7":          lambda: self.nr7_strat.generate_signal(df, pair),
            "virginpoc":    lambda: self.vpoc_strat.generate_signal(df, pair),
            "hl2":          lambda: self.hl2_strat.generate_signal(df, pair),
            "alwaysin":     lambda: self.alwaysin_strat.generate_signal(df, pair),
            "stalking":     lambda: self.stalking_strat.generate_signal(df, pair, htf_df=htf_df),
            "hft":          lambda: self._dispatch_hft(df, pair, htf_df),
            "mtfsmc":       lambda: self.mtf_smc.generate_signal(dfs_by_tf or {}, pair),
            "fractal_smc":  lambda: self.fractal_smc.generate_signal(dfs_by_tf or {}, pair),
        }
        fn = dispatch_map.get(strategy)
        if fn is None:
            logger.warning(f"[Engine] Stratégie inconnue '{strategy}', fallback SMC")
            return self.smc.generate_signal(df, pair)
        return fn()

    @staticmethod
    def _compute_atr(df: pd.DataFrame, period: int = 14) -> float:
        """Lissage Wilder EWM — délègue à calc_atr pour cohérence avec les stratégies."""
        if df is None or len(df) < period + 1:
            return 0.0
        return calc_atr(df, period)

    def _normalize(
        self,
        raw: Any,
        strategy: str,
        condition: MarketCondition,
        df: Optional[pd.DataFrame] = None,
        pair: str = "",
        intermarket_ctx: "Optional[IntermarketContext]" = None,
        bias_ctx: "Optional[BiasContext]" = None,
    ) -> StrategySignal:
        """Convertit n'importe quel signal brut en StrategySignal unifié."""
        atr = self._compute_atr(df) if df is not None else 0.0

        if not raw.valid:
            return StrategySignal(
                valid=False, strategy=strategy, direction="",
                entry=0, stop_loss=0, take_profit=0,
                confidence=0, confluence=[], setup_type="",
                reason=raw.reason, market_condition=condition, atr=atr,
            )

        # ── NR7 dual-stop (Crabel) : bypass des gates directionnels ──
        if getattr(raw, "direction", "") == "dual":
            return StrategySignal(
                valid=True,
                strategy=strategy,
                direction="dual",
                entry=raw.entry,
                stop_loss=0,
                take_profit=0,
                confidence=raw.confidence,
                confluence=getattr(raw, "confluence", []),
                setup_type=getattr(raw, "setup_type", ""),
                reason=raw.reason,
                market_condition=condition,
                atr=atr,
                buy_stop=getattr(raw, "buy_stop", None),
                sell_stop=getattr(raw, "sell_stop", None),
                sl_buy=getattr(raw, "sl_buy", None),
                sl_sell=getattr(raw, "sl_sell", None),
                tp_buy=getattr(raw, "tp_buy", None),
                tp_sell=getattr(raw, "tp_sell", None),
            )

        # ── Filtre de cohérence : signal vs tendance globale forte ──
        # Désactivé en mode quant et pour les stratégies contre-courant (trap, meanreversion)
        # qui tirent précisément profit des mouvements échoués en tendance forte.
        if not config.QUANT_MODE and strategy not in ("trap", "meanreversion"):
            if raw.direction == "buy" and condition.trend == "bearish" and condition.momentum == "strong":
                logger.info("[Engine] Signal BUY filtre - contre-tendance forte baissiere")
                return StrategySignal(
                    valid=False, strategy=strategy, direction="buy",
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=getattr(raw, "setup_type", ""),
                    reason="Filtre : contre-tendance forte baissiere",
                    market_condition=condition, atr=atr,
                )

            if raw.direction == "sell" and condition.trend == "bullish" and condition.momentum == "strong":
                logger.info("[Engine] Signal SELL filtre - contre-tendance forte haussiere")
                return StrategySignal(
                    valid=False, strategy=strategy, direction="sell",
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=getattr(raw, "setup_type", ""),
                    reason="Filtre : contre-tendance forte haussiere",
                    market_condition=condition, atr=atr,
                )

        # ── EMA Slope Filter (HL2 et AlwaysIn) ──
        # Évite d'entrer sur des EMA plates (range déguisé) pour les stratégies
        # de suivi de tendance pure (Brooks H2/L2 et Spike).
        if (
            config.EMA_SLOPE_FILTER_ENABLED
            and strategy in ("hl2", "alwaysin")
            and df is not None
        ):
            slope = condition.ema_slope_pct  # calculé une seule fois dans get_indicators()
            if abs(slope) < config.EMA_SLOPE_MIN_PCT:
                logger.debug(
                    f"[Engine] EMA slope {slope:+.4f}% < {config.EMA_SLOPE_MIN_PCT}% "
                    f"({strategy}) — rejet pente insuffisante"
                )
                return StrategySignal(
                    valid=False, strategy=strategy, direction=raw.direction,
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=getattr(raw, "setup_type", ""),
                    reason=(
                        f"EMA slope insuffisant ({slope:+.4f}% < {config.EMA_SLOPE_MIN_PCT}%) "
                        f"— phase de range, pas de pente claire"
                    ),
                    market_condition=condition, atr=atr,
                )

        # ── Brooks Signal Bar Filter (qualité de la barre T-1) ──
        # Appliqué sur toutes les stratégies sauf alwaysin (qui entre "at the market")
        _brooks_exempt = ("alwaysin", "meanreversion", "volatility", "gap", "pairs", "trap", "stalking", "hft")
        # H-SMC : seuil de corps réduit — une spike institutionnelle prime sur l'esthétique
        _body_threshold = (
            config.SMC_SIGNAL_BAR_BODY
            if (config.SMC_HYPER_MODE and strategy == "smc")
            else config.BROOKS_SIGNAL_BAR_MIN_BODY
        )
        if (
            config.BROOKS_SIGNAL_BAR_FILTER
            and strategy not in _brooks_exempt
            and df is not None
            and not BrooksBarFilter.is_valid(df, raw.direction, _body_threshold)
        ):
            # Entry Bar Fallback : seuil réduit si la barre est "acceptable" sans être idéale
            # (Brooks : si signal bar est un doji, attendre l'entry bar — ici on l'accepte à conf réduite)
            if (
                config.BROOKS_ENTRY_BAR_FALLBACK
                and BrooksBarFilter.is_valid(df, raw.direction, config.BROOKS_ENTRY_BAR_MIN_BODY)
            ):
                raw.confidence = round(raw.confidence * config.BROOKS_ENTRY_BAR_CONF_PENALTY, 3)
                logger.debug(
                    f"[Engine] {strategy} Brooks Entry Bar (seuil réduit "
                    f"{config.BROOKS_ENTRY_BAR_MIN_BODY:.0%}) — conf×{config.BROOKS_ENTRY_BAR_CONF_PENALTY}"
                )
                # Continue vers la validation finale
            else:
                # ── Brooks AlwaysIn Fallback ────────────────────────────
                if config.BROOKS_ALWAYSIN_FALLBACK and strategy not in ("alwaysin",):
                    sig_ai = self._normalize(
                        self._dispatch("alwaysin", df, pair),
                        "alwaysin", condition, df, pair,
                    )
                    if sig_ai.valid:
                        logger.info(
                            f"[Engine] Brooks rejet → fallback alwaysin OK "
                            f"(dir={sig_ai.direction}, conf={sig_ai.confidence:.2f})"
                        )
                        return sig_ai
                # ── Fin fallback ────────────────────────────────────────
                return StrategySignal(
                    valid=False, strategy=strategy, direction=raw.direction,
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=getattr(raw, "setup_type", ""),
                    reason=(
                        f"Filtre Brooks : barre T-1 invalide "
                        f"(corps < {config.BROOKS_SIGNAL_BAR_MIN_BODY:.0%} du range ou contre-courant)"
                    ),
                    market_condition=condition, atr=atr,
                )

        # ── Anti-surtrading gates ──
        # Volume spike : appliqué à toutes les stratégies hors QUANT_MODE (y compris MTF-SMC)
        # VWAP + confluences : exemptés pour MTF-SMC dont les filtres multi-couches internes
        # (H4/H1 consensus, volume ≥2×, OB/FVG frais) assurent déjà la qualité de l'IC.
        # ── Filtre / inversion par setup_type ──
        _setup = getattr(raw, "setup_type", "")
        _setup_inverted = False
        _setup_invert_reason = ""

        if _setup and _setup in config.BLOCKED_SETUP_TYPES:
            logger.info(f"[Engine] Setup `{_setup}` bloqué (PF 0.50–0.80)")
            return StrategySignal(
                valid=False, strategy=strategy, direction=raw.direction,
                entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                confidence=0, confluence=getattr(raw, "confluence", []),
                setup_type=_setup,
                reason=f"Setup `{_setup}` bloqué (pertes historiques)",
                market_condition=condition, atr=atr,
            )

        if _setup and _setup in config.INVERT_SETUP_TYPES and config.INVERT_SETUP_TYPES_ENABLED:
            # Guard : si la stratégie génératrice est désactivée, bloquer plutôt qu'inverser
            if strategy in config.DISABLED_STRATEGIES:
                logger.info(f"[Engine] Setup `{_setup}` non inversé — stratégie `{strategy}` désactivée")
                return StrategySignal(
                    valid=False, strategy=strategy, direction=raw.direction,
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=_setup,
                    reason=f"Setup `{_setup}` (stratégie source désactivée)",
                    market_condition=condition, atr=atr,
                )
            _orig_dir_st = raw.direction
            raw.direction = "sell" if _orig_dir_st == "buy" else "buy"
            _risk_st   = abs(raw.entry - raw.stop_loss)
            _reward_st = abs(raw.take_profit - raw.entry)
            if _orig_dir_st == "buy":
                raw.stop_loss   = raw.entry + _risk_st
                raw.take_profit = raw.entry - _reward_st
            else:
                raw.stop_loss   = raw.entry - _risk_st
                raw.take_profit = raw.entry + _reward_st
            if hasattr(raw, "confluence") and isinstance(raw.confluence, list):
                raw.confluence.append(f"↩️ Setup inversé ({_setup})")
            _setup_inverted = True
            _setup_invert_reason = f"setup:{_setup}"
            logger.info(f"[SetupInvert] {pair} `{_setup}` inversé → {raw.direction}")

        # ── Bias Kill Switch (défensif — kill_switch déjà vérifié dans run()) ──
        if bias_ctx is not None and getattr(bias_ctx, "kill_switch_active", False):
            return StrategySignal(
                valid=False, strategy=strategy, direction=raw.direction,
                entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                confidence=0, confluence=getattr(raw, "confluence", []),
                setup_type=getattr(raw, "setup_type", ""),
                reason=f"Kill Switch: {getattr(bias_ctx, 'kill_switch_reason', 'dd_limit')}",
                market_condition=condition, atr=atr,
            )

        # ── Confluence Scoring (Module 6) ──────────────────────────────────────
        if getattr(config, "CONFLUENCE_SCORE_ENABLED", False) and df is not None:
            _conf_score, _conf_reasons = self.check_confluences(
                raw, intermarket_ctx, bias_ctx, df
            )
            if _conf_reasons:
                _rc = list(getattr(raw, "confluence", []) or [])
                _rc.append(f"ConfScore={_conf_score}" + (f" [{', '.join(_conf_reasons)}]" if _conf_reasons else ""))
                raw.confluence = _rc
            if (
                getattr(config, "CONFLUENCE_HARD_REJECT", False)
                and not config.QUANT_MODE
                and _conf_score < getattr(config, "CONFLUENCE_SCORE_THRESHOLD", 70)
            ):
                return StrategySignal(
                    valid=False, strategy=strategy, direction=raw.direction,
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=getattr(raw, "confluence", []),
                    setup_type=getattr(raw, "setup_type", ""),
                    reason=f"ConfScore {_conf_score} < seuil {config.CONFLUENCE_SCORE_THRESHOLD}",
                    market_condition=condition, atr=atr,
                )

        if not config.QUANT_MODE and df is not None:
            raw_confluence = getattr(raw, "confluence", [])

            if not self._volume_spike_ok(df):
                return StrategySignal(
                    valid=False, strategy=strategy, direction=raw.direction,
                    entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                    confidence=0, confluence=raw_confluence,
                    setup_type=getattr(raw, "setup_type", ""),
                    reason="Filtre : volume spike insuffisant",
                    market_condition=condition, atr=atr,
                )

            if strategy not in ("mtfsmc", "fractal_smc"):
                # Trap et meanreversion sont des stratégies contre-courant —
                # le VWAP y est structurellement opposé au signal (c'est le principe).
                if strategy not in ("trap", "meanreversion") and not self._vwap_ok(df, raw.direction):
                    return StrategySignal(
                        valid=False, strategy=strategy, direction=raw.direction,
                        entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                        confidence=0, confluence=raw_confluence,
                        setup_type=getattr(raw, "setup_type", ""),
                        reason="Filtre : VWAP contre le signal",
                        market_condition=condition, atr=atr,
                    )

                if not self._confluences_ok(raw_confluence):
                    return StrategySignal(
                        valid=False, strategy=strategy, direction=raw.direction,
                        entry=raw.entry, stop_loss=raw.stop_loss, take_profit=raw.take_profit,
                        confidence=0, confluence=raw_confluence,
                        setup_type=getattr(raw, "setup_type", ""),
                        reason=f"Filtre : {len(raw_confluence)}/{config.MIN_SIGNAL_CONFLUENCES} confluences",
                        market_condition=condition, atr=atr,
                    )

        signal = StrategySignal(
            valid=True,
            strategy=strategy,
            direction=raw.direction,
            entry=raw.entry,
            stop_loss=raw.stop_loss,
            take_profit=raw.take_profit,
            confidence=raw.confidence,
            confluence=getattr(raw, "confluence", []),
            setup_type=getattr(raw, "setup_type", ""),
            reason=raw.reason,
            market_condition=condition,
            atr=atr,
            sl_mode=getattr(raw, "sl_mode", ""),
        )

        if _setup_inverted:
            signal.inverted = True
            signal.invert_reason = _setup_invert_reason

        # ── Setup Scanner enrichment (Module 5) ────────────────────────────────
        if (
            getattr(config, "SETUP_SCANNER_ENABLED", False)
            and self.setup_scanner is not None
            and df is not None
        ):
            try:
                raw_smc = {"signal": signal.direction, **{k: True for k in signal.confluence}}
                _setups = self.setup_scanner.scan(df, pair, atr, timeframe="current", smc_signal=raw_smc)
                for _s in _setups[:getattr(config, "SETUP_SCANNER_MAX_RESULTS", 3)]:
                    signal.confluence.append(
                        f"Setup({_s.setup_type},{_s.direction},{_s.score:.0f})"
                    )
            except Exception as _sse:
                logger.debug(f"[SetupScanner] Erreur: {_sse}")

        # ── Order Book Analytics enrichment (Module 12) ────────────────────────
        if (
            getattr(config, "ORDER_BOOK_ANALYTICS_ENABLED", False)
            and self.ob_analytics is not None
            and df is not None
            and atr > 0
        ):
            try:
                _ob = self.ob_analytics.analyze(
                    df, atr,
                    lookback=getattr(config, "OB_ANALYTICS_LOOKBACK", 20)
                )
                signal.confluence.append(
                    f"OBImbalance={_ob.imbalance_score:+.3f}"
                    + (" [Absorption]" if _ob.absorption_detected else "")
                )
                # Scoring bonus si imbalance alignée avec la direction
                if (
                    (signal.direction == "buy"  and _ob.imbalance_score > 0.1)
                    or (signal.direction == "sell" and _ob.imbalance_score < -0.1)
                ):
                    signal.confluence.append(
                        f"OB aligné (+{getattr(config, 'OB_IMBALANCE_CONFLUENCE_PTS', 15)}pts)"
                    )
            except Exception as _obe:
                logger.debug(f"[OBAnalytics] Erreur: {_obe}")

        # ── Measured Move TP Override (amélioration optionnelle du TP) ──
        # Remplace le TP de la stratégie par le Measured Move target si celui-ci est
        # plus avantageux (plus loin dans la direction) et respecte le RR minimum.
        # Les stratégies qui calculent déjà leur propre MM sont exemptées.
        if (
            config.MEASURED_MOVE_ENABLED
            and strategy not in config.MEASURED_MOVE_EXEMPT
            and df is not None
            and signal.entry > 0
            and signal.stop_loss > 0
        ):
            try:
                mm = self.mm_engine.compute(
                    df=df,
                    direction=signal.direction,
                    entry=signal.entry,
                    sl=signal.stop_loss,
                    pair=pair,
                )
                if mm is not None:
                    sl_dist = abs(signal.entry - signal.stop_loss)
                    old_rr  = abs(signal.take_profit - signal.entry) / sl_dist if sl_dist > 0 else 0
                    # N'override que si MM apporte un RR supérieur
                    if mm.rr > old_rr + 0.5:
                        old_tp = signal.take_profit
                        signal.take_profit = mm.tp
                        signal.confluence.append(
                            f"MM TP ({mm.method}) : {old_tp:.5f} → {mm.tp:.5f} "
                            f"| RR {old_rr:.1f}x → {mm.rr:.1f}x"
                            + (" [arrondi inst.]" if mm.round_adjusted else "")
                        )
                        signal.confidence = min(signal.confidence + 0.04, 0.95)
                        logger.info(
                            f"[MM] {strategy} TP overridé {old_tp:.5f} → {mm.tp:.5f} "
                            f"méthode={mm.method} RR={mm.rr:.1f}"
                        )
            except Exception as _mm_err:
                logger.debug(f"[MM] Erreur calcul ({strategy}): {_mm_err}")

        return signal

    @staticmethod
    def _volume_spike_ok(df: pd.DataFrame) -> bool:
        """True si le volume courant >= N × moyenne, ou filtre désactivé."""
        if not config.VOLUME_SPIKE_FILTER_ENABLED:
            return True
        if "volume" not in df.columns:
            return True
        vol     = df["volume"].astype(float)
        avg_vol = vol.rolling(config.VOLUME_SPIKE_AVG_PERIOD).mean().iloc[-1]
        cur_vol = vol.iloc[-1]
        if avg_vol <= 0:
            return True
        return cur_vol >= avg_vol * config.VOLUME_SPIKE_MIN_MULT

    @staticmethod
    def _vwap_ok(df: pd.DataFrame, direction: str) -> bool:
        """True si le prix est du bon côté du VWAP, ou filtre désactivé."""
        if not config.VWAP_FILTER_ENABLED:
            return True
        vwap = MarketAnalyzer.calculate_vwap(df)
        if vwap == 0.0:
            return True
        close = float(df["close"].iloc[-1])
        if direction == "buy":
            return close > vwap
        return close < vwap

    @staticmethod
    def _confluences_ok(confluence: list) -> bool:
        """True si le nombre de confluences atteint le minimum requis."""
        return len(confluence) >= config.MIN_SIGNAL_CONFLUENCES

    @staticmethod
    def _has_price_gap(df: pd.DataFrame, min_atr_mult: float = 0.5) -> bool:
        """
        True si un gap prix significatif existe entre la clôture précédente
        et l'ouverture courante (>= min_atr_mult × ATR14).
        Exclut les micro-gaps de spread/arrondi.
        """
        if len(df) < 20:
            return False
        try:
            prev_close = float(df["close"].iloc[-2])
            curr_open  = float(df["open"].iloc[-1])
            gap = abs(curr_open - prev_close)
            if gap == 0:
                return False
            high  = df["high"].astype(float)
            low   = df["low"].astype(float)
            close = df["close"].astype(float)
            tr = pd.concat([
                high - low,
                (high - close.shift()).abs(),
                (low  - close.shift()).abs(),
            ], axis=1).max(axis=1)
            atr = float(tr.rolling(14).mean().iloc[-1])
            return atr > 0 and gap >= atr * min_atr_mult
        except Exception:
            return False

    # ──────────────────────────────────────────
    # CONFLUENCE SCORING (Module 6)
    # ──────────────────────────────────────────

    def check_confluences(
        self,
        raw_signal: Any,
        intermarket_ctx: "Optional[IntermarketContext]",
        bias_ctx: "Optional[BiasContext]",
        df: Optional[pd.DataFrame],
    ) -> Tuple[int, List[str]]:
        """
        Score de confluence institutionnel [0..100+].
        SMC OB+FVG=40, yield_spread=30, risk_sentiment=20, RSI_div=10.
        Retourne (score, reasons). Retourne (0, []) si CONFLUENCE_SCORE_ENABLED=False.
        """
        if not getattr(config, "CONFLUENCE_SCORE_ENABLED", False):
            return 0, []

        score   = 0
        reasons: List[str] = []
        direction = str(getattr(raw_signal, "direction", "")).lower()
        confs     = getattr(raw_signal, "confluence", []) or []
        conf_str  = " ".join(str(c).lower() for c in confs)

        # SMC Order Block + Fair Value Gap
        has_ob  = "ob" in conf_str or "order block" in conf_str or "orderblock" in conf_str
        has_fvg = "fvg" in conf_str or "fair value" in conf_str
        if has_ob and has_fvg:
            pts = getattr(config, "CONFLUENCE_SMC_OB_FVG_PTS", 40)
            score += pts
            reasons.append(f"OB+FVG(+{pts})")

        # Intermarket context
        if intermarket_ctx is not None and getattr(intermarket_ctx, "available", False):
            yield_bias = getattr(intermarket_ctx, "yield_spread_bias", "neutral")
            pts_yield  = getattr(config, "CONFLUENCE_YIELD_SPREAD_PTS", 30)
            if direction == "buy"  and yield_bias == "gold_positive":
                score += pts_yield; reasons.append(f"YieldPos(+{pts_yield})")
            elif direction == "sell" and yield_bias == "gold_negative":
                score += pts_yield; reasons.append(f"YieldNeg(+{pts_yield})")

            risk_sent = getattr(intermarket_ctx, "risk_sentiment", "neutral")
            pts_risk  = getattr(config, "CONFLUENCE_RISK_SENTIMENT_PTS", 20)
            if direction == "buy"  and risk_sent == "risk_on":
                score += pts_risk; reasons.append(f"RiskOn(+{pts_risk})")
            elif direction == "sell" and risk_sent == "risk_off":
                score += pts_risk; reasons.append(f"RiskOff(+{pts_risk})")

        # RSI divergence
        if df is not None and self._detect_rsi_divergence(df, direction):
            pts = getattr(config, "CONFLUENCE_RSI_DIV_PTS", 10)
            score += pts
            reasons.append(f"RSIDiv(+{pts})")

        return score, reasons

    def _detect_rsi_divergence(self, df: pd.DataFrame, direction: str) -> bool:
        """
        Bullish div : prix fait new low mais RSI ne confirme pas.
        Bearish div : prix fait new high mais RSI ne confirme pas.
        """
        if df is None or len(df) < 30:
            return False
        try:
            closes  = df["close"].values.astype(float)[-30:]
            period  = 14
            deltas  = np.diff(closes)
            gains   = np.where(deltas > 0, deltas, 0.0)
            losses  = np.where(deltas < 0, -deltas, 0.0)
            avg_g   = float(np.mean(gains[:period]))
            avg_l   = float(np.mean(losses[:period]))
            rsi_vals: List[float] = []
            for i in range(period, len(deltas)):
                avg_g = (avg_g * (period - 1) + gains[i]) / period
                avg_l = (avg_l * (period - 1) + losses[i]) / period
                rs    = avg_g / (avg_l + 1e-10)
                rsi_vals.append(100.0 - 100.0 / (1.0 + rs))
            if len(rsi_vals) < 10:
                return False
            price_recent = closes[-5:]
            price_prev   = closes[-10:-5]
            rsi_recent   = rsi_vals[-5:]
            rsi_prev     = rsi_vals[-10:-5]
            if direction == "buy":
                return (float(np.min(price_recent)) < float(np.min(price_prev))
                        and float(np.min(rsi_recent)) > float(np.min(rsi_prev)))
            if direction == "sell":
                return (float(np.max(price_recent)) > float(np.max(price_prev))
                        and float(np.max(rsi_recent)) < float(np.max(rsi_prev)))
        except Exception:
            pass
        return False

    def _normalize_pairs(
        self,
        raw: PairsSignal,
        condition: MarketCondition,
        df: Optional[pd.DataFrame] = None,
    ) -> StrategySignal:
        """Normalise un PairsSignal en StrategySignal."""
        atr = self._compute_atr(df) if df is not None else 0.0
        if not raw.valid:
            return StrategySignal(
                valid=False, strategy="pairs", direction="",
                entry=0, stop_loss=0, take_profit=0,
                confidence=0, confluence=[], setup_type="",
                reason=raw.reason, market_condition=condition, atr=atr,
            )
        return StrategySignal(
            valid=True,
            strategy="pairs",
            direction=raw.direction,
            entry=raw.entry,
            stop_loss=raw.stop_loss,
            take_profit=raw.take_profit,
            confidence=raw.confidence,
            confluence=raw.confluence,
            setup_type=raw.setup_type,
            reason=raw.reason,
            market_condition=condition,
            atr=atr,
        )

    # ──────────────────────────────────────────
    # CONFIGURATION
    # ──────────────────────────────────────────

    def set_strategy(self, name: str) -> bool:
        if name in self.VALID_STRATEGIES:
            self.active_strategy = name
            logger.info(f"[Engine] Stratégie changée : {name}")
            return True
        return False

    def set_mode(self, mode: str) -> bool:
        if mode in config.TRADING_MODES:
            self.active_mode = mode
            logger.info(f"[Engine] Mode changé : {mode}")
            return True
        return False

    def get_status(self) -> dict:
        return {
            "strategy": self.active_strategy,
            "mode":     self.active_mode,
        }
