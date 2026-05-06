"""
presets.py — Combinaisons cohérentes de paramètres et stratégies TRADO.

Chaque preset garantit la compatibilité interne entre :
  - La stratégie active (ou cascade auto)
  - Le mode de gestion du risque (Livermore, Quant, CPO…)
  - Les filtres actifs (MetaLabeling, WFA, Régime, Saisonnalité…)
  - Les options de timing (Session Router, Kill Zones, Dead Zone)

Usage :
    from presets import apply_preset, list_presets
    apply_preset("scalping_quant")   # applique immédiatement
    apply_preset("hft_sniper")       # bascule vers HFT

    result = apply_preset("swing_institutional")
    print(result["warnings"])        # conflits détectés
    print(result["applied"])         # changements effectués

Presets disponibles :
    scalping_quant        — Auto-cascade M1, profit fixe QUANT, WFA 12h
    hft_sniper            — HFT autonome HA+RSI+Volume, biais H1 injecté
    stalking_mtf          — Sniper H1→M1, NR7+Brooks, RR 1:5+
    swing_institutional   — SMC/ICT H4/D1, Livermore scaling, CPO adaptatif
    range_mean_reversion  — Bollinger+RSI+VirginPOC, QUANT fixe, pas d'Always-In
    crypto_flow           — Réacteur chirurgical 8 cryptos, H1 biais + QUANT M1 0.12%
    alpha_mode            — Micro-scalping < 20s, cible 5-10$ / trade, trail ATR × 0.1
    trado_velocity        — HFT Hybride session-dynamique + contrarian
    microburst            — H4 biais + QUANT M1 + StatArb Z-Score + SL EQH/EQL, micro-scalp chirurgical
    omega                 — ICT × SMC : liquidité institutionnelle, OB fresh, sweep obligatoire, Livermore 33/33/34%
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# DÉFINITION DES PRESETS
# ══════════════════════════════════════════════════════════════════════════════

PRESETS: Dict[str, Dict[str, Any]] = {

    # ── 1. SCALPING QUANTITATIF ───────────────────────────────────────────────
    # Mode recommandé par défaut. Cascade auto sur M1, profit cible fixe,
    # Session Router + WFA périodique pour s'adapter à la volatilité du jour.
    "scalping_quant": {
        "label": "Scalping Quantitatif",
        "description": (
            "Cascade auto sur M1/M5 avec profit cible fixe (QUANT_MODE). "
            "Session Router → trades uniquement en Kill Zones ICT. "
            "WFA recalibre TP/SL toutes les 12h. MetaLabeling filtre les signaux faibles. "
            "Compatible : auto, alwaysin, stalking, rocmomentum, rsimomentum, trap."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   False,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    True,
            "QUANT_TP_PCT":                  0.25,
            "QUANT_SL_PCT":                  0.65,
            "LIVERMORE_ENABLED":             False,   # Incompatible QUANT_MODE
            "LOT_BOOST_ENABLED":             False,   # Trop risqué à haute fréquence
            "MIN_RISK_REWARD":               1.5,
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        1.5,
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.3,
            "TRAILING_BREAKEVEN_RR":         1.0,

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    4,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.60,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   False,   # Conflit : deux systèmes de TP
            "WFA_AUTO_APPLY":                True,
            "WFA_SLTP_ENABLED":              True,
            "WFA_SLTP_INTERVAL_HOURS":       12,
            "WFA_INTERVAL_HOURS":            24,

            # ── Timing ──
            "SESSION_ROUTER_ENABLED":        True,
            "TIMING_KILL_ZONE_ENABLED":      True,
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,   # Overhead inutile sur M1 court terme
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             True,
            "VOLUME_SPIKE_FILTER_ENABLED":   False,   # Trop restrictif en M1 scalping
            "VWAP_FILTER_ENABLED":           True,
            "MIN_SIGNAL_CONFLUENCES":        0,       # QUANT_MODE : volume > nb confluences

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,   # GMM trop lent sur M1
            "REGIME_AUTO_STRATEGY":          False,

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         True,

            # ── Brooks ──
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_BREAKOUT_MODE_ENABLED":  True,

            # ── MTF / HFT ──
            "MTF_KAMA_ENABLED":              False,
            "HFT_HTF_BIAS_ENABLED":          True,
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 2. HFT SNIPER ─────────────────────────────────────────────────────────
    # Micro-scalping autonome à 2s. Désactive tous les filtres lents.
    # La cascade et MetaLabeling sont incompatibles avec la boucle HFT.
    "hft_sniper": {
        "label": "HFT Sniper",
        "description": (
            "Micro-scalping autonome sur M1 (boucle 2s). "
            "HA 3/3 + RSI50 Gate + Volume spike. "
            "Biais institutionnel H1 injecté depuis TrendValidatorHTF. "
            "Désactive MetaLabeling, WFA, Régime et Cascade (latence incompatible). "
            "Compatible uniquement avec HFT mode momentum_ignition."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "hft",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   True,
            "HFT_MODE":                      "momentum_ignition",
            "HFT_HA_FILTER":                 True,
            "HFT_HTF_BIAS_ENABLED":          True,
            "HFT_RSI50_GATE":                True,
            "HFT_VOLUME_CONFIRM":            True,
            "HFT_VOLUME_MULT":               1.3,
            "HFT_MIN_BODY_PCT":              0.55,
            "HFT_HA_NO_SHADOW":              False,   # Activable manuellement pour Kill Zones
            "HFT_ATR_SL_MULT":               0.2,
            "HFT_ATR_TP_MULT":               0.3,
            "HFT_LOOP_INTERVAL":             2.0,
            "HFT_KILL_DAILY_DD_PCT":         1.0,
            "HFT_KILL_CONSEC_LOSSES":        5,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    True,
            "QUANT_TP_PCT":                  0.15,
            "QUANT_SL_PCT":                  0.40,
            "LIVERMORE_ENABLED":             False,
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               1.2,
            "TRAILING_STOP_ENABLED":         False,   # HFT : sortie systématique sur TP

            # ── Cascade — désactivée (HFT est autonome) ──
            "CASCADE_FALLBACK_ENABLED":      False,   # Incompatible HFT standalone
            "REJECTION_TRAP_ENABLED":        False,

            # ── Filtres IA — désactivés (latence > boucle 2s) ──
            "METALABELING_ENABLED":          False,   # Incompatible HFT
            "CPO_ENABLED":                   False,
            "WFA_AUTO_APPLY":                False,   # Ne pas modifier les params mid-session
            "WFA_SLTP_ENABLED":              False,

            # ── Timing ──
            "SESSION_ROUTER_ENABLED":        False,   # HFT gère ses kill switches en interne
            "TIMING_KILL_ZONE_ENABLED":      True,    # Respecté au niveau timing_filter
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal — HFT a ses propres filtres internes ──
            "WILL_TELL_ENABLED":             False,
            "VOLUME_SPIKE_FILTER_ENABLED":   False,
            "VWAP_FILTER_ENABLED":           False,
            "MIN_SIGNAL_CONFLUENCES":        0,

            # ── Détection de régime — incompatible boucle 2s ──
            "REGIME_DETECTION_ENABLED":      False,   # Incompatible HFT
            "REGIME_AUTO_STRATEGY":          False,

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         False,

            # ── Brooks ──
            "BROOKS_ALWAYS_IN_FILTER":       False,   # HFT a ses propres filtres de barre
            "BROOKS_SIGNAL_BAR_FILTER":      False,

            # ── MTF / KAMA ──
            "MTF_KAMA_ENABLED":              False,
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 3. STALKING MTF ───────────────────────────────────────────────────────
    # Sniper chirurgical H1 → M1. TP structurel H1, SL micro M1.
    # Stalking gère lui-même ses Kill Zones → Session Router désactivé.
    "stalking_mtf": {
        "label": "Stalking MTF (Sniper H1→M1)",
        "description": (
            "Sniper multi-timeframe H1 → M1. "
            "Biais institutionnel H1 (5 couches Dow/EMA200/EMA30-150/RSI/MACD) "
            "conditionne l'entrée NR7 + Brooks Signal Bar sur M1. "
            "TP structurel H1, SL micro M1 → RR cible 1:5+. "
            "Kill Zones ICT requises (gérées en interne). "
            "Session Router désactivé pour éviter le double-filtre Kill Zone."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "stalking",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   False,

            # ── Paramètres Stalking ──
            "STALKING_KILL_ZONE_REQ":        True,
            "STALKING_MIN_HTF_LAYERS":       3,
            "STALKING_BROOKS_BODY":          0.50,
            "STALKING_RR_MIN":               3.0,
            "STALKING_SL_ATR_MULT":          0.3,
            "STALKING_MAX_RANGE_ATR":        0.8,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    False,   # TP structurel H1, pas de TP fixe %
            "LIVERMORE_ENABLED":             False,   # Entrée pleine sur NR7 signal bar
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               3.0,
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        1.0,
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.5,
            "TRAILING_BREAKEVEN_RR":         1.0,

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    3,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.65,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   False,   # TP vient du swing H1
            "WFA_AUTO_APPLY":                False,   # Params stalking calibrés manuellement
            "WFA_SLTP_ENABLED":              False,

            # ── Timing ──
            "SESSION_ROUTER_ENABLED":        False,   # Incompatible : double-filtre Kill Zone
            "TIMING_KILL_ZONE_ENABLED":      True,
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             False,   # Dow structure H1 = proxy suffisant
            "VOLUME_SPIKE_FILTER_ENABLED":   False,   # NR7 = proxy de compression volume
            "VWAP_FILTER_ENABLED":           False,   # Signal Bar Brooks remplace VWAP
            "MIN_SIGNAL_CONFLUENCES":        0,       # Stalking a son propre scoring layers

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,
            "REGIME_AUTO_STRATEGY":          False,   # Incompatible : écrase la stratégie fixe

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         False,   # TP = swing H1, pas de MM

            # ── Brooks ──
            "BROOKS_SIGNAL_BAR_ENABLED":     True,
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_ENTRY_BAR_FALLBACK":     True,

            # ── MTF / HFT ──
            "MTF_KAMA_ENABLED":              False,
            "HFT_HTF_BIAS_ENABLED":          False,   # Stalking utilise son propre validator
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 4. SWING INSTITUTIONNEL ────────────────────────────────────────────────
    # Trading multi-jour sur structures SMC/ICT. Livermore scaling.
    # CPO prédit le TP optimal par trade. Régime GMM actif.
    "swing_institutional": {
        "label": "Swing Institutionnel",
        "description": (
            "Trading swing via SMC/ICT sur H4/D1. "
            "Livermore scaling en 3 tranches progressives. "
            "CPO (GradientBoosting) prédit le TP optimal par trade. "
            "Détection de régime GMM active (5 phases Dow). "
            "Saisonnalité activée (Gold Seasonality, hard block en phase négative). "
            "Session Router et Dead Zone désactivés (swing ignore les sessions intraday). "
            "Compatible : smc, ict, abcd, supplydemand, virginpoc."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",
            "ACTIVE_MODE":                   "swing",
            "HFT_ENABLED":                   False,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    False,   # TP structurel par swing
            "LIVERMORE_ENABLED":             True,    # Scaling en 3 tranches
            "LIVERMORE_TRANCHES":            3,
            "LOT_BOOST_ENABLED":             True,
            "LOT_BOOST_MAX_DD_PCT":          2.0,
            "MIN_RISK_REWARD":               3.0,
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        2.0,
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.8,
            "TRAILING_BREAKEVEN_RR":         1.5,

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    4,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.60,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   True,    # TP adaptatif par trade
            "WFA_AUTO_APPLY":                True,
            "WFA_SLTP_ENABLED":              False,   # Incompatible CPO (deux systèmes TP)
            "WFA_INTERVAL_HOURS":            24,

            # ── Timing ──
            "SESSION_ROUTER_ENABLED":        False,   # Swing ignore les sessions intraday
            "TIMING_KILL_ZONE_ENABLED":      False,
            "DEAD_ZONE_ENABLED":             False,   # Swing traverse la dead zone
            "SEASONAL_ENABLED":              True,
            "SEASONAL_HARD_BLOCK":           True,
            "PAIR_SCHEDULE_ENABLED":         False,   # Swing = pas de contrainte horaire
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             True,
            "VOLUME_SPIKE_FILTER_ENABLED":   True,
            "VWAP_FILTER_ENABLED":           True,
            "MIN_SIGNAL_CONFLUENCES":        2,

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      True,
            "REGIME_AUTO_STRATEGY":          True,
            "REGIME_CIRCUIT_BREAKER":        True,
            "REGIME_GMM_COMPONENTS":         5,
            "REGIME_GMM_LOOKBACK":           200,

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         True,

            # ── Brooks ──
            "BROOKS_ALWAYS_IN_FILTER":       False,   # Swing n'utilise pas Always-In
            "BROOKS_SIGNAL_BAR_FILTER":      False,   # ICT/SMC ont leurs propres filtres

            # ── MTF / HFT ──
            "MTF_KAMA_ENABLED":              False,
            "HFT_HTF_BIAS_ENABLED":          False,
            "MTF_CONFIRMATION_ENABLED":      True,    # Confirmation HTF → LTF utile en swing
        },
    },

    # ── 5. RANGE / MEAN REVERSION ─────────────────────────────────────────────
    # Spécialisé consolidation. Always-In désactivé (pas de direction dominante).
    "range_mean_reversion": {
        "label": "Range / Mean Reversion",
        "description": (
            "Spécialisé consolidation et range intraday. "
            "Bollinger Bands + RSI Momentum + VirginPOC. "
            "Profit cible QUANT fixe (0.20%). Always-In désactivé "
            "(pas de direction dominante en range). "
            "Breakout mode ii/iii actif pour capter les sorties de range. "
            "Compatible : meanreversion, rsimomentum, virginpoc, trap, nr7."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",
            "ACTIVE_MODE":                   "intraday",
            "HFT_ENABLED":                   False,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    True,
            "QUANT_TP_PCT":                  0.20,
            "QUANT_SL_PCT":                  0.50,
            "LIVERMORE_ENABLED":             False,
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               2.0,
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        1.0,
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.3,
            "TRAILING_BREAKEVEN_RR":         1.0,

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    4,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.60,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   False,
            "WFA_AUTO_APPLY":                True,
            "WFA_SLTP_ENABLED":              True,
            "WFA_SLTP_INTERVAL_HOURS":       12,

            # ── Timing ──
            "SESSION_ROUTER_ENABLED":        True,
            "TIMING_KILL_ZONE_ENABLED":      True,
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             True,
            "VOLUME_SPIKE_FILTER_ENABLED":   False,
            "VWAP_FILTER_ENABLED":           True,
            "MIN_SIGNAL_CONFLUENCES":        1,

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,
            "REGIME_AUTO_STRATEGY":          False,

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         False,   # Range = pas de MM directionnel

            # ── Brooks ──
            "BROOKS_ALWAYS_IN_FILTER":       False,   # Pas de direction dominante en range
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_BREAKOUT_MODE_ENABLED":  True,    # Sortie de range ii/iii

            # ── MTF / HFT ──
            "MTF_KAMA_ENABLED":              False,
            "HFT_HTF_BIAS_ENABLED":          False,
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 6. CRYPTO-FLOW (Réacteur de liquidité chirurgical — 8 cryptos) ────────
    # Cerveau H1 (TrendValidatorHTF ≥3/5) + Exécuteur QUANT M1.
    # Routing per-asset : SMC pour BTC/ETH | ROC percentile pour SOL/AVAX/DOGE
    # | Market Making HFT pour ADA/DOT/MATIC (accumulation latérale).
    # Zero Blanc : rejet Brooks doji → fallback alwaysin (spike institutionnel).
    # Session Router désactivé : crypto 24/7, filtrage via Kill Zones uniquement.
    "crypto_flow": {
        "label": "Crypto-Flow (Réacteur Chirurgical 8 Cryptos)",
        "description": (
            "Preset micro-scalping 24/7 sur BTC, ETH, SOL, DOGE, DOT, ADA, AVAX, MATIC. "
            "H1 TrendValidatorHTF (≥3/5 couches) verrouille le biais institutionnel. "
            "QUANT M1 cible 0.12% par trade (≈3.60$ sur 3000$). "
            "Routing chirurgical : BTC/ETH→SMC+FVG, SOL/AVAX→ROC percentile, "
            "DOGE→RSI sentiment, ADA/DOT/MATIC→Market Making HFT (si ATR%<0.55). "
            "Zero Blanc : rejet doji Brooks → alwaysin spike. "
            "MetaLabeling filtre les faux breakouts. Cascade 4 niveaux active."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   True,    # Nécessaire pour ADA/DOT/MATIC → hft
            "HFT_MODE":                      "market_making",  # Mode HFT des paires d'accumulation
            "HFT_DYNAMIC_MODE_ENABLED":      False,   # Ne pas écraser le routing per-asset
            "HFT_HA_FILTER":                 True,
            "HFT_HTF_BIAS_ENABLED":          True,    # TrendValidatorHTF H1 injecté dans HFT
            "HFT_RSI50_GATE":                True,
            "HFT_VOLUME_CONFIRM":            True,
            "HFT_VOLUME_MULT":               1.2,     # Seuil assoupli vs 1.3 (crypto moins liquide)
            "HFT_MIN_BODY_PCT":              0.35,    # Aligné Brooks réduit
            "HFT_ATR_SL_MULT":               0.3,
            "HFT_ATR_TP_MULT":               0.4,
            "HFT_LOOP_INTERVAL":             3.0,
            "HFT_KILL_DAILY_DD_PCT":         2.0,     # Tolérance crypto plus haute
            "HFT_KILL_CONSEC_LOSSES":        6,
            "HFT_MAX_SPREAD_PCT":            0.0006,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    True,
            "QUANT_TP_PCT":                  0.12,    # ≈3.60$ sur 3000$ capital
            "QUANT_SL_PCT":                  0.30,    # SL serré pour crypto volatile
            "QUANT_LOOP_INTERVAL":           3,
            "QUANT_MAX_SPREAD_PCT":          0.0006,  # 0.06% max spread
            "LIVERMORE_ENABLED":             False,   # Entrée pleine en QUANT_MODE
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               1.2,     # RR assoupli (micro-targets)
            "TRAILING_STOP_ENABLED":         False,   # Sortie systématique sur TP fixe
            "MAX_DAILY_DRAWDOWN_PCT":        5.0,     # Crypto : variance journalière élevée

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    4,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.55,

            # ── Zero Blanc — Recyclage des rejets Brooks ──
            "BROOKS_ALWAYSIN_FALLBACK":      True,    # Doji rejeté → retry alwaysin
            "PERPETUAL_RECYCLER_ENABLED":    True,

            # ── Filtres IA ──
            # Note : HFT_ENABLED=True + METALABELING_ENABLED=True déclenche le
            # warning de conflit connu, mais c'est intentionnel ici : HFT ne concerne
            # que ADA/DOT/MATIC (boucle 3s) ; ML s'applique aux 5 autres paires.
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   False,   # Conflit : deux systèmes TP
            "WFA_AUTO_APPLY":                False,   # Params calibrés manuellement
            "WFA_SLTP_ENABLED":              False,

            # ── Session / Timing ──
            "SESSION_ROUTER_ENABLED":        False,   # Crypto 24/7 → routing per-asset
            "NEXUS_ROUTER_ENABLED":          False,
            "TIMING_KILL_ZONE_ENABLED":      False,   # Kill Zones non pertinentes en crypto
            "DEAD_ZONE_ENABLED":             False,   # Crypto n'a pas de dead zone
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         False,   # 24/7
            "FRIDAY_CLOSE_ENABLED":          False,   # Crypto : pas de fermeture weekend

            # ── Brooks ──
            "BROOKS_SIGNAL_BAR_ENABLED":     True,
            "BROOKS_SIGNAL_BAR_MIN_BODY":    0.35,    # Réduit de 0.55 pour accepter plus de M1
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_ENTRY_BAR_FALLBACK":     True,    # T+1 fallback si doji sur T-1
            "BROOKS_BREAKOUT_MODE_ENABLED":  True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             False,   # Latence incompatible micro-scalping
            "VOLUME_SPIKE_FILTER_ENABLED":   False,
            "VWAP_FILTER_ENABLED":           False,   # Désactivé en QUANT_MODE
            "MIN_SIGNAL_CONFLUENCES":        0,

            # ── Measured Move (BTC/ETH AB=CD TP boost) ──
            "MEASURED_MOVE_ENABLED":         True,

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,   # GMM trop lent sur M1
            "REGIME_AUTO_STRATEGY":          False,   # Routing géré par CRYPTO_FLOW_PAIR_STRATEGY

            # ── MTF / KAMA ──
            "MTF_KAMA_ENABLED":              False,
            "MTF_CONFIRMATION_ENABLED":      False,

            # ── Crypto-Flow overrides par actif ──
            "CRYPTO_FLOW_HTF_MIN_LAYERS":    3,       # ≥3/5 couches H1 pour biais verrouillé
            "CRYPTO_FLOW_DOGE_SENTIMENT_MULT": 1.5,
            "CRYPTO_FLOW_MM_ATR_MAX":        0.55,
        },
    },

    # ── 7. ALPHA MODE — Micro-scalping USD-ciblé < 20 secondes ───────────────
    # Chaque trade vise un profit absolu fixe (défaut 7.5$, fourchette 5-10$).
    # Durée de vie maximale : 20 secondes → sortie forcée quelle que soit la P&L.
    # SL large (protection crash uniquement) — l'exit normal est le trailing ou l'expiration.
    # Trail progressif 3 phases pour verrouiller le profit avant l'expiration.
    # Sécurité capital stricte : DD 2%, 4 pertes consécutives max.
    "alpha_mode": {
        "label": "Alpha Mode (Micro-scalping < 20s, 5-10$ / trade)",
        "description": (
            "Mode ultra-rapide : chaque trade vise 5-10$ de profit absolu (défaut 7.5$) "
            "avec une durée de vie maximale de 20 secondes. Sortie forcée à l'expiration. "
            "SL LARGE (protection crash) : 3×ATR paires standard, 5×ATR paires volatiles "
            "(XAUUSD/XAGUSD/GBPNZD/BTCUSD). Le lot est recalculé après le SL pour que "
            "le risque $ reste proportionnel. BE après 0.8×ATR de profit. "
            "Trail progressif 3 phases : 0.80×ATR → 0.35×ATR → 0.12×ATR. "
            "Max 3 trades simultanés. DD cap 2%. Boucle 1s."
        ),
        "params": {
            # ── ALPHA core ──
            "ALPHA_MODE":                    True,
            "ALPHA_TARGET_USD":              7.5,    # Profit cible par trade (5-10$)
            "ALPHA_MAX_DURATION_SEC":        20,     # Lifetime max en secondes
            "ALPHA_TRAILING_ATR_MULT":       0.10,   # Fallback statique si pas d'ATR
            "ALPHA_BREAKEVEN_ATR_MULT":      0.8,    # BE : profit ≥ 0.8×ATR
            "ALPHA_MAX_CONCURRENT":          3,      # Trades simultanés max
            "ALPHA_MAX_DAILY_DD_PCT":        2.0,    # Protection capital
            "ALPHA_MAX_CONSEC_LOSSES":       4,
            "ALPHA_MAX_SPREAD_PCT":          0.0004,
            "ALPHA_LOOP_INTERVAL":           1,      # Boucle 1s
            # ── SL large (protection crash, pas l'exit normal) ──
            "ALPHA_VOLATILE_PAIRS":          {"XAUUSD", "XAGUSD", "GBPNZD", "BTCUSD"},
            "ALPHA_SL_ATR_MULT":             3.0,    # SL standard : 3×ATR
            "ALPHA_VOLATILE_SL_ATR_MULT":    5.0,    # SL volatiles : 5×ATR
            "ALPHA_VOLATILE_BE_ATR_MULT":    1.5,    # BE volatiles : profit ≥ 1.5×ATR
            # ── Trail progressif (3 phases sur la durée de vie) ──
            "ALPHA_TRAIL_PHASE_1_PCT":       0.40,   # 0–40% : respiration (trail large)
            "ALPHA_TRAIL_PHASE_2_PCT":       0.75,   # 40–75% : serrage progressif
            "ALPHA_TRAIL_EARLY_MULT":        0.80,   # ATR × 0.80 en phase 1
            "ALPHA_TRAIL_MID_MULT":          0.35,   # ATR × 0.35 en phase 2
            "ALPHA_TRAIL_LATE_MULT":         0.12,   # ATR × 0.12 en phase 3

            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   False,  # HFT standalone incompatible (latence)
            "HFT_HTF_BIAS_ENABLED":          False,  # Pas de lookback HTF sur boucle 1s

            # ── Risque / Sizing ──
            # ALPHA_MODE remplace QUANT_MODE pour le calcul du TP (USD fixe vs %)
            "QUANT_MODE":                    True,   # Active le override SL + le spread filter
            "QUANT_TP_PCT":                  0.25,   # Fallback si ALPHA_MODE=False
            "QUANT_SL_PCT":                  1.0,    # Inactif en ALPHA_MODE, garde une valeur sane
            "QUANT_LOOP_INTERVAL":           1,
            "QUANT_MAX_SPREAD_PCT":          0.0004, # Spread max ALPHA
            "LIVERMORE_ENABLED":             False,  # Entrée pleine (pas de scaling)
            "LOT_BOOST_ENABLED":             False,  # Interdit en mode ultra-court
            "MIN_RISK_REWARD":               0.3,    # RR assoupli — TP/SL peut être < 1 (SL large intentionnel)
            "TRAILING_STOP_ENABLED":         False,  # Géré par _apply_alpha_exit
            "MAX_DAILY_DRAWDOWN_PCT":        2.0,    # Identique à ALPHA_MAX_DAILY_DD_PCT
            "MAX_CONSECUTIVE_LOSSES":        4,

            # ── Cascade (courte — 3 étapes max pour ne pas perdre de temps) ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    3,
            "REJECTION_TRAP_ENABLED":        False,  # Trap = trop lent pour < 20s

            # ── Filtres IA — désactivés (latence incompatible boucle 1s) ──
            "METALABELING_ENABLED":          False,
            "CPO_ENABLED":                   False,
            "WFA_AUTO_APPLY":                False,
            "WFA_SLTP_ENABLED":              False,

            # ── Session / Timing — 24/7, le temps est le seul filtre ──
            "SESSION_ROUTER_ENABLED":        False,
            "NEXUS_ROUTER_ENABLED":          False,
            "TIMING_KILL_ZONE_ENABLED":      False,
            "DEAD_ZONE_ENABLED":             False,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         False,
            "FRIDAY_CLOSE_ENABLED":          False,

            # ── Brooks — corps réduit pour capter plus de M1 ──
            "BROOKS_SIGNAL_BAR_ENABLED":     True,
            "BROOKS_SIGNAL_BAR_MIN_BODY":    0.30,   # Plus permissif en ultra-court
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_ENTRY_BAR_FALLBACK":     True,
            "BROOKS_ALWAYSIN_FALLBACK":      True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             False,
            "VOLUME_SPIKE_FILTER_ENABLED":   False,
            "VWAP_FILTER_ENABLED":           False,
            "MIN_SIGNAL_CONFLUENCES":        0,

            # ── Measured Move — désactivé (TP fixé en USD absolu) ──
            "MEASURED_MOVE_ENABLED":         False,

            # ── Détection de régime — trop lent ──
            "REGIME_DETECTION_ENABLED":      False,
            "REGIME_AUTO_STRATEGY":          False,

            # ── MTF / KAMA ──
            "MTF_KAMA_ENABLED":              False,
            "MTF_CONFIRMATION_ENABLED":      False,

            # ── Panic — désactivé (les microtrades n'interagissent pas avec la panique macro) ──
            "PANIC_MODE":                    "off",
        },
    },

    # ── 8. TRADO VELOCITY (Hybride HFT + Auto + Contrarian) ──────────────────
    # Preset fusion : HFT comme moteur d'exécution par session, auto-cascade
    # comme filet de sécurité, Panic Detector comme disjoncteur contrarian.
    # Le HFT_MODE bascule automatiquement (market_making / statarb /
    # momentum_ignition) selon l'heure UTC via HFT_DYNAMIC_MODE_ENABLED.
    "trado_velocity": {
        "label": "Trado Velocity (HFT Hybride)",
        "description": (
            "Moteur de liquidité perpétuelle. "
            "HFT_MODE bascule automatiquement par session UTC : "
            "Asie (market_making) → London/NY (momentum_ignition) → Dead Zone (statarb). "
            "Auto-cascade active si HFT échoue (alwaysin / trap / meanreversion). "
            "Panic Detector → mode contrarian : capitalise sur les capitulations retail. "
            "Failed Move recycling : rejet breakout → signal trap inverse. "
            "TP micro fixe 0.15%, spread max 0.04%, circuit breaker 3% DD."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "auto",   # Auto pour bénéficier de la cascade
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   True,
            "HFT_MODE":                      "momentum_ignition",  # Mode statique de secours
            "HFT_DYNAMIC_MODE_ENABLED":      True,     # Bascule automatique par session UTC
            "HFT_HA_FILTER":                 True,
            "HFT_HTF_BIAS_ENABLED":          True,
            "HFT_RSI50_GATE":                True,
            "HFT_VOLUME_CONFIRM":            True,
            "HFT_VOLUME_MULT":               1.3,
            "HFT_MIN_BODY_PCT":              0.55,
            "HFT_HA_NO_SHADOW":              False,
            "HFT_ATR_SL_MULT":               0.2,
            "HFT_ATR_TP_MULT":               0.3,
            "HFT_LOOP_INTERVAL":             2.0,
            "HFT_KILL_DAILY_DD_PCT":         1.0,
            "HFT_KILL_CONSEC_LOSSES":        5,
            "HFT_MAX_SPREAD_PCT":            0.0004,

            # ── Risque / Sizing ──
            "QUANT_MODE":                    True,
            "QUANT_TP_PCT":                  0.15,     # Micro-scalping : cible courte
            "QUANT_SL_PCT":                  0.40,
            "QUANT_MAX_SPREAD_PCT":          0.0004,   # 4 pips max — critique en HF
            "LIVERMORE_ENABLED":             False,    # Exécution immédiate pleine
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               1.2,
            "TRAILING_STOP_ENABLED":         False,    # HFT sort sur TP fixe
            "MAX_DAILY_DRAWDOWN_PCT":        3.0,      # Circuit breaker survie

            # ── Cascade — active car ACTIVE_STRATEGY = "auto" ──
            "CASCADE_FALLBACK_ENABLED":      True,
            "CASCADE_FALLBACK_MAX_DEPTH":    3,        # Réduit pour limiter la latence
            "REJECTION_TRAP_ENABLED":        True,     # Failed Move → signal inverse
            "REJECTION_TRAP_MIN_CONF":       0.60,

            # ── Panic / Inversion contrarian ──
            "PANIC_MODE":                    "contrarian",  # Achète la capitulation retail
            "PANIC_RSI_THRESHOLD":           22,
            "PANIC_VOL_MULT":                2.5,
            "PANIC_SENTIMENT_THRESHOLD":     -0.8,
            "PANIC_MIN_CRITERIA":            2,
            "PANIC_CONTRARIAN_BARS":         20,
            "SIGNAL_INVERT":                 False,    # Géré dynamiquement par PanicDetector

            # ── Filtres IA — désactivés (latence incompatible HFT 2s) ──
            "METALABELING_ENABLED":          False,
            "CPO_ENABLED":                   False,
            "WFA_AUTO_APPLY":                False,    # Ne pas modifier les params en cours de session
            "WFA_SLTP_ENABLED":              False,

            # ── Session / Timing ──
            "SESSION_ROUTER_ENABLED":        True,     # Router appelle HFT_DYNAMIC_MODE
            "TIMING_KILL_ZONE_ENABLED":      True,
            "DEAD_ZONE_ENABLED":             False,    # Dead Zone gérée par HFT statarb en interne
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,     # Focus paires par session
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             False,    # Latence, HFT gère la vélocité
            "VOLUME_SPIKE_FILTER_ENABLED":   False,    # HFT a son propre filtre volume
            "VWAP_FILTER_ENABLED":           False,    # Désactivé en QUANT_MODE
            "MIN_SIGNAL_CONFLUENCES":        0,        # Volume d'exécution prioritaire

            # ── Brooks ──
            "BROOKS_SIGNAL_BAR_MIN_BODY":    0.35,     # Moins strict pour capter plus de M1
            "BROOKS_SIGNAL_BAR_ENABLED":     True,
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_ENTRY_BAR_FALLBACK":     True,     # T+1 fallback si T-1 est un doji

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,    # Incompatible boucle HFT 2s
            "REGIME_AUTO_STRATEGY":          False,

            # ── Measured Move ──
            "MEASURED_MOVE_ENABLED":         False,    # TP micro fixe QUANT, pas de MM

            # ── MTF / KAMA ──
            "MTF_KAMA_ENABLED":              False,
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 9. MICRO-BURST — H4 Biais + QUANT M1 + StatArb Z-Score + EQH/EQL SL ──
    # Architecture à deux couches : H4 verrouille le biais directionnel via
    # TrendValidatorHTF (Dow Theory + EMA200 + Golden Cross + RSI + MACD).
    # M1 exécute chirurgicalement via Z-Score StatArb (|Z|>1.8 = anomalie),
    # OB frais SMC et SL derrière les poches de liquidité EQH/EQL.
    # Stop Hunt IA : PoP < 0.30 → inversion pour trader la chasse aux stops.
    # Trail ATR×0.8 : verrouille chaque micro-profit sur mèche institutionnelle.
    # Spread max 0.4$ (QUANT_MAX_SPREAD_PCT=0.0004) — critique en micro-scalp.
    "microburst": {
        "label": "Micro-Burst (H4 biais + QUANT M1 StatArb)",
        "description": (
            "Architecture à deux couches : H4 (Cerveau) → M1 (Lame). "
            "TrendValidatorHTF sur H4 (Dow Theory + EMA200 + Golden Cross) verrouille un GLOBAL_BIAS. "
            "QUANT_MODE M1 + SMC OB fresh : exécution chirurgicale dès qu'un déséquilibre est détecté. "
            "Z-Score StatArb sur 20 barres M1 : |Z|>1.8 → anomalie statistique → retour à la moyenne. "
            "SL derrière EQH/EQL : placé au-delà de la poche de liquidité, pas sur le niveau retail. "
            "Brooks alwaysin fallback si signal bar rejeté (corps < 30%). "
            "SIGNAL_INVERT_IA : PoP < 0.30 → stop hunt contrarian. "
            "Spread gate 0.0004 (4 pips) + WFA 24h + Kill Zones London/NY. "
            "Risque 0.5% base, 1% max. Trail ATR×0.8."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "smc",
            "ACTIVE_MODE":                   "scalping",
            "HFT_ENABLED":                   False,

            # ── Biais HTF H4 ──
            "SMC_HTF_BIAS_ENABLED":          True,     # Charge H4 + injecte via TrendValidatorHTF
            "PA_HTF_TIMEFRAME":              "H4",     # H4 = biais de session (structure institutionnelle)
            "PA_HTF_BARS":                   300,

            # ── SMC institutionnel ──
            "SMC_OB_FRESH_ONLY":             True,     # Seuls les OBs non testés (liquidité intacte)
            "SMC_BOS_VOL_MULT":              0.0,      # Volume M1 peu fiable — gate désactivé
            "SMC_SL_TYPE":                   "liquidity",  # SL derrière EQH/EQL (pas niveau retail)
            "EQH_EQL_LOOKBACK":              30,
            "EQH_EQL_TOLERANCE_PCT":         0.0002,

            # ── Z-Score StatArb ──
            "STATARB_ZSCORE_ENABLED":        True,
            "STATARB_ZSCORE_WINDOW":         20,
            "STATARB_ZSCORE_THRESHOLD":      1.8,

            # ── ICT ──
            "ICT_OTE_REQUIRES_SWEEP":        True,
            "ICT_SWEEP_LOOKBACK":            10,

            # ── QUANT / Risque ──
            "QUANT_MODE":                    True,     # Zéro latence — désactive gates anti-overtrading
            "QUANT_TP_PCT":                  0.15,     # Cible micro 0.15%
            "QUANT_SL_PCT":                  0.25,     # Perte max 0.25% / trade
            "QUANT_MAX_SPREAD_PCT":          0.0004,   # Bloque si spread > 0.4$ — critique
            "QUANT_LOOP_INTERVAL":           1,        # Boucle 1s
            "DEFAULT_RISK_PERCENT":          0.5,      # Risque conservateur en micro-scalp
            "MAX_RISK_PERCENT":              1.0,
            "LIVERMORE_ENABLED":             False,    # Incompatible QUANT_MODE (entrée pleine immédiate)
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               1.2,      # RR assoupli pour micro-cibles
            "MAX_DAILY_DRAWDOWN_PCT":        2.0,
            "MAX_CONSECUTIVE_LOSSES":        4,

            # ── Trailing stop (verrouillage micro-profits) ──
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        0.8,      # Serre au prix pour capter mèches courtes
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.08,
            "TRAILING_BREAKEVEN_RR":         0.8,

            # ── Brooks ──
            "BROOKS_SIGNAL_BAR_FILTER":      True,
            "BROOKS_SIGNAL_BAR_MIN_BODY":    0.30,     # Corps réduit : accepte le bruit M1
            "BROOKS_ALWAYS_IN_FILTER":       True,
            "BROOKS_ALWAYSIN_FALLBACK":      True,     # Si signal bar rejeté → alwaysin capture le spike
            "BROOKS_ENTRY_BAR_FALLBACK":     True,

            # ── Rejection Recycler (Stop Hunt IA) ──
            "REJECTION_RECYCLER_ENABLED":    True,
            "REJECTION_RECYCLER_POP_MAX":    0.30,     # PoP < 0.30 → inversion contrarian
            "REJECTION_RECYCLER_MIN_RR":     1.2,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   False,    # QUANT_MODE fixe le TP — CPO inutile
            "WFA_AUTO_APPLY":                True,     # Re-calibration Z-Score seuils toutes les 24h
            "WFA_SLTP_ENABLED":              False,    # Incompatible QUANT_MODE

            # ── Session / Kill Zones ──
            "SESSION_ROUTER_ENABLED":        False,
            "TIMING_KILL_ZONE_ENABLED":      True,     # London 07-10h + NY 13-16h UTC
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             False,
            "VOLUME_SPIKE_FILTER_ENABLED":   False,    # QUANT_MODE + Z-Score filtrent déjà
            "VWAP_FILTER_ENABLED":           False,    # Désactivé en QUANT_MODE
            "MIN_SIGNAL_CONFLUENCES":        1,        # Au moins 1 confluence SMC

            # ── Cascade — désactivée (SMC fixe, Z-Score est le filtre) ──
            "CASCADE_FALLBACK_ENABLED":      False,
            "REJECTION_TRAP_ENABLED":        True,
            "REJECTION_TRAP_MIN_CONF":       0.60,

            # ── Panic ──
            "PANIC_MODE":                    "contrarian",

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,
            "REGIME_AUTO_STRATEGY":          False,

            # ── Measured Move — TP fixe QUANT ──
            "MEASURED_MOVE_ENABLED":         False,

            # ── MTF ──
            "MTF_KAMA_ENABLED":              False,
            "MTF_CONFIRMATION_ENABLED":      False,
        },
    },

    # ── 10. OMEGA — ICT × SMC : Liquidité Institutionnelle ───────────────────
    # Fusion des deux lectures de la Smart Money.
    # SMC fournit la structure (OB fresh, FVG, BOS/CHOCH avec volume spike ≥2×).
    # ICT fournit le timing (Kill Zones Londres/NY) et la zone d'entrée OTE (62-79%).
    # Sweep de liquidité obligatoire avant toute entrée → chasse les stops retail détectée.
    # SIGNAL_INVERT_IA : si PoP < 0.30, retournement contrarian pour trader le stop hunt.
    # Livermore 33/33/34% : montée en position progressive sur confirmation institutionnelle.
    # CPO prédit le TP optimal. Risque 1% base, cap 2% pour les setups haute confluence.
    "omega": {
        "label": "Omega (ICT × SMC — Liquidité Institutionnelle)",
        "description": (
            "Fusion ICT + SMC centrée sur les relais de liquidité institutionnelle. "
            "SMC_OB_FRESH_ONLY : seuls les Order Blocks non testés sont valides. "
            "SMC_BOS_VOL_MULT=2.0 : le BOS/CHOCH exige un volume spike ≥2× pour être confirmé. "
            "ICT_OTE_REQUIRES_SWEEP : entrée OTE (Fib 62-79%) conditionée à un sweep préalable. "
            "Kill Zones ICT actives (Londres 07-10h / New York 13-16h UTC). "
            "SIGNAL_INVERT_IA via Rejection Recycler : si PoP < 0.30 → trade le stop hunt inverse. "
            "Livermore 33/33/34% : scaling progressif sur 3 tranches. "
            "CPO adaptatif + MetaLabeling filtre les signaux faibles. "
            "Risque 1% base, plafonné à 2% sur setups haute confluence. "
            "Compatible : smc, ict, supplydemand, abcd, virginpoc."
        ),
        "params": {
            # ── Stratégie ──
            "ACTIVE_STRATEGY":               "smc",    # SMC comme moteur primaire (OB, FVG, Sweep, BOS)
            "ACTIVE_MODE":                   "intraday",
            "HFT_ENABLED":                   False,

            # ── SMC institutionnel ──
            "SMC_OB_FRESH_ONLY":             True,     # Ignore les OBs déjà testés (liquidité épuisée)
            "SMC_BOS_VOL_MULT":              2.0,      # BOS/CHOCH validé uniquement avec volume ≥ 2× moy.

            # ── ICT timing & OTE ──
            "ICT_OTE_REQUIRES_SWEEP":        True,     # Sweep préalable obligatoire avant OTE
            "ICT_SWEEP_LOOKBACK":            10,       # Lookback pour détecter le sweep

            # ── Risque / Sizing ──
            "QUANT_MODE":                    False,    # TP structurel (swing high/low SMC), pas de % fixe
            "QUANT_TP_PCT":                  0.15,     # Fallback uniquement si QUANT_MODE activé manuellement
            "DEFAULT_RISK_PERCENT":          1.0,      # Risque de base : 1% du capital
            "MAX_RISK_PERCENT":              2.0,      # Cap 2% sur setups haute confluence
            "LIVERMORE_ENABLED":             True,     # Scaling 33/33/34%
            "LIVERMORE_TRANCHES":            3,
            "LIVERMORE_WEIGHTS":             [0.33, 0.33, 0.34],
            "LIVERMORE_TRANCHE2_ATR":        0.5,      # Tranche 2 après ≥ 0.5×ATR de profit
            "LIVERMORE_TRANCHE3_ATR":        1.0,      # Tranche 3 après ≥ 1.0×ATR de profit
            "LOT_BOOST_ENABLED":             False,
            "MIN_RISK_REWARD":               2.0,
            "TRAILING_STOP_ENABLED":         True,
            "TRAILING_STOP_ATR_MULT":        1.5,
            "TRAILING_STOP_MIN_PROFIT_PCT":  0.5,
            "TRAILING_BREAKEVEN_RR":         1.0,

            # ── SIGNAL_INVERT_IA — Rejection Recycler (Stop Hunt contrarian) ──
            # Si PoP < 0.30 → signal inversé pour trader la chasse aux stops
            "REJECTION_RECYCLER_ENABLED":    True,
            "REJECTION_RECYCLER_POP_MAX":    0.30,
            "REJECTION_RECYCLER_MIN_RR":     1.5,

            # ── Filtres IA ──
            "METALABELING_ENABLED":          True,
            "METALABELING_POP_THRESHOLD":    0.55,
            "CPO_ENABLED":                   True,     # TP adaptatif par trade (GradientBoosting)
            "WFA_AUTO_APPLY":                False,    # Params Omega calibrés manuellement
            "WFA_SLTP_ENABLED":              False,    # Incompatible CPO (deux systèmes TP)

            # ── Timing ICT Kill Zones ──
            "SESSION_ROUTER_ENABLED":        False,    # Kill Zones gérées par timing_filter
            "TIMING_KILL_ZONE_ENABLED":      True,     # Londres 07-10h + New York 13-16h UTC
            "DEAD_ZONE_ENABLED":             True,
            "SEASONAL_ENABLED":              False,
            "PAIR_SCHEDULE_ENABLED":         True,
            "FRIDAY_CLOSE_ENABLED":          True,

            # ── Filtres signal ──
            "WILL_TELL_ENABLED":             True,     # Vélocité de swing Larry Williams
            "VOLUME_SPIKE_FILTER_ENABLED":   False,    # Désactivé : SMC_BOS_VOL_MULT=2.0 et sweep font déjà ce travail de façon contextuelle
            "VWAP_FILTER_ENABLED":           True,     # Biais directionnel VWAP
            "MIN_SIGNAL_CONFLUENCES":        2,        # Au moins 2 confluences SMC/ICT

            # ── Cascade ──
            "CASCADE_FALLBACK_ENABLED":      False,    # Stratégie fixe smc, cascade inactif
            "REJECTION_TRAP_ENABLED":        True,     # Faux breakout → setup Trap inverse
            "REJECTION_TRAP_MIN_CONF":       0.65,

            # ── Brooks ──
            "BROOKS_SIGNAL_BAR_FILTER":      True,     # Barre signal confirme l'entrée sur OB
            "BROOKS_ALWAYS_IN_FILTER":       False,    # SMC a ses propres filtres directionnels
            "BROOKS_BREAKOUT_MODE_ENABLED":  False,

            # ── Measured Move (OTE Fibonacci + AB=CD) ──
            "MEASURED_MOVE_ENABLED":         True,     # TP institutionnel via projection AB=CD

            # ── MTF / HFT ──
            "MTF_KAMA_ENABLED":              False,
            "HFT_HTF_BIAS_ENABLED":          True,     # H1 TrendValidatorHTF confirme le biais
            "MTF_CONFIRMATION_ENABLED":      True,     # Confirmation HTF → LTF pour les entrées OTE

            # ── Détection de régime ──
            "REGIME_DETECTION_ENABLED":      False,    # Structure SMC suffit, GMM désactivé
            "REGIME_AUTO_STRATEGY":          False,    # Stratégie fixe : smc
        },
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# CONFLITS CONNUS
# Format : (param_A, valeur_A, param_B, valeur_B, message_explicatif)
# Vérifiés à chaque apply_preset pour détecter des configurations invalides.
# ══════════════════════════════════════════════════════════════════════════════

_KNOWN_CONFLICTS: List[tuple] = [
    (
        "QUANT_MODE", True, "CPO_ENABLED", True,
        "CPO_ENABLED remplace QUANT_TP_PCT dynamiquement — deux systèmes de TP coexistent",
    ),
    (
        "QUANT_MODE", True, "LIVERMORE_ENABLED", True,
        "QUANT_MODE impose une entrée pleine — Livermore (scaling) est sans effet",
    ),
    (
        "CPO_ENABLED", True, "WFA_SLTP_ENABLED", True,
        "CPO et WFA_SLTP optimisent tous les deux le TP — conflit de priorité",
    ),
    (
        "ACTIVE_STRATEGY", "hft", "CASCADE_FALLBACK_ENABLED", True,
        "ACTIVE_STRATEGY='hft' est une stratégie fixe — CASCADE_FALLBACK_ENABLED est ignoré "
        "(la cascade ne s'active que si ACTIVE_STRATEGY='auto')",
    ),
    (
        "HFT_ENABLED", True, "METALABELING_ENABLED", True,
        "MetaLabeling (inférence ML) est trop lent pour la boucle HFT 2s",
    ),
    (
        "HFT_ENABLED", True, "REGIME_DETECTION_ENABLED", True,
        "Détection de régime GMM est incompatible avec la boucle HFT 2s",
    ),
    (
        "SESSION_ROUTER_ENABLED", True, "STALKING_KILL_ZONE_REQ", True,
        "Stalking gère ses Kill Zones en interne — Session Router crée un double-filtre",
    ),
    (
        "HFT_DYNAMIC_MODE_ENABLED", True, "HFT_ENABLED", False,
        "HFT_DYNAMIC_MODE_ENABLED est sans effet si HFT_ENABLED = False",
    ),
    (
        "HFT_DYNAMIC_MODE_ENABLED", True, "SESSION_ROUTER_ENABLED", False,
        "Le mode dynamique HFT passe par le Session Router — désactivé = aucun routage",
    ),
    (
        "PANIC_MODE", "contrarian", "SIGNAL_INVERT", True,
        "Double inversion : PanicDetector active SIGNAL_INVERT → signal inversé deux fois",
    ),
    (
        "REGIME_AUTO_STRATEGY", True, "ACTIVE_STRATEGY", "stalking",
        "REGIME_AUTO_STRATEGY écrase silencieusement la stratégie fixe 'stalking'",
    ),
    (
        "REGIME_AUTO_STRATEGY", True, "ACTIVE_STRATEGY", "hft",
        "REGIME_AUTO_STRATEGY écrase silencieusement la stratégie fixe 'hft'",
    ),
    (
        "WFA_AUTO_APPLY", True, "ACTIVE_STRATEGY", "stalking",
        "WFA peut modifier les seuils Stalking (STALKING_*) sans validation manuelle",
    ),
    (
        "REJECTION_RECYCLER_ENABLED", True, "METALABELING_ENABLED", False,
        "Rejection Recycler se base sur le PoP du meta-labeler — désactivé = aucune inversion possible",
    ),
    (
        "SMC_OB_FRESH_ONLY", True, "ACTIVE_STRATEGY", "hft",
        "SMC_OB_FRESH_ONLY est sans effet en mode HFT (hft_strategy ne lit pas les OBs SMC)",
    ),
    (
        "SMC_BOS_VOL_MULT", 2.0, "VOLUME_SPIKE_FILTER_ENABLED", True,
        "Double gate volume redondant : SMC_BOS_VOL_MULT vérifie le volume sur le BOS/CHOCH "
        "avec contexte — VOLUME_SPIKE_FILTER_ENABLED (générique, sans contexte) bloque en plus "
        "tous les signaux SMC/ICT sur volume moyen. Désactiver VOLUME_SPIKE_FILTER_ENABLED avec SMC.",
    ),
    (
        "SMC_HTF_BIAS_ENABLED", True, "SMC_SL_TYPE", "structural",
        "Micro-Burst : SMC_HTF_BIAS_ENABLED injecte le biais H4 pour bloquer les contre-tendances, "
        "mais SMC_SL_TYPE='structural' place le SL sur swing points qui peuvent coïncider avec des "
        "zones retail visibles — utiliser SMC_SL_TYPE='liquidity' pour des SL derrière EQH/EQL.",
    ),
    (
        "STATARB_ZSCORE_ENABLED", True, "ACTIVE_STRATEGY", "hft",
        "Z-Score StatArb calcule une fenêtre de 20 barres M1 — la stratégie HFT a sa propre logique "
        "statarb interne. Les deux couches peuvent générer des signaux contradictoires.",
    ),
    (
        "SMC_SL_TYPE", "liquidity", "SMC_OB_FRESH_ONLY", False,
        "SL derrière EQH/EQL sans filtre OB fresh expose à des OBs déjà testés (liquidité épuisée) "
        "avec un SL microstructurel — combinaison sous-optimale. Activer SMC_OB_FRESH_ONLY=True.",
    ),
]


# ══════════════════════════════════════════════════════════════════════════════
# API PUBLIQUE
# ══════════════════════════════════════════════════════════════════════════════

def check_conflicts(params: Dict[str, Any]) -> List[str]:
    """
    Retourne les messages d'avertissement pour un ensemble de paramètres.
    Vérifie toutes les paires de conflits connus.
    """
    warnings: List[str] = []
    for p_a, v_a, p_b, v_b, msg in _KNOWN_CONFLICTS:
        if params.get(p_a) == v_a and params.get(p_b) == v_b:
            warnings.append(f"⚠️  {p_a}={v_a!r} × {p_b}={v_b!r} → {msg}")
    return warnings


def apply_preset(name: str, config_module=None) -> Dict[str, Any]:
    """
    Applique le preset <name> sur le module config au runtime.

    Paramètres
    ----------
    name          : identifiant du preset (ex: "hft_sniper")
    config_module : module config (importé automatiquement si None)

    Retourne
    --------
    dict avec :
      "label"    : nom humain du preset
      "applied"  : liste des changements effectués ("param : ancien → nouveau")
      "warnings" : liste des conflits détectés (non bloquants)

    Lève
    ----
    ValueError si le nom de preset est inconnu.
    """
    if name not in PRESETS:
        available = ", ".join(PRESETS)
        raise ValueError(
            f"Preset inconnu : '{name}'. "
            f"Disponibles : {available}"
        )

    if config_module is None:
        import config as config_module

    preset = PRESETS[name]
    params = preset["params"]

    # ── Détection des conflits AVANT application ──
    conflicts = check_conflicts(params)
    for msg in conflicts:
        logger.warning(f"[Preset:{name}] {msg}")

    # ── Application ──
    applied: List[str] = []
    for key, new_val in params.items():
        old_val = getattr(config_module, key, "<absent>")
        setattr(config_module, key, new_val)
        if old_val != new_val:
            applied.append(f"{key} : {old_val!r} → {new_val!r}")
            logger.info(f"[Preset:{name}] {key} = {new_val!r}  (était {old_val!r})")

    # ── Enregistrement du preset actif ──
    setattr(config_module, "ACTIVE_PRESET", name)

    n = len(applied)
    logger.info(
        f"[Preset] '{preset['label']}' appliqué — "
        f"{n} paramètre(s) modifié(s), {len(conflicts)} conflit(s) détecté(s)"
    )

    return {
        "label":    preset["label"],
        "applied":  applied,
        "warnings": conflicts,
    }


def list_presets() -> List[Dict[str, str]]:
    """Retourne la liste des presets avec leur nom, label et description."""
    return [
        {
            "name":        name,
            "label":       p["label"],
            "description": p["description"],
        }
        for name, p in PRESETS.items()
    ]


def current_preset(config_module=None) -> str:
    """Retourne le nom du preset actif (chaîne vide si aucun n'a été appliqué)."""
    if config_module is None:
        import config as config_module
    return getattr(config_module, "ACTIVE_PRESET", "")


def preset_diff(name: str, config_module=None) -> List[str]:
    """
    Compare les paramètres du preset <name> avec la config actuelle.
    Retourne la liste des différences sans rien modifier.
    Utile pour prévisualiser un changement de preset.
    """
    if name not in PRESETS:
        raise ValueError(f"Preset inconnu : '{name}'")

    if config_module is None:
        import config as config_module

    params = PRESETS[name]["params"]
    diffs: List[str] = []
    for key, new_val in params.items():
        current = getattr(config_module, key, "<absent>")
        if current != new_val:
            diffs.append(f"{key} : {current!r} → {new_val!r}")
    return diffs
