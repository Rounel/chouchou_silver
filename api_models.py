"""
api_models.py
Modèles Pydantic pour le contrat d'API REST Trado (PYTHON_API.md).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


# ─────────────────────────────────────────────────────────
# /status
# ─────────────────────────────────────────────────────────

class BotStatus(BaseModel):
    active: bool
    running: bool
    mode: str
    strategy: str
    broker: str
    balance: float
    dailyPnl: float
    dailyTrades: int
    consecutiveLosses: int
    peakBalance: float
    panicMode: str
    signalInvert: bool
    activePairs: List[str]
    dailyDrawdownPct: float
    totalDrawdownPct: float
    activePreset: Optional[str]
    alphaMode: bool
    alphaTargetUsd: float
    alphaDurationSec: int
    alphaActiveTrades: int
    cryptoFlowEnabled: bool
    lastUpdate: str


# ─────────────────────────────────────────────────────────
# /command
# ─────────────────────────────────────────────────────────

class CommandRequest(BaseModel):
    action: str
    params: Optional[Dict[str, Any]] = None


class CommandResponse(BaseModel):
    ok: bool
    message: str


# ─────────────────────────────────────────────────────────
# /trades/open  &  /trades/history
# ─────────────────────────────────────────────────────────

class OpenTrade(BaseModel):
    id: str
    pair: str
    direction: str
    strategy: str
    setupType: str
    entryPrice: float
    sl: float
    tp: float
    lot: float
    openTime: str
    floatingPnl: float
    rr: float


class ClosedTrade(BaseModel):
    id: str
    pair: str
    direction: str
    strategy: str
    setupType: str
    entryPrice: float
    exitPrice: Optional[float]
    sl: float
    tp: float
    lot: float
    openTime: str
    closeTime: Optional[str]
    pnl: Optional[float]
    rr: float
    durationMin: Optional[int]
    closeReason: Optional[str]


class TradesHistoryResponse(BaseModel):
    trades: List[ClosedTrade]
    total: int
    page: int
    pageSize: int


# ─────────────────────────────────────────────────────────
# /performance
# ─────────────────────────────────────────────────────────

class PerformanceStats(BaseModel):
    totalTrades: int
    winRate: float
    profitFactor: float
    expectancy: float
    totalPnl: float
    maxDrawdownPct: float
    sharpe: float
    psr: float
    ic: float
    ir: float
    var95: float
    avgWin: float
    avgLoss: float
    bestTrade: float
    worstTrade: float
    avgDurationMin: float
    consecutiveLossesMax: int
    consecutiveWinsMax: int
    updatedAt: str


class EquityPoint(BaseModel):
    timestamp: str
    balance: float
    drawdown: float


class StrategyStats(BaseModel):
    strategy: str
    trades: int
    winRate: float
    pnl: float
    profitFactor: float
    avgRr: float


class SetupTypeStats(BaseModel):
    setupType: str
    strategy: str
    trades: int
    winRate: float
    pnl: float


class PairStats(BaseModel):
    pair: str
    trades: int
    winRate: float
    pnl: float


class SessionStats(BaseModel):
    session: str
    hoursUtc: str
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class HourStats(BaseModel):
    hour: int
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class WeekdayStats(BaseModel):
    weekday: str
    weekdayIndex: int
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class DirectionStats(BaseModel):
    direction: str
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class CloseReasonStats(BaseModel):
    closeReason: str
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class DurationStats(BaseModel):
    bucket: str
    bucketOrder: int
    trades: int
    winRate: float
    pnl: float
    profitFactor: Optional[float] = None


class RRStats(BaseModel):
    bucket: str
    bucketOrder: int
    trades: int
    winRate: float
    pnl: float


class StrategySessionStats(BaseModel):
    strategy: str
    session: str
    pnl: float


class FullPerformance(BaseModel):
    stats: PerformanceStats
    equity: List[EquityPoint]
    byStrategy: List[StrategyStats]
    bySetupType: List[SetupTypeStats]
    byPair: List[PairStats]
    bySession: List[SessionStats] = []
    byHour: List[HourStats] = []
    byWeekday: List[WeekdayStats] = []
    byDirection: List[DirectionStats] = []
    byCloseReason: List[CloseReasonStats] = []
    byDuration: List[DurationStats] = []
    byRR: List[RRStats] = []
    strategyXSession: List[StrategySessionStats] = []


# ─────────────────────────────────────────────────────────
# /news
# ─────────────────────────────────────────────────────────

class NewsEvent(BaseModel):
    id: str
    timestamp: str
    currency: str
    title: str
    impact: str
    actual: Optional[str]
    forecast: Optional[str]
    previous: Optional[str]


class SentimentEntry(BaseModel):
    pair: str
    score: float
    label: str
    sources: int
    updatedAt: str


class NewsResponse(BaseModel):
    events: List[NewsEvent]
    sentiment: List[SentimentEntry]


# ─────────────────────────────────────────────────────────
# /ml/status
# ─────────────────────────────────────────────────────────

class MetaLabelerStatus(BaseModel):
    available: bool
    trainedAt: Optional[str]
    totalSamples: int
    accuracy: float
    precision: float
    recall: float
    f1: float
    threshold: float
    auc: float


class CpoStatus(BaseModel):
    available: bool
    trainedAt: Optional[str]
    totalSamples: int
    mse: float
    r2: float
    avgPredictedRr: float


class MlStatusResponse(BaseModel):
    metaLabeler: MetaLabelerStatus
    cpo: CpoStatus


# ─────────────────────────────────────────────────────────
# /backtest
# ─────────────────────────────────────────────────────────

class BacktestRequest(BaseModel):
    strategy: str
    mode: Optional[str] = "intraday"
    pair: str
    dateFrom: Optional[str] = None
    dateTo: Optional[str] = None
    riskPerTrade: Optional[float] = 1.0
    walkForward: Optional[bool] = False
    wfFolds: Optional[int] = 5


class BacktestResponse(BaseModel):
    totalTrades: int
    winRate: float
    profitFactor: float
    sharpe: float
    maxDrawdownPct: float
    totalPnl: float
    avgRr: float
    expectancy: float


# ─────────────────────────────────────────────────────────
# /risk
# ─────────────────────────────────────────────────────────

class RiskConfig(BaseModel):
    maxDailyDrawdownPct: float
    maxTotalDrawdownPct: float
    maxConsecutiveLosses: int
    maxDailyTrades: int
    riskPerTrade: float
    slAtrMultiplier: float
    tpAtrMultiplier: float
    trailingEnabled: bool
    trailingAtrMultiplier: float
    trailingActivationRr: float
    timeTpEnabled: bool
    timeTpMinutes: int
    timeSlEnabled: bool
    timeSlMinutes: int
    dynamicTpEnabled: bool
    liverscaleEnabled: bool
    liverscaleMaxEntries: int
    liverscaleRrTrigger: float
    cascadeEnabled: bool
    cascadeMaxEntries: int
    cascadeSpacingAtr: float
    hftKillDailyDdPct: float


# ─────────────────────────────────────────────────────────
# /hft/config
# ─────────────────────────────────────────────────────────

class HftConfig(BaseModel):
    enabled: bool
    maxSpreadPips: float
    minVolumeFactor: float
    targetRr: float
    maxHoldingSeconds: int
    killDailyDdPct: float
    pairsAllowed: List[str]


# ─────────────────────────────────────────────────────────
# /panic/config
# ─────────────────────────────────────────────────────────

class PanicConfig(BaseModel):
    rsiThreshold: float
    volumeMultiplier: float
    sentimentThreshold: float
    minTriggers: int
    circuitBreakerEnabled: bool
    contrarianEnabled: bool
    autoResumeAfterMinutes: int
