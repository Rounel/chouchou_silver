Variables d'état dynamiques (mutées à chaque trade)                                                                                                                                                                              
                                                                                                                                                                                                                                     RiskManager (risk_management.py:273-278)                                                                                                                                                                                         
                                                                                                                                                                                                                                   
  ┌────────────────────┬───────────────────────────────────────────────────────────┐
  │      Variable      │                           Role                            │
  ├────────────────────┼───────────────────────────────────────────────────────────┤
  │ consecutive_losses │ Compteur de pertes consécutives — remis à 0 à chaque gain │
  ├────────────────────┼───────────────────────────────────────────────────────────┤
  │ daily_trades       │ Nombre de trades du jour (reset quotidien)                │
  ├────────────────────┼───────────────────────────────────────────────────────────┤
  │ daily_pnl          │ PnL cumulé de la journée                                  │
  ├────────────────────┼───────────────────────────────────────────────────────────┤
  │ peak_balance       │ Plus haut capital atteint (pour le calcul du drawdown)    │
  ├────────────────────┼───────────────────────────────────────────────────────────┤
  │ bot_active         │ Mis à False si le drawdown max est dépassé                │
  └────────────────────┴───────────────────────────────────────────────────────────┘

  LotBooster (risk_management.py:136-137)

  ┌─────────────────────┬───────────────────────────────────────────────────────────────────────────────────────┐
  │      Variable       │                                         Role                                          │
  ├─────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ _profit_since_start │ Profit accumulé depuis le début du monitoring (pour activer le compounding)           │
  ├─────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ _history            │ Deque glissante des N derniers trades (pnl, was_boost_active)                         │
  ├─────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ _boost_active       │ True/False — activé quand profit delta + Kelly ok, désactivé au premier trade perdant │
  └─────────────────────┴───────────────────────────────────────────────────────────────────────────────────────┘

  PerformanceTracker (performance_tracker.py:57)

  ┌──────────┬───────────────────────────────────────────────────────────────────────────────────────┐
  │ Variable │                                         Role                                          │
  ├──────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ trades   │ Liste croissante de tous les trades fermés — sert de base à tous les calculs de stats │
  └──────────┴───────────────────────────────────────────────────────────────────────────────────────┘

  ---
  En pratique, consecutive_losses et _boost_active sont les deux variables qui influencent directement les décisions futures (blocage du bot, multiplicateur de lot). Les autres (daily_pnl, peak_balance, _profit_since_start)    
  alimentent les seuils de protection.

  Tu voulais vérifier quelque chose de précis sur l'une de ces variables ?

✻ Crunched for 37s

❯ c'est quoi le compounding ?                                                                                                                                                                                                                                    
● Le compounding (ou "dynamisation des lots") dans ce bot, c'est le fait d'augmenter automatiquement la taille des positions quand le bot est en profit, plutôt que de garder un lot fixe.                                                                                                                 
  Principe simple
                                                                                                                                                                                                                                     Sans compounding :
  - Trade 1 → 0.10 lot → +50$                                                                                                                                                                                                      
  - Trade 2 → 0.10 lot → +50$                               
  - Trade 3 → 0.10 lot → +50$

  Avec compounding :
  - Trade 1 → 0.10 lot → +50$
  - Trade 2 → 0.15 lot → +75$ (lot augmenté car profit accumulé)
  - Trade 3 → 0.20 lot → +100$ (encore augmenté)

  Le profit génère plus de profit, de façon exponentielle.

  ---
  Comment c'est implémenté ici (LotBooster)

  Le boost ne s'active que si 3 conditions sont réunies simultanément :

  1. Profit delta — le bot a accumulé un certain montant de profit réel depuis le début (_profit_since_start >= BOOST_PROFIT_DELTA)
  2. Critère de Kelly — le Kelly calculé sur les N derniers trades confirme que le risque est justifié (kelly_pct >= BOOST_KELLY_MIN_PCT)
  3. Régime trending — interdit en marché ranging (trop d'allers-retours destructeurs)

  Et il se désactive immédiatement si :
  - Premier trade perdant sous boost → circuit breaker instantané
  - Drawdown journalier dépasse le seuil
  - Le régime bascule en non-trending

  ---
  Le risque

  C'est une arme à double tranchant : en série gagnante, les gains s'accélèrent. Mais si le bot enchaîne des pertes pendant que le boost est actif, les pertes sont aussi amplifiées. C'est pour ça que le circuit breaker
  (_boost_active = False au premier trade perdant) est là.

❯ c'est quoi le PnL ?                                                                                                                                                                                                                                                                                      
● PnL = Profit and Loss (Profit et Perte).                                                                                                                                                                                                                                                                                                                                                                                                                            
  C'est simplement le résultat financier d'un trade :                                                                                                                                                                              
                                                                                                                                                                                                                                     - Trade gagnant → PnL positif (ex: +50$)                                                                                                                                                                                         
  - Trade perdant → PnL négatif (ex: -30$)                                                                                                                                                                                         
                                                            
  ---
  Dans le bot

  # performance_tracker.py:116
  total_pnl = sum(t.pnl for t in closed)

  Le pnl de chaque trade est calculé à la fermeture :
  - Prix de sortie > prix d'entrée sur un BUY → profit
  - Prix de sortie < prix d'entrée sur un SELL → profit
  - Inverse → perte

  Le bot suit plusieurs formes de PnL :

  ┌──────────────────────────┬─────────────────────────────────┐
  │         Métrique         │           Description           │
  ├──────────────────────────┼─────────────────────────────────┤
  │ total_pnl                │ Somme de tous les trades        │
  ├──────────────────────────┼─────────────────────────────────┤
  │ daily_pnl                │ PnL du jour (reset chaque jour) │
  ├──────────────────────────┼─────────────────────────────────┤
  │ best_trade / worst_trade │ Meilleur/pire trade individuel  │
  ├──────────────────────────┼─────────────────────────────────┤
  │ avg_win / avg_loss       │ Gain/perte moyen par trade      │
  └──────────────────────────┴─────────────────────────────────┘

