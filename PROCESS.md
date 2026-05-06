 ---
  Ce que fait TRADO quand tu le lances

  Phase 1 — Démarrage (une seule fois)

  Le bot instancie tous ses modules :

  - StrategyEngine — charge les 18 stratégies en RAM, dont maintenant 2 instances ROC métal-spécifiques (XAU à 85e percentile, XAG à 82e)
  - RiskManager — lit la balance du compte broker et l'enregistre comme peak_balance                                                                                                                                                                                                                               
  - TradeExecutor — connexion au broker (MT4/MT5 ou simulé)
  - MetaLabeler — tente de charger un modèle .pkl de méta-labeling IA (s'il existe)
  - CPOptimizer — charge le modèle ML de TP dynamique (s'il existe)
  - PanicDetector — arme le détecteur de capitulation de marché
  - TimingFilter — prépare les Kill Zones ICT et le filtre RSI 50
  - MarketRegimeDetector — prépare le détecteur Dow Theory + GMM
  - Le bot démarre en timeframe M1 (QUANT_MODE = True) avec un scan toutes les 10 secondes

  ---
  Phase 2 — La boucle principale (toutes les 10 secondes)

  Pour chaque paire active (XAUUSD, XAGUSD, etc.), le bot exécute 7 vérifications en séquence avant d'envisager un trade :

  Pour chaque paire :
   ① SL/TP + Trailing Stop   → vérifie les trades ouverts
   ② News Filter             → bloque si annonce dans les 5 min
   ③ Filtre Spread           → skip si spread > 0.08% (QUANT_MAX_SPREAD_PCT)
   ④ Données marché          → charge 200 barres M1 + H1 HTF si stalking
   ⑤ Détection panique       → circuit breaker si RSI + volatilité en capitulation
   ⑥ Détection régime Dow    → peut forcer un override de stratégie
   ⑦ Génération du signal    → appelle StrategyEngine.run()

  ---
  Phase 3 — Ce que fait StrategyEngine.run() (le cerveau)

  C'est ici que toutes tes optimisations entrent en jeu.

  Pour XAUUSD à 14h30 UTC (NY Overlap) :

  1. _auto_select() → détecte is_metal=True + session="overlap"
     → retourne "rocmomentum" comme stratégie primaire
     → utilise self.roc_mom_xau (85e/15e percentile)

  2. roc_mom_xau.generate_signal(df) calcule :
     Score composite = 0.5×ROC(5) + 0.3×ROC(10) + 0.2×ROC(20) × vol_multiplier
     → Signal BUY si score > 85e percentile historique (100 barres)

  3. Si le ROC ne donne pas de signal → cascade Metal NY :
     rocmomentum → volatility → rsimomentum → trap

  4. Dans "trap" : vérifie Bull/Bear Trap ET Smash Day (Standard + Hidden)

  5. _normalize() applique les filtres universels :
     • Brooks Signal Bar (corps ≥ 35%)
     • EMA Slope (pas de range déguisé)
     • Si rejet Brooks → redirect alwaysin
     • Si faux breakout → redirect trap
     • Si marché plat → redirect nr7

  6. Dernier filet : REJECTION_TRAP_ENABLED = True
     → Si tout a échoué, tente un trap counter-signal en sens inverse

  ---
  Phase 4 — Validation finale du signal

  Si un signal valide est produit, 4 filtres supplémentaires :

  1. Meta-Labeler IA — filtre si la probabilité de profit (PoP) < 55%
  2. TimingFilter Strauss — Kill Zone active ? RSI 50 croisé ? Biais intraday favorable ?
  3. RiskManager — calcule la taille de lot, vérifie le drawdown journalier (≤ 3%), le spread
  4. Sentiment NLP — ajuste la confiance ±50% selon les news

  ---
  Phase 5 — Exécution

  TradeExecutor.open_trade(pair, direction, lot, entry, sl, tp)
   → Notification Discord en temps réel

  Trailing Stop actif dès +0.3% de profit :
   Phase 1 : SL déplacé au breakeven
   Phase 2 : trail à 1.0 × ATR derrière le prix (verrouille les gains)

  ---
  Phase 6 — Toutes les 12h (fond de tâche)

  Walk-Forward Auto-Optimisation (WFA_SLTP_ENABLED = True) :
  Teste toutes les combinaisons de TP/SL sur les 1000 dernières barres → applique automatiquement le meilleur couple QUANT_TP_PCT / QUANT_SL_PCT si WFA_AUTO_APPLY = True. Le bot s'auto-calibre sans intervention.

  ---
  Résumé en une phrase

  ▎ TRADO scanne toutes les 10 secondes, détecte la session en cours, choisit la stratégie la plus adaptée à la paire et à l'heure (ROC pour l'Or en NY, S&D en Asie, SMC à Londres), cascades vers une stratégie de secours si aucun signal, recycle les rejets en signaux inverses (Trap/Smash Day), valide via 4
   filtres, et s'auto-optimise TP/SL toutes les 12h.