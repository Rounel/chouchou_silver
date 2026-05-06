"""
api_server.py
Serveur FastAPI Trado — contrat PYTHON_API.md.
Lance dans le même event loop asyncio que le bot Discord via start_api_server().
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

import config
from db import init_db
from router_rapport import router as rapport_router
from api_models import (
    BacktestRequest,
    BacktestResponse,
    BotStatus,
    CloseReasonStats,
    ClosedTrade,
    CommandRequest,
    CommandResponse,
    CpoStatus,
    DirectionStats,
    DurationStats,
    EquityPoint,
    FullPerformance,
    HftConfig,
    HourStats,
    MetaLabelerStatus,
    MlStatusResponse,
    NewsEvent,
    NewsResponse,
    OpenTrade,
    PairStats,
    PanicConfig,
    PerformanceStats,
    RiskConfig,
    RRStats,
    SentimentEntry,
    SessionStats,
    SetupTypeStats,
    StrategySessionStats,
    StrategyStats,
    TradesHistoryResponse,
    WeekdayStats,
)

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────
# Singleton bot référence
# ─────────────────────────────────────────────────────────

_bot = None  # TradingBot injecté par bot.py


def init_api(bot_instance) -> None:
    global _bot
    _bot = bot_instance


# ─────────────────────────────────────────────────────────
# SSE — Broadcast vers tous les clients connectés
# ─────────────────────────────────────────────────────────

_sse_subscribers: List[asyncio.Queue] = []


async def broadcast(event_type: str, data: dict) -> None:
    """Envoie un événement à tous les clients SSE connectés."""
    payload = {"type": event_type, "data": data}
    for q in list(_sse_subscribers):
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


def push_event(event_type: str, data: dict) -> None:
    """Appelée depuis du code synchrone — schedule le broadcast dans l'event loop."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.ensure_future(broadcast(event_type, data))
    except Exception:
        pass


# ─────────────────────────────────────────────────────────
# App FastAPI
# ─────────────────────────────────────────────────────────

app = FastAPI(title="Trado API", version="1.0.0")
app.include_router(rapport_router)
init_db()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_TRADO_API_KEY = os.getenv("TRADO_API_KEY", "")


async def verify_key(x_api_key: str = Header(default="")) -> None:
    if _TRADO_API_KEY and x_api_key != _TRADO_API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized")


# ─────────────────────────────────────────────────────────
# Helpers internes
# ─────────────────────────────────────────────────────────

def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _trade_rr(trade) -> float:
    sl_dist = abs(trade.entry - trade.stop_loss)
    tp_dist = abs(trade.take_profit - trade.entry)
    return round(tp_dist / sl_dist, 2) if sl_dist > 0 else 0.0


def _trade_to_open(trade) -> OpenTrade:
    return OpenTrade(
        id=str(trade.id),
        pair=trade.pair,
        direction=trade.direction.upper(),
        strategy=trade.strategy or "",
        setupType=trade.setup_type or "",
        entryPrice=trade.entry,
        sl=trade.stop_loss,
        tp=trade.take_profit,
        lot=trade.lot_size,
        openTime=_iso(trade.open_time) or _utcnow_iso(),
        floatingPnl=trade.pnl or 0.0,
        rr=_trade_rr(trade),
    )


def _trade_to_closed(trade) -> ClosedTrade:
    duration = None
    if trade.open_time and trade.close_time:
        duration = int((trade.close_time - trade.open_time).total_seconds() / 60)
    return ClosedTrade(
        id=str(trade.id),
        pair=trade.pair,
        direction=trade.direction.upper(),
        strategy=trade.strategy or "",
        setupType=trade.setup_type or "",
        entryPrice=trade.entry,
        exitPrice=trade.close_price,
        sl=trade.stop_loss,
        tp=trade.take_profit,
        lot=trade.lot_size,
        openTime=_iso(trade.open_time) or "",
        closeTime=_iso(trade.close_time),
        pnl=trade.pnl,
        rr=_trade_rr(trade),
        durationMin=duration,
        closeReason=trade.close_reason or "",
    )


def _get_balance() -> float:
    if _bot is None:
        return 0.0
    try:
        return float(_bot.executor.get_balance())
    except Exception:
        return 0.0


def _daily_dd_pct() -> float:
    if _bot is None:
        return 0.0
    rm = _bot.risk_manager
    peak = rm.peak_balance or 1.0
    return round(rm.daily_pnl / peak * 100, 4)


def _total_dd_pct() -> float:
    if _bot is None:
        return 0.0
    rm = _bot.risk_manager
    peak = rm.peak_balance or 1.0
    bal = _get_balance()
    return round((peak - bal) / peak * -100, 4)


# ─────────────────────────────────────────────────────────
# Dimensions extra pour /performance
# ─────────────────────────────────────────────────────────

_SESSION_META: Dict[str, tuple] = {
    "asian":     (0,  7,  "00–07"),
    "london":    (7,  13, "07–13"),
    "overlap":   (13, 16, "13–16"),
    "new_york":  (16, 21, "16–21"),
    "off_hours": (21, 24, "21–24"),
}
_SESSION_ORDER = ["asian", "london", "overlap", "new_york", "off_hours"]
_WEEKDAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_WEEKDAY_IDX   = {d: i for i, d in enumerate(_WEEKDAY_ORDER)}
_DUR_BINS: List[tuple] = [
    (0,   1,            "< 1 min"),
    (1,   5,            "1–5 min"),
    (5,   15,           "5–15 min"),
    (15,  60,           "15–60 min"),
    (60,  240,          "1–4 h"),
    (240, float("inf"), "> 4 h"),
]
_RR_BINS: List[tuple] = [
    (0.0,  0.5,          "< 0.5"),
    (0.5,  1.0,          "0.5–1.0"),
    (1.0,  1.5,          "1.0–1.5"),
    (1.5,  2.0,          "1.5–2.0"),
    (2.0,  3.0,          "2.0–3.0"),
    (3.0,  float("inf"), "> 3.0"),
]


def _sess_for_hour(h: int) -> str:
    for name, (lo, hi, _) in _SESSION_META.items():
        if lo <= h < hi:
            return name
    return "off_hours"


def _new_dim() -> dict:
    return {"trades": 0, "wins": 0, "pnl": 0.0, "pnl_pos": 0.0, "pnl_neg": 0.0}


def _acc_dim(d: dict, pnl: float) -> None:
    d["trades"] += 1
    d["pnl"]    += pnl
    if pnl > 0:
        d["wins"]    += 1
        d["pnl_pos"] += pnl
    elif pnl < 0:
        d["pnl_neg"] += pnl


def _pf_from_dim(d: dict) -> Optional[float]:
    if d["pnl_neg"] == 0.0:
        return None
    return round(d["pnl_pos"] / abs(d["pnl_neg"]), 4)


def _wr(d: dict) -> float:
    return round(d["wins"] / d["trades"], 4) if d["trades"] else 0.0


def _compute_extra_dims(closed_trades) -> dict:
    sess_acc: Dict[str, dict] = {s: _new_dim() for s in _SESSION_ORDER}
    hour_acc: Dict[int, dict] = defaultdict(_new_dim)
    wday_acc: Dict[str, dict] = {d: _new_dim() for d in _WEEKDAY_ORDER}
    dir_acc:  Dict[str, dict] = defaultdict(_new_dim)
    cr_acc:   Dict[str, dict] = defaultdict(_new_dim)
    dur_acc:  Dict[str, dict] = {lb: _new_dim() for _, _, lb in _DUR_BINS}
    rr_acc:   Dict[str, dict] = {lb: _new_dim() for _, _, lb in _RR_BINS}
    sx_acc:   Dict[tuple, float] = defaultdict(float)

    for t in closed_trades:
        pnl  = t.pnl or 0.0
        ct   = t.close_time
        h    = ct.hour if ct is not None else None
        sess = _sess_for_hour(h) if h is not None else "off_hours"

        _acc_dim(sess_acc[sess], pnl)

        if h is not None:
            _acc_dim(hour_acc[h], pnl)

        if ct is not None:
            wd = ct.strftime("%A")
            if wd in wday_acc:
                _acc_dim(wday_acc[wd], pnl)

        direction = (t.direction or "").upper()
        if direction:
            _acc_dim(dir_acc[direction], pnl)

        cr = (t.close_reason or "").strip().lower()
        if cr:
            _acc_dim(cr_acc[cr], pnl)

        if t.open_time and ct:
            dur_min = (ct - t.open_time).total_seconds() / 60
            for lo, hi, lb in _DUR_BINS:
                if lo <= dur_min < hi:
                    _acc_dim(dur_acc[lb], pnl)
                    break

        rr = _trade_rr(t)
        if 0.0 < rr <= 20.0:
            for lo, hi, lb in _RR_BINS:
                if lo <= rr < hi:
                    _acc_dim(rr_acc[lb], pnl)
                    break

        strat = (t.strategy or "unknown").lower()
        sx_acc[(strat, sess)] += pnl

    by_session = []
    for s in _SESSION_ORDER:
        d = sess_acc[s]
        if d["trades"] > 0:
            by_session.append(SessionStats(
                session=s, hoursUtc=_SESSION_META[s][2],
                trades=d["trades"], winRate=_wr(d),
                pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
            ))

    by_hour = []
    for h in sorted(hour_acc):
        d = hour_acc[h]
        by_hour.append(HourStats(
            hour=h, trades=d["trades"], winRate=_wr(d),
            pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
        ))

    by_weekday = []
    for wd in _WEEKDAY_ORDER:
        d = wday_acc[wd]
        if d["trades"] > 0:
            by_weekday.append(WeekdayStats(
                weekday=wd, weekdayIndex=_WEEKDAY_IDX[wd],
                trades=d["trades"], winRate=_wr(d),
                pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
            ))

    by_direction = []
    for direction, d in dir_acc.items():
        by_direction.append(DirectionStats(
            direction=direction, trades=d["trades"], winRate=_wr(d),
            pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
        ))

    by_close_reason = []
    for cr, d in cr_acc.items():
        by_close_reason.append(CloseReasonStats(
            closeReason=cr, trades=d["trades"], winRate=_wr(d),
            pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
        ))

    by_duration = []
    for i, (_, _, lb) in enumerate(_DUR_BINS):
        d = dur_acc[lb]
        if d["trades"] > 0:
            by_duration.append(DurationStats(
                bucket=lb, bucketOrder=i, trades=d["trades"], winRate=_wr(d),
                pnl=round(d["pnl"], 2), profitFactor=_pf_from_dim(d),
            ))

    by_rr = []
    for i, (_, _, lb) in enumerate(_RR_BINS):
        d = rr_acc[lb]
        if d["trades"] > 0:
            by_rr.append(RRStats(
                bucket=lb, bucketOrder=i, trades=d["trades"], winRate=_wr(d),
                pnl=round(d["pnl"], 2),
            ))

    strategy_x_session = [
        StrategySessionStats(strategy=strat, session=sess, pnl=round(pnl, 2))
        for (strat, sess), pnl in sx_acc.items()
    ]

    return {
        "bySession":        by_session,
        "byHour":           by_hour,
        "byWeekday":        by_weekday,
        "byDirection":      by_direction,
        "byCloseReason":    by_close_reason,
        "byDuration":       by_duration,
        "byRR":             by_rr,
        "strategyXSession": strategy_x_session,
    }


# ─────────────────────────────────────────────────────────
# GET /status
# ─────────────────────────────────────────────────────────

@app.get("/status", response_model=BotStatus, dependencies=[Depends(verify_key)])
async def get_status() -> BotStatus:
    if _bot is None:
        raise HTTPException(status_code=503, detail="Bot non initialisé")
    rm = _bot.risk_manager
    try:
        alpha_active = len(_bot.executor.get_open_trades()) if config.ALPHA_MODE else 0
    except Exception:
        alpha_active = 0

    return BotStatus(
        active=rm.bot_active,
        running=_bot.running,
        mode=config.ACTIVE_MODE,
        strategy=_bot.engine.active_strategy,
        broker=config.BROKER,
        balance=_get_balance(),
        dailyPnl=rm.daily_pnl,
        dailyTrades=rm.daily_trades,
        consecutiveLosses=rm.consecutive_losses,
        peakBalance=rm.peak_balance,
        panicMode=config.PANIC_MODE,
        signalInvert=config.SIGNAL_INVERT,
        activePairs=list(_bot.active_pairs),
        dailyDrawdownPct=_daily_dd_pct(),
        totalDrawdownPct=_total_dd_pct(),
        activePreset=getattr(config, "ACTIVE_PRESET", None) or None,
        alphaMode=bool(getattr(config, "ALPHA_MODE", False)),
        alphaTargetUsd=float(getattr(config, "ALPHA_TARGET_USD", 7.5)),
        alphaDurationSec=int(getattr(config, "ALPHA_MAX_DURATION_SEC", 20)),
        alphaActiveTrades=alpha_active,
        cryptoFlowEnabled=getattr(config, "ACTIVE_PRESET", "") == "crypto_flow",
        lastUpdate=_utcnow_iso(),
    )


# ─────────────────────────────────────────────────────────
# POST /command
# ─────────────────────────────────────────────────────────

@app.post("/command", response_model=CommandResponse, dependencies=[Depends(verify_key)])
async def post_command(body: CommandRequest) -> CommandResponse:
    if _bot is None:
        return CommandResponse(ok=False, message="Bot non initialisé")

    action = body.action
    params = body.params or {}

    try:
        if action == "start":
            msg = _bot.start(
                mode=params.get("mode"),
                strategy=params.get("strategy"),
                risk=params.get("risk"),
                timeframe=params.get("timeframe"),
                pair=params.get("pair"),
                invert=params.get("invert"),
            )
            return CommandResponse(ok=True, message=str(msg) if msg else "Bot démarré")

        elif action == "stop":
            msg = _bot.stop()
            return CommandResponse(ok=True, message=msg or "Bot arrêté")

        elif action == "resume":
            msg = _bot.resume_panic()
            return CommandResponse(ok=True, message=msg or "Bot réactivé")

        elif action == "resetdd":
            _bot.risk_manager.daily_pnl = 0.0
            _bot.risk_manager.daily_trades = 0
            _bot.risk_manager.bot_active = True
            return CommandResponse(ok=True, message="Compteurs drawdown réinitialisés")

        elif action == "set_mode":
            mode = params.get("mode", "")
            if mode not in ("scalping", "intraday", "swing"):
                return CommandResponse(ok=False, message=f"Mode invalide : {mode}")
            config.ACTIVE_MODE = mode
            tf_map = {"scalping": "M5", "intraday": "H1", "swing": "H4"}
            _bot.active_timeframe = tf_map.get(mode, "H1")
            return CommandResponse(ok=True, message=f"Mode {mode} activé")

        elif action == "set_strategy":
            strat = params.get("strategy", "")
            if config.SILVER_MODE_ENABLED:
                strat = "fractal_smc"
            _bot.engine.active_strategy = strat
            config.ACTIVE_STRATEGY = strat
            return CommandResponse(ok=True, message=f"Stratégie {strat} activée")

        elif action == "set_risk":
            risk = float(params.get("risk", 1.0))
            if _bot.risk_manager.set_risk(risk):
                return CommandResponse(ok=True, message=f"Risque → {risk}%")
            return CommandResponse(ok=False, message="Risque invalide")

        elif action == "set_timeframe":
            tf = params.get("timeframe", "H1").upper()
            _bot.active_timeframe = tf
            return CommandResponse(ok=True, message=f"Timeframe → {tf}")

        elif action == "add_pair":
            pair = params.get("pair", "").upper()
            if config.SILVER_MODE_ENABLED:
                pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
                _bot.active_pairs = [pair]
                config.ACTIVE_PAIRS = [pair]
                return CommandResponse(ok=True, message=f"Silver Mode actif : seule paire autorisée {pair}")
            if pair and pair not in _bot.active_pairs:
                _bot.active_pairs.append(pair)
                config.ACTIVE_PAIRS = list(_bot.active_pairs)
            return CommandResponse(ok=True, message=f"Paire {pair} ajoutée")

        elif action == "remove_pair":
            pair = params.get("pair", "").upper()
            if config.SILVER_MODE_ENABLED:
                pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
                _bot.active_pairs = [pair]
                config.ACTIVE_PAIRS = [pair]
                return CommandResponse(ok=True, message=f"Silver Mode actif : {pair} reste obligatoire")
            if pair in _bot.active_pairs:
                _bot.active_pairs.remove(pair)
                config.ACTIVE_PAIRS = list(_bot.active_pairs)
            return CommandResponse(ok=True, message=f"Paire {pair} retirée")

        elif action == "panic_off":
            msg = _bot.resume_panic()
            return CommandResponse(ok=True, message=msg or "Panic réinitialisé")

        elif action == "set_panic_mode":
            mode = params.get("mode", "off")
            if mode not in ("circuit_breaker", "contrarian", "off"):
                return CommandResponse(ok=False, message=f"Mode panic invalide : {mode}")
            config.PANIC_MODE = mode
            return CommandResponse(ok=True, message=f"Panic mode → {mode}")

        elif action == "hft_reset":
            _bot.risk_manager.consecutive_losses = 0
            _bot.risk_manager.daily_pnl = 0.0
            return CommandResponse(ok=True, message="HFT kill switches réinitialisés")

        elif action == "ml_retrain":
            success, msg = await asyncio.get_event_loop().run_in_executor(
                None, lambda: _bot.meta_labeler.train(config.LOG_FILE)
            )
            return CommandResponse(ok=success, message=msg)

        elif action == "cpo_retrain":
            success, msg = await asyncio.get_event_loop().run_in_executor(
                None, lambda: _bot.cpo.train(config.LOG_FILE)
            )
            return CommandResponse(ok=success, message=msg)

        elif action == "apply_preset":
            preset_name = params.get("preset", "")
            if not preset_name:
                return CommandResponse(ok=False, message="Paramètre 'preset' manquant")
            try:
                from presets import apply_preset
                result = apply_preset(preset_name, config)
                # Synchroniser les attributs d'instance de l'engine avec les nouveaux config.*
                _bot.engine.active_strategy = config.ACTIVE_STRATEGY
                _bot.engine.active_mode     = config.ACTIVE_MODE
                n = len(result["applied"])
                w = len(result["warnings"])
                msg = f"Preset '{result['label']}' appliqué — {n} param(s) modifié(s)"
                if w:
                    msg += f", {w} conflit(s) détecté(s)"
                return CommandResponse(ok=True, message=msg)
            except ValueError as e:
                return CommandResponse(ok=False, message=str(e))

        elif action == "set_alpha_mode":
            enabled = bool(params.get("enabled", False))
            config.ALPHA_MODE = enabled
            return CommandResponse(ok=True, message=f"Alpha mode → {'activé' if enabled else 'désactivé'}")

        elif action == "set_alpha_target":
            target = float(params.get("targetUsd", 7.5))
            if target <= 0:
                return CommandResponse(ok=False, message="targetUsd doit être > 0")
            config.ALPHA_TARGET_USD = target
            return CommandResponse(ok=True, message=f"Alpha target → {target}$")

        else:
            return CommandResponse(ok=False, message=f"Action inconnue : {action}")

    except Exception as e:
        logger.error(f"[API] /command erreur : {e}")
        return CommandResponse(ok=False, message=str(e))


# ─────────────────────────────────────────────────────────
# GET /events  (SSE)
# ─────────────────────────────────────────────────────────

@app.get("/events", dependencies=[Depends(verify_key)])
async def get_events() -> StreamingResponse:
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    _sse_subscribers.append(q)

    async def stream():
        # Envoyer un status initial dès la connexion
        try:
            if _bot is not None:
                status = await get_status()
                yield f"data: {json.dumps({'type': 'status', 'data': status.model_dump()})}\n\n"
        except Exception:
            pass

        try:
            while True:
                evt = await asyncio.wait_for(q.get(), timeout=30.0)
                yield f"data: {json.dumps(evt)}\n\n"
        except asyncio.TimeoutError:
            # Heartbeat keep-alive
            yield "data: {\"type\":\"ping\"}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            try:
                _sse_subscribers.remove(q)
            except ValueError:
                pass

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ─────────────────────────────────────────────────────────
# GET /trades/open
# ─────────────────────────────────────────────────────────

@app.get("/trades/open", response_model=List[OpenTrade], dependencies=[Depends(verify_key)])
async def get_trades_open() -> List[OpenTrade]:
    if _bot is None:
        return []
    try:
        return [_trade_to_open(t) for t in _bot.executor.get_open_trades()]
    except Exception as e:
        logger.error(f"[API] /trades/open erreur : {e}")
        return []


# ─────────────────────────────────────────────────────────
# GET /trades/history
# ─────────────────────────────────────────────────────────

@app.get("/trades/history", response_model=TradesHistoryResponse, dependencies=[Depends(verify_key)])
async def get_trades_history(
    pair: Optional[str] = Query(None),
    strategy: Optional[str] = Query(None),
    dateFrom: Optional[str] = Query(None),
    dateTo: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    pageSize: int = Query(50, ge=1, le=500),
) -> TradesHistoryResponse:
    if _bot is None:
        return TradesHistoryResponse(trades=[], total=0, page=page, pageSize=pageSize)

    trades = list(_bot.tracker.trades)

    # Filtres
    if pair:
        trades = [t for t in trades if t.pair.upper() == pair.upper()]
    if strategy:
        trades = [t for t in trades if (t.strategy or "").lower() == strategy.lower()]
    if dateFrom:
        try:
            df = datetime.fromisoformat(dateFrom.replace("Z", "+00:00"))
            trades = [t for t in trades if t.open_time and t.open_time >= df.replace(tzinfo=None)]
        except ValueError:
            pass
    if dateTo:
        try:
            dt = datetime.fromisoformat(dateTo.replace("Z", "+00:00"))
            trades = [t for t in trades if t.open_time and t.open_time <= dt.replace(tzinfo=None)]
        except ValueError:
            pass

    total = len(trades)
    start = (page - 1) * pageSize
    page_trades = trades[start: start + pageSize]

    return TradesHistoryResponse(
        trades=[_trade_to_closed(t) for t in page_trades],
        total=total,
        page=page,
        pageSize=pageSize,
    )


# ─────────────────────────────────────────────────────────
# GET /performance
# ─────────────────────────────────────────────────────────

@app.get("/performance", response_model=FullPerformance, dependencies=[Depends(verify_key)])
async def get_performance() -> FullPerformance:
    if _bot is None:
        raise HTTPException(status_code=503, detail="Bot non initialisé")

    tracker = _bot.tracker
    trades = list(tracker.trades)
    stats_obj = tracker.calculate_stats(trades)

    now_iso = _utcnow_iso()

    perf_stats = PerformanceStats(
        totalTrades=stats_obj.total_trades,
        winRate=round(stats_obj.win_rate, 4),
        profitFactor=round(stats_obj.profit_factor, 4),
        expectancy=round(stats_obj.expectancy, 2),
        totalPnl=round(stats_obj.total_pnl, 2),
        maxDrawdownPct=round(stats_obj.max_drawdown, 4),
        sharpe=round(stats_obj.sharpe_ratio, 4),
        psr=round(stats_obj.psr, 4),
        ic=round(stats_obj.information_coefficient, 4),
        ir=round(stats_obj.information_ratio, 4),
        var95=round(stats_obj.var_95, 2),
        avgWin=round(stats_obj.avg_win, 2),
        avgLoss=round(stats_obj.avg_loss, 2),
        bestTrade=round(stats_obj.best_trade, 2),
        worstTrade=round(stats_obj.worst_trade, 2),
        avgDurationMin=0.0,
        consecutiveLossesMax=stats_obj.consecutive_losses,
        consecutiveWinsMax=stats_obj.consecutive_wins,
        updatedAt=now_iso,
    )

    # Equity curve
    sorted_trades = sorted(
        [t for t in trades if t.close_time and t.pnl is not None],
        key=lambda t: t.close_time,
    )
    balance = float(_bot.risk_manager.peak_balance) - stats_obj.total_pnl
    peak = balance
    equity: List[EquityPoint] = []
    for t in sorted_trades:
        balance += t.pnl
        if balance > peak:
            peak = balance
        dd = round((peak - balance) / peak * -100, 4) if peak > 0 else 0.0
        equity.append(EquityPoint(
            timestamp=_iso(t.close_time) or now_iso,
            balance=round(balance, 2),
            drawdown=dd,
        ))

    # Durée moyenne
    durations = []
    for t in sorted_trades:
        if t.open_time and t.close_time:
            durations.append((t.close_time - t.open_time).total_seconds() / 60)
    if durations:
        perf_stats.avgDurationMin = round(sum(durations) / len(durations), 1)

    # Par stratégie
    by_strat: Dict[str, dict] = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0, "rr_sum": 0.0})
    for t in trades:
        s = (t.strategy or "unknown").lower()
        by_strat[s]["trades"] += 1
        by_strat[s]["pnl"] += t.pnl or 0.0
        if (t.pnl or 0.0) > 0:
            by_strat[s]["wins"] += 1
        by_strat[s]["rr_sum"] += _trade_rr(t)

    strat_stats = []
    for s, d in by_strat.items():
        n = d["trades"]
        wins = d["wins"]
        losses = n - wins
        avg_win_pnl = d["pnl"] / wins if wins else 0.0
        avg_loss_pnl = d["pnl"] / losses if losses else -1.0
        pf = abs(avg_win_pnl * wins / (avg_loss_pnl * losses)) if losses and avg_loss_pnl != 0 else 0.0
        strat_stats.append(StrategyStats(
            strategy=s,
            trades=n,
            winRate=round(wins / n, 4) if n else 0.0,
            pnl=round(d["pnl"], 2),
            profitFactor=round(pf, 4),
            avgRr=round(d["rr_sum"] / n, 2) if n else 0.0,
        ))

    # Par setup_type
    by_setup: Dict[str, dict] = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0, "strategy": ""})
    for t in trades:
        k = (t.setup_type or "unknown").lower()
        by_setup[k]["trades"] += 1
        by_setup[k]["pnl"] += t.pnl or 0.0
        if (t.pnl or 0.0) > 0:
            by_setup[k]["wins"] += 1
        by_setup[k]["strategy"] = t.strategy or ""

    setup_stats = [
        SetupTypeStats(
            setupType=k,
            strategy=d["strategy"],
            trades=d["trades"],
            winRate=round(d["wins"] / d["trades"], 4) if d["trades"] else 0.0,
            pnl=round(d["pnl"], 2),
        )
        for k, d in by_setup.items()
    ]

    # Par paire
    by_pair: Dict[str, dict] = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
    for t in trades:
        p = t.pair.upper()
        by_pair[p]["trades"] += 1
        by_pair[p]["pnl"] += t.pnl or 0.0
        if (t.pnl or 0.0) > 0:
            by_pair[p]["wins"] += 1

    pair_stats = [
        PairStats(
            pair=p,
            trades=d["trades"],
            winRate=round(d["wins"] / d["trades"], 4) if d["trades"] else 0.0,
            pnl=round(d["pnl"], 2),
        )
        for p, d in by_pair.items()
    ]

    extra = _compute_extra_dims(sorted_trades)

    return FullPerformance(
        stats=perf_stats,
        equity=equity,
        byStrategy=sorted(strat_stats, key=lambda x: x.trades, reverse=True),
        bySetupType=sorted(setup_stats, key=lambda x: x.trades, reverse=True),
        byPair=sorted(pair_stats, key=lambda x: x.trades, reverse=True),
        **extra,
    )


# ─────────────────────────────────────────────────────────
# GET|POST /pairs
# ─────────────────────────────────────────────────────────

@app.get("/pairs", response_model=List[str], dependencies=[Depends(verify_key)])
async def get_pairs() -> List[str]:
    if _bot is None:
        return []
    return list(_bot.active_pairs)


@app.post("/pairs", response_model=CommandResponse, dependencies=[Depends(verify_key)])
async def post_pairs(pairs: List[str]) -> CommandResponse:
    if _bot is None:
        return CommandResponse(ok=False, message="Bot non initialisé")
    if config.SILVER_MODE_ENABLED:
        pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
        _bot.active_pairs = [pair]
        config.ACTIVE_PAIRS = [pair]
        return CommandResponse(ok=True, message=f"Silver Mode actif : seule paire autorisée {pair}")
    clean = [p.upper() for p in pairs if p.strip()]
    _bot.active_pairs = clean
    config.ACTIVE_PAIRS = clean
    return CommandResponse(ok=True, message=f"Paires mises à jour : {', '.join(clean)}")


# ─────────────────────────────────────────────────────────
# GET|POST /risk
# ─────────────────────────────────────────────────────────

@app.get("/risk", response_model=RiskConfig, dependencies=[Depends(verify_key)])
async def get_risk() -> RiskConfig:
    rm = _bot.risk_manager if _bot else None
    return RiskConfig(
        maxDailyDrawdownPct=config.MAX_DAILY_DRAWDOWN_PCT,
        maxTotalDrawdownPct=config.MAX_TOTAL_DRAWDOWN_PCT,
        maxConsecutiveLosses=config.MAX_CONSECUTIVE_LOSSES,
        maxDailyTrades=config.MAX_DAILY_TRADES,
        riskPerTrade=float(rm.risk_pct if rm else config.DEFAULT_RISK_PERCENT),
        slAtrMultiplier=config.MOMENTUM_ATR_SL_MULT,
        tpAtrMultiplier=float(getattr(config, "QUANT_TP_PCT", 0.25)),
        trailingEnabled=config.TRAILING_STOP_ENABLED,
        trailingAtrMultiplier=config.TRAILING_STOP_ATR_MULT,
        trailingActivationRr=config.TRAILING_BREAKEVEN_RR,
        timeTpEnabled=bool(_bot.timetp_enabled if _bot else False),
        timeTpMinutes=int((_bot.timetp_seconds if _bot else 300) / 60),
        timeSlEnabled=bool(_bot.timesl_enabled if _bot else False),
        timeSlMinutes=int((_bot.timesl_seconds if _bot else 300) / 60),
        dynamicTpEnabled=config.DYNAMIC_TP_ENABLED,
        liverscaleEnabled=config.LIVERMORE_ENABLED,
        liverscaleMaxEntries=config.LIVERMORE_TRANCHES,
        liverscaleRrTrigger=config.LIVERMORE_TRANCHE2_ATR,
        cascadeEnabled=config.CASCADE_FALLBACK_ENABLED,
        cascadeMaxEntries=config.CASCADE_FALLBACK_MAX_DEPTH,
        cascadeSpacingAtr=0.5,
        hftKillDailyDdPct=config.HFT_KILL_DAILY_DD_PCT,
    )


@app.post("/risk", response_model=CommandResponse, dependencies=[Depends(verify_key)])
async def post_risk(body: RiskConfig) -> CommandResponse:
    if _bot is None:
        return CommandResponse(ok=False, message="Bot non initialisé")
    try:
        config.MAX_DAILY_DRAWDOWN_PCT  = body.maxDailyDrawdownPct
        config.MAX_TOTAL_DRAWDOWN_PCT  = body.maxTotalDrawdownPct
        config.MAX_CONSECUTIVE_LOSSES  = body.maxConsecutiveLosses
        config.MAX_DAILY_TRADES        = body.maxDailyTrades
        config.MOMENTUM_ATR_SL_MULT    = body.slAtrMultiplier
        config.TRAILING_STOP_ENABLED   = body.trailingEnabled
        config.TRAILING_STOP_ATR_MULT  = body.trailingAtrMultiplier
        config.TRAILING_BREAKEVEN_RR   = body.trailingActivationRr
        config.DYNAMIC_TP_ENABLED      = body.dynamicTpEnabled
        config.LIVERMORE_ENABLED       = body.liverscaleEnabled
        config.LIVERMORE_TRANCHES      = body.liverscaleMaxEntries
        config.LIVERMORE_TRANCHE2_ATR  = body.liverscaleRrTrigger
        config.CASCADE_FALLBACK_ENABLED = body.cascadeEnabled
        config.CASCADE_FALLBACK_MAX_DEPTH = body.cascadeMaxEntries
        config.HFT_KILL_DAILY_DD_PCT   = body.hftKillDailyDdPct
        _bot.risk_manager.set_risk(body.riskPerTrade)
        _bot.timetp_enabled = body.timeTpEnabled
        _bot.timetp_seconds = body.timeTpMinutes * 60
        _bot.timesl_enabled = body.timeSlEnabled
        _bot.timesl_seconds = body.timeSlMinutes * 60
        return CommandResponse(ok=True, message="Configuration risque mise à jour")
    except Exception as e:
        return CommandResponse(ok=False, message=str(e))


# ─────────────────────────────────────────────────────────
# GET /news
# ─────────────────────────────────────────────────────────

@app.get("/news", response_model=NewsResponse, dependencies=[Depends(verify_key)])
async def get_news(pair: Optional[str] = Query(None)) -> NewsResponse:
    target_pair = (pair or ((_bot.active_pairs[0] if _bot and _bot.active_pairs else "XAUUSD"))).upper()

    events_out: List[NewsEvent] = []
    sentiment_out: List[SentimentEntry] = []

    try:
        from news_scraper import NewsScraper
        scraper = NewsScraper()
        raw_items = await asyncio.get_event_loop().run_in_executor(
            None, lambda: scraper.fetch(target_pair, hours_ahead=12)
        )
        for item in raw_items:
            events_out.append(NewsEvent(
                id=getattr(item, "uid", str(id(item))),
                timestamp=_iso(item.timestamp) or _utcnow_iso(),
                currency=item.currency or "",
                title=item.headline,
                impact=item.impact.lower(),
                actual=item.actual,
                forecast=item.forecast,
                previous=item.previous,
            ))
    except Exception as e:
        logger.warning(f"[API] /news scraper erreur : {e}")

    # Sentiment par paire (les N premières paires actives)
    pairs_to_analyze = list((_bot.active_pairs if _bot else [target_pair]))[:5]
    try:
        from news_scraper import NewsScraper
        from sentiment_strategy import SentimentStrategy
        scraper = NewsScraper()
        sent_engine = SentimentStrategy()
        for p in pairs_to_analyze:
            headlines = await asyncio.get_event_loop().run_in_executor(
                None, lambda pp=p: scraper.headlines_for_sentiment(pp, max_items=20)
            )
            if headlines:
                result = await asyncio.get_event_loop().run_in_executor(
                    None, lambda h=headlines, pp=p: sent_engine.analyze(h, pp)
                )
                sentiment_out.append(SentimentEntry(
                    pair=p,
                    score=round(result.score, 4),
                    label="bullish" if result.score > 0.1 else ("bearish" if result.score < -0.1 else "neutral"),
                    sources=result.headlines_count,
                    updatedAt=_utcnow_iso(),
                ))
    except Exception as e:
        logger.warning(f"[API] /news sentiment erreur : {e}")

    return NewsResponse(events=events_out[:50], sentiment=sentiment_out)


# ─────────────────────────────────────────────────────────
# GET /ml/status
# ─────────────────────────────────────────────────────────

@app.get("/ml/status", response_model=MlStatusResponse, dependencies=[Depends(verify_key)])
async def get_ml_status() -> MlStatusResponse:
    if _bot is None:
        raise HTTPException(status_code=503, detail="Bot non initialisé")

    ml = _bot.meta_labeler
    cpo = _bot.cpo

    ml_status = MetaLabelerStatus(
        available=ml._trained,
        trainedAt=_iso(ml._trained_at) if ml._trained_at else None,
        totalSamples=ml._n_samples,
        accuracy=round(ml._accuracy, 4),
        precision=round(ml._precision, 4),
        recall=round(ml._recall, 4),
        f1=round(ml._f1, 4),
        threshold=ml.threshold,
        auc=round(ml._auc, 4),
    )

    avg_rr = 0.0
    if cpo._trained and cpo._model is not None:
        try:
            import numpy as np
            dummy = np.zeros((1, 11))
            avg_rr = round(float(cpo._model.predict(dummy)[0]) * 100, 2)
        except Exception:
            pass

    cpo_status = CpoStatus(
        available=cpo._trained,
        trainedAt=_iso(cpo._trained_at) if cpo._trained_at else None,
        totalSamples=cpo._n_samples,
        mse=round(cpo._mse, 6),
        r2=round(cpo._r2, 4),
        avgPredictedRr=avg_rr,
    )

    return MlStatusResponse(metaLabeler=ml_status, cpo=cpo_status)


# ─────────────────────────────────────────────────────────
# POST /backtest
# ─────────────────────────────────────────────────────────

@app.post("/backtest", response_model=BacktestResponse, dependencies=[Depends(verify_key)])
async def post_backtest(body: BacktestRequest) -> BacktestResponse:
    if _bot is None:
        raise HTTPException(status_code=503, detail="Bot non initialisé")
    try:
        bars = 500
        df = await asyncio.get_event_loop().run_in_executor(
            None, lambda: _bot.get_market_data(body.pair, _bot.active_timeframe, bars=bars)
        )
        if df is None or len(df) < 120:
            raise HTTPException(status_code=400, detail="Données insuffisantes (min 120 barres)")

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: _bot.backtester.run(df, _bot.engine, body.pair, body.strategy)
        )
        if result is None:
            raise HTTPException(status_code=500, detail="Backtest échoué")

        win_rate = result.win_rate / 100.0 if result.win_rate > 1 else result.win_rate
        expectancy = (result.total_pnl_usd / result.total_trades) if result.total_trades else 0.0

        return BacktestResponse(
            totalTrades=result.total_trades,
            winRate=round(win_rate, 4),
            profitFactor=round(result.profit_factor, 4),
            sharpe=round(result.sharpe_ratio, 4),
            maxDrawdownPct=round(result.max_drawdown_pct, 4),
            totalPnl=round(result.total_pnl_usd, 2),
            avgRr=round(result.avg_rr_realized, 2),
            expectancy=round(expectancy, 2),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] /backtest erreur : {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─────────────────────────────────────────────────────────
# GET|POST /hft/config
# ─────────────────────────────────────────────────────────

@app.get("/hft/config", response_model=HftConfig, dependencies=[Depends(verify_key)])
async def get_hft_config() -> HftConfig:
    return HftConfig(
        enabled=config.HFT_ENABLED,
        maxSpreadPips=round(config.HFT_MAX_SPREAD_PCT * 10000, 2),
        minVolumeFactor=config.HFT_VOLUME_MULT,
        targetRr=config.HFT_ATR_TP_MULT / max(config.HFT_ATR_SL_MULT, 0.01),
        maxHoldingSeconds=120,
        killDailyDdPct=config.HFT_KILL_DAILY_DD_PCT,
        pairsAllowed=list(_bot.active_pairs if _bot else []),
    )


@app.post("/hft/config", response_model=CommandResponse, dependencies=[Depends(verify_key)])
async def post_hft_config(body: HftConfig) -> CommandResponse:
    try:
        config.HFT_ENABLED         = body.enabled
        config.HFT_MAX_SPREAD_PCT  = body.maxSpreadPips / 10000
        config.HFT_VOLUME_MULT     = body.minVolumeFactor
        config.HFT_KILL_DAILY_DD_PCT = body.killDailyDdPct
        return CommandResponse(ok=True, message="Config HFT mise à jour")
    except Exception as e:
        return CommandResponse(ok=False, message=str(e))


# ─────────────────────────────────────────────────────────
# GET|POST /panic/config
# ─────────────────────────────────────────────────────────

@app.get("/panic/config", response_model=PanicConfig, dependencies=[Depends(verify_key)])
async def get_panic_config() -> PanicConfig:
    return PanicConfig(
        rsiThreshold=config.PANIC_RSI_THRESHOLD,
        volumeMultiplier=config.PANIC_VOL_MULT,
        sentimentThreshold=config.PANIC_SENTIMENT_THRESHOLD,
        minTriggers=config.PANIC_MIN_CRITERIA,
        circuitBreakerEnabled=config.PANIC_MODE in ("circuit_breaker",),
        contrarianEnabled=config.PANIC_MODE in ("contrarian",),
        autoResumeAfterMinutes=0,
    )


@app.post("/panic/config", response_model=CommandResponse, dependencies=[Depends(verify_key)])
async def post_panic_config(body: PanicConfig) -> CommandResponse:
    try:
        config.PANIC_RSI_THRESHOLD       = body.rsiThreshold
        config.PANIC_VOL_MULT            = body.volumeMultiplier
        config.PANIC_SENTIMENT_THRESHOLD = body.sentimentThreshold
        config.PANIC_MIN_CRITERIA        = body.minTriggers
        return CommandResponse(ok=True, message="Config panic mise à jour")
    except Exception as e:
        return CommandResponse(ok=False, message=str(e))


# ─────────────────────────────────────────────────────────
# Démarrage uvicorn dans l'event loop Discord
# ─────────────────────────────────────────────────────────

def _find_free_port(start: int, attempts: int = 10) -> int:
    """Return the first free TCP port starting from *start*."""
    import socket
    for port in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise OSError(f"No free port found in range {start}–{start + attempts - 1}")


async def start_api_server() -> None:
    """Lance uvicorn dans l'event loop courant (partagé avec Discord)."""
    base_port = int(os.getenv("TRADO_API_PORT", 8000))
    try:
        port = _find_free_port(base_port)
    except OSError as exc:
        logger.error(f"[API] Impossible de démarrer le serveur FastAPI : {exc}")
        return
    if port != base_port:
        logger.warning(f"[API] Port {base_port} occupé — utilisation du port {port}")
    cfg = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=port,
        loop="none",
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(cfg)
    logger.info(f"[API] Serveur FastAPI démarré sur http://0.0.0.0:{port} | /docs disponible")
    try:
        await server.serve()
    except SystemExit as exc:
        logger.error(f"[API] Serveur FastAPI arrêté de façon inattendue (code {exc.code})")
