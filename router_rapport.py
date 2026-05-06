"""router_rapport.py — Endpoints FastAPI pour les rapports analytiques."""
from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select, func

from db import get_session
from models_report import (
    Report, ReportSummary, ReportByStrategy, ReportBySetupType,
    ReportByPair, ReportByDirection, ReportBySession, ReportByHour,
    ReportByWeekday, ReportByMonth, ReportByCloseReason,
    ReportAtrQuartile, ReportDurationBucket, ReportRRBucket,
    ReportStrategyXSession,
)
from report_builder import build as build_report_data

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/rapports", tags=["rapports"])

_CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trades_journal.csv")


def _row(obj: Any) -> dict:
    return {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}


@router.post("/import")
async def import_rapport(db: Session = Depends(get_session)) -> dict[str, Any]:
    if not os.path.exists(_CSV_PATH):
        raise HTTPException(404, f"CSV introuvable : {_CSV_PATH}")
    try:
        data = build_report_data(_CSV_PATH)
    except Exception as e:
        raise HTTPException(500, f"Erreur calcul rapport : {e}")

    meta = data["meta"]
    report = Report(**meta)
    db.add(report)
    db.flush()
    rid = report.id

    db.add(ReportSummary(report_id=rid, **data["summary"]))

    for row in data["by_strategy"]:
        db.add(ReportByStrategy(
            report_id=rid, strategy_name=row["name"],
            trades=row["trades"], win_rate=row["win_rate"],
            pnl_total=row["pnl_total"], profit_factor=row["profit_factor"],
            expectancy=row["expectancy"], avg_win=row["avg_win"], avg_loss=row["avg_loss"],
        ))

    for row in data["by_setup_type"]:
        db.add(ReportBySetupType(
            report_id=rid, setup_type=row["name"],
            strategy_name=row.get("strategy_name"),
            trades=row["trades"], win_rate=row["win_rate"],
            pnl_total=row["pnl_total"], profit_factor=row["profit_factor"],
            expectancy=row["expectancy"], avg_win=row["avg_win"], avg_loss=row["avg_loss"],
        ))

    for row in data["by_pair"]:
        db.add(ReportByPair(
            report_id=rid, pair=row["name"],
            trades=row["trades"], win_rate=row["win_rate"],
            pnl_total=row["pnl_total"], profit_factor=row["profit_factor"],
            expectancy=row["expectancy"], avg_win=row["avg_win"], avg_loss=row["avg_loss"],
        ))

    for row in data["by_direction"]:
        db.add(ReportByDirection(report_id=rid, **row))

    for row in data["by_session"]:
        db.add(ReportBySession(report_id=rid, **row))

    for row in data["by_hour"]:
        db.add(ReportByHour(report_id=rid, **row))

    for row in data["by_weekday"]:
        db.add(ReportByWeekday(report_id=rid, **row))

    for row in data["by_month"]:
        db.add(ReportByMonth(report_id=rid, **row))

    for row in data["by_close_reason"]:
        db.add(ReportByCloseReason(report_id=rid, **row))

    for row in data["atr_quartiles"]:
        db.add(ReportAtrQuartile(report_id=rid, **row))

    for row in data["duration_buckets"]:
        db.add(ReportDurationBucket(report_id=rid, **row))

    for row in data["rr_buckets"]:
        db.add(ReportRRBucket(report_id=rid, **row))

    for row in data["strategy_x_session"]:
        db.add(ReportStrategyXSession(report_id=rid, **row))

    db.commit()
    db.refresh(report)
    logger.info(f"[rapports] Import terminé — report_id={rid}, {meta['total_trades']} trades")
    return {"ok": True, "report_id": rid, "total_trades": meta["total_trades"]}


@router.get("")
async def list_rapports(
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_session),
) -> dict[str, Any]:
    total = db.exec(select(func.count()).select_from(Report)).one()
    offset = (page - 1) * page_size
    reports = db.exec(
        select(Report).order_by(Report.generated_at.desc()).offset(offset).limit(page_size)
    ).all()

    items = []
    for r in reports:
        s = db.exec(select(ReportSummary).where(ReportSummary.report_id == r.id)).first()
        items.append({
            "id": r.id,
            "generated_at": r.generated_at.isoformat(),
            "source": r.source,
            "total_trades": r.total_trades,
            "period_start": r.period_start,
            "period_end": r.period_end,
            "pnl_total": s.pnl_total if s else None,
            "win_rate": s.win_rate if s else None,
            "profit_factor": s.profit_factor if s else None,
        })

    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{report_id}")
async def get_rapport(report_id: int, db: Session = Depends(get_session)) -> dict[str, Any]:
    report = db.get(Report, report_id)
    if not report:
        raise HTTPException(404, "Rapport introuvable")

    def q(model):
        return [_row(r) for r in db.exec(
            select(model).where(getattr(model, "report_id") == report_id)
        ).all()]

    summary_obj = db.exec(
        select(ReportSummary).where(ReportSummary.report_id == report_id)
    ).first()

    return {
        "id": report.id,
        "generated_at": report.generated_at.isoformat(),
        "source": report.source,
        "total_trades": report.total_trades,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "summary": _row(summary_obj) if summary_obj else None,
        "by_strategy": q(ReportByStrategy),
        "by_setup_type": q(ReportBySetupType),
        "by_pair": q(ReportByPair),
        "by_direction": q(ReportByDirection),
        "by_session": q(ReportBySession),
        "by_hour": q(ReportByHour),
        "by_weekday": q(ReportByWeekday),
        "by_month": q(ReportByMonth),
        "by_close_reason": q(ReportByCloseReason),
        "atr_quartiles": q(ReportAtrQuartile),
        "duration_buckets": q(ReportDurationBucket),
        "rr_buckets": q(ReportRRBucket),
        "strategy_x_session": q(ReportStrategyXSession),
    }
