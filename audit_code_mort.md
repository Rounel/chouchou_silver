---                                                                                                                                                                                                                               
  Audit — Code mort du projet                                                                                                                                                                                                          
  ---                                                                                                                                                                                                                               
  🔴 FICHIER ENTIER ORPHELIN (supprimable sans risque)                                                                                                                                                                              

  ┌────────────────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
  │        Fichier         │                                                               Raison                                                               │
  ├────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ timeframe_optimizer.py │ 0 référence dans tout le projet. Contient RegimeTimeframeRouter, TimeframeRecommendation — jamais importés ni utilisés nulle part. │
  └────────────────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

  ---
  🔴 STRATÉGIES DÉSACTIVÉES — imports morts dans strategy_engine.py

  Ces 9 stratégies sont dans DISABLED_STRATEGIES (aucun signal produit, aucun trade possible), mais strategy_engine.py les importe et les instancie quand même à chaque démarrage :

  priceaction / volatility / rocmomentum / abcd / rsimomentum
  hft / alwaysin / meanreversion / nr7

  → Les imports correspondants dans strategy_engine.py et les instanciations de leurs classes peuvent être conditionnés sur strategy not in DISABLED_STRATEGIES, ou simplement supprimés tant qu'elles restent désactivées.

  ---
  🟠 FONCTIONS JAMAIS APPELÉES HORS DE LEUR FICHIER (confirmé)

  risk_management.py — API publique fantôme

  Toutes ces méthodes ont 0 appel externe (bot.py appelle le RiskManager via d'autres méthodes) :

  ┌─────────────────────────────────┬────────────────────────────────────────────────────┐
  │             Méthode             │                       Statut                       │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ calculate_lot_size()            │ définie 1×, jamais appelée                         │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ calculate_lot_size_strategy()   │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ calculate_take_profit()         │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ calculate_alpha_tp()            │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ calculate_quant_tp()            │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ get_scaling_position()          │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ ScalingPosition.remaining_lot() │ 0 appel externe                                    │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ ATRTrailingStop.compute_trail() │ 0 appel externe (remplacé par DynamicRiskTrailing) │
  ├─────────────────────────────────┼────────────────────────────────────────────────────┤
  │ LotBooster.get_multiplier()     │ 0 appel externe                                    │
  └─────────────────────────────────┴────────────────────────────────────────────────────┘

  ict_strategy.py — helpers jamais intégrés dans analyze()

  find_breaker_blocks()   — défini mais jamais appelé, même dans analyze()
  Les 3 autres (find_ote_zone, find_liquidity_pools, detect_judas_swing) sont appelés dans analyze(), donc gardés.

  gold_seasonality.py — méthodes feature-flagged mais flags jamais activés

  get_components()                 — 0 ref extérieure
  get_correlation_bias()           — 0 ref extérieure
  central_bank_accumulation_score()— flag SEASONAL_CB_ACCUMULATION_ENABLED=False
  opportunity_cost_filter()        — flag SEASONAL_OPP_COST_FILTER_ENABLED=False

  timing_filter.py — méthodes publiques jamais appelées de l'extérieur

  is_in_pair_schedule()    — appelée seulement en interne dans allow_trade()
  intraday_bias()          — idem
  confidence_multiplier()  — idem
  mtf_confirm()            — idem
  ema50_pullback_gate()    — idem
  candle_confirm_gate()    — idem
  → Ce sont des helpers internes documentés comme publics. Pas dangereux, mais pourraient être préfixés _ pour clarifier qu'ils ne font pas partie de l'API publique.

  smc_strategy.py

  get_premium_discount()    — 0 appel externe
  detect_liquidity_sweep()  — 0 appel externe (duplique la logique de panic_detector)
  find_eqh_eql()            — 0 appel externe

  market_analysis.py

  calculate_ema()           — wraps pandas ewm(), jamais appelé hors du fichier
  calculate_atr()           — 0 appel externe (chaque module recalcule son propre ATR)
  calculate_kama()          — 0 appel externe
  compute_ema_slope_pct()   — 0 appel externe

  analyse_journal.py

  section_resume() … section_rr_planned()   — fonctions internes à build_report(), pas réellement orphelines
  build_report()                             — lui est appelé par discord_interface.py ✓

  Divers

  dynamic_risk_trailing.active_trade_ids()  — utilitaire debug, jamais appelé
  market_session_orchestrator.batch_context() — convenience, jamais appelée
  market_session_orchestrator.dst_status()   — idem
  strategy_engine.classify_rejection()       — 0 appel externe
  strategy_engine.get_session_strategy()     — 0 appel externe
  strategy_engine.FailedMoveRecycler (class) — instancié dans strategy_engine, 0 ref externe
  presets.check_conflicts()                  — 0 appel (disponible mais jamais utilisé)
  presets.current_preset()                   — 0 appel externe
  hft_strategy.update_kill_switch()          — 0 appel externe
  ml_sentiment.add_training_sample()         — 0 appel externe
  ml_sentiment.cross_validate()             — 0 appel externe
  sentiment_strategy.score_text()           — 0 appel externe
  sentiment_strategy.is_aligned()           — 0 appel externe
  news_filter.fetch_forexfactory_calendar() — 0 appel (XML parser jamais utilisé)
  news_scraper.high_impact_events()         — 0 appel
  performance_tracker.format_trade_notification() — 0 appel

  ---
  🟡 IMPORTS INUTILISÉS PAR FICHIER (nettoyage mécanique, 0 risque)

  ┌───────────────────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
  │          Fichier          │                                                                                Imports à supprimer                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ bot.py                    │ from datetime import time as dtime, from trade_executor import Trade, from datetime import timezone as _tz                                                                         │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ strategy_engine.py        │ from options_model import OptionsModel, from stalking_strategy import StalkingSignal, from mtf_smc_strategy import MTFSMCSignal, from fractal_smc_strategy import FractalSMCSignal │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ config.py                 │ from dataclasses import dataclass, field, from typing import List                                                                                                                  │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ sentiment_strategy.py     │ from ai_sentiment import AISentimentResult, from ml_sentiment import MLSentimentResult                                                                                             │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ smc_strategy.py           │ import numpy as np, from market_analysis import MarketCondition                                                                                                                    │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ ict_strategy.py           │ import numpy as np                                                                                                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ supply_demand_strategy.py │ import numpy as np                                                                                                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ news_filter.py            │ import xml.etree.ElementTree as ET                                                                                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ telegram_interface.py     │ from telegram.ext import MessageHandler, filters                                                                                                                                   │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ ai_sentiment.py           │ import tensorflow as _tf, import torch as _torch                                                                                                                                   │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ optimizer.py              │ import numpy as np                                                                                                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ mtf_smc_strategy.py       │ import numpy as np                                                                                                                                                                 │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ volatility_strategy.py    │ import numpy as np, from dataclasses import field                                                                                                                                  │
  ├───────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ Multiples                 │ from __future__ import annotations, from dataclasses import field, from typing import Optional/Tuple                                                                               │
  └───────────────────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

  ---
  🟡 VARIABLES config.py JAMAIS RÉFÉRENCÉES (35 variables)

  # Jamais lues nulle part (ni config.VAR ni getattr(config, "VAR"))                                                                                                                                                                
  PAIRS_USE_HEDGE_RATIO          # pairs_trading_strategy lit directement PAIRS_USE_HEDGE_RATIO ? À vérifier                                                                                                                        
  STRATEGIES_ENABLED             # non utilisé (le bot lit DISABLED_STRATEGIES)                                                                                                                                                     
  MOMENTUM_SHORT_WINDOW
  MOMENTUM_LONG_WINDOW
  VOL_HV_WINDOW
  RSI_MOM_PERIOD / RSI_MOM_OVERSOLD / RSI_MOM_OVERBOUGHT
  ROC_HIST_WINDOW
  SENTIMENT_BUY_THRESHOLD / SENTIMENT_SELL_THRESHOLD
  ABCD_BC_MIN / ABCD_BC_MAX / ABCD_ATR_TOLERANCE
  GAP_MAX_ATR_MULT / GAP_VOL_MULT
  BACKTEST_START / BACKTEST_END
  WILL_TELL_LOOKBACK / WILL_TELL_WEIGHT
  PA_HTF_PROXIMITY
  SMC_BOS_IMMEDIATE
  MOMENTUM_PULLBACK_ENTRY
  VPOC_LVN_TP_ENABLED
  STALKING_KZ_REQUIRED / STALKING_LEVEL_REQUIRED
  TIMEFRAME_OVERRIDE_AUTO_SELECT
  LIQUIDITY_DETECTOR_ENABLED
  CONFLUENCE_HIGH_PROB_FLAG / CONFLUENCE_OB_ANALYTICS_PTS
  SESSION_ORCH_DST_AUTO          # lu via getattr() non détecté (faux positif probable)                                                                                                                                             
  DYNAMIC_TRAIL_ATR_PERIOD / STRUCTURAL_LB / BE_BUFFER_ATR / MIN_PROFIT_PCT / ATR_WEIGHT / STRUCT_WEIGHT

  Les 6 dernières (DYNAMIC_TRAIL_*) sont des faux positifs — elles sont lues via getattr(config, "...") dans dynamic_risk_trailing.py avec des noms non capturés par l'audit. Les autres sont des vrais morts.

  ---
  Résumé priorisé

  ┌────────────────┬────────────────────────────────────────────────────────────────────────┬──────────────────────────────────┐
  │    Priorité    │                                 Action                                 │              Impact              │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🔴 Immédiat    │ Supprimer timeframe_optimizer.py                                       │ -1 fichier entier                │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🔴 Immédiat    │ Retirer les 9 stratégies désactivées des imports de strategy_engine.py │ -9 imports, démarrage plus léger │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🟠 Court terme │ Supprimer find_breaker_blocks() dans ict_strategy.py                   │ dead code                        │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🟠 Court terme │ Supprimer les 4 méthodes non-appelées dans gold_seasonality.py         │ dead features                    │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🟡 Nettoyage   │ Supprimer tous les imports inutilisés (tableau ci-dessus)              │ lisibilité                       │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ 🟡 Nettoyage   │ Supprimer les ~29 variables config mortes                              │ lisibilité                       │
  ├────────────────┼────────────────────────────────────────────────────────────────────────┼──────────────────────────────────┤
  │ ⚪ Optionnel   │ Préfixer _ les méthodes internes de timing_filter.py                   │ clarté API                       │
  └────────────────┴────────────────────────────────────────────────────────────────────────┴──────────────────────────────────┘
