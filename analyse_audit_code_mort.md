 ---                                                                                                                                                                                                                               
  Verdict : quoi garder, quoi supprimer                                                                                                                                                                                             
                                                                                                                                                                                                                                      ---                                                                                                                                                                                                                               
  timeframe_optimizer.py — GARDER ET INTÉGRER                                                                                                                                                                                       
                                                                                                                                                                                                                                  
  Ce que ça fait : mappe chaque RegimeState vers un timeframe optimal (ex : accumulation → D1/W1, imbalance_bullish → M15/M10, trading_range → H1/M30). Inclut une vérification de compatibilité avec le TF courant.

  Verdict : valeur réelle, pas du doublon.
  Le bot utilise actuellement un TF fixe (M5 scalping, H1 intraday) quelle que soit la structure de marché. Utiliser M15/M10 automatiquement quand le régime détecté est imbalance_bullish ou imbalance_bearish améliore directement
   la précision des entrées SMC/ICT en alignant le timeframe d'exécution sur la microstructure institutionnelle. C'est une feature complète et propre qui attend juste d'être branchée dans bot.py.

  ---
  ict_strategy.py — find_breaker_blocks() — INTÉGRER

  Ce que ça fait : identifie les Order Blocks cassés qui flippent en support/résistance (concept ICT central). La fonction existe, scanne les 5 derniers OB, filtre les "fresh only" via ICT_BREAKER_FRESH_ONLY.

  Verdict : code correct, juste oublié dans analyze().
  L'ICT analyze() intègre Order Blocks, FVG, BOS, CHOCH, Liquidity Sweeps, Judas Swing — mais pas les Breaker Blocks. C'est une confluence de haute valeur en ICT (le BB frais = zone de liquidité institutionnelle non consommée). 
  Il suffit d'appeler self.find_breaker_blocks(df) dans analyze() et d'ajouter son résultat comme confluence.

  ---
  gold_seasonality.py — 4 méthodes orphelines — VERDICT MIXTE

  ┌───────────────────────────────────┬──────────────────┬──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐   
  │              Méthode              │     Verdict      │                                                                                Raison                                                                                │   
  ├───────────────────────────────────┼──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤   
  │ get_components()                  │ Supprimer        │ Pure décomposition debug. Retourne un dict pour log, zero impact trading.                                                                                            │   
  ├───────────────────────────────────┼──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤   
  │ get_correlation_bias()            │ Activer          │ Combine saisonnalité + DXY + spread de taux + risk sentiment. Score composite or [-1,+1]. Logique complète et correcte, bloquée derrière                             │   
  │                                   │                  │ SEASONAL_INTERMARKET_ENABLED=False.                                                                                                                                  │   
  ├───────────────────────────────────┼──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤   
  │ central_bank_accumulation_score() │ Activer          │ Proxy CB via momentum mensuel. Valide conceptuellement (WGC data suggèrent corrélation). Nécessite des données monthly — OK si backtesté d'abord.                    │   
  │                                   │ prudemment       │                                                                                                                                                                      │   
  ├───────────────────────────────────┼──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤   
  │ opportunity_cost_filter()         │ Activer          │ Bloque BUY or quand yield_spread_bias = "gold_negative". C'est la logique yield↔gold standard (taux réels négatifs = or haussier). Bloquée derrière                  │   
  │                                   │                  │ SEASONAL_OPP_COST_FILTER_ENABLED=False.                                                                                                                              │   
  └───────────────────────────────────┴──────────────────┴──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘   

  ---
  smc_strategy.py — méthodes "orphelines" — FAUX POSITIFS

  L'audit s'est trompé ici. detect_liquidity_sweep() est appelée ligne 259 (sweep = self.detect_liquidity_sweep(df)) et find_eqh_eql() ligne 394 — toutes deux via self. donc non détectées par le grep de noms. Ces fonctions sont 
  actives.

  get_premium_discount() en revanche n'est jamais appelée dans generate_signal(). Elle calcule l'Equilibrium (0.5 Fib), OTE low (0.62) et OTE high (0.79). C'est exactement ce que l'ICT utilise pour valider les entrées en zone   
  premium/discount. À intégrer comme confluence SMC : si le prix est dans la zone OTE lors d'un BOS, le score de confluence monte.

  ---
  risk_management.py — API publique — FAUX POSITIFS

  classify_rejection(), get_session_strategy(), et les méthodes de RiskManager sont toutes appelées via self.recycler.classify_rejection(...), self.session_router.get_session_strategy(...),
  self.risk_manager.calculate_lot_size_strategy(...) — le grep sur nom nu rate les appels d'instance. Ce code est actif.

  Exception réelle : ScalingPosition.remaining_lot() — vérification confirmée à 0 appel même interne. Doublon avec le calcul direct sur tranches[filled:].

  ---
  timing_filter.py — méthodes "orphelines" — FAUX POSITIFS

  is_in_pair_schedule(), intraday_bias(), confidence_multiplier(), etc. sont toutes appelées en interne par allow_trade() via self.. Ce sont des helpers d'implémentation de la méthode publique. Rien à supprimer.

  ---
  market_analysis.py — méthodes "orphelines" — FAUX POSITIFS

  calculate_ema(), calculate_atr(), calculate_kama() sont toutes appelées via self.calculate_ema(series, period) etc. dans les méthodes de MarketAnalyzer. Actives.

  compute_ema_slope_pct() — appelée 1 fois dans son propre fichier. Faux positif.

  ---
  strategy_engine.py — FailedMoveRecycler, classify_rejection(), get_session_strategy() — FAUX POSITIFS COMPLETS

  - FailedMoveRecycler : instancié ligne 601, appelé ligne 868. Actif et central au système de recyclage des signaux rejetés.
  - classify_rejection() : appelé ligne 868. Actif.
  - get_session_strategy() : appelé ligne 1139. Actif.

  ---
  strategy_engine.py — imports morts — VRAIS POSITIFS

  from options_model import OptionsModel          # OptionsModel jamais utilisé directement                                                                                                                                         
  from stalking_strategy import StalkingSignal    # type hint uniquement, pas de runtime usage                                                                                                                                      
  from mtf_smc_strategy import MTFSMCSignal       # idem                                                                                                                                                                            
  from fractal_smc_strategy import FractalSMCSignal  # idem                                                                                                                                                                         

  Ces 4 imports chargent les modules (et leurs dépendances) à chaque démarrage sans usage réel. Suppressibles ou à remplacer par TYPE_CHECKING guards.

  ---
  Stratégies dans DISABLED_STRATEGIES — GARDER LES FICHIERS, CONDITIONNER LES IMPORTS

  Les 9 stratégies désactivées (priceaction, volatility, rocmomentum, etc.) sont dans DISABLED_STRATEGIES avec un historique documenté de pertes. Leurs fichiers .py contiennent de la logique réutilisable (ex :
  price_action_strategy.py a des fonctions de détection de patterns utilisées par FailedMoveRecycler via les clés string). Ne pas supprimer les fichiers. En revanche, conditionner leur import dans strategy_engine.py éviterait de
   les charger si jamais nécessaire.

  ---
  Variables config.py non référencées — RÉSUMÉ

  ┌──────────────────────────┬───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┬──────────────────────────────────────────────────┐   
  │        Catégorie         │                                                                   Variables                                                                   │                     Verdict                      │   
  ├──────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────┤   
  │ Doublon fonctionnel      │ STRATEGIES_ENABLED                                                                                                                            │ La logique utilise DISABLED_STRATEGIES, pas la   │   
  │                          │                                                                                                                                               │ liste positive. Supprimer.                       │   
  ├──────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────┤   
  │ Feature-flags de         │ SESSION_ORCH_DST_AUTO, DYNAMIC_TRAIL_* (lus via getattr)                                                                                      │ Faux positifs — actifs.                          │   
  │ features à activer       │                                                                                                                                               │                                                  │   
  ├──────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────┤   
  │ Params de stratégies     │ ABCD_BC_MIN/MAX, GAP_MAX_ATR_MULT, ROC_HIST_WINDOW, RSI_MOM_*                                                                                 │ Garder tant que les stratégies existent, même    │   
  │ désactivées              │                                                                                                                                               │ désactivées.                                     │   
  ├──────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────┤   
  │ Params jamais lus nulle  │ BACKTEST_START/END, WILL_TELL_LOOKBACK/WEIGHT, PA_HTF_PROXIMITY, MOMENTUM_PULLBACK_ENTRY, VPOC_LVN_TP_ENABLED,                                │ Supprimer — paramètres de features jamais        │   
  │ part                     │ STALKING_KZ_REQUIRED/LEVEL_REQUIRED, TIMEFRAME_OVERRIDE_AUTO_SELECT, LIQUIDITY_DETECTOR_ENABLED, CONFLUENCE_HIGH_PROB_FLAG                    │ implémentées.                                    │   
  └──────────────────────────┴───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┴──────────────────────────────────────────────────┘   

  ---
  Récapitulatif décisionnel

  ┌──────────────────────────────────────────────────────────────────────┬────────────────────────────────────────────────────────┐
  │                               Élément                                │                        Décision                        │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ timeframe_optimizer.py                                               │ Intégrer dans bot.py — adapte le TF au régime          │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ ict_strategy.find_breaker_blocks()                                   │ Brancher dans analyze() — confluence ICT manquante     │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ smc_strategy.get_premium_discount()                                  │ Brancher dans generate_signal() — filtre OTE Fibonacci │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ gold_seasonality.get_correlation_bias()                              │ Activer (SEASONAL_INTERMARKET_ENABLED=True)            │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ gold_seasonality.opportunity_cost_filter()                           │ Activer (SEASONAL_OPP_COST_FILTER_ENABLED=True)        │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ gold_seasonality.central_bank_accumulation_score()                   │ Activer après backtest                                 │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ gold_seasonality.get_components()                                    │ Supprimer — debug pur                                  │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ strategy_engine.py — 4 imports morts                                 │ Supprimer ou TYPE_CHECKING                             │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ ScalingPosition.remaining_lot()                                      │ Supprimer — jamais appelé                              │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ config.py — ~12 variables fantômes                                   │ Supprimer                                              │
  ├──────────────────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────┤
  │ Faux positifs (timing_filter, market_analysis, smc, risk_management) │ Ne rien toucher                                        │
  └──────────────────────────────────────────────────────────────────────┴────────────────────────────────────────────────────────┘