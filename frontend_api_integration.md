# Frontend API Integration — Trado

Guide complet pour intégrer le backend FastAPI Trado dans une interface Next.js.
Source de vérité : `PYTHON_API.md`. Ce fichier documente les **patterns d'intégration** côté frontend.

---

## Sommaire

1. [Configuration de l'environnement](#1-configuration-de-lenvironnement)
2. [Client HTTP de base](#2-client-http-de-base)
3. [Types TypeScript](#3-types-typescript)
4. [Endpoints par fonctionnalité](#4-endpoints-par-fonctionnalité)
5. [SSE — Connexion temps réel](#5-sse--connexion-temps-réel)
6. [Store Zustand recommandé](#6-store-zustand-recommandé)
7. [Mode ALPHA — UI spécifique](#7-mode-alpha--ui-spécifique)
8. [Preset Crypto-Flow — UI spécifique](#8-preset-crypto-flow--ui-spécifique)
9. [Gestion des erreurs](#9-gestion-des-erreurs)
10. [Valeurs d'énumération](#10-valeurs-dénumération)

---

## 1. Configuration de l'environnement

```bash
# .env.local (Next.js)
TRADO_API_URL=http://localhost:8000
TRADO_API_KEY=                        # Laisser vide en dev local
```

```ts
// src/lib/config.ts
export const API_URL  = process.env.TRADO_API_URL ?? "http://localhost:8000";
export const API_KEY  = process.env.TRADO_API_KEY ?? "";
```

---

## 2. Client HTTP de base

```ts
// src/lib/api/client.ts
import { API_URL, API_KEY } from "@/lib/config";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(API_KEY ? { "X-API-Key": API_KEY } : {}),
      ...init.headers,
    },
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body.detail ?? res.statusText);
  }
  return res.json() as Promise<T>;
}

export const api = {
  get:    <T>(path: string)                      => request<T>(path),
  post:   <T>(path: string, body: unknown)       => request<T>(path, { method: "POST", body: JSON.stringify(body) }),
  put:    <T>(path: string, body: unknown)       => request<T>(path, { method: "PUT",  body: JSON.stringify(body) }),
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}
```

---

## 3. Types TypeScript

Fichiers à placer dans `src/lib/types/` :

### `bot.ts`

```ts
export type BrokerType    = "demo" | "mt5" | "binance" | "oanda";
export type TradingMode   = "scalping" | "intraday" | "swing";
export type PanicMode     = "off" | "circuit_breaker" | "contrarian";
export type PresetName    = "scalping_quant" | "hft_sniper" | "stalking_mtf"
                          | "swing_institutional" | "range_mean_reversion"
                          | "crypto_flow" | "alpha_mode" | "trado_velocity"
                          | "omega";

export interface BotStatus {
  active:            boolean;
  running:           boolean;
  mode:              TradingMode;
  strategy:          string;
  broker:            BrokerType;
  balance:           number;
  dailyPnl:          number;
  dailyTrades:       number;
  consecutiveLosses: number;
  peakBalance:       number;
  panicMode:         PanicMode;
  signalInvert:      boolean;
  activePairs:       string[];
  dailyDrawdownPct:  number;
  totalDrawdownPct:  number;
  activePreset:      PresetName | null;
  alphaMode:         boolean;
  alphaTargetUsd:    number;
  alphaDurationSec:  number;
  alphaActiveTrades: number;
  cryptoFlowEnabled: boolean;
  lastUpdate:        string; // ISO
}

export interface BotCommand {
  action: string;
  params?: Record<string, unknown>;
}

export interface CommandResponse {
  ok:      boolean;
  message: string;
}

export type BotStreamEvent =
  | { type: "status";      data: BotStatus }
  | { type: "trade_open";  data: OpenTrade }
  | { type: "trade_close"; data: ClosedTrade }
  | { type: "signal";      data: Signal }
  | { type: "rejection";   data: RejectionEvent }
  | { type: "panic";       data: PanicEvent }
  | { type: "log";         data: LogEntry }
  | { type: "ping" };   // heartbeat keep-alive toutes les 30s — à ignorer
```

### `trade.ts`

```ts
export type TradeDirection = "BUY" | "SELL";

export interface OpenTrade {
  id:          string;
  pair:        string;
  direction:   TradeDirection;
  strategy:    string;
  setupType:   string;
  entryPrice:  number;
  sl:          number;
  tp:          number;
  lot:         number;
  openTime:    string; // ISO
  floatingPnl: number;
  rr:          number;
}

export interface ClosedTrade extends OpenTrade {
  exitPrice:   number | null;
  closeTime:   string | null; // ISO
  pnl:         number | null;
  durationMin: number | null;
  closeReason: string | null;
}

export interface TradesHistoryResponse {
  trades:   ClosedTrade[];
  total:    number;
  page:     number;
  pageSize: number;
}
```

### `signal.ts`

```ts
export interface Signal {
  pair:         string;
  direction:    "BUY" | "SELL";
  strategy:     string;
  setupType:    string;
  confidence:   number;
  confluences:  string[];
  entry:        number;
  sl:           number;
  tp:           number;
  rr:           number;
  timestamp:    string;
}

export interface RejectionEvent {
  pair:      string;
  direction: "BUY" | "SELL";
  strategy:  string;
  reason:    RejectionReason;
  detail:    string;
  timestamp: string;
}

export type RejectionReason =
  | "max_trades_open" | "news_blackout" | "spread_too_wide" | "insufficient_data"
  | "panic_circuit_breaker" | "regime_panic" | "no_signal" | "volume_spike_gate"
  | "vwap_gate" | "confluence_gate" | "ema_slope_filter" | "brooks_signal_bar"
  | "cascade_exhausted" | "dead_zone" | "schedule_out_of_range" | "kill_zone"
  | "rsi50_gate" | "mtf_unconfirmed" | "ema50_pullback" | "candle_confirm"
  | "seasonal_unfavorable" | "intraday_bias" | "meta_labeler_pop"
  | "risk_bot_stopped" | "daily_trade_limit" | "consecutive_losses"
  | "total_drawdown" | "daily_drawdown" | "rr_insufficient"
  | "alpha_max_concurrent" | "alpha_spread_too_wide" | "alpha_daily_dd";

export interface PanicEvent {
  triggered: boolean;
  mode:      "circuit_breaker" | "contrarian";
  reason:    string;
}

export type LogLevel = "info" | "signal" | "trade" | "rejection" | "warning" | "error" | "panic";

export interface LogEntry {
  level:     LogLevel;
  message:   string;
  pair?:     string;
  timestamp: string;
}
```

### `performance.ts`

```ts
export interface PerformanceStats {
  totalTrades:          number;
  winRate:              number;
  profitFactor:         number;
  expectancy:           number;
  totalPnl:             number;
  maxDrawdownPct:       number;
  sharpe:               number;
  psr:                  number;
  ic:                   number;
  ir:                   number;
  var95:                number;
  avgWin:               number;
  avgLoss:              number;
  bestTrade:            number;
  worstTrade:           number;
  avgDurationMin:       number;
  consecutiveLossesMax: number;
  consecutiveWinsMax:   number;
  updatedAt:            string;
}

export interface EquityPoint {
  timestamp: string;
  balance:   number;
  drawdown:  number;
}

export interface StrategyStats {
  strategy:     string;
  trades:       number;
  winRate:      number;
  pnl:          number;
  profitFactor: number;
  avgRr:        number;
}

export interface FullPerformance {
  stats:       PerformanceStats;
  equity:      EquityPoint[];
  byStrategy:  StrategyStats[];
  bySetupType: { setupType: string; strategy: string; trades: number; winRate: number; pnl: number }[];
  byPair:      { pair: string; trades: number; winRate: number; pnl: number }[];
}
```

---

## 4. Endpoints par fonctionnalité

### Statut du bot

```ts
// Polling fallback (si SSE indisponible)
import { api } from "@/lib/api/client";
import type { BotStatus } from "@/lib/types/bot";

export const getStatus = () => api.get<BotStatus>("/status");
```

### Envoyer une commande

```ts
import type { BotCommand, CommandResponse } from "@/lib/types/bot";

export const sendCommand = (cmd: BotCommand) =>
  api.post<CommandResponse>("/command", cmd);

// ── Cycle de vie ──────────────────────────────────────────────────
sendCommand({ action: "start" });
sendCommand({ action: "start", params: { mode: "scalping", strategy: "smc", risk: 1.0, timeframe: "M5", pair: "XAUUSD", invert: false } });
sendCommand({ action: "stop" });
sendCommand({ action: "resume" });      // réactive après panic/arrêt
sendCommand({ action: "resetdd" });     // remet à zéro le drawdown quotidien

// ── Configuration ─────────────────────────────────────────────────
sendCommand({ action: "set_mode",      params: { mode: "scalping" } });          // "scalping" | "intraday" | "swing"
sendCommand({ action: "set_strategy",  params: { strategy: "smc" } });
sendCommand({ action: "set_risk",      params: { risk: 1.5 } });
sendCommand({ action: "set_timeframe", params: { timeframe: "H1" } });

// ── Paires ────────────────────────────────────────────────────────
sendCommand({ action: "add_pair",    params: { pair: "EURUSD" } });
sendCommand({ action: "remove_pair", params: { pair: "EURUSD" } });

// ── Presets ───────────────────────────────────────────────────────
sendCommand({ action: "apply_preset", params: { preset: "alpha_mode" } });

// ── Alpha mode ────────────────────────────────────────────────────
sendCommand({ action: "set_alpha_mode",   params: { enabled: true } });
sendCommand({ action: "set_alpha_target", params: { targetUsd: 7.5 } });

// ── Panic ─────────────────────────────────────────────────────────
sendCommand({ action: "panic_off" });
sendCommand({ action: "set_panic_mode", params: { mode: "contrarian" } }); // "circuit_breaker" | "contrarian" | "off"

// ── HFT ───────────────────────────────────────────────────────────
sendCommand({ action: "hft_reset" });   // remet à zéro les kill switches HFT

// ── ML ────────────────────────────────────────────────────────────
sendCommand({ action: "ml_retrain" });
sendCommand({ action: "cpo_retrain" });
```

### Trades ouverts / historique

```ts
import type { OpenTrade, TradesHistoryResponse } from "@/lib/types/trade";

export const getOpenTrades = () =>
  api.get<OpenTrade[]>("/trades/open");

export const getTradeHistory = (params: {
  pair?: string; strategy?: string;
  dateFrom?: string; dateTo?: string;
  page?: number; pageSize?: number;
}) => {
  const qs = new URLSearchParams(Object.entries(params)
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => [k, String(v)]));
  return api.get<TradesHistoryResponse>(`/trades/history?${qs}`);
};
```

### Performance

```ts
import type { FullPerformance } from "@/lib/types/performance";
export const getPerformance = () => api.get<FullPerformance>("/performance");
```

### Paires actives

```ts
export const getPairs    = ()                  => api.get<string[]>("/pairs");
export const setPairs    = (pairs: string[])   => api.post<{ ok: boolean; message: string }>("/pairs", pairs);
```

### Configuration risque

```ts
export const getRiskConfig   = ()      => api.get("/risk");
export const updateRiskConfig = (cfg: Partial<RiskConfig>) => api.post("/risk", cfg);
```

### News & sentiment

```ts
// pair optionnel — défaut : première paire active du bot
export const getNews = (pair?: string) =>
  api.get(`/news${pair ? `?pair=${pair}` : ""}`);
```

### Statut ML

```ts
export const getMlStatus = () => api.get("/ml/status");
```

### Backtest

```ts
export const runBacktest = (params: {
  strategy: string; mode: string; pair: string;
  dateFrom: string; dateTo: string; riskPerTrade: number;
  walkForward?: boolean; wfFolds?: number;
}) => api.post("/backtest", params);
```

### Config HFT / Panic

```ts
export const getHftConfig   = ()     => api.get("/hft/config");
export const setHftConfig   = (cfg)  => api.post("/hft/config", cfg);
export const getPanicConfig = ()     => api.get("/panic/config");
export const setPanicConfig = (cfg)  => api.post("/panic/config", cfg);
```

---

## 5. SSE — Connexion temps réel

### Règle d'or : une seule connexion SSE par session

Ne jamais ouvrir plusieurs `EventSource` simultanés. Utiliser un singleton géré par le store Zustand.

### Hook `useTraderStream`

```ts
// src/hooks/useTraderStream.ts
import { useEffect, useRef } from "react";
import { useTradeStore } from "@/stores/tradeStore";
import type { BotStreamEvent } from "@/lib/types/bot";
import { API_URL, API_KEY } from "@/lib/config";

export function useTraderStream() {
  const esRef = useRef<EventSource | null>(null);
  const { applyEvent, setConnected } = useTradeStore();

  useEffect(() => {
    const url = new URL(`${API_URL}/events`);
    if (API_KEY) url.searchParams.set("apiKey", API_KEY);

    function connect() {
      const es = new EventSource(url.toString());
      esRef.current = es;

      es.onopen = () => setConnected(true);

      es.onmessage = (e) => {
        try {
          const event: BotStreamEvent = JSON.parse(e.data);
          applyEvent(event);
        } catch { /* ignore malformed frames */ }
      };

      es.onerror = () => {
        setConnected(false);
        es.close();
        // Reconnect with exponential backoff (cap 30s)
        setTimeout(connect, Math.min(30_000, 1_000 * 2 ** reconnectCount++));
      };
    }

    let reconnectCount = 0;
    connect();

    return () => {
      esRef.current?.close();
      setConnected(false);
    };
  }, []);
}
```

### Traitement des types d'événements

| Type SSE | Action dans le store |
|----------|---------------------|
| `status` | Écrase `botStatus` en entier |
| `trade_open` | Ajoute à `openTrades[]` |
| `trade_close` | Retire de `openTrades[]`, ajoute à `recentClosed[]` |
| `signal` | Push dans `signalFeed[]` (garder les 50 derniers) |
| `rejection` | Push dans `rejectionFeed[]` (garder les 50 derniers) |
| `panic` | Set `panicAlert`, afficher une bannière |
| `log` | Push dans `logFeed[]` (garder les 200 derniers) |
| `ping` | Ignorer — heartbeat keep-alive envoyé toutes les 30s |

---

## 6. Store Zustand recommandé

```ts
// src/stores/tradeStore.ts
import { create } from "zustand";
import type { BotStatus, BotStreamEvent } from "@/lib/types/bot";
import type { OpenTrade, ClosedTrade } from "@/lib/types/trade";
import type { Signal, RejectionEvent, LogEntry, PanicEvent } from "@/lib/types/signal";

interface TradeStore {
  connected:      boolean;
  botStatus:      BotStatus | null;
  openTrades:     OpenTrade[];
  recentClosed:   ClosedTrade[];
  signalFeed:     Signal[];
  rejectionFeed:  RejectionEvent[];
  panicAlert:     PanicEvent | null;
  logFeed:        LogEntry[];

  setConnected:   (v: boolean) => void;
  applyEvent:     (e: BotStreamEvent) => void;
  clearPanic:     () => void;
}

export const useTradeStore = create<TradeStore>((set) => ({
  connected:     false,
  botStatus:     null,
  openTrades:    [],
  recentClosed:  [],
  signalFeed:    [],
  rejectionFeed: [],
  panicAlert:    null,
  logFeed:       [],

  setConnected: (v) => set({ connected: v }),

  applyEvent: (e) => set((s) => {
    switch (e.type) {
      case "status":
        return { botStatus: e.data };
      case "trade_open":
        return { openTrades: [...s.openTrades, e.data] };
      case "trade_close":
        return {
          openTrades:   s.openTrades.filter((t) => t.id !== e.data.id),
          recentClosed: [e.data, ...s.recentClosed].slice(0, 100),
        };
      case "signal":
        return { signalFeed: [e.data, ...s.signalFeed].slice(0, 50) };
      case "rejection":
        return { rejectionFeed: [e.data, ...s.rejectionFeed].slice(0, 50) };
      case "panic":
        return { panicAlert: e.data };
      case "log":
        return { logFeed: [e.data, ...s.logFeed].slice(0, 200) };
    }
  }),

  clearPanic: () => set({ panicAlert: null }),
}));
```

---

## 7. Mode ALPHA — UI spécifique

### Comportements requis

- **Refresh 1s** : en mode ALPHA, les trades durent < 20s. Le polling de `/trades/open` (si utilisé en fallback du SSE) doit passer à 1s.
- **Countdown par trade** : afficher `Math.max(0, ALPHA_MAX_DURATION_SEC - elapsedSec)` pour chaque trade ouvert.
- **Badge SL type** : distinguer visuellement "SL élargi ATR" (paires volatiles) vs "SL standard".
- **Indicateur de phase trail** : Early / Mid / Late selon `elapsedSec / ALPHA_MAX_DURATION_SEC`.

### Composant `AlphaTradeCard`

```tsx
function AlphaTradeCard({ trade, alphaDurationSec }: { trade: OpenTrade; alphaDurationSec: number }) {
  const elapsed = useElapsedSeconds(trade.openTime);
  const remaining = Math.max(0, alphaDurationSec - elapsed);
  const phasePct = elapsed / alphaDurationSec;
  const phase = phasePct < 0.40 ? "Early" : phasePct < 0.75 ? "Mid" : "Late";
  const isVolatile = ["XAUUSD", "XAGUSD", "GBPNZD", "BTCUSD"].includes(trade.pair);

  return (
    <div>
      <span>{trade.pair} {trade.direction}</span>
      <span>⏱ {remaining}s</span>
      <span>Phase: {phase}</span>
      {isVolatile && <span title="SL élargi ATR×1.5">⚡ Volatile</span>}
      <span>PnL flottant: {trade.floatingPnl.toFixed(2)}$</span>
    </div>
  );
}

function useElapsedSeconds(openTime: string) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const interval = setInterval(() => {
      setElapsed(Math.floor((Date.now() - new Date(openTime).getTime()) / 1000));
    }, 250);
    return () => clearInterval(interval);
  }, [openTime]);
  return elapsed;
}
```

### Bannière ALPHA active

```tsx
function AlphaBanner({ status }: { status: BotStatus }) {
  if (!status.alphaMode) return null;
  return (
    <div className="bg-yellow-500 text-black px-4 py-2 text-sm font-bold">
      ⚡ MODE ALPHA — cible {status.alphaTargetUsd}$ / trade · {status.alphaDurationSec}s max ·{" "}
      {status.alphaActiveTrades}/{3} trades actifs
    </div>
  );
}
```

### Activation via le panneau de commandes

```ts
// Activer ALPHA mode
await sendCommand({ action: "apply_preset", params: { preset: "alpha_mode" } });
// ou manuellement
await sendCommand({ action: "set_alpha_mode",   params: { enabled: true } });
await sendCommand({ action: "set_alpha_target", params: { targetUsd: 7.5 } });
```

---

## 8. Preset Crypto-Flow — UI spécifique

### Affichage du routage par paire

```ts
const CRYPTO_FLOW_ROUTING: Record<string, { primary: string; fallback: string; note?: string }> = {
  BTCUSD:   { primary: "smc",         fallback: "rocmomentum" },
  ETHUSD:   { primary: "smc",         fallback: "rocmomentum" },
  SOLUSD:   { primary: "rocmomentum", fallback: "alwaysin" },
  AVAXUSD:  { primary: "rocmomentum", fallback: "alwaysin" },
  DOGEUSD:  { primary: "rocmomentum", fallback: "rsimomentum", note: "sentiment ×1.5" },
  ADAUSD:   { primary: "hft",         fallback: "meanreversion", note: "market_making" },
  DOTUSD:   { primary: "hft",         fallback: "meanreversion", note: "market_making" },
  MATICUSD: { primary: "hft",         fallback: "meanreversion", note: "market_making" },
};
```

Afficher pour chaque trade/signal la stratégie active et son mode de routage.

### Score HTF bias

Le filtre H1 TrendValidatorHTF évalue 5 couches (Dow, EMA200, EMA30/150, RSI, MACD). Afficher la progression :

```tsx
function HtfBiasBar({ score, min = 3 }: { score: number; min?: number }) {
  return (
    <div className="flex gap-1">
      {Array.from({ length: 5 }).map((_, i) => (
        <div
          key={i}
          className={`h-3 w-6 rounded ${i < score ? "bg-green-500" : "bg-gray-300"}`}
        />
      ))}
      <span className="text-xs ml-1">{score}/5 {score >= min ? "✅" : "❌"}</span>
    </div>
  );
}
```

### Activation

```ts
await sendCommand({ action: "apply_preset", params: { preset: "crypto_flow" } });
```

---

## 9. Gestion des erreurs

### Codes HTTP

| Code | Signification | Action recommandée |
|------|--------------|-------------------|
| `401` | API key invalide ou manquante | Afficher une erreur de configuration permanente |
| `422` | Paramètre de requête invalide | Afficher le message `detail` de la réponse |
| `500` | Erreur interne du bot | Afficher une alerte, logguer, ne pas retry automatiquement |
| `503` | Bot non démarré / FastAPI non lancé | Afficher "Bot hors ligne", retry SSE avec backoff |

### Pattern de retry SSE

```ts
// Reconnect strategy : 1s → 2s → 4s → 8s → 16s → 30s (cap)
const delay = Math.min(30_000, 1_000 * Math.pow(2, reconnectCount));
```

### Toast d'erreur sur commande

```ts
async function executeCommand(cmd: BotCommand) {
  try {
    const res = await sendCommand(cmd);
    if (!res.ok) toast.error(res.message);
    else toast.success(res.message);
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.status === 401) toast.error("Clé API invalide");
      else toast.error(`Erreur ${err.status}: ${err.message}`);
    }
  }
}
```

---

## 10. Valeurs d'énumération

### Stratégies (21 valeurs)

```ts
export const STRATEGIES = [
  "auto", "smc", "ict", "supplydemand", "priceaction",
  "momentum", "meanreversion", "rsimomentum", "rocmomentum",
  "volatility", "abcd", "gap", "trap", "nr7",
  "virginpoc", "hl2", "alwaysin", "stalking", "hft", "pairs",
] as const;
export type Strategy = typeof STRATEGIES[number];
```

### Timeframes

```ts
export const TIMEFRAMES = ["M1", "M5", "M15", "H1", "H4", "D1"] as const;
export type Timeframe = typeof TIMEFRAMES[number];
```

### Presets (8 valeurs)

```ts
export const PRESETS = [
  "scalping_quant",
  "hft_sniper",
  "stalking_mtf",
  "swing_institutional",
  "range_mean_reversion",
  "crypto_flow",
  "alpha_mode",
  "trado_velocity",
  "omega",
] as const;
export type PresetName = typeof PRESETS[number];
```

### Paires crypto (Crypto-Flow)

```ts
export const CRYPTO_FLOW_PAIRS = [
  "BTCUSD", "ETHUSD", "SOLUSD", "DOGEUSD",
  "DOTUSD", "ADAUSD", "AVAXUSD", "MATICUSD",
] as const;

export const ALPHA_VOLATILE_PAIRS = ["XAUUSD", "XAGUSD", "GBPNZD", "BTCUSD"] as const;
```

### Niveaux de log

```ts
export const LOG_LEVELS = ["info", "signal", "trade", "rejection", "warning", "error", "panic"] as const;
export type LogLevel = typeof LOG_LEVELS[number];
```

---

## Récapitulatif des endpoints

| Méthode | Route | Description |
|---------|-------|-------------|
| GET | `/status` | État complet du bot (inclut alphaMode, cryptoFlowEnabled, activePreset) |
| POST | `/command` | Commande bot (start, stop, set_mode, apply_preset, set_alpha_mode, …) |
| GET | `/events` | SSE multiplexé (status, trade_open, trade_close, signal, rejection, panic, log) |
| GET | `/trades/open` | Positions ouvertes |
| GET | `/trades/history` | Historique paginé et filtrable |
| GET | `/performance` | Métriques complètes (stats, equity curve, by strategy/pair) |
| GET | `/pairs` | Liste des paires actives |
| POST | `/pairs` | Remplace la liste des paires actives |
| GET | `/risk` | Config risque courante (inclut tous les paramètres ALPHA) |
| POST | `/risk` | Mise à jour config risque |
| GET | `/news?pair=XAUUSD` | Calendrier économique + sentiment NLP (param `pair` optionnel) |
| GET | `/ml/status` | État des modèles MetaLabeler + CPO |
| POST | `/backtest` | Lance un backtest (longue opération, pas de timeout) |
| GET | `/hft/config` | Config HFT |
| POST | `/hft/config` | Mise à jour config HFT |
| GET | `/panic/config` | Seuils panic detector |
| POST | `/panic/config` | Mise à jour seuils panic |

> **CORS** : en dev, seuls `http://localhost:3000` et `http://127.0.0.1:3000` sont autorisés (`api_server.py`). Pour un déploiement en prod, configurer la variable `TRADO_ALLOWED_ORIGINS` ou modifier `allow_origins` dans `CORSMiddleware`.
