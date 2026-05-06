Optimisations appliquées

1. Stratégies désactivées (config.py)

  7 stratégies perdantes déplacées dans DISABLED_STRATEGIES : priceaction (-1.19M$), volatility (-242k$), rocmomentum (-97k$), abcd, rsimomentum, hft, alwaysin.

  STRATEGIES_ENABLED ne contient plus que les 9 stratégies rentables : smc, ict, mtfsmc, momentum, meanreversion, nr7, supplydemand, trap, stalking.

2. Setup_types bloqués (config.py + strategy_engine.py)

  11 setup_types détruits bloqués à la normalisation du signal : BEARISH_RETEST (-925k$), VOL_SPIKE_REVERSAL, BULLISH_RETEST, PATTERN_SUPPORT, ROC_TOP_PERCENTILE, FVG_RETEST, etc.

3. Filtre heure UTC (strategy_engine.py)

  Heures {0, 1, 3, 4, 5, 8, 9, 13} bloquées dès l'entrée de run() — ces heures cumulent ~-1.7M$.

4. Filtre jour de semaine (strategy_engine.py)

  Mardi et vendredi bloqués — -1.44M$ à eux deux (PF=0.46 et 0.14).

5. Anti-duplication (trade_executor.py)

  Si un trade sur la même paire + direction a été ouvert dans les 30 dernières secondes, le nouvel ordre est ignoré. Corrige la duplication massive observée (11 trades/seconde).
  
 ---                                                                                                                                                                                                                               
  Logique de l'inversion temporelle                                                                                                                                                                                                 
                                                                                                                                                                                                                                      Au lieu de bloquer les créneaux perdants, le bot continue de produire ses signaux normalement, puis les retourne juste avant de les rendre — exactement comme le fait déjà le mode contrarian du PanicDetector.                   
                                                                                                                                                                                                                                    
  Heure 03h UTC → stratégie dit BUY XAUUSD                                                                                                                                                                                        
  → _temporal_invert = True
  → signal retourné : SELL XAUUSD, SL↔TP swappés
  → log : [TemporalInvert] XAUUSD signal inversé → sell (03h UTC)

  Pourquoi ça tient la route :
  - Les créneaux {0h, 1h, 3h, 4h, 5h, 8h, 9h, 13h} et {mardi, vendredi} ont des PF catastrophiques, ce qui signifie que les stratégies produisent systématiquement des signaux dans la mauvaise direction à ces moments. L'inversion
   exploite cet alpha négatif en positif.
  - Le signal NR7 direction="dual" est exempté (entrées symétriques, pas de sens à inverser).
  - La confluence affiche ↩️ Inversion temporelle (03h UTC) pour traçabilité dans les logs et le journal.
  - Toggle via config.TEMPORAL_INVERT_ENABLED = False pour désactiver en un flag.
  Résumé des changements

  Tâche 4 — CSV 19 → 25 colonnes
  - Trade dataclass : +3 champs (inverted, invert_reason, rr_planned) ; 3 champs déjà existants (midpoint_sl_triggered, take_profit_original, dynamic_tp_tier) maintenant exportés
  - StrategySignal dataclass : +2 champs (inverted, invert_reason)
  - _append_csv / _load_history / _CSV_HEADER mis à jour — migration automatique des anciens CSV
  - analyse_journal.py : 2 nouvelles sections (#20 Inversions par type, #21 RR planifié vs résultat)

  Tâche 1 — Setup inversion PF < 0.4
  - INVERT_SETUP_TYPES créé : BEARISH_RETEST, BULLISH_RETEST, PATTERN_SUPPORT, RSI_OVERBOUGHT_CROSS, SPIKE_BULL, ABCD_BULL → inversés au lieu d'être bloqués
  - BLOCKED_SETUP_TYPES allégé aux PF 0.50–0.80 (pas assez fiables pour être inversés)
  - Guard : si la stratégie source est désactivée, blocage au lieu d'inversion

  Tâche 3 — Inversion par paire
  - SIGNAL_INVERT_PAIRS pré-rempli : NZDUSD, NZDJPY, SOLUSD
  - INVERT_PAIRS_ENABLED master switch ajouté
  - invert_reason propagé jusqu'au CSV sur les 3 sites open_trade()                                                                                                                                                                 

  Tâche 2 — Protection temporelle 5/10 min
  - Time-TP activé par défaut à 5 min avec reduce_to_price (verrouille gain ET coupe perte en un seul mécanisme)
  - Time-SL backstop à 10 min avec close (fermeture forcée absolue)
  - Variables câblées depuis config.py — overridables via /timetp et /timesl Discord

config.py: Added PAIR_SL_MIN_ATR = {"XAUUSD": 2.0, "XAGUSD": 2.0} after MOMENTUM_ATR_SL_MULT.
risk_management.py: Injected the floor check just before return TradeParameters(...). When a XAUUSD/XAGUSD SL is tighter than ATR × 2.0, it widens the SL to that minimum, recalculates lot size (same $ risk, wider stop), and 
logs a [RiskMgr] SL élargi bruit: line. Skipped entirely in ALPHA_MODE (that mode already uses ATR × 5.0).

  To adjust the multiplier later, just change the values in PAIR_SL_MIN_ATR — 2.0 means roughly 2× the current ATR distance as the minimum breathing room.
  

Voici l'analyse complète avec les déductions d'optimisation prioritaires.                                                                                                                                                         
                                                                    
  ---                                                                                                                                                                                                                               
  Analyse du rapport — 12 380 trades (24 avril → 5 mai 2026)                                                                                                                                                                                                                                                                                                                                                                                                            
  Vue d'ensemble                                                                                                                                                                                                                    
                  
  Le bot est globalement profitable (+$98,993, PF 1.8, Sharpe 1.3) mais masque des destructions de valeur énormes derrière ses meilleures stratégies. La majorité du PnL vient d'un seul pilier (fractal_smc + GBPJPY), tandis que
  plusieurs composantes sont activement perdantes.

  ---
  1. Stratégies — couper les pertes immédiatement

  ┌───────────────┬───────────────┬─────────┬───────────────────────────────────────────────────────────────┐
  │    Action     │   Stratégie   │   PnL   │                             Motif                             │
  ├───────────────┼───────────────┼─────────┼───────────────────────────────────────────────────────────────┤
  │ ❌ Désactiver │ meanreversion │ -$4,358 │ PF 0.81, avg loss $50 > avg win $36                           │
  ├───────────────┼───────────────┼─────────┼───────────────────────────────────────────────────────────────┤
  │ ❌ Désactiver │ nr7           │ -$2,426 │ PF 0.91, NR7_BEAR seul = -$2,810                              │
  ├───────────────┼───────────────┼─────────┼───────────────────────────────────────────────────────────────┤
  │ ⚠️ Surveiller │ momentum      │ +$5,475 │ PF 1.30 seulement sur 3933 trades — coûteux en frais/slippage │
  ├───────────────┼───────────────┼─────────┼───────────────────────────────────────────────────────────────┤
  │ ⚠️ Surveiller │ ict           │ +$132   │ PF 1.46 sur 292 trades — marginal, ne vaut pas le risque      │
  └───────────────┴───────────────┴─────────┴───────────────────────────────────────────────────────────────┘

  Gains potentiels si désactivation : récupération de ~$6,800 en pertes directes + libération de capital pour les meilleures stratégies.

  ---
  2. Setup types — le NO_SL et SCALE_IN_L2 sont catastrophiques

  C'est la découverte la plus critique du rapport :

  ┌──────────────────────────────────────────────────────────────┬──────────┬──────┐
  │                      Setup à désactiver                      │   PnL    │  PF  │
  ├──────────────────────────────────────────────────────────────┼──────────┼──────┤
  │ FRACTAL_H4_BOS+H1_BOS+M5_EXEC+NO_SL_DIRECTIONAL              │ -$13,647 │ 0.00 │
  ├──────────────────────────────────────────────────────────────┼──────────┼──────┤
  │ FRACTAL_H4_BOS+H1_BOS+M5_EXEC+NO_SL_DIRECTIONAL+SCALE_IN_L2  │ -$11,604 │ 0.01 │
  ├──────────────────────────────────────────────────────────────┼──────────┼──────┤
  │ FRACTAL_H4_BOS+H1_BOS+M1_EXEC+NO_SL_DIRECTIONAL+SCALE_IN_L2  │ -$2,286  │ 0.04 │
  ├──────────────────────────────────────────────────────────────┼──────────┼──────┤
  │ FRACTAL_H4_BOS+H1_BOS+M30_EXEC+NO_SL_DIRECTIONAL+SCALE_IN_L2 │ -$2,076  │ 0.00 │
  ├──────────────────────────────────────────────────────────────┼──────────┼──────┤
  │ FRACTAL_H1_BOS+M5_EXEC+SCALE_IN_L2                           │ -$1,061  │ 0.21 │
  └──────────────────────────────────────────────────────────────┴──────────┴──────┘

  Total détruit : ~$30,674 — soit 31% du PnL total parti dans ces 5 configurations.

  La combinaison NO_SL_DIRECTIONAL + SCALE_IN_L2 est particulièrement toxique : scale-in sans SL sur un trade qui part dans le mauvais sens = perte illimitée. À désactiver dans fractal_smc_strategy.py ou via filtre dans
  strategy_engine.py.

  Les setups gagnants de la même stratégie confirment que le problème est le NO_SL, pas le signal :
  - FRACTAL_H4_BOS+M5_EXEC → PF 26.19, +$53,139
  - FRACTAL_H4_BOS+H1_BOS+M5_EXEC → PF 10.18, +$47,205

  ---
  3. Direction — biais SELL à exploiter, BUY à filtrer

  ┌───────────┬───────────┬──────┬───────┐
  │ Direction │    PnL    │  PF  │  WR   │
  ├───────────┼───────────┼──────┼───────┤
  │ SELL      │ +$118,152 │ 3.16 │ 59.7% │
  ├───────────┼───────────┼──────┼───────┤
  │ BUY       │ -$19,159  │ 0.72 │ 56.8% │
  └───────────┴───────────┴──────┴───────┘

  Le bot perd de l'argent sur chaque trade BUY en moyenne. Ceci peut indiquer :
  - Un biais de marché baissier sur la période (contexte macro)
  - Ou des filtres de confirmation asymétriques (plus stricts pour SELL)

  Action recommandée : activer SIGNAL_INVERT = True globalement, ou ajouter un filtre HTF-bias dans timing_filter.py pour bloquer les BUY quand le H4 est baissier. Vérifier aussi si fractal_smc gère différemment les BOS bullish 
  vs bearish.

  ---
  4. Sessions et heures — couper New York, protéger Asian

  ┌───────────────────┬──────────┬──────┬───────────────────────┐
  │      Session      │   PnL    │  PF  │       Décision        │
  ├───────────────────┼──────────┼──────┼───────────────────────┤
  │ Asian (00–07)     │ +$71,948 │ 2.47 │ ✅ Maximiser les lots │
  ├───────────────────┼──────────┼──────┼───────────────────────┤
  │ London (07–13)    │ +$35,980 │ 1.67 │ ✅ Garder             │
  ├───────────────────┼──────────┼──────┼───────────────────────┤
  │ Overlap (13–16)   │ +$1,124  │ 1.63 │ ✅ Garder             │
  ├───────────────────┼──────────┼──────┼───────────────────────┤
  │ New York (16–21)  │ -$10,241 │ 0.47 │ ❌ Désactiver         │
  ├───────────────────┼──────────┼──────┼───────────────────────┤
  │ Off hours (21–24) │ +$182    │ 8.68 │ Peu de trades, garder │
  └───────────────────┴──────────┴──────┴───────────────────────┘

  Heures critiques à bloquer (ajouter dans timing_filter.py) :

  ┌───────┬──────────┬───────────────┐
  │ Heure │   PnL    │    Action     │
  ├───────┼──────────┼───────────────┤
  │ 01h   │ -$16,179 │ ❌ Bloquer    │
  ├───────┼──────────┼───────────────┤
  │ 20h   │ -$13,954 │ ❌ Bloquer    │
  ├───────┼──────────┼───────────────┤
  │ 17h   │ -$95     │ ⚠️ Surveiller │
  └───────┴──────────┴───────────────┘

  Heures en or à sur-pondérer : 04h (PF 979 !), 02h (PF 9.45), 06h, 12h.

  ---
  5. Paires — couper les perdantes, concentrer sur les gagnantes

  ┌────────────────┬──────────┬─────────────────┐
  │ Paire à couper │   PnL    │       PF        │
  ├────────────────┼──────────┼─────────────────┤
  │ ETHUSD         │ -$11,647 │ 0.38            │
  ├────────────────┼──────────┼─────────────────┤
  │ NZDUSD         │ -$2,437  │ 0.02 (WR 23.6%) │
  ├────────────────┼──────────┼─────────────────┤
  │ EURJPY         │ -$2,024  │ 0.92            │
  ├────────────────┼──────────┼─────────────────┤
  │ AUDJPY         │ -$1,125  │ 0.80            │
  ├────────────────┼──────────┼─────────────────┤
  │ US500          │ -$84     │ 0.23            │
  ├────────────────┼──────────┼─────────────────┤
  │ US30           │ -$30     │ 0.21            │
  ├────────────────┼──────────┼─────────────────┤
  │ EURCAD         │ -$113    │ 0.27            │
  ├────────────────┼──────────┼─────────────────┤
  │ GBPAUD         │ -$80     │ 0.89            │
  └────────────────┴──────────┴─────────────────┘

  ETHUSD seul = -$11,647 sur 383 trades avec avg loss $96 vs avg win $37. Le comportement crypto de ETH est visiblement incompatible avec les stratégies actuelles — probablement fractal_smc mal calibré sur la volatilité ETH.    

  Paires à concentrer / augmenter les lots :
  - GBPJPY (+$85,856, PF 3.90) — génère 87% du PnL total
  - XAUUSD (+$15,548, PF 6.21)
  - USDCHF (PF 9.59), USDCAD (PF 7.40), GBPUSD (PF 6.83)

  ---
  6. Jours — bloquer le dimanche

  ┌──────────┬──────────┬──────┐
  │   Jour   │   PnL    │  PF  │
  ├──────────┼──────────┼──────┤
  │ Monday   │ +$95,456 │ 4.37 │
  ├──────────┼──────────┼──────┤
  │ Tuesday  │ +$2,974  │ 2.91 │
  ├──────────┼──────────┼──────┤
  │ Friday   │ +$12,169 │ 1.16 │
  ├──────────┼──────────┼──────┤
  │ Saturday │ +$2,301  │ 1.49 │
  ├──────────┼──────────┼──────┤
  │ Sunday   │ -$13,908 │ 0.02 │
  └──────────┴──────────┴──────┘

  Dimanche = -$13,908 sur 427 trades avec PF 0.02. Liquidité faible + gaps d'ouverture = comportement des stratégies SMC/fractal non fiable. Bloquer le dimanche dans timing_filter.py.

  ---
  7. Inversions de signal — désactiver les mauvaises

  ┌───────────────────────┬───────────┬──────┬─────────────────────────┐
  │         Type          │    PnL    │  PF  │        Décision         │
  ├───────────────────────┼───────────┼──────┼─────────────────────────┤
  │ Normal (non inversé)  │ +$105,485 │ 3.40 │ ✅ C'est le core        │
  ├───────────────────────┼───────────┼──────┼─────────────────────────┤
  │ Inversé pair          │ -$6,930   │ 0.21 │ ❌ Désactiver           │
  ├───────────────────────┼───────────┼──────┼─────────────────────────┤
  │ Inversé temporal_hour │ -$9,522   │ 0.67 │ ❌ Désactiver           │
  ├───────────────────────┼───────────┼──────┼─────────────────────────┤
  │ Inversé temporal_day  │ +$9,961   │ 1.24 │ ⚠️ Marginal, surveiller │
  └───────────────────────┴───────────┴──────┴─────────────────────────┘

  Les inversions de signal coûtent $16,452 net. Désactiver les inversions par paire et par heure dans discord_interface.py ou strategy_engine.py.

  ---
  8. Time-TP — il détruit de la valeur

  ┌───────────────┬───────────┬──────┐
  │    Time-TP    │    PnL    │  PF  │
  ├───────────────┼───────────┼──────┤
  │ Déclenché     │ -$8,419   │ 0.42 │
  ├───────────────┼───────────┼──────┤
  │ Non déclenché │ +$107,413 │ 1.98 │
  └───────────────┴───────────┴──────┘

  Quand Time-TP coupe un trade avant son TP naturel, ça perd de l'argent. Allonger ou désactiver le TIME_TP dans config.py, surtout pour fractal_smc où les trades < 1 min sont très profitables.

  ---
  9. Durée des trades — les courts gagnent, les longs perdent

  ┌──────────┬───────────┬──────┐
  │  Durée   │    PnL    │  PF  │
  ├──────────┼───────────┼──────┤
  │ < 1 min  │ +$112,213 │ 2.27 │
  ├──────────┼───────────┼──────┤
  │ 1–5 min  │ -$5,263   │ 0.66 │
  ├──────────┼───────────┼──────┤
  │ 5–15 min │ -$7,956   │ 0.60 │
  └──────────┴───────────┴──────┘

  Les trades > 1 minute perdent de l'argent. Cela suggère soit :
  - Des trades qui manquent leur TP et traînent → ajouter un trailing stop agressif après 1 min
  - Le Time-TP à recalibrer pour fermer plus tôt ce qui ne marche pas

  ---
  10. Drawdown — ratio à améliorer

  Le drawdown max est de -$34,572 pour un PnL de +$98,993 → ratio 35%. Compte tenu du Sharpe de 1.3 et du Recovery Factor de 2.87, c'est acceptable mais améliorable. En coupant les setups NO_SL_DIRECTIONAL et les sessions New   
  York / dimanche, le drawdown devrait baisser de ~$25,000 mécaniquement.

  ---
  Récapitulatif des actions prioritaires

  ┌──────────┬────────────────────────────────────────────────────┬────────────────┐
  │ Priorité │                       Action                       │  Gain estimé   │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 1     │ Désactiver tous les setups NO_SL_DIRECTIONAL       │ +$27,300       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 2     │ Désactiver ETHUSD, NZDUSD                          │ +$14,085       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 3     │ Bloquer session New York (16h–21h) + dimanche      │ +$24,150       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 4     │ Bloquer heures 01h et 20h                          │ +$30,133       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟠 5     │ Désactiver meanreversion + nr7                     │ +$6,784        │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟠 6     │ Désactiver inversions pair + temporal_hour         │ +$16,452       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  Le drawdown max est de -$34,572 pour un PnL de +$98,993 → ratio 35%. Compte tenu du Sharpe de 1.3 et du Recovery Factor de 2.87, c'est acceptable mais améliorable. En coupant les setups NO_SL_DIRECTIONAL et les sessions New   
  York / dimanche, le drawdown devrait baisser de ~$25,000 mécaniquement.

  ---
  Récapitulatif des actions prioritaires

  ┌──────────┬────────────────────────────────────────────────────┬────────────────┐
  │ Priorité │                       Action                       │  Gain estimé   │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 1     │ Désactiver tous les setups NO_SL_DIRECTIONAL       │ +$27,300       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 2     │ Désactiver ETHUSD, NZDUSD                          │ +$14,085       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 3     │ Bloquer session New York (16h–21h) + dimanche      │ +$24,150       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🔴 4     │ Bloquer heures 01h et 20h                          │ +$30,133       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟠 5     │ Désactiver meanreversion + nr7                     │ +$6,784        │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟠 6     │ Désactiver inversions pair + temporal_hour         │ +$16,452       │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟠 7     │ Désactiver Time-TP ou l'allonger significativement │ +$8,419        │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟡 8     │ Ajouter filtre directional BUY (HTF bias requis)   │ +?             │
  ├──────────┼────────────────────────────────────────────────────┼────────────────┤
  │ 🟡 9     │ Augmenter les lots sur GBPJPY / Asian / 02h–06h    │ multiplicateur │
  └──────────┴────────────────────────────────────────────────────┴────────────────┘

  Gain théorique si tout appliqué : ~$127,000 supplémentaires sur la même période, soit passer de $99k à ~$226k pour le même nombre de trades — sans modifier les signaux, juste en coupant ce qui perd.

