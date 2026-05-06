"""models_report.py — Modèles SQLModel pour les rapports analytiques."""
from datetime import datetime
from typing import Optional
from sqlmodel import Field, SQLModel


class Report(SQLModel, table=True):
    __tablename__ = "reports"
    id: Optional[int] = Field(default=None, primary_key=True)
    generated_at: datetime
    source: str
    total_trades: int
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ReportSummary(SQLModel, table=True):
    __tablename__ = "report_summary"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    total_trades: int
    winners: int
    losers: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None
    expectancy: float
    avg_win: float
    avg_loss: float
    best_trade: float
    worst_trade: float
    max_drawdown: float
    sharpe: float
    max_win_streak: int
    max_loss_streak: int
    avg_duration_win: float
    avg_duration_loss: float
    rr_avg_winners: float
    rr_avg_losers: float


class ReportByStrategy(SQLModel, table=True):
    __tablename__ = "report_by_strategy"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    strategy_name: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None
    expectancy: float
    avg_win: float
    avg_loss: float


class ReportBySetupType(SQLModel, table=True):
    __tablename__ = "report_by_setup_type"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    setup_type: str
    strategy_name: Optional[str] = None
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None
    expectancy: float
    avg_win: float
    avg_loss: float


class ReportByPair(SQLModel, table=True):
    __tablename__ = "report_by_pair"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    pair: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None
    expectancy: float
    avg_win: float
    avg_loss: float


class ReportByDirection(SQLModel, table=True):
    __tablename__ = "report_by_direction"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    direction: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportBySession(SQLModel, table=True):
    __tablename__ = "report_by_session"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    session_name: str
    hours_utc: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportByHour(SQLModel, table=True):
    __tablename__ = "report_by_hour"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    hour: int
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportByWeekday(SQLModel, table=True):
    __tablename__ = "report_by_weekday"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    weekday: str
    weekday_index: int
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportByMonth(SQLModel, table=True):
    __tablename__ = "report_by_month"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    month: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None
    pnl_cumulative: float


class ReportByCloseReason(SQLModel, table=True):
    __tablename__ = "report_by_close_reason"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    close_reason: str
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportAtrQuartile(SQLModel, table=True):
    __tablename__ = "report_atr_quartiles"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    quartile: str
    quartile_order: int
    avg_atr: float
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportDurationBucket(SQLModel, table=True):
    __tablename__ = "report_duration_buckets"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    bucket: str
    bucket_order: int
    trades: int
    win_rate: float
    pnl_total: float
    profit_factor: Optional[float] = None


class ReportRRBucket(SQLModel, table=True):
    __tablename__ = "report_rr_buckets"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    bucket: str
    bucket_order: int
    trades: int
    win_rate: float
    pnl_total: float


class ReportStrategyXSession(SQLModel, table=True):
    __tablename__ = "report_strategy_x_session"
    id: Optional[int] = Field(default=None, primary_key=True)
    report_id: int = Field(foreign_key="reports.id", index=True)
    strategy_name: str
    session_name: str
    pnl_total: float
