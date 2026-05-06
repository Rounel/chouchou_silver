 Rapport : Trailing-SL / Trail-lock & Time-TP / Time-SL                                                                                                                                                                            
                                                                                                                                                                                                                                      ---                                                                                                                                                                                                                               
  1. Trailing Stop — architecture à 3 chemins (bot.py:564)                                                                                                                                                                          
                  
  La méthode _apply_trailing_stops() est appelée à chaque tick hors mode ALPHA, avec une priorité stricte (premier chemin applicable court-circuite les suivants) :

  Chemin 0 — Price-lock ratchet (défaut actif)

  Config : PRICE_LOCK_TRAIL_ENABLED = True, PRICE_LOCK_TRAIL_BUFFER_ATR = 0.2                                                                                                                                                       

  Dès qu'un trade est en profit, le SL remonte à current_price − ATR×0.2 (BUY) ou current_price + ATR×0.2 (SELL). Ratchet pur : le SL ne peut qu'avancer, jamais reculer. Ce chemin est actif par défaut et prend la main sur tous  
  les autres.

  Chemin 1 — DynamicRiskTrailing v15.0 (ATR_TRAIL_ENHANCED_ENABLED)

  Config : ATR_TRAIL_ENHANCED_ENABLED = False (désactivé par défaut)

  Délègue à self._dyn_trail.update() qui supporte plusieurs modes : ATR / Structural / MA / Composite. Inactif tant que PRICE_LOCK_TRAIL_ENABLED = True.

  Chemin 2 — Trail inline historique

  Config : TRAILING_STOP_ENABLED = True, TRAILING_STOP_ATR_MULT = 1.5, TRAILING_STOP_MIN_PROFIT_PCT = 0.3, TRAILING_BREAKEVEN_RR = 1.0                                                                                              

  Deux phases :
  - Breakeven : quand profit ≥ 1×SL-distance, SL → entry + buffer (ATR×0.1)
  - ATR trail : SL = current_price − ATR×1.5, ou gamma-trail si options_model disponible

  Inaccessible en pratique tant que le Chemin 0 est actif.

  ---
  2. Trail ALPHA — sortie ultra-rapide (bot.py:719)

  Activé si ALPHA_MODE = True. Remplace le trail standard. 3 phases temporelles (basées sur elapsed / ALPHA_MAX_DURATION_SEC) :

  ┌───────┬───────────────────┬───────────────────────────────┐
  │ Phase │ % du temps écoulé │      Multiplicateur ATR       │
  ├───────┼───────────────────┼───────────────────────────────┤
  │ Early │ 0–40%             │ 0.80 (large, laisse respirer) │
  ├───────┼───────────────────┼───────────────────────────────┤
  │ Mid   │ 40–75%            │ 0.35 (serrage progressif)     │
  ├───────┼───────────────────┼───────────────────────────────┤
  │ Late  │ 75–100%           │ 0.12 (verrouillage max)       │
  └───────┴───────────────────┴───────────────────────────────┘

  - Breakeven : profit ≥ ATR × 0.8 (paires standard) ou ATR × 1.5 (paires volatiles : XAUUSD, XAGUSD, GBPNZD, BTCUSD)
  - Expiration forcée : si elapsed ≥ ALPHA_MAX_DURATION_SEC (20s) → close_trade(reason="alpha_expire")                                                                                                                              

  ---
  3. Midpoint-SL (bot.py:991)

  Config : MIDPOINT_SL_ENABLED = True                                                                                                                                                                                               

  Déclenchement unique par trade : quand le prix atteint le mi-chemin entry→TP, le SL est déplacé à ce niveau (verrouille 50% du gain potentiel). Tracé via trade.midpoint_sl_triggered.

  ---
  4. Time-TP (bot.py:826)

  Config : TIMETP_ENABLED_DEFAULT = False, TIMETP_SECONDS_DEFAULT = 420s, TIMETP_ACTION_DEFAULT = "reduce_to_price"                                                                                                                 

  Désactivé par défaut — commentaire explicite dans config.py:368 : "déclenché = −8 419 $ (PF=0.42) dans le journal".

  Déclenché après timetp_seconds sans atteindre le TP. Actions disponibles :

  ┌─────────────────┬──────────────────────────────────────────────────────────┐
  │     Action      │                          Effet                           │
  ├─────────────────┼──────────────────────────────────────────────────────────┤
  │ reduce_to_price │ TP → prix courant (lock ou cut immédiat au tick suivant) │
  ├─────────────────┼──────────────────────────────────────────────────────────┤
  │ halve           │ Distance entry→TP réduite de 50%                         │
  ├─────────────────┼──────────────────────────────────────────────────────────┤
  │ reduce_to_pct   │ Distance réduite à timetp_tp_cible %                     │
  ├─────────────────┼──────────────────────────────────────────────────────────┤
  │ close           │ Fermeture forcée                                         │
  └─────────────────┴──────────────────────────────────────────────────────────┘

  Filtre optionnel timetp_retrace : ne se déclenche que si le prix a reculé de X% depuis le TP. Marque trade.timetp_triggered = True pour traçabilité journal.

  ---
  5. Time-SL (bot.py:904)

  Config : TIMESL_ENABLED_DEFAULT = True, TIMESL_SECONDS_DEFAULT = 600s, TIMESL_ACTION_DEFAULT = "breakeven"                                                                                                                        

  Actif par défaut comme backstop absolu à 10 min. Actions disponibles :

  ┌─────────────────┬────────────────────────────────────────────┐
  │     Action      │                   Effet                    │
  ├─────────────────┼────────────────────────────────────────────┤
  │ breakeven       │ SL → prix d'entrée                         │
  ├─────────────────┼────────────────────────────────────────────┤
  │ reduce_to_price │ SL → prix courant (dans le sens favorable) │
  ├─────────────────┼────────────────────────────────────────────┤
  │ halve           │ Distance entry→SL réduite de 50%           │
  ├─────────────────┼────────────────────────────────────────────┤
  │ reduce_to_pct   │ Distance réduite à timesl_sl_cible %       │
  ├─────────────────┼────────────────────────────────────────────┤
  │ close           │ Fermeture forcée                           │
  └─────────────────┴────────────────────────────────────────────┘

  Filtre optionnel timesl_advance : ne se déclenche que si le prix a avancé d'au moins X% vers le TP.

  ---
  6. Ordre d'exécution dans la boucle principale (bot.py:462)

  1. ALPHA_MODE ?  → _apply_alpha_exit()    [trail 3-phases + expiration]
     sinon         → _apply_trailing_stops() [chemins 0→1→2]
  2. _apply_time_tp()
  3. _apply_time_sl()
  4. _apply_midpoint_sl()
  5. _apply_dynamic_tp()
  6. check_sl_tp()   ← fermeture effective

  ---
  7. Points d'attention

  ┌───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┬───────────────────────────┐
  │                                                               Problème                                                                │       Localisation        │
  ├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼───────────────────────────┤
  │ PRICE_LOCK_TRAIL court-circuite TRAILING_STOP_ENABLED — le Chemin 2 (avec breakeven + gamma trail) est mort-code en config par défaut │ bot.py:600, config.py:427 │
  ├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼───────────────────────────┤
  │ Time-TP désactivé sur la foi du journal (−8k$) mais l'action reduce_to_price peut être utile en mode intraday court                   │ config.py:368             │
  ├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼───────────────────────────┤
  │ Time-TP et Time-SL s'exécutent même en ALPHA — risque de conflit avec _apply_alpha_exit() qui gère déjà l'expiration                  │ bot.py:484-488            │
  ├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼───────────────────────────┤
  │ TIMETP_SECONDS = 420s mais le commentaire dit "5 min" (= 300s) — incohérence documentation/valeur                                     │ config.py:369             │
  └───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┴───────────────────────────┘