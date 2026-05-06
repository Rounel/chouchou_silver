 ---
  setup_type — inventaire complet

  Le champ est une étiquette de sous-setup : il dit non seulement quelle stratégie a généré le signal, mais quel pattern précis à l'intérieur de cette stratégie.

  ---
  SMC (smc_strategy.py)

  ┌─────────────────┬──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
  │   setup_type    │                                                     Déclencheur                                                      │
  ├─────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ OB_BOS          │ Order Block confirmé par un Break of Structure (la clé cassée est la preuve que l'OB est institutionnel)             │
  ├─────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ LIQUIDITY_SWEEP │ Le prix a d'abord balayé les liquidités au-dessus/en-dessous d'un swing, puis est revenu — setup de chasse aux stops │
  ├─────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ FVG_RETEST      │ Fair Value Gap (déséquilibre entre 3 bougies) retesté — entrée dans le gap pour le combler                           │
  └─────────────────┴──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

  ---
  ICT (ict_strategy.py)

  ┌─────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────┐
  │ setup_type  │                                              Déclencheur                                               │
  ├─────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ OTE         │ Optimal Trade Entry — retracement Fibonacci 62–79% sur un swing récent en Kill Zone                    │
  ├─────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────┤
  │ JUDAS_SWING │ Faux mouvement en début de session (manipulation Judas) — spike suivi d'un retournement institutionnel │
  └─────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────┘

  ---
  Price Action (price_action_strategy.py)

  ┌───────────────────────┬───────────────────────────────────────────────────────────────────────────────────────┐
  │      setup_type       │                                      Déclencheur                                      │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ BULLISH_BREAKOUT      │ Cassure haussière d'un niveau S/R identifié                                           │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ BEARISH_BREAKOUT      │ Cassure baissière d'un niveau S/R                                                     │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ BULLISH_RETEST        │ Retour sur un niveau cassé (ancien résistance → support) direction haussière          │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ BEARISH_RETEST        │ Retour sur ancien support → résistance, direction baissière                           │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ PATTERN_SUPPORT       │ Pattern bougie (englobing, doji, pin bar…) exactement sur un niveau support           │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ PATTERN_RESISTANCE    │ Idem sur résistance                                                                   │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ TREND_CONTINUATION    │ Tendance confirmée (EMA + RSI + structure) sans pattern particulier                   │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ COMPRESSION_<BM>      │ Compression Brooks détectée (barres en compression → breakout imminent)               │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ TRAPPED_BULL_TRAP     │ Traders acheteurs piégés au-dessus d'un high — signal SELL contrarian                 │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ TRAPPED_BEAR_TRAP     │ Traders vendeurs piégés sous un low — signal BUY contrarian                           │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ BROOKS_<LABEL>_<type> │ Préfixe ajouté quand les filtres Brooks PA sont actifs (ex: BROOKS_H2_BULLISH_RETEST) │
  ├───────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ NR7_<type>            │ Préfixe ajouté quand le filtre NR7 est actif et la barre est une NR7                  │
  └───────────────────────┴───────────────────────────────────────────────────────────────────────────────────────┘

  ---
  RSI Momentum (rsi_momentum_strategy.py)

  ┌────────────────────────┬─────────────────────────────────────────────────────────────────────────────┐
  │       setup_type       │                                 Déclencheur                                 │
  ├────────────────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ RSI_OVERSOLD_CROSS     │ RSI remonte au-dessus de 30 (croisement depuis oversold)                    │
  ├────────────────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ RSI_OVERBOUGHT_CROSS   │ RSI redescend sous 70 (croisement depuis overbought)                        │
  ├────────────────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ RSI_BULLISH_DIVERGENCE │ Prix fait un lower low mais RSI fait un higher low                          │
  ├────────────────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ RSI_BEARISH_DIVERGENCE │ Prix fait un higher high mais RSI fait un lower high                        │
  ├────────────────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ GREEN_SLOPE_RSI        │ RSI entre 45–60 avec pente positive ET prix au-dessus EMA (momentum propre) │
  └────────────────────────┴─────────────────────────────────────────────────────────────────────────────┘

  ---
  ROC Momentum (roc_momentum_strategy.py)

  ┌───────────────────────┬────────────────────────────────────────────────────────────────────────┐
  │      setup_type       │                              Déclencheur                               │
  ├───────────────────────┼────────────────────────────────────────────────────────────────────────┤
  │ ROC_TOP_PERCENTILE    │ ROC dépasse son 90e percentile sur la fenêtre → momentum fort haussier │
  ├───────────────────────┼────────────────────────────────────────────────────────────────────────┤
  │ ROC_BOTTOM_PERCENTILE │ ROC sous son 10e percentile → momentum fort baissier                   │
  └───────────────────────┴────────────────────────────────────────────────────────────────────────┘

  ---
  Momentum (momentum_strategy.py)

  ┌────────────────┬──────────────────────────────────────────────────────────────────┐
  │   setup_type   │                           Déclencheur                            │
  ├────────────────┼──────────────────────────────────────────────────────────────────┤
  │ SMA_CROSSOVER  │ Croisement SMA rapide / SMA lente                                │
  ├────────────────┼──────────────────────────────────────────────────────────────────┤
  │ ALMA_CROSSOVER │ Idem avec ALMA (Arnaud Legoux Moving Average) — si use_alma=True │
  └────────────────┴──────────────────────────────────────────────────────────────────┘

  ---
  Volatilité (volatility_strategy.py)

  ┌─────────────────────────────┬────────────────────────────────────────────────────────────────────────────────────────┐
  │         setup_type          │                                      Déclencheur                                       │
  ├─────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────┤
  │ VOL_SPIKE_REVERSAL          │ Spike de volatilité extrême → retournement attendu (mean-reversion du vol)             │
  ├─────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────┤
  │ VOL_MOMENTUM_BREAKOUT       │ Vol en expansion avec momentum directionnel fort → continuation                        │
  ├─────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────┤
  │ VOL_MEAN_REVERSION_BUY/SELL │ Vol redescend après excès → retour à la moyenne                                        │
  ├─────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────┤
  │ STRADDLE_BREAKOUT_UP/DOWN   │ Cassure du prix hors de la fourchette straddle synthétique (TP calculé sur les Greeks) │
  └─────────────────────────────┴────────────────────────────────────────────────────────────────────────────────────────┘

  ---
  Mean Reversion (mean_reversion_strategy.py)

  ┌─────────────────────┬─────────────────────────────────────────────────────────────────────────────────────┐
  │     setup_type      │                                     Déclencheur                                     │
  ├─────────────────────┼─────────────────────────────────────────────────────────────────────────────────────┤
  │ BOLLINGER_REVERSION │ Prix touche la bande externe de Bollinger avec RSI extrême — retour vers la moyenne │
  └─────────────────────┴─────────────────────────────────────────────────────────────────────────────────────┘

  ---
  Gap (gap_strategy.py)

  ┌──────────────────────────────────────┬───────────────────────────────────────────────────────────────┐
  │              setup_type              │                          Déclencheur                          │
  ├──────────────────────────────────────┼───────────────────────────────────────────────────────────────┤
  │ GAP / GAP_FILL_UP / GAP_FILL_DN      │ Gap d'ouverture de session → trade dans le sens du comblement │
  ├──────────────────────────────────────┼───────────────────────────────────────────────────────────────┤
  │ GAP_CONT / GAP_CONT_UP / GAP_CONT_DN │ Gap de continuation → trade dans le sens du gap (momentum)    │
  └──────────────────────────────────────┴───────────────────────────────────────────────────────────────┘

  ---
  Trap (trap_strategy.py)

  ┌────────────┬───────────────────────────────────────────────────────────────────────┐
  │ setup_type │                              Déclencheur                              │
  ├────────────┼───────────────────────────────────────────────────────────────────────┤
  │ bull_trap  │ Faux breakout haussier — prix perce un high puis échoue → signal SELL │
  ├────────────┼───────────────────────────────────────────────────────────────────────┤
  │ bear_trap  │ Faux breakout baissier → signal BUY                                   │
  └────────────┴───────────────────────────────────────────────────────────────────────┘

  ---
  NR7 (nr7_strategy.py)

  ┌────────────┬─────────────────────────────────────────────────────────────────────────────┐
  │ setup_type │                                 Déclencheur                                 │
  ├────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ NR7_BULL   │ La barre courante est la plus petite range des 7 dernières + biais haussier │
  ├────────────┼─────────────────────────────────────────────────────────────────────────────┤
  │ NR7_BEAR   │ Idem, biais baissier                                                        │
  └────────────┴─────────────────────────────────────────────────────────────────────────────┘

  ---
  Virgin POC (virgin_poc_strategy.py)

  ┌──────────────┬────────────────────────────────────────────────────────────────────────────┐
  │  setup_type  │                                Déclencheur                                 │
  ├──────────────┼────────────────────────────────────────────────────────────────────────────┤
  │ VPOC_SUPPORT │ Virgin POC non retesté sous le prix actuel → support institutionnel vierge │
  ├──────────────┼────────────────────────────────────────────────────────────────────────────┤
  │ VPOC_RESIST  │ Idem au-dessus → résistance                                                │
  └──────────────┴────────────────────────────────────────────────────────────────────────────┘

  ---
  Brooks / Always-In (brooks_strategy.py)

  ┌───────────────────────────────┬─────────────────────────────────────────────────────────────┐
  │          setup_type           │                         Déclencheur                         │
  ├───────────────────────────────┼─────────────────────────────────────────────────────────────┤
  │ H2 / L2                       │ 2e signal de pullback Brooks (Higher High 2 / Lower Low 2)  │
  ├───────────────────────────────┼─────────────────────────────────────────────────────────────┤
  │ HL2                           │ Signal combiné H2/L2                                        │
  ├───────────────────────────────┼─────────────────────────────────────────────────────────────┤
  │ SPIKE_BULL / SPIKE_BEAR       │ Spike institutionnel — impulsion > 1.5×ATR avec volume      │
  ├───────────────────────────────┼─────────────────────────────────────────────────────────────┤
  │ STALKING_BULL / STALKING_BEAR │ Setup Stalking Ultime : H1 aligné + NR7 + Brooks Signal Bar │
  ├───────────────────────────────┼─────────────────────────────────────────────────────────────┤
  │ ABCD_BULL / ABCD_BEAR         │ Pattern harmonique ABCD confirmé                            │
  └───────────────────────────────┴─────────────────────────────────────────────────────────────┘

  ---
  HFT (hft_strategy.py)

  ┌───────────────────┬─────────────────────────────────────────────────────────────┐
  │    setup_type     │                         Déclencheur                         │
  ├───────────────────┼─────────────────────────────────────────────────────────────┤
  │ momentum_ignition │ HA 3× consécutives + RSI50 + volume spike → impulsion micro │
  ├───────────────────┼─────────────────────────────────────────────────────────────┤
  │ market_making     │ Spread capture en basse volatilité (régime "low_vol")       │
  ├───────────────────┼─────────────────────────────────────────────────────────────┤
  │ statarb           │ Z-Score du spread > 1.8 → retour à la moyenne statistique   │
  └───────────────────┴─────────────────────────────────────────────────────────────┘

  ---
  Pairs Trading

  ┌─────────────┬──────────────────────────────────────────────────────────────────────────────┐
  │ setup_type  │                                 Déclencheur                                  │
  ├─────────────┼──────────────────────────────────────────────────────────────────────────────┤
  │ PAIRS_TRADE │ Z-Score du spread entre deux paires dépasse le seuil → arbitrage statistique │
  └─────────────┴──────────────────────────────────────────────────────────────────────────────┘

  ---
  Livermore (dans bot.py)

  ┌──────────────┬─────────────────────────────────────────────────────┐
  │  setup_type  │                     Déclencheur                     │
  ├──────────────┼─────────────────────────────────────────────────────┤
  │ livermore_t1 │ Première tranche du scaling-in (entrée initiale)    │
  ├──────────────┼─────────────────────────────────────────────────────┤
  │ livermore_t2 │ Deuxième tranche déclenchée après avance de 0.5×ATR │
  ├──────────────┼─────────────────────────────────────────────────────┤
  │ livermore_t3 │ Troisième tranche après 1.0×ATR                     │
  └──────────────┴─────────────────────────────────────────────────────┘

  ---
  Note sur le CSV : setup_type est vide ("") pour les signaux de stratégies dont la condition d'entrée n'a pas matché (trades rejetés qui se sont quand même retrouvés dans le journal) ou pour les anciens trades avant que le     
  champ soit systématisé.