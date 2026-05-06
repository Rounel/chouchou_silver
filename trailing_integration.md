 Price-lock trail (Chemin 0) — ce qu'il fait exactement                                                                                                                                                                                                                                                                                                                                                                                                                
  Condition d'activation : PRICE_LOCK_TRAIL_ENABLED = True (actif par défaut)                                                                                                                                                       
                                                                                                                                                                                                                                      Logique : À chaque tick/boucle, pour chaque trade ouvert sur la paire :                                                                                                                                                           
                                                                                                                                                                                                                                    
  BUY  : si current_price > entry  →  new_SL = max(SL_actuel, current_price)
  SELL : si current_price < entry  →  new_SL = min(SL_actuel, current_price)

  Ce que ça signifie concrètement :

  ┌────────────────────┬──────┬──────────┬─────────────────────┬─────────────────┐
  │       Étape        │ Prix │ SL avant │       Calcul        │    SL après     │
  ├────────────────────┼──────┼──────────┼─────────────────────┼─────────────────┤
  │ Ouverture          │ 1000 │ 950      │ —                   │ 950             │
  ├────────────────────┼──────┼──────────┼─────────────────────┼─────────────────┤
  │ Prix monte         │ 1025 │ 950      │ max(950, 1025)      │ 1025            │
  ├────────────────────┼──────┼──────────┼─────────────────────┼─────────────────┤
  │ Prix monte encore  │ 1060 │ 1025     │ max(1025, 1060)     │ 1060            │
  ├────────────────────┼──────┼──────────┼─────────────────────┼─────────────────┤
  │ Pullback           │ 1045 │ 1060     │ max(1060, 1045)     │ 1060 (ratchet)  │
  ├────────────────────┼──────┼──────────┼─────────────────────┼─────────────────┤
  │ Pullback touche SL │ 1060 │ 1060     │ déclenche fermeture │ profit sécurisé │
  └────────────────────┴──────┴──────────┴─────────────────────┴─────────────────┘

  Le ratchet : la condition if new_sl > trade.stop_loss garantit que le SL ne recule jamais. Une fois monté à 1060, il ne peut pas redescendre.

  Quand ça ne s'active pas : si le prix est en dessous de l'entrée (trade en perte), la condition current_price > trade.entry est fausse — le SL d'origine reste intact.

  Priorité absolue : le return à la fin du bloc fait que les chemins 1 et 2 ne s'exécutent jamais quand ce chemin est actif.

  ---
  Trailing stop classique (Chemin 2) — ce qu'il fait exactement

  Actif uniquement si PRICE_LOCK_TRAIL_ENABLED = False ET ATR_TRAIL_ENHANCED_ENABLED = False.

  Il a deux phases successives pour chaque trade :

  Phase 1 : Breakeven

  Condition : profit_pct >= TRAILING_BREAKEVEN_RR × (sl_dist / entry)                                                                                                                                                               

  Autrement dit : le profit en % doit atteindre un multiple du RR de départ. Avec TRAILING_BREAKEVEN_RR = 1.0 et Entry=1000, SL=950 → sl_dist=50, sl_dist/entry=5% → activation à +5% de profit (prix=1050).

  Ce qu'il fait : déplace le SL à entry + ATR×0.1 (un micro-buffer au-dessus du point d'entrée). Donc le trade ne peut plus finir en perte.

  Ce déplacement n'est fait qu'une fois (dès que la condition est remplie, il écrase le SL précédent puis la condition reste vraie mais new_sl_be est déjà >= SL donc rien ne bouge plus à cette phase).

  Phase 2 : ATR trail

  Calcul de la distance de trail : trail_dist = ATR × TRAILING_STOP_ATR_MULT (= ATR × 1.5 par défaut).

  Deux sous-cas :

  Sous-cas A — options_model disponible (gamma trail) : appelle options_model.gamma_trailing_stop() qui ajuste la distance de trail selon le régime de volatilité (vol basse → trail plus serré, vol haute → trail plus lâche).     

  Sous-cas B — pas d'options_model : trail simple :
  BUY  : new_SL = current_price - ATR × 1.5
  SELL : new_SL = current_price + ATR × 1.5

  Dans les deux cas, ratchet identique : new_sl > trade.stop_loss pour BUY (le SL ne recule jamais).

  Condition d'entrée dans ce chemin : profit_pct >= TRAILING_STOP_MIN_PROFIT_PCT / 100 = 0.3% de profit minimum avant de commencer à trailer. En dessous de ce seuil, le trade est ignoré à cette itération.

  ---
  Comparaison des deux mécanismes

  ┌───────────────────────────┬─────────────────────────────────────────┬────────────────────────────────┐
  │                           │          Price-lock (Chemin 0)          │      ATR Trail (Chemin 2)      │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ SL placé à                │ current_price exactement                │ current_price − ATR×1.5        │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Espace de respiration     │ Zéro — moindre pullback = sortie        │ ATR×1.5 sous le prix           │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Seuil d'activation        │ Dès 1 pip de profit                     │ +0.3% de profit                │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Phase breakeven           │ Non (SL = prix, donc déjà "breakeven+") │ Oui, déplacé à entry+buffer    │
  Deux sous-cas :

  Sous-cas A — options_model disponible (gamma trail) : appelle options_model.gamma_trailing_stop() qui ajuste la distance de trail selon le régime de volatilité (vol basse → trail plus serré, vol haute → trail plus lâche).     

  Sous-cas B — pas d'options_model : trail simple :
  BUY  : new_SL = current_price - ATR × 1.5
  SELL : new_SL = current_price + ATR × 1.5

  Dans les deux cas, ratchet identique : new_sl > trade.stop_loss pour BUY (le SL ne recule jamais).

  Condition d'entrée dans ce chemin : profit_pct >= TRAILING_STOP_MIN_PROFIT_PCT / 100 = 0.3% de profit minimum avant de commencer à trailer. En dessous de ce seuil, le trade est ignoré à cette itération.

  ---
  Comparaison des deux mécanismes

  ┌───────────────────────────┬─────────────────────────────────────────┬────────────────────────────────┐
  │                           │          Price-lock (Chemin 0)          │      ATR Trail (Chemin 2)      │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ SL placé à                │ current_price exactement                │ current_price − ATR×1.5        │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Espace de respiration     │ Zéro — moindre pullback = sortie        │ ATR×1.5 sous le prix           │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Seuil d'activation        │ Dès 1 pip de profit                     │ +0.3% de profit                │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Phase breakeven           │ Non (SL = prix, donc déjà "breakeven+") │ Oui, déplacé à entry+buffer    │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Adaptatif à la volatilité │ Non                                     │ Oui (ATR, gamma si disponible) │
  ├───────────────────────────┼─────────────────────────────────────────┼────────────────────────────────┤
  │ Risque                    │ Sortie prématurée sur microstructure    │ Plus tolérant aux mèches       │
  └───────────────────────────┴─────────────────────────────────────────┴────────────────────────────────┘

  ---
  Le problème avec le Price-lock tel qu'implémenté

  Le Price-lock place le SL exactement au prix actuel. En pratique, cela veut dire que le moindre pullback d'1 pip déclenche le stop. Sur un marché liquide, le spread seul peut fermer le trade immédiatement après l'activation.  

  C'est extrêmement agressif — probablement trop. Une version plus réaliste serait new_SL = current_price - buffer (ex: ATR×0.2) pour laisser un minimum de respiration tout en sécurisant les gains. Veux-tu que j'ajoute ce buffer
   configurable ?


 Voici ce que ça donne maintenant avec ton exemple (ATR=10, buffer_mult=0.2 → buffer=2) :

  ┌─────────────────┬─────────────────────────────────────┬─────────────────────┐
  │      Prix       │               Calcul                │         SL          │
  ├─────────────────┼─────────────────────────────────────┼─────────────────────┤
  │ 1025            │ max(950, 1025−2) = max(950, 1023)   │ 1023                │
  ├─────────────────┼─────────────────────────────────────┼─────────────────────┤
  │ 1060            │ max(1023, 1060−2) = max(1023, 1058) │ 1058                │
  ├─────────────────┼─────────────────────────────────────┼─────────────────────┤
  │ 1045            │ max(1058, 1045−2) = max(1058, 1043) │ 1058 (ratchet)      │
  ├─────────────────┼─────────────────────────────────────┼─────────────────────┤
  │ Pullback à 1058 │ SL touché                           │ fermeture à +58 pts │
  └─────────────────┴─────────────────────────────────────┴─────────────────────┘

  Le buffer laisse 2 pts (ATR×0.2) de respiration sous le prix — suffisant pour absorber un spread ou une mèche courte, sans laisser trop de profit exposé. Tu peux ajuster PRICE_LOCK_TRAIL_BUFFER_ATR : 0.0 = comportement        
  original (SL collé au prix), 0.5 = plus lâche (demi-ATR de marge).

 dans l'exemple que tu donnes, le prix monte à 1060 donc le SL à aussi monte à 1058 puis le prix descend à 1045 mais pour quoi le SL ne s'active pas à ce moment là ?                                                                                                                                                                                                                                     
● Bonne question. Le SL de 1058 s'active bien quand le prix redescend à 1058 — mais dans mon exemple j'ai écrit "pullback à 1058" comme si le prix tombait directement à 1058 depuis 1060.                                          
  La confusion vient de la ligne du tableau :
                                                                                                                                                                                                                                      | 1045 | max(1058, 1043) | 1058 (ratchet) |
                                                                                                                                                                                                                                    
  Ce que ça dit : le prix est à 1045, le bot calcule 1045 - buffer(2) = 1043, compare avec le SL actuel 1058, garde 1058. Le SL reste à 1058, il ne bouge pas. Mais le trade est toujours ouvert — le prix est à 1045, le SL est à  
  1058, donc...

  le SL a déjà été déclenché avant d'arriver à 1045.

  Le broker ferme le trade dès que le prix touche 1058 (en descente depuis 1060). Le trade ne peut jamais atteindre 1045 parce qu'il est déjà fermé à 1058. La ligne "1045" dans mon tableau est un cas impossible — j'aurais dû    
  m'arrêter à 1058.

  Tableau corrigé :

  ┌────────┬─────────────────┬──────┬─────────────────────────┐
  │  Prix  │     Calcul      │  SL  │          Trade          │
  ├────────┼─────────────────┼──────┼─────────────────────────┤
  │ 1000   │ —               │ 950  │ ouvert                  │
  ├────────┼─────────────────┼──────┼─────────────────────────┤
  │ 1025   │ max(950, 1023)  │ 1023 │ ouvert                  │
  ├────────┼─────────────────┼──────┼─────────────────────────┤
  │ 1060   │ max(1023, 1058) │ 1058 │ ouvert                  │
  ├────────┼─────────────────┼──────┼─────────────────────────┤
  │ ↓ 1058 │ SL touché       │ —    │ fermé, profit = +58 pts │
  ├────────┼─────────────────┼──────┼─────────────────────────┤
  │ ↓ 1045 │ —               │ —    │ trade inexistant        │
  └────────┴─────────────────┴──────┴─────────────────────────┘
