 Tous les rejets possibles — Pipeline complet                                                                                                                                                                                     
                                                                                                                                                                                                                                     _analyze_and_trade() dans bot.py                                                                                                                                                                                                 
                                                                                                                                                                                                                                   
  ---
  1. Trop de trades ouverts sur la paire

  Condition : len(pair_trades) >= MAX_TRADES_PER_PAIR
  Message log : {pair} — N/M trades ouverts, skip
  Explication : Protection contre la sur-exposition sur une même paire. Si le bot a déjà atteint le nombre max de positions simultanées autorisées, il ne prend pas de nouveau trade.

  ---
  2. Filtre News (blackout économique)

  Condition : news_filter.is_trading_allowed(pair) retourne False
  Message log : {pair} — trading bloqué : {reason}
  Explication : Annonce économique à fort impact prévue (NFP, FOMC, etc.) → le bot suspend le trading N minutes avant/après pour éviter les spikes de volatilité incontrôlable.

  ---
  3. Spread Bid-Ask trop large

  Condition : spread_pct > QUANT_MAX_SPREAD_PCT
  Message log : {pair} — spread trop large (X% > Y%), skip
  Explication : En mode Quant, les TP sont courts (0.05% du capital). Si le spread mange une part trop grande du profit cible, le trade n'est pas rentable mathématiquement.

  ---
  4. Données de marché insuffisantes

  Condition : df is None or len(df) < 50
  Message log : {pair} — données insuffisantes
  Explication : Le broker n'a pas renvoyé assez de bougies historiques pour calculer les indicateurs (EMA, RSI, ATR…). Pas de signal possible.

  ---
  5. Circuit breaker Panic (mode circuit_breaker)

  Condition : panic_detector.check() détecte une panique + PANIC_MODE == "circuit_breaker"
  Message log : alerte Discord + self.running = False
  Explication : Le bot détecte une anomalie de marché extrême (RSI hors norme, volume anormal, sentiment très négatif) → il s'arrête complètement et attend une réactivation manuelle via /panic off.

  ---
  6. Régime de marché PANIC (circuit breaker régime)

  Condition : regime_state.name == "panic" + REGIME_CIRCUIT_BREAKER = True
  Message log : {pair} — trade bloqué (regime PANIC, conf=X%)
  Explication : Le détecteur de régime (Dow Theory + E. Chan) classe le marché en état de capitulation/panique. Différent du panic_detector, c'est une analyse structurelle plus lente.

  ---
  7. Pas de signal stratégie (signal.valid = False)

  Condition : signal.valid == False
  Message log : {pair} — pas de signal : {signal.reason}
  Explication : La stratégie n'a trouvé aucun setup valide. Peut inclure les sous-rejets internes :

  ┌───────────────────┬────────────────────────────────────────────────────────────┐
  │    Sous-rejet     │                           Cause                            │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ Volume Spike gate │ Volume < VOLUME_SPIKE_MIN_MULT × moyenne                   │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ VWAP gate         │ BUY sous le VWAP ou SELL au-dessus                         │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ Confluence gate   │ Pas assez de confirmations (< MIN_SIGNAL_CONFLUENCES)      │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ EMA Slope filter  │ Pente de l'EMA trop plate (< EMA_SLOPE_MIN)                │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ Brooks Signal Bar │ Bougie signal trop petite selon les règles Brooks          │
  ├───────────────────┼────────────────────────────────────────────────────────────┤
  │ Cascade épuisée   │ Les 4 stratégies de cascade ont toutes échoué en mode auto │
  └───────────────────┴────────────────────────────────────────────────────────────┘

  ---
  8. TimingFilter — Dead Zone

  Condition : Heure UTC dans DEAD_ZONE_HOURS_UTC (défaut 10h-13h) + DEAD_ZONE_ENABLED = True
  Message log : {pair} rejeté — dead zone (Xh UTC, nadir liquidite)
  Explication : Creux intraday de liquidité entre la clôture de Londres et l'ouverture de New York. Price action non fiable sur M1/M5. (Exception : si market_structure est fournie, la confiance est juste réduite à ×0.60 sans   
  rejet complet.)

  ---
  9. TimingFilter — Schedule paire hors plage

  Condition : Heure UTC hors de PAIR_SCHEDULE[pair] + PAIR_SCHEDULE_ENABLED = True
  Message log : {pair} rejeté — hors plage schedule paire (Xh UTC)
  Explication : Chaque paire peut avoir une plage horaire autorisée. Ex: USDJPY autorisé uniquement 23h-09h UTC (sessions asiatique + Londres).

  ---
  10. TimingFilter — Hors Kill Zone

  Condition : Pas de session majeure active pour cette paire
  Message log : {pair} rejeté — hors Kill Zone (session=dead)
  Explication : Les Kill Zones ICT (London Open 7h-9h, NY Open 13h-15h, Overlap 13h-16h, Asian 23h-2h) sont les seules fenêtres de liquidité institutionnelle. En dehors, les mouvements sont peu fiables. Les paires agnostiques  
  (XAUUSD, XAGUSD, indices) passent toujours si une session est active.

  ---
  11. TimingFilter — RSI50 gate

  Condition : RSI n'a pas croisé 50 dans la direction du signal (3 dernières barres)
  Message log : {pair} {direction} rejeté — RSI 50 gate
  Explication : Pour un BUY valide, le RSI doit être passé sous 50 puis repassé au-dessus (confirmation de momentum). Pour un SELL, l'inverse. Protège contre les entrées en milieu de range sans momentum. Suspendu
  automatiquement si régime = ranging.

  ---
  12. TimingFilter — MTF non confirmé

  Condition : Direction LTF (EMA9/EMA21) opposée à la direction du signal + MTF_CONFIRMATION_ENABLED = True
  Message log : {pair} {direction} rejeté — MTF non confirmé
  Explication : Le lower timeframe (ex: M1 si signal sur M5) doit être aligné avec le signal. EMA rapide > EMA lente ET prix au-dessus de l'EMA lente pour un BUY.

  ---
  13. TimingFilter — Pullback EMA50 trop loin

  Condition : Prix à plus de EMA50_PULLBACK_PCT de l'EMA50 + EMA50_PULLBACK_ENABLED = True
  Message log : {pair} {direction} rejeté — hors zone pullback EMA50
  Explication : Méthode Strauss : les entrées en continuation optimales se font quand le prix revient tester l'EMA50. Si le prix est déjà trop étendu loin de l'EMA, on attend le retour.

  ---
  14. TimingFilter — Candle confirmation

  Condition : Les N dernières bougies ne progressent pas dans la direction du signal + CANDLE_CONFIRM_ENABLED = True
  Message log : {pair} {direction} rejeté — confirmation N bougies non validée
  Explication : Anti-faux départ : exige que les N dernières bougies soient directionnelles (closes consécutives dans le bon sens) avant d'entrer.

  ---
  15. TimingFilter — Saisonnalité défavorable

  Condition : Score saisonnier < SEASONAL_HARD_BLOCK_THR + SEASONAL_HARD_BLOCK = True
  Message log : {pair} {direction} rejeté — saisonnalité défavorable (score=X)
  Explication : Le module de saisonnalité (mensuelle, jour de semaine, jour du mois) indique que la direction demandée est statistiquement défavorable. Ex: l'or a un biais baissier certains jours du mois.

  ---
  16. TimingFilter — Biais intraday contraire

  Condition : Biais de la paire à cette heure UTC contraire à la direction + min_bias > 0
  Message log : {pair} {direction} rejeté — biais contraire (X.XX)
  Explication : Chaque paire a une table de biais horaire (ex: XAGUSD a un biais haussier à 13h-15h UTC). Si la direction du signal va à l'encontre du biais configuré, le trade est bloqué.

  ---
  17. Meta-Labeler — PoP insuffisant

  Condition : PoP < METALABELING_POP_THRESHOLD (0.55) + METALABELING_ENABLED = True
  Message log : {pair} — signal rejeté par meta-labeler (PoP=X.XX < 0.55)
  Explication : Le modèle RandomForest entraîné sur l'historique des trades estime que ce setup a moins de 55% de chances de gagner → rejet. (Si PoP < 0.30 et Rejection Recycler actif → inversion au lieu du rejet.)

  ---
  18. RiskManager — Bot arrêté (drawdown/pertes consécutives)

  Condition : bot_active == False
  Message log : Trade rejete : Bot arrete (drawdown/pertes consecutives)
  Explication : Le bot s'est auto-arrêté lors d'un check précédent (drawdown total ou série de pertes). Il ne prend plus aucun trade jusqu'à réactivation manuelle.

  ---
  19. RiskManager — Limite journalière de trades

  Condition : daily_trades >= MAX_DAILY_TRADES
  Message log : Trade rejete : Limite journaliere atteinte (N trades)
  Explication : Plafond de trades par jour atteint. Protection anti-overtrading.

  ---
  20. RiskManager — Pertes consécutives

  Condition : consecutive_losses >= MAX_CONSECUTIVE_LOSSES
  Message log : Trade rejete : N pertes consecutives - bot arrete
  Explication : Après N pertes d'affilée, le bot considère que quelque chose ne va pas (régime adverse, bug) et s'arrête. La variable bot_active passe à False.

  ---
  21. RiskManager — Drawdown total

  Condition : (peak_balance - balance) / peak_balance * 100 >= MAX_TOTAL_DRAWDOWN_PCT
  Message log : Trade rejete : Drawdown total X.X% atteint - bot arrete
  Explication : La perte cumulée depuis le plus haut du capital dépasse le seuil absolu configuré → arrêt complet du bot.

  ---
  22. RiskManager — Drawdown journalier

  Condition : daily_pnl / balance * 100 <= -MAX_DAILY_DRAWDOWN_PCT
  Message log : Trade rejete : Drawdown journalier X.X% atteint
  Explication : Perte du jour trop importante → trading suspendu jusqu'au lendemain (reset quotidien).

  ---
  23. RiskManager — RR insuffisant

  Condition : rr < MIN_RISK_REWARD + QUANT_MODE = False
  Message log : Trade rejete : RR X.XX insuffisant (min Y.YY)
  Explication : Le ratio Risque/Récompense du setup est trop faible. Désactivé en mode Quant (le TP est recalculé dynamiquement).

  ---
  Récapitulatif visuel du pipeline

  Trop de trades ouverts        → return
  News blackout                 → return
  Spread trop large             → return
  Données insuffisantes         → return
  Panic circuit breaker         → return + bot off
  Régime PANIC                  → return
  Signal invalide (stratégie)   → return
    └ Volume / VWAP / Confluence / EMA Slope / Brooks / Cascade
  TimingFilter                  → return
    └ Dead zone / Schedule / Kill Zone / RSI50 / MTF / EMA50 / Bougies / Saisonnalité / Biais
  Meta-Labeler PoP              → return (ou inversion si Recycler)
  RiskManager                   → return
    └ Bot off / Limite trades / Pertes consec / DD total / DD jour / RR
