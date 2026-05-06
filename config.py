"""
Configuration centrale du bot de trading.
Modifiez ce fichier selon votre configuration.
"""

import os
from dataclasses import dataclass, field
from typing import List, Dict

# ─────────────────────────────────────────────
# DISCORD
# ─────────────────────────────────────────────
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")
DISCORD_GUILD_ID  = int(os.getenv("DISCORD_GUILD_ID", "0"))

# Mise à jour automatique du tableau Discord à chaque trade (ouverture/fermeture).
# False = tableau désactivé ; utiliser /rapport pour afficher les résultats manuellement.
DISCORD_AUTO_TABLE = False

# Version du bot — détermine le canal cible dans chaque catégorie
# Valeurs typiques : "og", "v2", "v3"
# Le canal Discord doit s'appeler exactement comme cette valeur (ex: #og, #v2)
BOT_VERSION = os.getenv("BOT_VERSION", "v2")

# ─────────────────────────────────────────────
# BROKER API
# ─────────────────────────────────────────────
BROKER = os.getenv("BROKER", "mt5")  # "demo", "mt5", "binance", "oanda"

# MetaTrader 5
MT5_LOGIN    = int(os.getenv("MT5_LOGIN", "0"))
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER   = os.getenv("MT5_SERVER", "")

# Binance
BINANCE_API_KEY    = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET", "")

# OANDA
OANDA_API_KEY    = os.getenv("OANDA_API_KEY", "")
OANDA_ACCOUNT_ID = os.getenv("OANDA_ACCOUNT_ID", "")

# ─────────────────────────────────────────────
# GESTION DU RISQUE (valeurs par défaut)
# ─────────────────────────────────────────────
DEFAULT_RISK_PERCENT      = 0.1    # Risque par trade en % (fallback)
MAX_RISK_PERCENT          = 0.2    # Risque maximum autorisé (toutes classes)

# Lot fixe — désactive le sizing dynamique
FIXED_LOT_ENABLED = False   # True = ignorer le calcul dynamique, utiliser FIXED_LOT
FIXED_LOT         = 0.05    # Taille de lot fixe (modifiable via /lot)
MIN_RISK_REWARD           = 2.0    # RR minimum
MAX_CONSECUTIVE_LOSSES    = 3000      # Arrêt après N pertes consécutives
MAX_DAILY_TRADES          = 0      # 0 = pas de limite journalière
MAX_DAILY_DRAWDOWN_PCT    = 5.0      # Drawdown journalier max en %
MAX_TOTAL_DRAWDOWN_PCT    = 15.0    # Drawdown total max en %

# ─────────────────────────────────────────────
# RISQUE PAR CLASSE D'ACTIF
# ─────────────────────────────────────────────
ASSET_CLASS: Dict[str, str] = {
    # Forex majeures
    "EURUSD": "forex_major", "GBPUSD": "forex_major", "USDJPY": "forex_major",
    "USDCHF": "forex_major", "AUDUSD": "forex_major", "NZDUSD": "forex_major",
    "USDCAD": "forex_major",
    # Forex croisées
    "EURJPY": "forex_cross", "EURGBP": "forex_cross", "GBPJPY": "forex_cross",
    "EURCAD": "forex_cross", "AUDCAD": "forex_cross",
    "GBPAUD": "forex_cross", "GBPNZD": "forex_cross",
    "AUDJPY": "forex_cross", "NZDJPY": "forex_cross",
    "USDTRY": "forex_cross", "USDZAR": "forex_cross",
    # Matières premières
    "XAUUSD": "commodity",   "XAGUSD": "commodity",
    # Crypto
    "BTCUSD": "crypto",  "ETHUSD": "crypto",  "SOLUSD":   "crypto",
    "DOGEUSD":"crypto",  "DOTUSD": "crypto",  "ADAUSD":   "crypto",
    "AVAXUSD":"crypto",  "MATICUSD":"crypto",
    # Énergie
    "USOIL":  "energy",      "UKOIL":  "energy",
    # Indices (valeur du point élevée → risque réduit)
    "US30":   "index",       "US500":  "index",       "NAS100": "index",
}

RISK_BY_ASSET_CLASS: Dict[str, float] = {
    "forex_major": 1.5,   # Liquidité maximale, spread serré
    "forex_cross": 1.5,   # Légèrement moins liquide que les majeures
    "commodity":   1.5,   # Or/Argent : volatilité + SMC institutionnel
    "energy":      1.5,   # Pétrole : volatilité fondamentale forte
    "crypto":      2.0,   # Volatilité historique élevée, lot dynamique
    "index":       1.0,   # Valeur du point élevée → exposition moindre
}

# ─────────────────────────────────────────────
# LOT BOOSTER — Dynamisation conditionnelle (aggressive compounding)
# ─────────────────────────────────────────────
# Actif uniquement en régime trending, après validation Kelly + profit delta.
LOT_BOOST_ENABLED       = True
LOT_BOOST_MULTIPLIER    = 2.0    # Facteur max (2.0 = doubler le lot)
LOT_BOOST_PROFIT_DELTA  = 50.0   # Profit en $ requis avant d'activer (approche Ryan)
LOT_BOOST_KELLY_MIN_PCT = 0.04   # Kelly min pour autoriser le boost (4% = 4× DEFAULT_RISK)
LOT_BOOST_MAX_HISTORY   = 20     # Trades récents pour le calcul Kelly rolling
LOT_BOOST_MIN_HISTORY   = 10     # Trades min dans l'historique (évite loi des petits nombres)
LOT_BOOST_MAX_DD_PCT    = 3.0    # Drawdown journalier max (%) pour autoriser le boost
LOT_BOOST_REGIME_ONLY   = True   # Restreindre aux régimes trending uniquement
LOT_BOOST_CIRCUIT_BREAK = True   # Désactiver au premier trade boosté perdant

# ─────────────────────────────────────────────
# SIZING PAR STRATÉGIE
# ─────────────────────────────────────────────
# Livermore Scaling In (SMC, ICT, Supply/Demand, Price Action, ABCD)
# Divise le lot total en 3 tranches progressives
LIVERMORE_ENABLED      = True
LIVERMORE_TRANCHES     = 3
LIVERMORE_WEIGHTS      = [0.33, 0.33, 0.34]   # Doit sommer à 1.0
LIVERMORE_TRANCHE2_ATR = 0.5   # Prix doit avancer ≥ 0.5×ATR pour déclencher tranche 2
LIVERMORE_TRANCHE3_ATR = 1.0   # Prix doit avancer ≥ 1.0×ATR pour déclencher tranche 3

# Momentum (SMA/ROC) : SL calculé sur ATR × mult pour le sizing
# (le SL réel placé reste structurel, seule la distance pour le lot change)
MOMENTUM_ATR_SL_MULT = 2.0

# SL minimum par paire (× ATR) — plancher pour absorber le bruit de marché
# Skip automatiquement en ALPHA_MODE (géré séparément avec ALPHA_VOLATILE_SL_ATR_MULT=5.0)
PAIR_SL_MIN_ATR: dict = {
    "XAUUSD": 4.0,   # Or : 2×ATR minimum pour absorber les spikes
    "XAGUSD": 4.0,   # Argent : même traitement que l'or
}

# Mean Reversion (Bollinger) : fraction fixe du capital pour lisser les faux signaux
MEANREV_CAPITAL_FRACTION = 0.05    # 5% du capital max par trade

# Volatility/Options : capital max alloué à une position synthétique
VOL_MAX_CAPITAL_PCT = 1.0          # 1% du capital max

# Pairs Trading : utiliser le hedge ratio pour équilibrer les deux jambes
PAIRS_USE_HEDGE_RATIO = True

# ─────────────────────────────────────────────
# PAIRES FUSIONMARKETS DEMO
# Listes construites à partir de fusionmarkets_pairs.py.
# Seules les paires présentes dans ASSET_CONFIG sont incluses.
# Symboles énergie : FM utilise XTIUSD (WTI) et XBRUSD (Brent),
# mappés respectivement sur "USOIL" et "UKOIL" dans ASSET_CONFIG.
# ─────────────────────────────────────────────

FM_FOREX_MAJORS: list = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "NZDUSD", "USDCAD",
]

FM_FOREX_CROSSES: list = [
    "EURJPY", "EURGBP", "EURCAD",
    "GBPJPY", "GBPAUD", "GBPNZD",
    "AUDJPY", "AUDCAD",
    "NZDJPY",
    "USDZAR",
]

FM_METALS: list = [
    "XAUUSD", "XAGUSD",
]

FM_ENERGY: list = [
    "USOIL",   # XTIUSD (WTI) sur FusionMarkets
    "UKOIL",   # XBRUSD (Brent) sur FusionMarkets
]

FM_INDICES: list = [
    "US30", "US500", "NAS100",
]

FM_CRYPTO: list = [
    "BTCUSD", "ETHUSD", "SOLUSD",
    # Exclues : spreads > 0.4% sur FusionMarkets, incompatibles avec QUANT_MODE
    # "DOGEUSD", "ADAUSD", "AVAXUSD", "DOTUSD", "MATICUSD",
]

FM_CUSTOM_PAIRS: list = [
    "XAUUSD",
    # "GBPUSD", "NZDUSD",
    # "GBPJPY",
    # "BTCUSD"
]

# Sélection recommandée pour compte FusionMarkets demo :
# spreads faibles, forte liquidité, couverture multi-session.
FM_ACTIVE_DEMO: list = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD",   # Forex majeures
    "GBPJPY", "EURJPY", "GBPAUD", "GBPNZD",             # Croisées volatiles
    "XAUUSD",                                            # Or
    "NAS100", "US500",                                   # Indices US
    "BTCUSD", "ETHUSD", "SOLUSD",                       # Crypto
]

# Toutes les paires FusionMarkets supportées par le bot (hors exotiques à spread élevé)
FM_ALL_PAIRS: list = (
    FM_FOREX_MAJORS + FM_FOREX_CROSSES + FM_METALS +
    FM_ENERGY + FM_INDICES + FM_CRYPTO
)

# ─────────────────────────────────────────────
# PAIRES ET ACTIFS
# ─────────────────────────────────────────────
DEFAULT_PAIRS = [
    # Matières premières
    "XAUUSD", "XAGUSD",
    # Forex majeures
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "NZDUSD", "USDCAD",
    # Forex croisées
    "EURJPY", "EURGBP", "GBPJPY", "EURCAD", "AUDCAD", "USDTRY", "USDZAR",
    # Crypto
    "BTCUSD", "ETHUSD",
    # Matières premières énergie
    "USOIL", "UKOIL",
    # Indices
    "US30", "US500", "NAS100",
]
ACTIVE_PAIR   = "XAUUSD"          # Paire principale (rétrocompat)
ACTIVE_PAIRS  = FM_CUSTOM_PAIRS
MAX_OPEN_PAIRS        = 0   # 0 = illimité
MAX_TRADES_PER_PAIR   = 0   # 0 = illimité

# Paramètres par actif
# pip_size      : valeur d'1 pip (unité de prix minimale significative)
# contract_size : unités par lot standard
# min_lot       : taille de lot minimale acceptée par le broker
ASSET_CONFIG: Dict[str, dict] = {
    # ── Matières premières ──────────────────────────────────
    "XAUUSD":  {"pip_size": 0.01,   "contract_size": 100,    "min_lot": 0.02},
    "XAGUSD":  {"pip_size": 0.001,  "contract_size": 5000,   "min_lot": 0.02},
    # ── Forex majeures ──────────────────────────────────────
    "EURUSD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "GBPUSD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "USDJPY":  {"pip_size": 0.01,   "contract_size": 100000, "min_lot": 0.1},
    "USDCHF":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "AUDUSD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "NZDUSD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.02},
    "USDCAD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    # ── Forex croisées ──────────────────────────────────────
    "EURJPY":  {"pip_size": 0.01,   "contract_size": 100000, "min_lot": 0.1},
    "EURGBP":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "GBPJPY":  {"pip_size": 0.01,   "contract_size": 100000, "min_lot": 0.02},
    "EURCAD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "AUDCAD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.02},
    "GBPAUD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.1},
    "GBPNZD":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.02},
    "AUDJPY":  {"pip_size": 0.01,   "contract_size": 100000, "min_lot": 0.02},
    "NZDJPY":  {"pip_size": 0.01,   "contract_size": 100000, "min_lot": 0.02},
    "USDTRY":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.02},
    "USDZAR":  {"pip_size": 0.0001, "contract_size": 100000, "min_lot": 0.02},
    # ── Crypto ──────────────────────────────────────────────
    "BTCUSD":  {"pip_size": 1.0,    "contract_size": 1,      "min_lot": 0.02},
    "ETHUSD":  {"pip_size": 0.01,   "contract_size": 1,      "min_lot": 0.02},
    "SOLUSD":  {"pip_size": 0.001,  "contract_size": 1,      "min_lot": 0.1},
    "DOGEUSD": {"pip_size": 0.00001,"contract_size": 1,      "min_lot": 1.0},
    "DOTUSD":  {"pip_size": 0.001,  "contract_size": 1,      "min_lot": 0.1},
    "ADAUSD":  {"pip_size": 0.0001, "contract_size": 1,      "min_lot": 1.0},
    "AVAXUSD": {"pip_size": 0.001,  "contract_size": 1,      "min_lot": 0.1},
    "MATICUSD":{"pip_size": 0.0001, "contract_size": 1,      "min_lot": 1.0},
    # ── Énergie ─────────────────────────────────────────────
    "USOIL":   {"pip_size": 0.01,   "contract_size": 1000,   "min_lot": 0.02},
    "UKOIL":   {"pip_size": 0.01,   "contract_size": 1000,   "min_lot": 0.02},
    # ── Indices ─────────────────────────────────────────────
    "US30":    {"pip_size": 1.0,    "contract_size": 1,      "min_lot": 0.02},
    "US500":   {"pip_size": 0.1,    "contract_size": 1,      "min_lot": 0.02},
    "NAS100":  {"pip_size": 0.1,    "contract_size": 1,      "min_lot": 0.02},
}

# ─────────────────────────────────────────────
# MODES DE TRADING
# ─────────────────────────────────────────────
TRADING_MODES = {
    "scalping":  {"timeframes": ["M1", "M5"],  "max_trades": 3000, "min_rr": 1.5},
    "intraday":  {"timeframes": ["M15", "H1"], "max_trades": 400, "min_rr": 2.0},
    "swing":     {"timeframes": ["H4", "D1"],  "max_trades": 200, "min_rr": 3.0},
}
ACTIVE_MODE = "scalping"

# ─────────────────────────────────────────────
# PRESET ACTIF
# Nom du preset appliqué via presets.apply_preset().
# Vide = aucun preset, paramètres manuels.
# Presets disponibles : scalping_quant | hft_sniper | stalking_mtf |
#                       swing_institutional | range_mean_reversion |
#                       crypto_flow | alpha_mode | trado_velocity
# ─────────────────────────────────────────────
ACTIVE_PRESET = ""   # Mis à jour automatiquement par apply_preset()

# ─────────────────────────────────────────────
# STRATÉGIES
# ─────────────────────────────────────────────
ACTIVE_STRATEGY  = "auto"  # "smc", "ict", "supplydemand", "priceaction",
                           # "momentum", "meanreversion", "pairs", "auto"

# Stratégies bloquées au runtime via /stratblock — aucun signal produit,
# ignorées y compris dans les fallback cascade/recycler.
# Désactivées suite à l'analyse du journal (33 890 trades) :
DISABLED_STRATEGIES: set = {
    "priceaction",   # -1 189 k$ PF=0.33
    "supplydemand",  # +1.2 k$   PF=17.91
    "trap",          # +755 $    PF=3.26
    "abcd",          # -11 k$    PF=0.65
    "hft",           # -637 $    PF=0.97
    "alwaysin",      # -415 $    PF=0.25
    "meanreversion", # -4 358 $  PF=0.81 (journal 10 502 trades)
    "nr7",           # -2 426 $  PF=0.91 (NR7_BEAR seul responsable : WR=41%)
}

STRATEGIES_ENABLED = [
    "smc",           # +1 164 k$ PF=3.22
    "ict",           # +101 k$   PF=4.14
    "mtfsmc",        # +34 k$    PF=17.57
    "momentum",      # +22 k$    PF=1.67
    "rsimomentum",   # -918 $    PF=0.45
    "volatility",    # -242 k$   PF=0.57
    "rocmomentum",   # -97 k$    PF=0.74
    "stalking",      # +545 $    PF=3.16
]

# Setup_types bloqués (PF 0.50–0.80 : pas assez fiables pour être inversés) :
BLOCKED_SETUP_TYPES: set = {
    "VOL_SPIKE_REVERSAL",   # -259 k$ PF=0.52
    "ROC_TOP_PERCENTILE",   # -136 k$ PF=0.54
    "FVG_RETEST",           # -60 k$  PF=0.68
    "TREND_CONTINUATION",   # -4.2 k$ PF=0.65
    "statarb",              # -1.5 k$ PF=0.80
}

# Setup_types inversés (PF < 0.4 → systématiquement dans la mauvaise direction :
# l'inversion exploite l'alpha négatif en positif)
INVERT_SETUP_TYPES_ENABLED: bool = True
INVERT_SETUP_TYPES: set = {
    "BEARISH_RETEST",       # -925 k$ PF=0.18
    "BULLISH_RETEST",       # -194 k$ PF=0.37
    "PATTERN_SUPPORT",      # -186 k$ PF=0.29
    "RSI_OVERBOUGHT_CROSS", # -1.2 k$ PF=0.06
    "SPIKE_BULL",           # -552 $  PF=0.01
    "ABCD_BULL",            # -8.7 k$ PF=0.40
}

# Inversion temporelle : sur ces créneaux, le signal est retourné (BUY→SELL, swap SL/TP)
# plutôt que bloqué — le bot trade la direction opposée à celle que les stratégies
# produiraient normalement, ce qui était historiquement rentable en contrarian.
TEMPORAL_INVERT_ENABLED: bool = True

# Heures UTC à inverser — vidé : temporal_hour inversions = -9 522 $ (PF=0.67) dans le journal.
# Les heures catastrophiques (01h, 20h) sont désormais dans BLOCKED_HOURS_UTC.
INVERT_HOURS_UTC: set = {}

# Jours de la semaine à inverser (0=lundi … 6=dimanche) :
INVERT_WEEKDAYS: set = {4}  # mardi=-351 k$ PF=0.46 | vendredi=-1 094 k$ PF=0.14

# ── Blocage total (pas d'inversion, pas de signal) ──
# Heures UTC bloquées : 01h (-16 179 $, PF=0.10) et 20h (-13 954 $, PF=0.00)
BLOCKED_HOURS_UTC: set = {1, 20}

# Jours bloqués : dimanche=6 (-13 908 $, PF=0.02)
BLOCKED_WEEKDAYS: set = {6}

# Durée maximale d'un trade (secondes) — au-delà de 5 min le PF chute à 0.18 :
MAX_TRADE_DURATION_SEC: int = 300

# ─────────────────────────────────────────────
# TIME-TP / TIME-SL — valeurs par défaut (initialisent les vars d'instance du bot)
# ─────────────────────────────────────────────
# Time-TP à 5 min : déplace le TP au prix courant.
#   → en profit  : verrouille le gain (le prochain tick ferme le trade)
#   → en perte   : force la clôture au prochain tick (loss cut)
TIMETP_ENABLED_DEFAULT: bool = False  # Désactivé : Time-TP déclenché = -8 419 $ (PF=0.42) dans le journal
TIMETP_SECONDS_DEFAULT: int  = 420              # 5 min — point de collapse PF journal
TIMETP_ACTION_DEFAULT:  str  = "reduce_to_price"
TIMETP_RETRACE_DEFAULT       = None             # pas de filtre retrace

# Time-SL à 10 min : backstop absolu — fermeture forcée quelle que soit la situation
TIMESL_ENABLED_DEFAULT: bool = True
TIMESL_SECONDS_DEFAULT: int  = 600              # 10 min
TIMESL_ACTION_DEFAULT:  str  = "close"
TIMESL_ADVANCE_DEFAULT       = None             # pas de filtre advance

# Anti-duplication : délai minimum (secondes) entre deux ordres sur la même paire/direction :
DEDUP_WINDOW_SEC: int = 30

# ─────────────────────────────────────────────
# INDICATEURS TECHNIQUES
# ─────────────────────────────────────────────
EMA_FAST   = 30
EMA_SLOW   = 150
RSI_PERIOD = 14
RSI_OB     = 70
RSI_OS     = 30
ATR_PERIOD = 14

# Seuils de classification de la structure de marché (market_analysis.analyze)
MARKET_STRUCTURE_VOLATILE_ATR_PCT = 0.8   # ATR% > seuil → structure "volatile"
MARKET_STRUCTURE_RANGING_EMA_PCT  = 0.1   # |EMA gap|% < seuil → structure "ranging"

# Seuils de volatilité pour la détection de régime (market_regime, règles techniques)
REGIME_RULES_VOL_HIGH = 0.012   # ATR% > seuil → haute volatilité
REGIME_RULES_VOL_LOW  = 0.004   # ATR% < seuil → basse volatilité

# ─────────────────────────────────────────────
# PARAMÈTRES STRATÉGIES QUANTITATIVES
# ─────────────────────────────────────────────
# Momentum / Trend Following (SMA Crossover)
MOMENTUM_SHORT_WINDOW = EMA_FAST    # Fenêtre SMA courte
MOMENTUM_LONG_WINDOW  = EMA_SLOW    # Fenêtre SMA longue

# Mean Reversion (Bollinger Bands)
BOLLINGER_WINDOW = 20               # Période Bollinger
BOLLINGER_STD    = 2.0              # Nombre d'écarts-types

# Pairs Trading (Statistical Arbitrage)
PAIRS_Z_ENTRY = 2.0                 # Z-Score d'entrée (valeur absolue)
PAIRS_Z_EXIT  = 0.5                 # Z-Score de sortie (retour à la moyenne)
PAIRS_WINDOW  = 60                  # Fenêtre de calcul du Z-Score

# ─────────────────────────────────────────────
# OPTIONS & VOLATILITÉ
# ─────────────────────────────────────────────
RISK_FREE_RATE    = 0.05        # Taux sans risque (Black-Scholes)
VOL_OPTION_DAYS   = 10          # Horizon option synthétique (jours)
VOL_HV_WINDOW     = 20          # Fenêtre volatilité historique
TRAILING_STOP_ENABLED        = True  # Trailing stop actif
TRAILING_STOP_MIN_PROFIT_PCT = 0.3   # Activer trailing stop après +0.3% de gain
TRAILING_STOP_ATR_MULT       = 1.5   # Distance de trail = ATR × ce multiplicateur
MIDPOINT_SL_ENABLED          = True  # Déplace le SL au mi-chemin (entry→TP) quand le prix l'atteint
TRAILING_BREAKEVEN_RR        = 1.0   # Déplacer SL au breakeven quand profit ≥ 1×SL-distance
PRICE_LOCK_TRAIL_ENABLED     = True   # Ratchet universel : SL = current_price - buffer dès que la position est en profit
PRICE_LOCK_TRAIL_BUFFER_ATR  = 0.2   # Buffer de respiration = ATR × cette valeur (évite sortie sur spread/mèche)

# ─────────────────────────────────────────────
# DYNAMIC TP — Réduction progressive du TP basée sur le temps en perte
# ─────────────────────────────────────────────
# Si un trade passe N secondes consécutives en perte, son TP est réduit
# selon le tier correspondant à la profondeur de perte atteinte.
# Le timer se remet à zéro si le prix revient en profit.
# Les tiers s'escaladent seulement (jamais en arrière).
DYNAMIC_TP_ENABLED = False

# Durée minimale en perte (secondes) avant déclenchement, par timeframe
DYNAMIC_TP_SECONDS: dict = {
    "M1":  10,
    "M5":  30,
    "M15": 180,
    "M30": 240,
    "H1":  300,
    "H4":  600,
    "D1":  1800,
}

# Tiers : (profondeur_max, tp_factor)
#   depth  = (entry - prix) / sl_dist  pour BUY  [0 = à l'entrée, 1 = au SL]
#   tp_factor > 0  → new_tp = entry + tp_dist_original * tp_factor
#   tp_factor < 0  → new_tp = entry − sl_dist * |tp_factor|  (TP sous l'entrée = sortie mini-perte)
DYNAMIC_TP_TIERS: list = [
    (0.25, +0.60),   # Tier 1 : depth  0–25%  → TP = entry + 60% du TP original
    (0.50, +0.20),   # Tier 2 : depth 25–50%  → TP = entry + 20% du TP original
    (0.75, -0.10),   # Tier 3 : depth 50–75%  → TP = entry − 10% de sl_dist (mini-loss exit)
    (1.00, -0.20),   # Tier 4 : depth 75–100% → TP = entry − 20% de sl_dist (sortie rapide)
]

# RSI Momentum (anti look-ahead, divergences)
RSI_MOM_PERIOD     = 14
RSI_MOM_OVERSOLD   = 30.0
RSI_MOM_OVERBOUGHT = 70.0

# RSI 50 Gate (principe Strauss) : filtre bloquant
# BUY uniquement si RSI > 50 ; SELL uniquement si RSI < 50
RSI_50_GATE_ENABLED = False

# Filtre EMA directionnel pour RSI Momentum (confluence obligatoire)
# BUY filtré si close < EMA_FAST ; SELL filtré si close > EMA_FAST
RSI_EMA_FILTER_ENABLED = False

# ROC Momentum Quantitatif (Rate of Change + percentile)
ROC_SHORT       = 5                 # Fenêtre ROC court terme
ROC_MID         = 10                # Fenêtre ROC moyen terme
ROC_LONG        = 20                # Fenêtre ROC long terme
ROC_PCT_BUY     = 80.0              # Signal achat si score > 80e percentile
ROC_PCT_SELL    = 20.0              # Signal vente si score < 20e percentile
ROC_HIST_WINDOW = 100               # Fenêtre historique pour les percentiles

# Sentiment NLP
SENTIMENT_ENABLED        = False
SENTIMENT_BUY_THRESHOLD  = 0.05
SENTIMENT_SELL_THRESHOLD = -0.05

# ─────────────────────────────────────────────
# ALMA (Arnaud Legoux Moving Average)
# ─────────────────────────────────────────────
ALMA_OFFSET  = 0.85   # Biais vers le prix récent [0=début, 1=fin fenêtre]
ALMA_SIGMA   = 6.0    # Largeur gaussienne — plus grand = plus lisse
USE_ALMA     = False  # True → ALMA, False → SMA classique dans MomentumStrategy

# ─────────────────────────────────────────────
# PATTERN ABCD (Harmonique)
# ─────────────────────────────────────────────
ABCD_SWING_LOOKBACK  = 10    # Demi-fenêtre de détection pivots (barres)
ABCD_BC_MIN          = 0.382 # Retracement BC minimum (Fib 38.2%)
ABCD_BC_MAX          = 0.786 # Retracement BC maximum (Fib 78.6%)
ABCD_ATR_TOLERANCE   = 1.5   # Distance max point D vs close (× ATR)

# ─────────────────────────────────────────────
# STRATÉGIE GAP + ATR
# ─────────────────────────────────────────────
GAP_MODE         = "fill"  # "fill" (comblement) ou "continuation"
GAP_MIN_ATR_MULT = 1.0     # Taille min du gap en multiples d'ATR
GAP_MAX_ATR_MULT = 5.0     # Gap extrême ignoré (outlier / week-end)
GAP_VOL_MULT     = 1.2     # Volume min en × de sa moyenne mobile

# ─────────────────────────────────────────────
# STRATÉGIE TRAP (Bull/Bear Trap — contre-tendance sur faux breakout)
# ─────────────────────────────────────────────
TRAP_LOOKBACK     = 20    # Fenêtre pour détecter les niveaux S/R (barres)
TRAP_MIN_ATR_MULT = 0.3   # Breakout minimum en × ATR (filtrer les micro-cassures)
TRAP_SL_ATR_MULT  = 0.5   # Buffer SL au-delà de l'extreme du piège (× ATR)

# ─────────────────────────────────────────────
# BROOKS PRICE ACTION (Signal Bar Filter + H2/L2 + Always-In Spike)
# ─────────────────────────────────────────────
# Signal Bar Filter (filtre universel — appliqué dans _normalize)
BROOKS_SIGNAL_BAR_ENABLED  = False
BROOKS_SIGNAL_BAR_MIN_BODY = 0.35   # Corps min de la barre T-1 (fraction du range)

# Entry Bar Fallback (Al Brooks — "attendre la bougie suivante")
# Si barre T-1 est un doji mais barre T est directionnelle, accepter à seuil réduit.
# Confidence pénalisée de BROOKS_ENTRY_BAR_CONF_PENALTY (ex: ×0.85).
BROOKS_ENTRY_BAR_FALLBACK    = False
BROOKS_ENTRY_BAR_MIN_BODY    = 0.35   # Seuil réduit (barre "acceptable" vs "idéale")
BROOKS_ENTRY_BAR_CONF_PENALTY = 0.85  # Multiplicateur confiance si seuil réduit accepté

# H2/L2 Strategy (deuxième signal de pullback)
HL2_EMA_PERIOD   = 20    # EMA de tendance (20 = standard Brooks M1/M5)
HL2_LOOKBACK     = 20    # Barres analysées pour détecter pullback + H1/H2
HL2_PB_MIN_BARS  = 2     # Pullback minimum en barres
HL2_PB_MAX_BARS  = 15    # Pullback maximum (au-delà = tendance peut-être finie)
HL2_SL_ATR_MULT  = 1.0   # Buffer SL au-delà du plus bas/haut du pullback

# ─────────────────────────────────────────────
# FILTRE PENTE EMA (EMA Slope Filter)
# Appliqué sur HL2 et AlwaysIn pour éviter les phases de range déguisées.
# Pente = variation % de l'EMA_FAST sur les N dernières barres.
# ─────────────────────────────────────────────
EMA_SLOPE_FILTER_ENABLED = False    # Activer le filtre pente sur HL2 / AlwaysIn
EMA_SLOPE_LOOKBACK       = 5       # Nombre de barres pour mesurer la pente
EMA_SLOPE_MIN_PCT        = 0.015   # Pente minimum |%| (0.015% sur 5 barres ≈ direction claire)

# Always-In Spike Mode (impulsion institutionnelle)
SPIKE_MA_PERIOD         = 20    # MA de référence (Always-In valide tant que price > MA)
SPIKE_MIN_BARS          = 2     # Barres de tendance consécutives min pour qualifier
SPIKE_MIN_BODY_PCT      = 0.60  # Corps minimum par barre de spike (fraction du range)
SPIKE_MAX_OVERLAP_PCT   = 0.30  # Chevauchement max entre barres successives (× ATR)
SPIKE_SL_ATR_MULT       = 1.0   # SL au-delà de l'extrême du spike (× ATR)

# ─────────────────────────────────────────────
# STRATÉGIE NR7 (Narrow Range 7 — compression de volatilité)
# ─────────────────────────────────────────────
NR7_PERIOD        = 7      # Barres comparées (7 = NR7, 4 = NR4)
NR7_EMA_PERIOD    = 50     # Filtre de tendance EMA
NR7_SL_ATR_MULT   = 0.3   # SL au-delà de l'extrême NR (× ATR)
NR7_MAX_RANGE_ATR = 0.8   # Range max de la barre NR (× ATR) — évite les NR7 en haute vol

# ─────────────────────────────────────────────
# STRATÉGIE VIRGIN POC (Market Profile — zones institutionnelles vierges)
# ─────────────────────────────────────────────
VPOC_SESSION_BARS     = 24    # Barres par session (24 H1 ≈ 1 journée)
VPOC_SESSIONS         = 10    # Sessions historiques à scanner
VPOC_PRICE_BINS       = 100   # Résolution du volume profile
VPOC_PROXIMITY_ATR    = 0.5   # Distance max prix ↔ VPOC pour déclencher (× ATR)
VPOC_MIN_DISTANCE_ATR = 0.05  # Distance min (évite d'être déjà sur le POC)
VPOC_SL_ATR_MULT      = 0.8   # SL au-delà du VPOC (× ATR)

# ─────────────────────────────────────────────
# MEASURED MOVE (TP par symétrie AB=CD)
# Couche d'amélioration du TP appliquée après tout signal valide.
# Remplace le TP de la stratégie si le MM est plus avantageux (RR supérieur).
# ─────────────────────────────────────────────
MEASURED_MOVE_ENABLED       = True    # Activer l'override TP par Measured Move
MEASURED_MOVE_FIB_BC_MIN    = 0.382   # Retracement BC minimum (Fib 38.2%)
MEASURED_MOVE_FIB_BC_MAX    = 0.786   # Retracement BC maximum (Fib 78.6%)
MEASURED_MOVE_FIB_EXT       = 1.0     # Extension : 1.0 (standard) ou 1.618 (Vague 3)
MEASURED_MOVE_PIVOT_LB      = 5       # Demi-fenêtre détection pivots (barres)
MEASURED_MOVE_PIVOT_PROM    = 0.5     # Prominence minimale (× ATR)
MEASURED_MOVE_RANGE_LB      = 30      # Lookback range breakout (barres)
MEASURED_MOVE_RANGE_ATR     = 3.0     # Hauteur max du range considéré (× ATR)
MEASURED_MOVE_GAP_ATR       = 0.5     # Taille min d'un Measuring Gap (× ATR)
MEASURED_MOVE_ROUND_NUMBERS = True    # Arrondi institutionnel XAUUSD / indices
MEASURED_MOVE_RR_MIN        = 1.5     # RR minimum pour retenir un TP Measured Move

# Stratégies exemptées (elles calculent déjà leur propre MM en interne)
MEASURED_MOVE_EXEMPT = {"abcd", "gap", "volatility", "pairs"}

# ─────────────────────────────────────────────
# STALKING ULTIME (Multi-Timeframe Sniper H1 → M1)
# Principe : H1 définit le biais institutionnel (triple filtre),
#            M1 fournit l'entrée chirurgicale via NR7 + Brooks Signal Bar.
#            SL micro M1 / TP structurel H1 → RR cible 1:5 à 1:10+.
# ─────────────────────────────────────────────
STALKING_HTF_TIMEFRAME   = "H1"    # Timeframe du filtre institutionnel
STALKING_HTF_BARS        = 250     # Barres HTF à charger (≥ EMA_INST + 10)
STALKING_EMA_FAST        = 30      # EMA rapide H1 (Golden Cross 30/150)
STALKING_EMA_SLOW        = 150     # EMA lente H1
STALKING_EMA_INST        = 200     # EMA institutionnelle H1 (ligne de démarcation)
STALKING_RSI_BULL_THR    = 55.0    # Seuil RSI H1 pour biais haussier
STALKING_RSI_BEAR_THR    = 45.0    # Seuil RSI H1 pour biais baissier
STALKING_MIN_HTF_LAYERS  = 3       # Couches minimum à valider (sur 5)
STALKING_NR_PERIOD       = 7       # Barres de compression NR (7 = NR7)
STALKING_SL_ATR_MULT     = 0.3     # Buffer SL au-delà de l'extrême NR (× ATR)
STALKING_MAX_RANGE_ATR   = 0.8     # Range NR max autorisé (× ATR) — filtre haute vol
STALKING_BROOKS_BODY     = 0.50    # Corps min Signal Bar (fraction du range)
STALKING_RR_MIN          = 3.0     # RR minimum (SL micro / TP macro H1)
STALKING_H1_SWING_LB     = 20      # Barres H1 lookback pour TP structurel
STALKING_KILL_ZONE_REQ   = True    # Exiger Kill Zone active (London/NY Open)

# ─────────────────────────────────────────────
# HFT MICRO-SCALPING
# Trois modes : "momentum_ignition" | "market_making" | "statarb"
#
# momentum_ignition : micro-impulsion institutionnelle (HA + RSI50 + volume)
# market_making     : capture spread en basse volatilité (simulé sur barres)
# statarb           : retour à la moyenne via Z-Score court terme
#
# Kill switches automatiques :
#   - Drawdown journalier > HFT_KILL_DAILY_DD_PCT → bot HFT suspendu
#   - N pertes consécutives > HFT_KILL_CONSEC_LOSSES → bot HFT suspendu
# ─────────────────────────────────────────────
HFT_ENABLED              = False              # Off par défaut (mode expérimental)
HFT_MODE                 = "momentum_ignition"  # Mode actif
HFT_LOOP_INTERVAL        = 2.0               # Scan toutes les N secondes (≥ 0.5)
HFT_MAX_SPREAD_PCT       = 0.0004            # Spread max autorisé (0.04%)
HFT_TARGET_SPREAD        = 0.0001            # Profit cible par transaction (0.01%)
HFT_HA_FILTER            = False            # Filtre Heikin-Ashi anti-bruit
HFT_RSI50_GATE           = False            # Gate RSI 50 directionnel
HFT_SLIPPAGE_FACTOR      = 0.5              # Fraction du spread = slippage estimé
HFT_KILL_DAILY_DD_PCT    = 1.0              # Kill switch DD journalier (%)
HFT_KILL_CONSEC_LOSSES   = 5               # Kill switch pertes consécutives
HFT_VOLUME_CONFIRM       = False            # Volume spike requis
HFT_VOLUME_MULT          = 1.3              # Multiplicateur volume minimum
HFT_RSI_PERIOD           = 8               # RSI ultra-court (scalping micro)
HFT_ATR_SL_MULT          = 0.2             # SL micro (0.2×ATR)
HFT_ATR_TP_MULT          = 0.3             # TP micro (0.3×ATR)
HFT_MIN_BODY_PCT         = 0.55            # Corps min barre d'entrée
HFT_HA_NO_SHADOW         = False           # Filtre pression pure : aucune mèche opposée sur la barre HA courante
HFT_HTF_BIAS_ENABLED     = True            # Aligner HFT sur le biais institutionnel H1 via TrendValidatorHTF

# ─────────────────────────────────────────────
# HFT DYNAMIQUE PAR SESSION (Trado Velocity)
# Quand True : HFT_MODE bascule automatiquement selon l'heure UTC.
# Priorité sur HFT_MODE statique. Ignoré si HFT_DYNAMIC_MODE_ENABLED = False.
# ─────────────────────────────────────────────
HFT_DYNAMIC_MODE_ENABLED: bool = True    # True = sélection du mode HFT par session UTC
HFT_SESSION_MODE_MAP: dict = {
    "asia":     "market_making",     # 00h-04h : range calme, capture spread pur
    "london":   "momentum_ignition", # 07h-10h : impulsion directionnelle London Open
    "lunch":    "statarb",           # 10h-13h : Dead Zone, Z-Score micro-bruit
    "ny":       "momentum_ignition", # 13h-16h : vélocité institutionnelle NY/London overlap
    "ny_close": "market_making",     # 18h-21h : retrait liquidité, spread calme
    "default":  "momentum_ignition", # hors fenêtres définies
}

# ─────────────────────────────────────────────
# KAMA — Kaufman Adaptive Moving Average (filtre bruit M1)
# Actif uniquement si MTF_KAMA_ENABLED = True.
# Le KAMA s'aplatit en range (ER faible) et s'incline sur impulsions directionnelles (ER élevé).
# Substitue la vélocité brute M1 dans HFT momentum_ignition.
# ─────────────────────────────────────────────
MTF_KAMA_ENABLED = False   # Lissage KAMA de la vélocité M1 avant le filtre directionnel
MTF_KAMA_PERIOD  = 10      # Fenêtre d'efficience KAMA (rendement / volatilité cumulée)

# ─────────────────────────────────────────────
# BACKTESTING
# ─────────────────────────────────────────────
BACKTEST_START       = "2024-01-01"
BACKTEST_END         = "2025-12-31"
BACKTEST_BARS        = 100000        # Barres historiques — M5 scalping (~5 semaines de marché)
BACKTEST_RISK_PCT    = 1.0          # % du capital risqué par trade
BACKTEST_SLIPPAGE    = 0.0003       # Slippage (0.03% ≈ 3 pips) — spreads plus larges en scalping M5
BACKTEST_COMMISSION  = 0.0001       # Commission (0.01% ≈ 1 pip)

# ─────────────────────────────────────────────
# NEWS FILTER
# ─────────────────────────────────────────────
NEWS_FILTER_ENABLED = False
NEWS_PAUSE_MINUTES  = 30      # Pause avant/après annonce
NEWS_API_KEY        = os.getenv("NEWS_API_KEY", "")  # ForexFactory ou Twelve Data

INITIAL_BALANCE = 3000.0

# ─────────────────────────────────────────────
# MODE QUANTITATIF (TP court fixe, SL structurel)
# ─────────────────────────────────────────────
# Quand True : le TP est recalculé pour donner exactement QUANT_TP_PCT
# du capital en profit. Le SL reste celui de la stratégie (ICT, SMC, etc.).
QUANT_MODE    = True
QUANT_TP_PCT  = 0.55   # % du capital → profit cible par trade
QUANT_SL_PCT  = 0.35   # % du capital → perte max autorisée par trade (cap SL)

# Intervalle de scan en mode quant (secondes) — indépendant du timeframe
QUANT_LOOP_INTERVAL   = 10
QUANT_MAX_SPREAD_PCT  = 0.0008  # Spread max autorisé (0.08% = ~8 pips EURUSD)
                                 # Au-delà : trade skipé (coût trop élevé pour 0.25% target)

# Seuils de spread par paire — surcharge QUANT_MAX_SPREAD_PCT pour les actifs
# dont la microstructure est naturellement plus large (crypto, exotiques).
# Laisser absent = utiliser QUANT_MAX_SPREAD_PCT global.
QUANT_MAX_SPREAD_PCT_PAIRS: dict = {
    "BTCUSD":  0.0030,   # 0.30% — BTC très liquide mais spread absolu élevé
    "ETHUSD":  0.0025,   # 0.25%
    "SOLUSD":  0.0025,   # 0.25%
    "DOGEUSD": 0.0060,   # 0.60%
    "ADAUSD":  0.0200,   # 2.00% — spread structurellement large sur FusionMarkets
    "AVAXUSD": 0.0080,   # 0.80%
    "DOTUSD":  0.0350,   # 3.50%
    "MATICUSD":0.0400,   # 4.00%
    "XAGUSD":  0.0020,   # 0.20% — argent plus volatile que l'or
    "USDZAR":  0.0015,   # 0.15% — exotique
}

# ─────────────────────────────────────────────
# OVERRIDES EN MODE QUANTITATIF
# Appliqués automatiquement si QUANT_MODE = True
# ─────────────────────────────────────────────
if QUANT_MODE:
    LIVERMORE_ENABLED         = False   # Position pleine à chaque signal, pas de scaling
    MAX_CONSECUTIVE_LOSSES    = 1000

    # Haute tolérance (positions brèves = variance normale)
    MAX_DAILY_DRAWDOWN_PCT    = 8.0      # Drawdown journalier élargi (quant)
    NEWS_PAUSE_MINUTES        = 5       # Pause réduite autour des annonces
    MIN_SIGNAL_CONFLUENCES    = 0       # Pas de filtre confluence en mode quant (volume prioritaire)
    # ACTIVE_PAIRS conserve la valeur définie ci-dessus (paires filtrées par backtest)

# ─────────────────────────────────────────────
# META-LABELING (Couche IA Corrective)
# ─────────────────────────────────────────────
METALABELING_ENABLED       = False    # Active le filtre PoP sur chaque signal
METALABELING_POP_THRESHOLD = 0.55     # Seuil : signal rejeté si PoP < ce seuil
METALABELING_MODEL_PATH    = "ml_metalabel_model.pkl"

# Rejection Recycler : inversion du signal quand PoP est très bas
REJECTION_RECYCLER_ENABLED = False   # Activer l'inversion sur rejet fort
REJECTION_RECYCLER_POP_MAX = 0.30    # PoP < cette valeur → inversion
REJECTION_RECYCLER_MIN_RR  = 1.5     # RR minimum exigé du signal inversé

# Zero Blank — Rejection Router
BROOKS_ALWAYSIN_FALLBACK  = False   # Brooks rejet doji → retry alwaysin
DEAD_ZONE_VIRGINPOC       = False   # Dead zone → forcer virginpoc
NEWS_VOLATILITY_FALLBACK  = False   # News blackout → switch volatility (risque : trade pendant annonce)

# ─────────────────────────────────────────────
# OPTIMISEUR DE PARAMÈTRES
# ─────────────────────────────────────────────
OPTIMIZER_DEFAULT_METHOD = "random"   # "grid" | "random" | "ga"
OPTIMIZER_DEFAULT_ITERS  = 50         # Itérations pour Random Search
OPTIMIZER_GA_POP_SIZE    = 20         # Taille population GA
OPTIMIZER_GA_GENERATIONS = 15         # Générations GA

# ─────────────────────────────────────────────
# WALK-FORWARD & AUTO-OPTIMISATION (Strauss)
# ─────────────────────────────────────────────
WFA_AUTO_APPLY       = True    # Injecter les meilleurs params après chaque cycle WFA
WFA_INTERVAL_HOURS   = 24      # Re-optimiser toutes les N heures (0 = désactivé)
WFA_N_SPLITS         = 5       # Nombre de fenêtres IS/OOS
WFA_TRAIN_PCT        = 0.70    # Part IS dans chaque fenêtre
WFA_STRATEGIES       = STRATEGIES_ENABLED  # Stratégies ciblées par l'auto-optimisation
WFA_BARS             = 500     # Barres historiques utilisées pour la WFA

# Walk-Forward auto-optimisation TP/SL (QUANT_MODE)
# Grille de valeurs testées pour QUANT_TP_PCT et QUANT_SL_PCT
WFA_SLTP_ENABLED   = False   # Active l'auto-opt périodique des seuils TP/SL
WFA_SLTP_INTERVAL_HOURS = 12 # Fréquence : toutes les N heures (0 = désactivé)
WFA_SLTP_BARS      = 1000    # Barres récentes utilisées pour la WFA SLTP
WFA_SLTP_TP_VALUES = [0.10, 0.15, 0.20, 0.25, 0.30]  # % capital cible TP
WFA_SLTP_SL_VALUES = [0.15, 0.20, 0.25, 0.35]         # % capital cap SL

# ─────────────────────────────────────────────
# CPO — Conditional Parameter Optimization (Strauss/Chan)
# GradientBoosting prédit le TP% optimal selon les conditions de marché.
# Remplace QUANT_TP_PCT fixe par une valeur adaptative par trade.
# ─────────────────────────────────────────────
CPO_ENABLED              = False          # Active le TP dynamique prédit par ML
CPO_MODEL_PATH           = "cpo_model.pkl"
CPO_MIN_SAMPLES          = 50            # Trades minimum pour entraîner le modèle
CPO_RETRAIN_HOURS        = 24            # Re-entraîner toutes les N heures
CPO_TP_MIN_PCT           = 0.05          # Floor TP prédit (sécurité)
CPO_TP_MAX_PCT           = 0.50          # Cap TP prédit (sécurité)
CPO_BB_WINDOW            = 20            # Fenêtre Bollinger Bands pour le z-score
CPO_BB_STD               = 2.0           # Écart-types Bollinger

# ─────────────────────────────────────────────
# SESSION ROUTER (Routage Dynamique par Session UTC)
# ─────────────────────────────────────────────
SESSION_ROUTER_ENABLED   = True    # Routage stratégie selon heure UTC + classe d'actif
NEXUS_ROUTER_ENABLED     = True    # Active la matrice Nexus (routing pair-spécifique par session)
                                   # False → comportement original TradoSessionRouter pré-Nexus

# ─────────────────────────────────────────────
# WILL-TELL (Larry Williams — Vélocité de Swing)
# ─────────────────────────────────────────────
WILL_TELL_ENABLED        = False   # Active le filtre Will-Tell dans l'auto-sélection
WILL_TELL_LOOKBACK       = 3       # Fenêtre de swing (barres) — standard Williams
WILL_TELL_THRESHOLD_ATR  = 2.5    # Seuil épuisement : swing > N × ATR → trap potentiel
WILL_TELL_WEIGHT         = 0.15   # Poids dans score composite (sentiment futur)

# ─────────────────────────────────────────────
# INVERSION DE SIGNAL (Contrarian mode)
# ─────────────────────────────────────────────
# SIGNAL_INVERT       : inverse TOUS les signaux, toutes paires confondues.
# SIGNAL_INVERT_PAIRS : inverse uniquement les paires listées (ex: {"XAUUSD","EURUSD"}).
# Les deux sont cumulables : une paire est inversée si SIGNAL_INVERT=True OU si elle
# figure dans SIGNAL_INVERT_PAIRS.
SIGNAL_INVERT        = False
INVERT_PAIRS_ENABLED: bool = True  # master switch pour SIGNAL_INVERT_PAIRS
SIGNAL_INVERT_PAIRS: set = {
    "NZDUSD",   # PF=0.36, -6 967$, 45 trades
    "NZDJPY",   # PF=0.47, -4 944$, 72 trades
    "SOLUSD",   # PF=0.49, -300$, 40 trades
    "XAGUSD",
}

# ─────────────────────────────────────────────
# PLANIFICATION AUTOMATIQUE (Schedule)
# ─────────────────────────────────────────────
# Plages horaires UTC autorisées — alignées sur les Kill Zones ICT.
# Format : liste de tuples (heure_debut, heure_fin), entiers 0-23.
# Plage franchissant minuit : ex. (22, 6) = 22h → 06h UTC.
SCHEDULE_DEFAULT_PERIODS: list = [
    (7,  10),   # London Open Kill Zone  (London/Asie overlap)
    (13, 16),   # NY Open / London-NY Overlap (liquidité maximale, 70-80% range/jour)
]

# Schedule par paire — surcharge SCHEDULE_DEFAULT_PERIODS pour chaque actif.
# Clés = noms de paires tels que dans ASSET_CONFIG.
# Les paires absentes utilisent SCHEDULE_DEFAULT_PERIODS.
PAIR_SCHEDULE_ENABLED: bool = False  # Peut être désactivé via /timing off
PAIR_SCHEDULE: dict = {
    # ── Matières premières ──────────────────────────────────────────────────
    # XAUUSD : London 07-12h (mort 10-13h bloqué par dead zone) + NY 13-17h
    "XAUUSD": [(7, 12), (13, 17)],
    "XAGUSD": [(7, 10), (13, 16)],
    # ── Forex majeures ──────────────────────────────────────────────────────
    "EURUSD": [(7, 10), (13, 16)],
    "GBPUSD": [(7, 10), (13, 16)],
    "USDCHF": [(7, 10), (13, 16)],
    "USDJPY": [(0, 3),  (7, 10), (13, 16)],   # Tokyo + London + NY
    "USDCAD": [(13, 16)],                      # Corrélé pétrole — NY uniquement
    "AUDUSD": [(0, 3),  (7, 10)],              # AUD — Sydney/Tokyo + London open
    "NZDUSD": [(0, 3),  (7, 10)],
    # ── Forex croisées JPY ──────────────────────────────────────────────────
    "EURJPY": [(0, 3),  (7, 10), (13, 16)],
    "GBPJPY": [(8, 10), (13, 17)],             # 2h London peak + NY plein
    "AUDJPY": [(0, 3),  (7, 10)],              # Tokyo primaire + London open
    "NZDJPY": [(0, 3),  (7, 10)],
    # ── Forex croisées GBP ──────────────────────────────────────────────────
    "GBPAUD": [(7, 12), (13, 17)],             # London + NY (dead zone filtre 10-13)
    "GBPNZD": [(7, 12), (13, 17)],
    # ── Forex émergents ─────────────────────────────────────────────────────
    "USDTRY": [(7, 10), (13, 17)],             # Istanbul/Europe + NY
    "USDZAR": [(7,  9), (12, 17)],             # Londres open + post-déjeuner EU/NY
    # ── Crypto — 24/7 (dead zone exempt, filtré par Kill Zones) ────────────
    "BTCUSD":  [(0, 24)],
    "ETHUSD":  [(0, 24)],
    "SOLUSD":  [(0, 24)],
    "DOGEUSD": [(0, 24)],
    "DOTUSD":  [(0, 24)],
    "ADAUSD":  [(0, 24)],
    "AVAXUSD": [(0, 24)],
    "MATICUSD":[(0, 24)],
    # ── Indices US — session NY complète ────────────────────────────────────
    "US30":   [(13, 22)],
    "NAS100": [(13, 22)],
    "US500":  [(13, 22)],
}

# ─────────────────────────────────────────────
# PROTECTION WEEK-END (vendredi soir → dimanche soir)
# ─────────────────────────────────────────────
FRIDAY_CLOSE_ENABLED  = False  # Arrêt automatique le vendredi avant clôture forex
FRIDAY_CLOSE_UTC      = 20     # Heure UTC d'arrêt le vendredi (marché forex ferme ~22h)
SUNDAY_RESUME_UTC     = 22     # Reprise le dimanche après cette heure (gap passé)

# ─────────────────────────────────────────────
# DEAD ZONE (nadir de liquidité intraday)
# ─────────────────────────────────────────────
# Mi-journée : volume faible, price action "sale", signaux non fiables.
# Appliqué comme gate dans timing_filter (en complément des Kill Zones).
DEAD_ZONE_ENABLED     = False
DEAD_ZONE_HOURS_UTC: list = [(10, 13)]  # Nadir London/NY : 10h-13h UTC

# ─────────────────────────────────────────────
# PRICE ACTION — MULTI-TIMEFRAME (H1/H4 → M5)
# ─────────────────────────────────────────────
# Charge les données HTF pour identifier les niveaux institutionnels S/R
# avant de descendre sur le LTF pour l'entrée.
PA_HTF_ENABLED   = False  # True = filtre S/R HTF actif sur la stratégie priceaction
PA_HTF_TIMEFRAME = "H1"   # TF haut pour les niveaux : "H1" (intraday) ou "H4" (swing)
PA_HTF_BARS      = 300    # Nombre de barres HTF à charger
PA_HTF_PROXIMITY = 0.003  # Tolérance de proximité : signal valide si < 0.3% du niveau HTF

# ─────────────────────────────────────────────
# TIMING FILTER (Strauss Green Book §7)
# Kill Zones ICT, RSI 50% gate, biais intraday, MTF
# ─────────────────────────────────────────────
TIMING_KILL_ZONE_ENABLED  = False    # Autoriser uniquement dans les Kill Zones ICT
TIMING_RSI50_GATE         = False   # Exiger un croisement RSI > 50 (buy) / < 50 (sell)
TIMING_MIN_BIAS           = 0.0     # Biais intraday minimum requis (0.0 = pas de filtre)
TIMING_RESIDUAL_WINDOW_MIN = 20     # Minutes de tolérance post/pre Kill Zone pour paires agnostiques

# Saisonnalité (Gold Seasonality — Strauss / Larry Williams)
SEASONAL_ENABLED          = False   # Active le filtre saisonnier
SEASONAL_HARD_BLOCK       = False   # True = rejet dur si score < seuil (vs. modifier seul)
SEASONAL_HARD_BLOCK_THR   = -0.30   # Seuil du hard block (ex: septembre sur XAUUSD)
SEASONAL_MONTHLY_W        = 0.55    # Poids biais mensuel
SEASONAL_DOW_W            = 0.25    # Poids jour de la semaine
SEASONAL_TDM_W            = 0.20    # Poids TDM (Trading Day of Month)
SEASONAL_DECOMPOSE_ENABLED= False   # Décomposition statsmodels (nécessite 500+ barres)
SEASONAL_DECOMPOSE_PERIOD = 252     # Période pour seasonal_decompose (barres/an)
MTF_CONFIRMATION_ENABLED  = False   # Confirmation multi-timeframe (LTF aligné avec HTF)
MTF_LTF_BARS              = 100     # Barres LTF à charger pour la confirmation MTF

# Pullback EMA50 (Strauss) : entrée optimale en continuation
# Filtrer si abs(close - EMA50) / EMA50 > seuil
EMA50_PULLBACK_ENABLED    = False   # True = activer pour stratégies de continuation
EMA50_PULLBACK_PCT        = 0.002   # 0.2% de proximité maximale à l'EMA50
EMA50_PULLBACK_PERIOD     = 50      # Période de la MA de référence

# Candle Confirmation Gate (anti faux-départ)
# Valide que N bougies consécutives confirment la direction avant entrée
CANDLE_CONFIRM_ENABLED    = False   # True = attendre N bougies de confirmation
CANDLE_CONFIRM_BARS       = 1       # Nombre de bougies de confirmation (1-3)

# Timeframe LTF par TF actif (confirmation descendante)
MTF_LTF_MAP = {
    "H4":  "H1",
    "H1":  "M15",
    "M15": "M5",
    "M5":  "M1",
    "M1":  "M1",   # Pas de TF inférieur — MTF désactivé automatiquement
}

# ─────────────────────────────────────────────
# ANTI-SURTRADING
# ─────────────────────────────────────────────
VOLUME_SPIKE_FILTER_ENABLED = False   # Volume spike requis pour valider un signal
VOLUME_SPIKE_MIN_MULT       = 1.5     # volume courant >= N × vol_avg_20
VOLUME_SPIKE_AVG_PERIOD     = 20      # Période de la moyenne glissante du volume

MIN_SIGNAL_CONFLUENCES      = 2       # Rejeter si len(confluences) < N
                                      # Désactivé automatiquement en QUANT_MODE

VWAP_FILTER_ENABLED         = False   # buy ssi close > VWAP, sell ssi close < VWAP

# ─────────────────────────────────────────────
# REJECTION → TRAP (Failed Move Brooks)
# ─────────────────────────────────────────────
# Quand une stratégie primaire échoue, tente TrapStrategy pour exploiter
# le mouvement échoué (liquidation des traders piégés dans la direction inverse).
REJECTION_TRAP_ENABLED      = True    # Activer la tentative trap après rejet
REJECTION_TRAP_MIN_CONF     = 0.60   # Confiance minimale requise pour le signal trap

# ─────────────────────────────────────────────
# CASCADE FALLBACK (boucle fermée — mode auto)
# ─────────────────────────────────────────────
# Cascade à 4 chaînes selon l'état du marché :
#   Tendance forte  : ict → smc → alwaysin → momentum
#   Tendance faible : smc → rocmomentum → abcd → priceaction
#   Range / Calme   : virginpoc → rsimomentum → meanreversion → priceaction
#   Volatilité/Trap : volatility → trap → nr7 → meanreversion
CASCADE_FALLBACK_ENABLED    = True   # Activer la cascade multi-niveaux
CASCADE_FALLBACK_MAX_DEPTH  = 4      # Nombre maximum d'étapes dans la chaîne
CASCADE_LOG_REJECTIONS      = True   # Logger chaque étape rejetée (debug)

# ─────────────────────────────────────────────
# PERPETUAL RECYCLER (Failed Move Recycler)
# Couche post-cascade qui transforme les rejets en contre-pieds ciblés.
# Classifie la cause du rejet (Brooks / BOS-CHOCH / SR / Panic / Session)
# et route vers la stratégie de recyclage optimale, avec SIGNAL_INVERT
# sur les invalidations de structure (Specialist's Trap).
# ─────────────────────────────────────────────
PERPETUAL_RECYCLER_ENABLED  = True   # Active le recyclage intelligent des rejets
RECYCLER_LOG                = True   # Logger les décisions du recycler (debug)

KAMA_PERIOD                 = 10      # Période efficiency ratio (KAMA)
KAMA_FAST_SC                = 2       # Barres EMA rapide (KAMA)
KAMA_SLOW_SC                = 30      # Barres EMA lente (KAMA)

ICT_SWEEP_LOOKBACK          = 10      # Barres à remonter pour chercher un sweep préalable
ICT_OTE_REQUIRES_SWEEP      = True    # False = comportement ICT legacy (sans condition sweep)

# SMC — Smart Money Concepts (paramètres Omega / institutionnel)
SMC_OB_FRESH_ONLY           = False   # True → ignore les Order Blocks déjà testés (liquidité épuisée)
SMC_BOS_VOL_MULT            = 0.0     # > 0 → volume spike minimum requis pour valider un BOS/CHOCH (ex: 2.0 = 2×)
SMC_HTF_BIAS_ENABLED        = False   # True → charge + injecte le biais HTF (H4) dans SMC via TrendValidatorHTF
SMC_SL_TYPE                 = "structural"  # "structural" | "liquidity" → SL positionné derrière EQH/EQL
EQH_EQL_LOOKBACK            = 30      # Barres pour identifier Equal Highs (EQH) / Equal Lows (EQL)
EQH_EQL_TOLERANCE_PCT       = 0.0002  # Tolérance prix pour deux niveaux "égaux" (0.02%)

# ── Z-Score StatArb (Micro-Burst Engine)
STATARB_ZSCORE_ENABLED      = False   # Active le filtre Z-Score sur fenêtre glissante M1
STATARB_ZSCORE_WINDOW       = 20      # Fenêtre de barres pour le calcul du Z-Score
STATARB_ZSCORE_THRESHOLD    = 1.8     # |Z| > seuil → anomalie statistique exploitable (retour à la moyenne)

# ─────────────────────────────────────────────
# AL BROOKS PRICE ACTION (méthode institutionnelle)
# Filtres activés uniquement quand ACTIVE_STRATEGY == "priceaction".
# ─────────────────────────────────────────────
# Always-In : bloquer les trades contre le flux institutionnel dominant
# (EMA21/EMA50 alignment + ratio bull/bear 10 dernières barres)
BROOKS_ALWAYS_IN_FILTER  = False

# H2/L2 counting : n'entrer qu'à la 2e tentative de reprise dans le pullback
# (correction ABC — setup Brooks le plus fiable)
BROOKS_H2L2_ENABLED      = False
BROOKS_H2L2_WINDOW       = 15      # Fenêtre de barres pour le comptage

# Signal bar : la bougie avant l'entrée doit être une trend bar (corps >= 50%)
BROOKS_SIGNAL_BAR_FILTER = False

# Spike detection : chercher une impulsion institutionnelle précédant l'entrée
# Un spike = BROOKS_SPIKE_MIN_BARS barres consécutives fortes sans mèche
BROOKS_SPIKE_FILTER      = False
BROOKS_SPIKE_MIN_BARS    = 2

# Micro-gap : breakout accepté seulement si gap entre barres (force institutionnelle)
BROOKS_MICRO_GAP_FILTER  = False

# Measured Move TP : TP = entrée + amplitude du spike (Leg 1 = Leg 2)
# Remplace le TP structurel ATR × RR quand un spike est détecté
BROOKS_MEASURED_MOVE_TP  = False   # Activer après validation sur backtest

# NR7 (Narrowest Range 7, Toby Crabel) : la bougie actuelle a le plus petit range
# des 7 dernières → compression extrême précédant une explosion directionnelle
BROOKS_NR7_ENABLED       = False
BROOKS_NR7_LOOKBACK      = 7       # Nombre de barres pour le calcul NR7

# Breakout Mode : détection des compressions ii/iii/ioi d'Al Brooks
# → ordres stop aux deux extrêmes, direction via Always-In
BROOKS_BREAKOUT_MODE_ENABLED = False

# Trapped Traders : détecte les fausses cassures et entre en sens inverse
# → la liquidation forcée des positions piégées génère un flux rapide
BROOKS_TRAPPED_TRADERS_ENABLED = False

# ─────────────────────────────────────────────
# DÉTECTION DU RÉGIME DE MARCHÉ
# Théorie de Dow (5 phases) + régimes de volatilité Ernest Chan.
# Adapte la stratégie, le TP/SL et la taille de position au contexte dominant.
# ─────────────────────────────────────────────
REGIME_DETECTION_ENABLED = False     # True = détection active à chaque barre
REGIME_METHOD            = "rules"     # "gmm" | "hmm" | "rules"
REGIME_GMM_COMPONENTS    = 5         # Clusters GMM (1 par régime Dow)
REGIME_GMM_LOOKBACK      = 200       # Barres historiques pour calibrer le GMM
REGIME_CONFIDENCE_MIN    = 0.45      # Confiance minimale pour appliquer les overrides
REGIME_AUTO_STRATEGY     = False     # True = changer la stratégie active selon régime
REGIME_CIRCUIT_BREAKER   = True      # True = bloquer les trades en régime "panic"

# ─────────────────────────────────────────────
# PANIC DETECTION
# ─────────────────────────────────────────────
PANIC_MODE                  = "contrarian"        # "circuit_breaker" | "contrarian" | "off"
PANIC_RSI_THRESHOLD         = 22      # RSI(14) < seuil → critère panique
PANIC_VOL_MULT              = 2.5     # volume > N × avg → critère panique
PANIC_SENTIMENT_THRESHOLD   = -0.8    # score sentiment < seuil → critère panique
PANIC_MIN_CRITERIA          = 2       # nb minimum de critères (sur 3) pour déclencher
PANIC_CONTRARIAN_BARS       = 20      # durée de l'inversion signal en mode contrarian

# ─────────────────────────────────────────────
# LOGS
# ─────────────────────────────────────────────
LOG_FILE   = "trades_journal.csv"
LOG_LEVEL  = "INFO"
STATS_FILE = "performance_stats.json"

# ─────────────────────────────────────────────
# MODE ALPHA — Micro-scalping USD-ciblé < 20 s
# ─────────────────────────────────────────────
# Quand True, chaque trade vise un profit absolu en USD (ALPHA_TARGET_USD).
# Le SL est dynamisé agressivement et tout trade expirant ALPHA_MAX_DURATION_SEC
# secondes est fermé de force (avec ou sans profit).
ALPHA_MODE                  = False    # Activer le mode ALPHA (preset ou /alpha on)

# Profit cible absolu par trade (USD).  5$ conservateur, 10$ agressif.
ALPHA_TARGET_USD            = 7.5

# Durée de vie maximale d'un trade (secondes).  Au-delà → fermeture forcée.
ALPHA_MAX_DURATION_SEC      = 20

# Trailing SL en mode ALPHA : distance = ATR × ce multiplicateur (très serré).
ALPHA_TRAILING_ATR_MULT     = 0.1

# Seuil de passage au breakeven : dès que profit ≥ ATR × ce mult → SL = entry.
# Large par défaut : le BE ne s'active qu'une fois le trade bien en profit (ATR × 0.8).
ALPHA_BREAKEVEN_ATR_MULT    = 0.8

# Nombre maximum de trades ALPHA ouverts simultanément (toutes paires confondues).
ALPHA_MAX_CONCURRENT        = 3

# Drawdown journalier maximum en mode ALPHA (protection capital stricte).
ALPHA_MAX_DAILY_DD_PCT      = 2.0

# Nombre de pertes consécutives avant suspension du mode ALPHA.
ALPHA_MAX_CONSEC_LOSSES     = 4

# Spread maximum autorisé en mode ALPHA (plus serré qu'en QUANT).
ALPHA_MAX_SPREAD_PCT        = 0.0004  # 0.04%

# Intervalle de boucle de monitoring en mode ALPHA (secondes).
ALPHA_LOOP_INTERVAL         = 1

# Paires volatiles ALPHA : SL encore plus large pour les actifs à forte amplitude.
ALPHA_VOLATILE_PAIRS: set = {"XAUUSD", "XAGUSD", "GBPNZD", "BTCUSD"}

# SL pour paires standard en ALPHA : distance = ATR × ce multiplicateur.
# Le SL est une protection crash — l'exit normal est le trailing ou l'expiration.
# 3.0 × ATR M1 = ~1.5–4.5 pips sur Forex, ~1.5–3$ sur XAUUSD → large mais pas excessif.
ALPHA_SL_ATR_MULT: float = 3.0

# SL pour paires volatiles (XAUUSD, XAGUSD, GBPNZD, BTCUSD) : encore plus large
# pour ne pas être stoppé par la respiration normale du marché sur des actifs à haute ATR.
ALPHA_VOLATILE_SL_ATR_MULT: float = 5.0

# Seuil de breakeven : le BE ne s'active qu'après ATR × ce mult de profit flottant.
# Plus grand = on laisse le trade vivre sans se bloquer à break-even trop tôt.
ALPHA_VOLATILE_BE_ATR_MULT: float = 1.5

# Trail progressif — 3 phases selon le % de la durée de vie écoulée.
# Phase 1 (début) : trail lâche → le trade respire, on laisse la directionnalité s'établir.
# Phase 2 (milieu) : trail intermédiaire → on commence à sécuriser.
# Phase 3 (fin)   : trail très serré → verrouillage max avant la fermeture forcée.
ALPHA_TRAIL_PHASE_1_PCT: float = 0.40   # 0–40 % du lifetime → phase "respiration"
ALPHA_TRAIL_PHASE_2_PCT: float = 0.75   # 40–75 % → phase "serrage"
ALPHA_TRAIL_EARLY_MULT:  float = 0.80   # ATR × 0.80 en phase 1 (trade peut bouger)
ALPHA_TRAIL_MID_MULT:    float = 0.35   # ATR × 0.35 en phase 2
ALPHA_TRAIL_LATE_MULT:   float = 0.12   # ATR × 0.12 en phase 3 (verrouillage)

# ─────────────────────────────────────────────
# CRYPTO-FLOW — Overrides par actif (preset "crypto_flow")
# ─────────────────────────────────────────────
# Nombre minimum de couches TrendValidatorHTF H1 (sur 5) pour verrouiller
# le biais directionnel. Ignoré si ACTIVE_PRESET != "crypto_flow".
CRYPTO_FLOW_HTF_MIN_LAYERS: int = 3

# Multiplicateur de confiance appliqué sur DOGEUSD quand le signal
# de sentiment (VADER/TextBlob) est aligné avec la direction du trade.
CRYPTO_FLOW_DOGE_SENTIMENT_MULT: float = 1.5

# ATR% maximum pour activer le mode market_making HFT sur ADA/DOT/MATIC.
# Si ATR% > seuil → la paire est routée vers meanreversion (volatilité trop haute).
CRYPTO_FLOW_MM_ATR_MAX: float = 0.55

# Routing primaire par actif pour le preset crypto_flow.
# Format : pair → (primary_strategy, fallback_strategy)
CRYPTO_FLOW_PAIR_STRATEGY: dict = {
    "BTCUSD":  ("smc",          "rocmomentum"),   # OB + FVG + Measured Move
    "ETHUSD":  ("smc",          "rocmomentum"),   # OB + FVG + Measured Move
    "SOLUSD":  ("rocmomentum",  "alwaysin"),       # Vélocité percentile + momentum_ignition
    "AVAXUSD": ("rocmomentum",  "alwaysin"),       # Vélocité percentile + momentum_ignition
    "DOGEUSD": ("rocmomentum",  "rsimomentum"),    # Sentiment-driven
    "ADAUSD":  ("hft",          "meanreversion"),  # Market Making HFT (accumulation)
    "DOTUSD":  ("hft",          "meanreversion"),  # Market Making HFT (accumulation)
    "MATICUSD":("hft",          "meanreversion"),  # Market Making HFT (accumulation)
}

# ─────────────────────────────────────────────
# MTF-SMC — Multi-Timeframe SMC (Analyse Top-Down)
# ─────────────────────────────────────────────

# Activation
MTF_SMC_ENABLED     = False   # True = stratégie mtfsmc disponible (activer via /mtfsmc on)

# Couches de confirmation (ordre décroissant : TF le plus haut en premier)
# Chaque TF doit confirmer le biais du TF supérieur pour produire un signal
MTF_SMC_LAYERS: list  = ["H4", "H1"]   # Confirmation : H4 (macro) → H1 (tendance)

# Timeframes d'exécution (cascade : on s'arrête au premier signal)
MTF_SMC_EXEC_TFS: list = ["M30", "M15", "M5", "M1"]

# Barres à charger par TF (adapté à la durée de chaque session)
MTF_SMC_BARS: dict = {
    "H4":  300,    # ~50 jours de data H4 → structure macro
    "H1":  250,    # ~10 jours H1 → tendance intraday
    "M30": 200,    # ~4 jours M30 → exploitation intraday
    "M15": 200,
    "M5":  200,
    "M1":  200,
}

# Gestion SL dynamique
# True  = SL structurel (derrière swing H1 ou H4) pour les trades alignés tendance
# False = SL ATR standard pour tous les trades
MTF_SMC_NO_SL_TREND = True

# Cap de sécurité : le SL structurel ne peut pas dépasser N× l'ATR du TF d'exécution
# Protège contre les flash crash même quand la tendance justifie un SL très large
MTF_SMC_MAX_SL_ATR  = 20.0   # 20×ATR M30 ≈ buffer flash crash réaliste

# ─────────────────────────────────────────────
# H-SMC — SMC Hyper-Optimisé (Moteur Micro-Scalping M1)
# Transforme le SMC analytique en prédateur de liquidité M1.
# ─────────────────────────────────────────────

# Activation du moteur H-SMC
SMC_HYPER_MODE          = False   # True = H-SMC actif (activer via /smc hyper ou preset)

# Order Blocks : prioriser les zones institutionnelles vierges (non retestées)
SMC_OB_FRESH_ONLY       = True    # True = OB déjà retesté ignoré (fraîcheur institutionnelle)

# BOS M1 Immédiat : chaque cassure de structure = signal d'entrée sans attente CHOCH
# Réduit le seuil de proximité OB de 3×ATR à SMC_BOS_PROX_ATR
SMC_BOS_IMMEDIATE       = True    # True = BOS M1 → entrée immédiate sans CHOCH
SMC_BOS_PROX_ATR        = 1.5     # Proximité max OB↔prix pour entrée M1 (× ATR)

# FVG Instant : entrée dès que le prix touche un FVG actif (sans BOS préalable)
# Exige QUANT_MODE pour la vitesse d'exécution
SMC_FVG_INSTANT         = True    # True = FVG retest → signal sans condition BOS

# Seuil de corps barre signal réduit (vs BROOKS_SIGNAL_BAR_MIN_BODY standard)
# En micro-scalping, un spike institutionnel prime sur l'esthétique de la barre
SMC_SIGNAL_BAR_BODY     = 0.35    # Corps min barre T-1 en mode H-SMC (fraction du range)

# Paires agnostiques de session : ignorent la dead zone (liquidité institutionnelle permanente)
# Métaux et crypto ne dépendent pas des fenêtres Forex classiques
SMC_SESSION_AGNOSTIC: set = {"XAUUSD", "XAGUSD", "BTCUSD", "ETHUSD"}

# ─────────────────────────────────────────────
# SILVER FLOW — Routing dédié XAGUSD / XAGEUR
# Stratégies autorisées : smc, trap, momentum (top 3 sur métal blanc)
# Toutes les autres stratégies sont bloquées sur ces paires quand activé.
# ─────────────────────────────────────────────
SILVER_MODE_ENABLED: bool = False   # Activer via /silvermode on

# Alpha Recycler : seuil PoP sous lequel le signal SMC est inversé (Liquidity Sweep hunter)
# Si Meta-Labeler prédit PoP < seuil → SIGNAL_INVERT activé, on chasse les stops
SMC_RECYCLER_INVERT_POP = 0.30    # PoP < 30% → inversion (capture Liquidity Sweep)

# ─────────────────────────────────────────────
# SMC FRACTAL — Architecture à Biais Directionnel Illimité
# H4 (Ancrage) → H1 (Cerveau) → M30 (Scout) → M5/M1 (Lame)
# ─────────────────────────────────────────────

SMC_FRACTAL_ENABLED          = False  # Activer via /smcfractal on
SMC_FRACTAL_NO_SL_ALIGNED    = False  # Désactivé (journal: -25k$ sur setups NO_SL_DIRECTIONAL)
SMC_FRACTAL_MAX_DD_PCT       = 100.0   # Circuit Breaker : drawdown total max en % (remplace SL technique)
SMC_FRACTAL_SCALING_IN       = False  # Désactivé (journal: tous les setups SCALE_IN_L2 sont perdants)
SMC_FRACTAL_MAX_SCALE_LAYERS = 3      # Layers max de scaling-in par position
SMC_FRACTAL_EQ_HIGHS_TP      = True   # TP sur Equal Highs/Lows HTF (liquidité institutionnelle)
SMC_FRACTAL_M30_EXPLOIT      = True   # Exploitation CHOCH M30 dans la tendance H1
SMC_FRACTAL_EQ_LOOKBACK      = 50     # Barres lookback pour détecter Equal Highs/Lows
SMC_FRACTAL_EQ_TOLERANCE_ATR = 0.3   # Tolérance EH/EL en × ATR (marge d'égalité de prix)

# ─────────────────────────────────────────────
# AUDIT STRATÉGIES — Nouvelles variables (audit trader 35 ans)
# Toutes les valeurs par défaut reproduisent le comportement actuel → zéro régression.
# ─────────────────────────────────────────────

# NR7 — Narrow Range 7
NR7_DUAL_STOP_ENABLED      = False   # True → double ordre stop (Buy+Sell simultanément, premier fill annule l'autre)
NR7_VOL_COMPRESSION_RATIO  = 0.7    # Volume courant < N × volume moyen pour valider compression
NR7_VOL_COMPRESSION_REQ    = False  # True → compression de volume obligatoire sur NR7

# ABCD Harmonique
ABCD_D_TOLERANCE_PCT       = 0.005  # Tolérance D ±0.5% du niveau théorique (vs ATR×1.5 antérieur)
ABCD_TIME_SYMMETRY_ENABLED = False  # True → bars(CD) doit ≈ bars(AB) ±30%
ABCD_TIME_SYMMETRY_TOL     = 0.30   # Tolérance symétrie temporelle (±30%)
ABCD_TP_FIBONACCI_ENABLED  = False  # True → TP1=0.382×AD, TP2=0.618×AD (vs RR fixe)

# Supply & Demand
SD_PROXIMAL_DISTAL_SL      = False  # True → SL au-delà du distal (bord loin de la zone)
SD_ZONE_MAX_AGE_BARS       = 0      # 0 = désactivé ; >0 → zone invalide après N barres
SD_TP_NEXT_ZONE            = False  # True → TP = prochaine zone S&D opposée

# Mean Reversion
MR_RSI_OVERBOUGHT          = 70     # Seuil RSI surachat (était 65)
MR_RSI_OVERSOLD            = 30     # Seuil RSI survente (était 35)
MR_TP_OPPOSITE_BAND        = False  # True → TP = bande opposée si range confirmé
MR_BB_SQUEEZE_ENABLED      = False  # True → sortie de squeeze = signal prioritaire
MR_BB_SQUEEZE_THRESHOLD    = 0.005  # Bandwidth < 0.5% → squeeze détecté

# Momentum
MOMENTUM_ADX_ENABLED       = False  # True → ADX(14) > 25 obligatoire (filtrer les ranges)
MOMENTUM_ADX_PERIOD        = 14
MOMENTUM_ADX_THRESHOLD     = 25.0
MOMENTUM_RSI_MAX_BUY       = 65.0   # RSI max pour BUY (était implicitement 72)
MOMENTUM_PULLBACK_ENTRY    = False  # True → entrée sur pullback EMA20 post-crossover

# ICT
ICT_MIDNIGHT_OPEN_ENABLED  = False  # True → Midnight Open (00:00 UTC) comme niveau pivot
ICT_KILL_ZONE_WEIGHTED     = False  # True → scoring pondéré dans la KZ (début > fin)
ICT_BREAKER_FRESH_ONLY     = False  # True → ignorer Breaker Blocks déjà testés

# HFT StatArb
HFT_STATARB_WINDOW         = 10    # Fenêtre Z-Score StatArb (était 20 hardcodé)
HFT_SPREAD_DYNAMIC_FILTER  = False # True → compare spread actuel vs moyenne N barres
HFT_SPREAD_FILTER_WINDOW   = 20    # Barres pour le spread moyen de référence

# Trap
TRAP_DIVERGENCE_REQUIRED   = False  # True → divergence RSI obligatoire (pas optionnelle)
TRAP_ENGULFING_REQUIRED    = False  # True → barre T doit engloutir barre T-1
TRAP_LEVEL_MIN_TOUCHES     = 1      # Nombre minimum de touches du niveau avant trap

# RSI Momentum
RSI_LTF_PERIOD             = 7     # Période RSI sur LTF (M1/M5) — plus réactif que 14
RSI_AUTO_PERIOD            = False  # True → RSI(7) sur M1/M5, RSI(14) sur H1+

# Virgin POC (VPOC)
VPOC_VAH_VAL_ENABLED       = True   # True → calculer Value Area High/Low (70% du volume)
VPOC_LVN_TP_ENABLED        = False  # True → TP intermédiaires sur Low Volume Nodes
VPOC_SL_VALUE_AREA         = False  # True → SL au bord de la Value Area (vs ATR du POC)

# Stalking
STALKING_RSI_EXTREME_BOOST = True   # True → RSI extrême dans sens du trade = bonus (correction de bug)
STALKING_KZ_REQUIRED       = True   # True → Kill Zone obligatoire (filtre actif par défaut)
STALKING_LEVEL_REQUIRED    = False  # True → entrée uniquement à un swing H1 significatif (±2×ATR H1)

# ─────────────────────────────────────────────
# MODULE 1 — Taxonomie étendue des régimes (14 régimes)
# ─────────────────────────────────────────────
REGIME_EXTENDED_TAXONOMY    = False  # True = taxonomie 14 régimes au lieu de 5
REGIME_PREFERRED_TF_ENABLED = False  # True = exposer preferred_timeframe dans RegimeState

# ─────────────────────────────────────────────
# MODULE 2 — TimeframeOptimizer
# ─────────────────────────────────────────────
TIMEFRAME_OPTIMIZER_ENABLED    = False  # True = routage automatique du TF selon régime
TIMEFRAME_OVERRIDE_AUTO_SELECT = False  # True = restreindre auto-select aux TF compatibles

# ─────────────────────────────────────────────
# MODULE 3 — IntermarketAnalysisEngine (MT5 only)
# ─────────────────────────────────────────────
INTERMARKET_ENABLED            = False
INTERMARKET_CACHE_TTL          = 300    # secondes de validité du cache
INTERMARKET_MT5_SYMBOL_DXY     = "USDX"
INTERMARKET_MT5_SYMBOL_SPX     = "US500"
INTERMARKET_MT5_SYMBOL_US10Y   = "US10YIELD"
INTERMARKET_CORRELATION_WINDOW = 20     # fenêtre Pearson (barres)

# ─────────────────────────────────────────────
# MODULE 4 — LiquidityPocketDetector
# ─────────────────────────────────────────────
LIQUIDITY_DETECTOR_ENABLED  = False
LIQUIDITY_SWING_WINDOW      = 10    # fenêtre rolling pour swing highs/lows
LIQUIDITY_EPSILON_ATR_MULT  = 0.1   # tolérance EQH/EQL = ATR × mult
LIQUIDITY_FVG_MIN_ATR_MULT  = 0.3   # taille min FVG = ATR × mult
LIQUIDITY_SWEEP_VOL_MULT    = 1.5   # volume spike requis pour confirmer un sweep

# ─────────────────────────────────────────────
# MODULE 5 — SetupScanner_Ultra_Core
# ─────────────────────────────────────────────
SETUP_SCANNER_ENABLED    = False
SETUP_SCANNER_MIN_SCORE  = 50.0  # score minimum pour inclure un setup dans les confluences
SETUP_SCANNER_MAX_RESULTS = 3    # top N setups à attacher

# ─────────────────────────────────────────────
# MODULE 6 — Confluence Scoring System
# ─────────────────────────────────────────────
CONFLUENCE_SCORE_ENABLED      = False
CONFLUENCE_SCORE_THRESHOLD    = 70    # score ≥ seuil → flag "high_probability"
CONFLUENCE_HIGH_PROB_FLAG     = True  # True = ajouter "high_probability" aux confluences
CONFLUENCE_HARD_REJECT        = False # True = rejeter les signaux sous le seuil
CONFLUENCE_SMC_OB_FVG_PTS     = 40   # OB + FVG alignés
CONFLUENCE_YIELD_SPREAD_PTS   = 30   # yield spread macro aligné
CONFLUENCE_RISK_SENTIMENT_PTS = 20   # sentiment risk-on/off aligné
CONFLUENCE_RSI_DIV_PTS        = 10   # divergence RSI détectée
CONFLUENCE_OB_ANALYTICS_PTS   = 15   # imbalance order book alignée

# ─────────────────────────────────────────────
# MODULE 7 — BiasExploitationSystem
# ─────────────────────────────────────────────
BIAS_EXPLOITATION_ENABLED    = False
BIAS_RETAIL_SCORE_THRESHOLD  = 0.80  # au-delà → smart_money_mode actif
BIAS_KILL_SWITCH_DD_PCT      = 2.0   # drawdown journalier % → kill switch
BIAS_MAGNET_ATR_RANGE        = 3.0   # N × ATR pour scanner les chiffres ronds
BIAS_RSI_RETAIL_LONG_THR     = 68.0  # RSI > seuil → retail long_heavy
BIAS_RSI_RETAIL_SHORT_THR    = 32.0  # RSI < seuil → retail short_heavy

# ─────────────────────────────────────────────
# MODULE 8 — ATRTrailingStop amélioré
# ─────────────────────────────────────────────
ATR_TRAIL_ENHANCED_ENABLED   = False  # True = déléguer à ATRTrailingStop au lieu du trail inline
ATR_TRAIL_SPIKE_FILTER       = True   # True = élargir temporairement le trail sur bougie spike
ATR_TRAIL_SPIKE_MULT         = 1.5    # multiplicateur supplémentaire sur spike
ATR_TRAIL_SPIKE_CANDLE_THRESH = 1.5   # range_bougie / ATR > seuil → spike détecté
ATR_TRAIL_CLOSE_ONLY         = True   # True = ne trailing que sur clôture de bougie confirmée

# ─────────────────────────────────────────────
# MODULE 13 — MarketSessionOrchestrator v14.0
# DST-aware session management + liquidity scoring
# ─────────────────────────────────────────────
SESSION_ORCH_ENABLED             = True   # Active le module d'orchestration de session
SESSION_ORCH_DST_AUTO            = True   # Ajustement automatique heure d'été US/EU/AU
SESSION_ORCH_WEEKEND_GAP_RISK    = True   # Pénalise les signaux le dimanche soir (gap risk)
SESSION_ORCH_3H_RULE_ENABLED     = True   # Marque la fenêtre des 3h post-open
SESSION_ORCH_OVERLAP_TRAIL_MULT  = 1.30  # ATR trail × 1.3 pendant l'overlap London/NY
SESSION_ORCH_DEAD_ZONE_TRAIL_MULT= 0.70  # ATR trail × 0.7 en dead zone (nadir liquidité)

# ─────────────────────────────────────────────
# MODULE 14 — DynamicRiskTrailing v15.0
# Multi-mode trailing stop : ATR | Structural | MA | Composite
# ─────────────────────────────────────────────
DYNAMIC_TRAIL_MODE          = "atr"   # "atr" | "structural" | "ma" | "composite"
DYNAMIC_TRAIL_ATR_MULT      = 3.0     # Chandelier Exit — Wilder standard (3× ATR)
DYNAMIC_TRAIL_ATR_PERIOD    = 14      # Période ATR
DYNAMIC_TRAIL_MA_PERIOD     = 20      # Période MA (mode "ma")
DYNAMIC_TRAIL_MA_TYPE       = "ema"   # "ema" | "smma" (Wilder's SMMA)
DYNAMIC_TRAIL_SESSION_AWARE = True    # Ajuster le multiplicateur selon la session
DYNAMIC_TRAIL_STRUCTURAL_LB = 5      # Lookback pour la détection des swing highs/lows
DYNAMIC_TRAIL_STRUCT_CLOSE_FILT = True  # Close-filter sur niveaux structurels (anti-spike)
DYNAMIC_TRAIL_BE_RR         = 1.0     # Breakeven au-delà de 1× la distance SL initiale
DYNAMIC_TRAIL_BE_BUFFER_ATR = 0.10    # Buffer breakeven = 0.1 × ATR au-dessus de l'entrée
DYNAMIC_TRAIL_MIN_PROFIT_PCT= 0.0     # % gain min avant activation du trail (0 = toujours actif)
DYNAMIC_TRAIL_ATR_WEIGHT    = 0.60    # Poids ATR dans le mode composite
DYNAMIC_TRAIL_STRUCT_WEIGHT = 0.40    # Poids structurel dans le mode composite

# ─────────────────────────────────────────────
# MODULE 9 — Métriques de performance étendues
# ─────────────────────────────────────────────
PERF_EXTENDED_METRICS_ENABLED = True  # analytics pures, activé par défaut (aucun impact trading)

# ─────────────────────────────────────────────
# MODULE 10 — GoldCorrelationAnalyzer
# ─────────────────────────────────────────────
SEASONAL_INTERMARKET_ENABLED      = False  # True = intégrer intermarket dans confidence_modifier
SEASONAL_CB_ACCUMULATION_ENABLED  = False  # True = proxy banques centrales (momentum mensuel)
SEASONAL_OPP_COST_FILTER_ENABLED  = False  # True = bloquer gold long si yields en hausse

# ─────────────────────────────────────────────
# MODULE 11 — IntermarketSpreadEngine
# ─────────────────────────────────────────────
SPREAD_ENGINE_ENABLED  = False
SPREAD_CORR_WINDOW     = 60    # barres pour la corrélation inter-paires
SPREAD_Z_THRESHOLD     = 2.0   # Z-score > seuil → opportunité mean-reversion
SPREAD_BOS_REQUIRED    = True  # True = skip si un BOS H4 est détecté (trend > range)
SPREAD_HEDGE_ENABLED   = False # True = suggérer des paires de couverture

# ─────────────────────────────────────────────
# MODULE 12 — OrderBookAnalytics (synthétique, volume-based)
# ─────────────────────────────────────────────
ORDER_BOOK_ANALYTICS_ENABLED = False
OB_ANALYTICS_LOOKBACK        = 20    # barres pour le calcul de l'imbalance
OB_ABSORPTION_VOL_MULT       = 2.0   # volume > N × moyenne → absorption institutionnelle
OB_ABSORPTION_PRICE_MULT     = 0.3   # range_prix < N × ATR + fort volume → absorption
