# PYTHON_API.md — Contrat d'API pour le backend Trado

Ce fichier documente **tout ce que le serveur Python doit exposer** pour que l'interface Next.js fonctionne complètement. L'interface contacte exclusivement `http://localhost:8000` (variable `TRADO_API_URL`). Chaque requête porte le header `X-API-Key: <TRADO_API_KEY>`.

Le framework recommandé est **FastAPI** — il génère automatiquement la doc Swagger sur `/docs`.

---

## Sommaire

1. [Authentification](#authentification)
2. [Démarrage minimal](#démarrage-minimal)
3. [GET /status](#get-status)
4. [POST /command](#post-command)
5. [GET /events (SSE)](#get-events-sse)
6. [GET /trades/open](#get-tradesopen)
7. [GET /trades/history](#get-tradeshistory)
8. [GET /performance](#get-performance)
9. [GET|POST /pairs](#getpost-pairs)
10. [GET|POST /risk](#getpost-risk)
11. [GET /news](#get-news)
12. [GET /ml/status](#get-mlstatus)
13. [POST /backtest](#post-backtest)
14. [GET|POST /hft/config](#getpost-hftconfig)
15. [GET|POST /panic/config](#getpost-panicconfig)
16. [Schémas TypeScript de référence](#schémas-typescript-de-référence)

---

## Authentification

Toutes les routes vérifient le header :

```
X-API-Key: <valeur de TRADO_API_KEY dans .env>
```

Si la clé est vide (dev local), ignorer la vérification. En production, retourner `401` si absente ou invalide.

```python
from fastapi import Header, HTTPException

async def verify_key(x_api_key: str = Header(default="")):
    if TRADO_API_KEY and x_api_key != TRADO_API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized")
```

---

## Démarrage minimal

```python
# main.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Trado API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# ⚠️ En production, remplacer allow_origins par l'URL de déploiement réelle.

# uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

---

## GET /status

Retourne l'état en temps réel du bot.

### Réponse `200`

```json
{
  "active": true,
  "running": true,
  "mode": "intraday",
  "strategy": "auto",
  "broker": "mt5",
  "balance": 10450.75,
  "dailyPnl": 125.30,
  "dailyTrades": 3,
  "consecutiveLosses": 0,
  "peakBalance": 10500.00,
  "panicMode": "off",
  "signalInvert": false,
  "activePairs": ["XAUUSD", "EURUSD", "GBPUSD"],
  "dailyDrawdownPct": -0.8,
  "totalDrawdownPct": -0.5,
  "activePreset": "alpha_mode",
  "alphaMode": true,
  "alphaTargetUsd": 7.5,
  "alphaDurationSec": 20,
  "alphaActiveTrades": 1,
  "cryptoFlowEnabled": false,
  "lastUpdate": "2026-04-18T14:23:01Z"
}
```

| Champ | Type | Description |
|-------|------|-------------|
| `active` | bool | Bot autorisé à trader (non bloqué par circuit breaker) |
| `running` | bool | Boucle principale en cours d'exécution |
| `mode` | `"scalping"│"intraday"│"swing"` | Mode actif |
| `strategy` | voir liste 20 stratégies | Stratégie active |
| `broker` | `"demo"│"mt5"│"binance"│"oanda"` | Broker connecté |
| `balance` | float | Balance actuelle en $ |
| `dailyPnl` | float | PnL du jour (positif = gain) |
| `dailyTrades` | int | Nombre de trades aujourd'hui |
| `consecutiveLosses` | int | Pertes consécutives depuis la dernière victoire |
| `peakBalance` | float | Plus haute balance atteinte (base drawdown total) |
| `panicMode` | `"off"│"circuit_breaker"│"contrarian"` | Mode panic actif |
| `signalInvert` | bool | Signaux inversés (mode contrarian) |
| `activePairs` | string[] | Paires surveillées actuellement |
| `dailyDrawdownPct` | float | DD journalier en % (négatif = perte) |
| `totalDrawdownPct` | float | DD total depuis peakBalance en % |
| `activePreset` | string \| null | Nom du dernier preset appliqué (`null` si aucun) |
| `alphaMode` | bool | Mode ALPHA actif |
| `alphaTargetUsd` | float | Profit cible ALPHA en $ |
| `alphaDurationSec` | int | Durée de vie max ALPHA en secondes |
| `alphaActiveTrades` | int | Nombre de trades ALPHA actuellement ouverts |
| `cryptoFlowEnabled` | bool | Preset crypto_flow actif |
| `lastUpdate` | ISO string | Horodatage de la dernière mise à jour |

---

## POST /command

Exécute une commande sur le bot. Équivalent des slash commands Discord.

### Corps de la requête

```json
{
  "action": "set_mode",
  "params": { "mode": "scalping" }
}
```

### Actions disponibles

| `action` | `params` requis | Description |
|----------|----------------|-------------|
| `start` | — | Démarre le bot |
| `stop` | — | Arrête le bot |
| `resume` | — | Reprend après circuit breaker / DD total |
| `resetdd` | — | Remet le compteur DD journalier à zéro |
| `set_mode` | `{ mode: "scalping"│"intraday"│"swing" }` | Change le mode de trading |
| `set_strategy` | `{ strategy: "<nom>" }` | Change la stratégie active |
| `set_risk` | `{ risk: 1.0 }` | Risque par trade en % |
| `set_timeframe` | `{ timeframe: "M15" }` | Timeframe principal |
| `add_pair` | `{ pair: "XAUUSD" }` | Ajoute une paire active |
| `remove_pair` | `{ pair: "XAUUSD" }` | Retire une paire active |
| `panic_off` | — | Désactive le mode panic |
| `set_panic_mode` | `{ mode: "circuit_breaker"│"contrarian" }` | Force un mode panic |
| `hft_reset` | — | Remet à zéro le DD journalier HFT |
| `ml_retrain` | — | Relance l'entraînement du meta-labeler |
| `cpo_retrain` | — | Relance l'entraînement du modèle CPO |
| `apply_preset` | `{ preset: "scalping_quant"│"hft_sniper"│"stalking_mtf"│"swing_institutional"│"range_mean_reversion"│"crypto_flow"│"alpha_mode"│"trado_velocity"│"omega" }` | Applique un preset complet |
| `set_alpha_mode` | `{ enabled: bool }` | Active / désactive le mode ALPHA |
| `set_alpha_target` | `{ targetUsd: float }` | Modifie le profit cible ALPHA en $ |

### Réponse `200`

```json
{ "ok": true, "message": "Mode scalping activé" }
```

En cas d'erreur :

```json
{ "ok": false, "message": "Description de l'erreur" }
```

---

## GET /events (SSE)

Stream Server-Sent Events multiplexé. L'interface Next.js maintient **une seule connexion** et l'utilise pour mettre à jour tout le store Zustand en temps réel.

### Format SSE

```
data: {"type": "status", "data": { ...BotStatus }}\n\n
data: {"type": "trade_open", "data": { ...OpenTrade }}\n\n
data: {"type": "trade_close", "data": { ...ClosedTrade }}\n\n
data: {"type": "signal", "data": { ...Signal }}\n\n
data: {"type": "rejection", "data": { ...RejectionEvent }}\n\n
data: {"type": "panic", "data": { "triggered": true, "mode": "circuit_breaker", "reason": "RSI<22 + vol×3" }}\n\n
data: {"type": "log", "data": { ...LogEntry }}\n\n
data: {"type": "ping"}\n\n
```

> Le frame `ping` est un heartbeat keep-alive envoyé toutes les ~30 s quand aucun événement n'est produit. L'interface doit l'ignorer silencieusement.

### Headers de réponse

```
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
```

### Exemple FastAPI

```python
from fastapi.responses import StreamingResponse
import asyncio, json

@app.get("/events")
async def events():
    async def generator():
        while True:
            # Lire la queue d'événements du bot
            event = await bot_event_queue.get()
            yield f"data: {json.dumps(event)}\n\n"
    return StreamingResponse(generator(), media_type="text/event-stream")
```

### Types d'événements détaillés

#### `status`
Envoyé à chaque changement d'état (toutes les ~10 s minimum). Données : objet `BotStatus` complet (voir [GET /status](#get-status)).

#### `trade_open`
```json
{
  "id": "uuid",
  "pair": "XAUUSD",
  "direction": "BUY",
  "strategy": "smc",
  "setupType": "OB_BOS",
  "entryPrice": 2345.50,
  "sl": 2335.00,
  "tp": 2366.00,
  "lot": 0.10,
  "openTime": "2026-04-18T14:23:01Z",
  "floatingPnl": 0.0,
  "rr": 2.0
}
```

#### `trade_close`
```json
{
  "id": "uuid",
  "pair": "XAUUSD",
  "direction": "BUY",
  "strategy": "smc",
  "setupType": "OB_BOS",
  "entryPrice": 2345.50,
  "exitPrice": 2366.00,
  "sl": 2335.00,
  "tp": 2366.00,
  "lot": 0.10,
  "openTime": "2026-04-18T14:23:01Z",
  "closeTime": "2026-04-18T15:10:00Z",
  "pnl": 205.00,
  "rr": 2.0,
  "durationMin": 47,
  "closeReason": "tp_hit"
}
```

#### `signal`
```json
{
  "pair": "XAUUSD",
  "direction": "BUY",
  "strategy": "smc",
  "setupType": "OB_BOS",
  "confidence": 0.82,
  "confluences": ["OB_identifié", "BOS_confirmé", "RSI<30"],
  "entry": 2345.50,
  "sl": 2335.00,
  "tp": 2366.00,
  "rr": 2.0,
  "timestamp": "2026-04-18T14:23:01Z"
}
```

#### `rejection`
```json
{
  "pair": "GBPUSD",
  "direction": "SELL",
  "strategy": "ict",
  "reason": "meta_labeler_pop",
  "detail": "PoP=0.42 < seuil 0.55",
  "timestamp": "2026-04-18T14:23:05Z"
}
```

Valeurs possibles pour `reason` :
`max_trades_open` · `news_blackout` · `spread_too_wide` · `insufficient_data` · `panic_circuit_breaker` · `regime_panic` · `no_signal` · `volume_spike_gate` · `vwap_gate` · `confluence_gate` · `ema_slope_filter` · `brooks_signal_bar` · `cascade_exhausted` · `dead_zone` · `schedule_out_of_range` · `kill_zone` · `rsi50_gate` · `mtf_unconfirmed` · `ema50_pullback` · `candle_confirm` · `seasonal_unfavorable` · `intraday_bias` · `meta_labeler_pop` · `risk_bot_stopped` · `daily_trade_limit` · `consecutive_losses` · `total_drawdown` · `daily_drawdown` · `rr_insufficient`

#### `log`
```json
{
  "level": "signal",
  "message": "XAUUSD OB_BOS BUY — confluence 3/3 — PoP 0.82",
  "pair": "XAUUSD",
  "timestamp": "2026-04-18T14:23:01Z"
}
```

`level` : `"info"│"signal"│"trade"│"rejection"│"warning"│"error"│"panic"`

---

## GET /trades/open

Retourne les positions actuellement ouvertes.

### Réponse `200`

```json
[
  {
    "id": "uuid",
    "pair": "XAUUSD",
    "direction": "BUY",
    "strategy": "smc",
    "setupType": "OB_BOS",
    "entryPrice": 2345.50,
    "sl": 2335.00,
    "tp": 2366.00,
    "lot": 0.10,
    "openTime": "2026-04-18T14:23:01Z",
    "floatingPnl": 87.50,
    "rr": 2.0
  }
]
```

---

## GET /trades/history

Journal des trades fermés, paginé et filtrable.

### Query params

| Param | Type | Description |
|-------|------|-------------|
| `pair` | string | Filtre par paire (ex: `XAUUSD`) |
| `strategy` | string | Filtre par stratégie |
| `dateFrom` | ISO date | Filtre depuis cette date |
| `dateTo` | ISO date | Filtre jusqu'à cette date |
| `page` | int (défaut: 1) | Page courante |
| `pageSize` | int (défaut: 50) | Éléments par page |

### Réponse `200`

```json
{
  "trades": [
    {
      "id": "uuid",
      "pair": "XAUUSD",
      "direction": "BUY",
      "strategy": "smc",
      "setupType": "OB_BOS",
      "entryPrice": 2345.50,
      "exitPrice": 2366.00,
      "sl": 2335.00,
      "tp": 2366.00,
      "lot": 0.10,
      "openTime": "2026-04-18T14:00:00Z",
      "closeTime": "2026-04-18T15:10:00Z",
      "pnl": 205.00,
      "rr": 2.0,
      "durationMin": 70
    }
  ],
  "total": 142,
  "page": 1,
  "pageSize": 50
}
```

> Source naturelle : `trades_journal.csv`. Recommandation : charger en mémoire au démarrage, recharger à chaque nouveau trade.

---

## GET /performance

Métriques de performance complètes calculées sur tous les trades fermés.

### Réponse `200`

```json
{
  "stats": {
    "totalTrades": 142,
    "winRate": 0.63,
    "profitFactor": 1.87,
    "expectancy": 45.20,
    "totalPnl": 6418.40,
    "maxDrawdownPct": -6.3,
    "sharpe": 1.42,
    "psr": 0.97,
    "ic": 0.08,
    "ir": 0.72,
    "var95": -312.00,
    "avgWin": 187.50,
    "avgLoss": -92.30,
    "bestTrade": 620.00,
    "worstTrade": -245.00,
    "avgDurationMin": 87,
    "consecutiveLossesMax": 2,
    "consecutiveWinsMax": 7,
    "updatedAt": "2026-04-18T14:23:01Z"
  },
  "equity": [
    { "timestamp": "2026-01-02T09:00:00Z", "balance": 10000.00, "drawdown": 0.0 },
    { "timestamp": "2026-01-02T11:30:00Z", "balance": 10205.00, "drawdown": 0.0 }
  ],
  "byStrategy": [
    {
      "strategy": "smc",
      "trades": 45,
      "winRate": 0.71,
      "pnl": 2840.00,
      "profitFactor": 2.1,
      "avgRr": 2.3
    }
  ],
  "bySetupType": [
    {
      "setupType": "OB_BOS",
      "strategy": "smc",
      "trades": 22,
      "winRate": 0.77,
      "pnl": 1540.00
    }
  ],
  "byPair": [
    {
      "pair": "XAUUSD",
      "trades": 38,
      "winRate": 0.68,
      "pnl": 2210.00
    }
  ]
}
```

> Source naturelle : `performance_stats.json` (stats) + `trades_journal.csv` (equity curve, by strategy/pair).

---

## GET|POST /pairs

### GET — liste des paires actives

```json
["XAUUSD", "EURUSD", "GBPUSD", "USDJPY"]
```

### POST — remplace la liste des paires actives

```json
["XAUUSD", "EURUSD", "GBPJPY"]
```

Réponse : `{ "ok": true, "message": "Paires mises à jour" }`

---

## GET|POST /risk

Paramètres de gestion du risque.

### GET — lecture de la config courante

### POST — mise à jour de la config

```json
{
  "maxDailyDrawdownPct": 3.0,
  "maxTotalDrawdownPct": 10.0,
  "maxConsecutiveLosses": 3,
  "maxDailyTrades": 8,
  "riskPerTrade": 1.0,
  "slAtrMultiplier": 1.5,
  "tpAtrMultiplier": 2.5,
  "trailingEnabled": false,
  "trailingAtrMultiplier": 1.0,
  "trailingActivationRr": 1.0,
  "timeTpEnabled": false,
  "timeTpMinutes": 60,
  "timeSlEnabled": false,
  "timeSlMinutes": 120,
  "dynamicTpEnabled": true,
  "liverscaleEnabled": false,
  "liverscaleMaxEntries": 3,
  "liverscaleRrTrigger": 1.0,
  "cascadeEnabled": false,
  "cascadeMaxEntries": 3,
  "cascadeSpacingAtr": 0.5,
  "hftKillDailyDdPct": 1.0,
  "alphaTargetUsd": 7.5,
  "alphaMaxDurationSec": 20,
  "alphaMaxConcurrent": 3,
  "alphaMaxDailyDdPct": 2.0,
  "alphaMaxConsecLosses": 4,
  "alphaMaxSpreadPct": 0.0004,
  "alphaVolatilePairs": ["XAUUSD", "XAGUSD", "GBPNZD", "BTCUSD"],
  "alphaVolatileSlAtrMult": 1.5,
  "alphaTrailPhase1Pct": 0.40,
  "alphaTrailPhase2Pct": 0.75,
  "alphaTrailEarlyMult": 0.80,
  "alphaTrailMidMult": 0.35,
  "alphaTrailLateMult": 0.12
}
```

| Champ | Description |
|-------|-------------|
| `maxDailyDrawdownPct` | DD journalier max en % → arrêt auto, reprise à minuit UTC |
| `maxTotalDrawdownPct` | DD total max depuis `peakBalance` → reprise manuelle `/resume` |
| `maxConsecutiveLosses` | Pertes consécutives max → reprise manuelle `/resume` |
| `maxDailyTrades` | Trades max par jour (toutes paires confondues) |
| `riskPerTrade` | % du capital risqué par trade |
| `slAtrMultiplier` | SL = `slAtrMultiplier × ATR(14)` |
| `tpAtrMultiplier` | TP fixe = `tpAtrMultiplier × ATR(14)` (ignoré si `dynamicTpEnabled`) |
| `dynamicTpEnabled` | Utilise le modèle CPO (`cpo_model.pkl`) pour calculer le TP |
| `trailingEnabled` | Active le trailing stop |
| `trailingAtrMultiplier` | Taille du trail = `trailingAtrMultiplier × ATR` |
| `trailingActivationRr` | Le trailing se déclenche quand le RR flottant atteint cette valeur |
| `timeTpEnabled` | Force la clôture en profit après `timeTpMinutes` |
| `timeSlEnabled` | Force la clôture en perte après `timeSlMinutes` |
| `liverscaleEnabled` | Pyramiding sur trades gagnants (style Livermore) |
| `liverscaleMaxEntries` | Nombre max d'ajouts de position |
| `liverscaleRrTrigger` | RR flottant à atteindre avant chaque ajout |
| `cascadeEnabled` | DCA (average down) sur trades perdants |
| `cascadeMaxEntries` | Nombre max d'entrées DCA |
| `cascadeSpacingAtr` | Écart entre entrées DCA en multiples d'ATR |
| `hftKillDailyDdPct` | Kill switch DD spécifique au mode HFT |
| `alphaTargetUsd` | Profit cible ALPHA en $ — TP calculé à partir du lot |
| `alphaMaxDurationSec` | Durée de vie max — le trade est clôturé de force après N secondes |
| `alphaMaxConcurrent` | Nombre max de trades ALPHA ouverts simultanément |
| `alphaMaxDailyDdPct` | DD journalier max avant suspension du mode ALPHA |
| `alphaMaxConsecLosses` | Pertes consécutives max avant suspension ALPHA |
| `alphaMaxSpreadPct` | Spread max accepté en fraction du prix (ex: 0.0004 = 0.04%) |
| `alphaVolatilePairs` | Paires avec SL élargi ATR (XAUUSD, XAGUSD, GBPNZD, BTCUSD) |
| `alphaVolatileSlAtrMult` | SL = ATR × mult pour les paires volatiles (défaut 1.5) |
| `alphaTrailPhase1Pct` | Seuil elapsed% pour entrer en phase Mid du trail (défaut 0.40) |
| `alphaTrailPhase2Pct` | Seuil elapsed% pour entrer en phase Late du trail (défaut 0.75) |
| `alphaTrailEarlyMult` | ATR mult trail Early — large, laisse le marché respirer (défaut 0.80) |
| `alphaTrailMidMult` | ATR mult trail Mid — resserrement progressif (défaut 0.35) |
| `alphaTrailLateMult` | ATR mult trail Late — capture max, serrage final (défaut 0.12) |

---

## GET /news

Calendrier économique + sentiment NLP par paire.

### Query params

| Param | Type | Description |
|-------|------|-------------|
| `pair` | string (optionnel) | Filtre la paire analysée pour le sentiment (ex: `XAUUSD`). Défaut : première paire active du bot. |

### Réponse `200`

```json
{
  "events": [
    {
      "id": "evt_001",
      "timestamp": "2026-04-18T14:30:00Z",
      "currency": "USD",
      "title": "Core CPI m/m",
      "impact": "high",
      "actual": null,
      "forecast": "0.3%",
      "previous": "0.4%"
    }
  ],
  "sentiment": [
    {
      "pair": "XAUUSD",
      "score": 0.45,
      "label": "bullish",
      "sources": 12,
      "updatedAt": "2026-04-18T14:00:00Z"
    }
  ]
}
```

| Champ `events` | Description |
|----------------|-------------|
| `impact` | `"high"│"medium"│"low"` |
| `actual` | Valeur réelle publiée (null avant publication) |
| `forecast` | Prévision des analystes |
| `previous` | Valeur précédente |

| Champ `sentiment` | Description |
|-------------------|-------------|
| `score` | Score NLP de -1.0 (très baissier) à +1.0 (très haussier) |
| `label` | `"bullish"│"bearish"│"neutral"` |
| `sources` | Nombre de sources analysées |

> Source : `sentiment_strategy.py` (5 couches NLP). Pour les events, utiliser une API calendrier économique (ex: ForexFactory, Investing.com, ou fichier CSV local).

---

## GET /ml/status

État des modèles ML embarqués.

### Réponse `200`

```json
{
  "metaLabeler": {
    "available": true,
    "trainedAt": "2026-04-15T08:00:00Z",
    "totalSamples": 87,
    "accuracy": 0.71,
    "precision": 0.68,
    "recall": 0.74,
    "f1": 0.71,
    "threshold": 0.55,
    "featureImportance": {
      "rsi": 0.22,
      "atr": 0.18,
      "ema_slope": 0.15,
      "volume_ratio": 0.12,
      "spread": 0.09
    }
  },
  "cpo": {
    "available": true,
    "trainedAt": "2026-04-15T08:00:00Z",
    "totalSamples": 87,
    "mse": 0.042,
    "r2": 0.61,
    "avgPredictedRr": 1.87
  }
}
```

> `available: false` si le fichier `.pkl` n'existe pas encore (< 50 trades). Le champ `totalSamples` permet à l'interface d'afficher la progression vers le seuil de 50.

---

## POST /backtest

Lance un backtest sur l'historique de données.

### Corps de la requête

```json
{
  "strategy": "smc",
  "mode": "intraday",
  "pair": "XAUUSD",
  "dateFrom": "2024-01-01",
  "dateTo": "2024-12-31",
  "riskPerTrade": 1.0,
  "walkForward": false,
  "wfFolds": 5
}
```

### Réponse `200`

```json
{
  "totalTrades": 218,
  "winRate": 0.64,
  "profitFactor": 1.92,
  "sharpe": 1.35,
  "maxDrawdownPct": -7.2,
  "totalPnl": 8420.00,
  "avgRr": 2.1,
  "expectancy": 38.62
}
```

> Cette route peut être longue (plusieurs secondes). L'interface affiche un spinner pendant l'attente. Pas de timeout côté Next.js — assurer que FastAPI ne coupe pas la connexion.

---

## GET|POST /hft/config

Configuration du mode HFT (micro-scalping M1).

### Corps POST / Réponse GET

```json
{
  "enabled": false,
  "maxSpreadPips": 3.0,
  "minVolumeFactor": 1.5,
  "targetRr": 1.2,
  "maxHoldingSeconds": 120,
  "killDailyDdPct": 1.0,
  "pairsAllowed": ["XAUUSD", "EURUSD"]
}
```

| Champ | Description |
|-------|-------------|
| `maxSpreadPips` | Refus du signal si spread > seuil |
| `minVolumeFactor` | Volume tick minimum (× volume moyen) |
| `targetRr` | RR cible pour le TP HFT |
| `maxHoldingSeconds` | Fermeture forcée si trade ouvert depuis plus longtemps |
| `killDailyDdPct` | Arrêt de tous les trades HFT si DD journalier atteint |

---

## GET|POST /panic/config

Seuils du détecteur de panic.

### Corps POST / Réponse GET

```json
{
  "rsiThreshold": 22,
  "volumeMultiplier": 2.5,
  "sentimentThreshold": -0.8,
  "minTriggers": 2,
  "circuitBreakerEnabled": true,
  "contrarianEnabled": true,
  "autoResumeAfterMinutes": 0
}
```

| Champ | Description |
|-------|-------------|
| `rsiThreshold` | Condition 1 : RSI < seuil |
| `volumeMultiplier` | Condition 2 : volume > × moyenne |
| `sentimentThreshold` | Condition 3 : score NLP < seuil |
| `minTriggers` | Nombre de conditions simultanées pour déclencher (`2` sur 3 par défaut) |
| `circuitBreakerEnabled` | Autorise le mode circuit_breaker |
| `contrarianEnabled` | Autorise le mode contrarian |
| `autoResumeAfterMinutes` | `0` = reprise manuelle uniquement (`panic_off`) |

---

## Schémas TypeScript de référence

Les types TypeScript utilisés par l'interface sont les sources de vérité des contrats. Ils se trouvent dans `src/lib/types/` :

| Fichier | Types exportés |
|---------|---------------|
| `bot.ts` | `BotStatus`, `BotCommand`, `CommandResponse`, `BotStreamEvent` |
| `trade.ts` | `OpenTrade`, `ClosedTrade`, `TradesHistoryResponse`, `SetupType` |
| `signal.ts` | `Signal`, `RejectionEvent`, `LogEntry`, `RejectionReason` |
| `performance.ts` | `FullPerformance`, `PerformanceStats`, `EquityPoint`, `StrategyStats` |

---

## Valeurs d'énumération

### Stratégies (21 valeurs)

```
auto  smc  ict  supplydemand  priceaction  momentum  meanreversion
rsimomentum  rocmomentum  volatility  abcd  gap  trap  nr7
virginpoc  hl2  alwaysin  stalking  hft  pairs  sentiment
```

### Presets (9 valeurs)

```
scalping_quant  hft_sniper  stalking_mtf  swing_institutional
range_mean_reversion  crypto_flow  alpha_mode  trado_velocity  omega
```

| Preset | Description courte |
|--------|-------------------|
| `scalping_quant` | Auto-cascade M1, profit fixe QUANT, WFA 12h |
| `hft_sniper` | HFT autonome HA+RSI+Volume, biais H1 injecté |
| `stalking_mtf` | Sniper H1→M1, NR7+Brooks, RR 1:5+ |
| `swing_institutional` | SMC/ICT H4/D1, Livermore scaling, CPO adaptatif |
| `range_mean_reversion` | Bollinger+RSI+VirginPOC, QUANT fixe |
| `crypto_flow` | Réacteur chirurgical 8 cryptos, H1 biais + QUANT M1 0.12% |
| `alpha_mode` | Micro-scalping < 20s, cible 5-10$ / trade |
| `trado_velocity` | HFT hybride session-dynamique + contrarian |
| `omega` | ICT × SMC : OB fresh, sweep obligatoire, BOS volume ≥2×, Livermore 33/33/34% |

### SetupType (valeurs connues)

```
OB_BOS  LIQUIDITY_SWEEP  FVG_RETEST              # SMC
OTE  JUDAS_SWING                                 # ICT
BULLISH_BREAKOUT  BEARISH_BREAKOUT               # Price Action
RSI_OVERSOLD_CROSS  RSI_OVERBOUGHT_CROSS         # RSI
RSI_BULLISH_DIVERGENCE  RSI_BEARISH_DIVERGENCE
ROC_TOP_PERCENTILE  ROC_BOTTOM_PERCENTILE        # ROC
VOL_SPIKE_REVERSAL  VOL_MOMENTUM_BREAKOUT        # Volatility
BOLLINGER_REVERSION                              # Mean Reversion
GAP  GAP_FILL_UP  GAP_FILL_DN  GAP_CONT          # Gap
bull_trap  bear_trap                             # Trap
NR7_BULL  NR7_BEAR                              # NR7
VPOC_SUPPORT  VPOC_RESIST                       # Virgin POC
H2  L2  HL2  SPIKE_BULL  SPIKE_BEAR             # Brooks
STALKING_BULL  STALKING_BEAR                    # Stalking
ABCD_BULL  ABCD_BEAR
momentum_ignition  market_making  statarb        # HFT
PAIRS_TRADE                                     # Pairs
livermore_t1  livermore_t2  livermore_t3        # Livermore
```

---

## Variables d'environnement nécessaires

Côté Next.js (fichier `.env.local`) :

```bash
TRADO_API_URL=http://localhost:8000   # URL du serveur FastAPI
TRADO_API_KEY=mon_secret_api_key      # Laisser vide en dev local
```

Côté Python, lire ces valeurs dans la config FastAPI :

```python
import os
TRADO_API_KEY = os.getenv("TRADO_API_KEY", "")
```
