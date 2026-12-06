"""OPS-06 post-run alert job: episode engine, then email, then clean-up (docs/alerts.md §5).

Not a pipeline stage: it never touches `pipeline_runs.status`, so an email problem cannot fail
a forecast run. Sending is at most once per (subscription, episode):

1. insert the `alert_notifications` row (status 'failed', error NULL = "in flight") and commit;
2. send;
3. mark the row 'sent', or 'failed' with a short reason.

A worker killed between 1 and 3 leaves an in-flight row, which is never retried (the mail may or
may not have gone out; a duplicate is worse than a miss). Only rows that failed with a reason
and have attempts < 3 are retried, by later runs while the episode is open.
Logs carry counts only: never an address, token, URL or message body.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.ids import uuid7
from app.core.tokens import unsubscribe_token
from app.models import PipelineRun
from app.models.alerts import AlertNotification, AlertSubscription
from app.models.predictions import Alert, Forecast, ModelVersion
from app.models.reference import ForecastPoint
from app.services import email
from app.services.alert_engine import SEVERITY, evaluate
from app.services.alert_service import one_click_unsubscribe_url, unsubscribe_page_url
from ingestion.live.common import safe_error, utc_now
from pipeline import runner, settings

logger = logging.getLogger("pipeline.alerts")

MAX_ATTEMPTS = 3
SEND_CAP = timedelta(hours=24)


def _error_text(exc: Exception) -> str:
    # EmailSendError never holds the recipient or body; anything else is reduced to its type.
    text = str(exc) if isinstance(exc, email.EmailSendError) else type(exc).__name__
    return (text or type(exc).__name__)[:200]


def _map_url(sub: AlertSubscription) -> str:
    base = get_settings().alerts_frontend_base_url
    if sub.zip:
        return f"{base}/?zip={sub.zip}"
    return f"{base}/?lat={sub.query_lat}&lon={sub.query_lon}"


def _message(session: Session, sub: AlertSubscription, alert: Alert, issued_at: datetime) -> email.EmailMessage:
    """Horizons still over the model's cut-off this cycle; else the episode's peak."""
    thresholds = (
        session.scalar(select(ModelVersion.thresholds).where(ModelVersion.model_key == alert.model_key))
        or {}
    )
    forecasts = session.scalars(
        select(Forecast)
        .where(
            Forecast.forecast_point_id == alert.forecast_point_id,
            Forecast.issued_at == issued_at,
            Forecast.model_key == alert.model_key,
            Forecast.source == "idw",
            Forecast.is_shadow.is_(False),
        )
        .order_by(Forecast.horizon_hours)
    ).all()
    over = [
        (f.horizon_hours, f.target_time, f.pm25_predicted)
        for f in forecasts
        if isinstance(t := thresholds.get(str(f.horizon_hours)), (int, float)) and f.pm25_predicted >= t
    ]
    if not over:
        over = [(alert.horizon_hours, alert.peak_target_time, alert.peak_pm25_predicted)]
    dist = min((f.nearest_monitor_dist_km for f in forecasts), default=0.0)
    unsub = unsubscribe_token(get_settings().alerts_token_secret, sub.id)
    return email.render_alert(
        to=sub.email,
        place=session.scalar(select(ForecastPoint.label).where(ForecastPoint.id == alert.forecast_point_id)),
        horizons=over,
        issued_at=issued_at,
        map_url=_map_url(sub),
        nearest_monitor_dist_km=dist,
        one_click_url=one_click_unsubscribe_url(unsub),
        unsubscribe_page_url=unsubscribe_page_url(unsub),
    )


def _finish_send(session: Session, sub, alert, issued_at, notification_id: str, now: datetime) -> bool:
    """Send one email for an already-committed in-flight row and record the outcome."""
    try:
        email.send(_message(session, sub, alert, issued_at))
    except Exception as exc:  # a send problem is recorded, never raised into the job
        session.rollback()
        session.execute(
            update(AlertNotification)
            .where(AlertNotification.id == notification_id)
            .values(status="failed", error=_error_text(exc))
        )
        session.commit()
        return False
    session.execute(
        update(AlertNotification)
        .where(AlertNotification.id == notification_id)
        .values(status="sent", sent_at=now, error=None)
    )
    session.commit()
    return True


def _capped(session: Session, subscription_id: str, now: datetime) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(
                    AlertNotification.subscription_id == subscription_id,
                    AlertNotification.kind == "alert",
                    AlertNotification.status == "sent",
                    AlertNotification.sent_at > now - SEND_CAP,
                )
            )
        )
    )


def _pending_pairs(session: Session) -> list[tuple[AlertSubscription, Alert]]:
    """Active subscribers of every open episode that have no notification row for it."""
    has_row = exists().where(
        AlertNotification.subscription_id == AlertSubscription.id,
        AlertNotification.alert_id == Alert.id,
    )
    rows = session.execute(
        select(AlertSubscription, Alert)
        .join(Alert, Alert.forecast_point_id == AlertSubscription.forecast_point_id)
        .where(
            AlertSubscription.status == "active",
            Alert.status == "open",
            Alert.severity == SEVERITY,
            ~has_row,
        )
        .order_by(Alert.first_triggered_at, AlertSubscription.id)
    ).all()
    return [(s, a) for s, a in rows]


def _retry_rows(session: Session) -> list[tuple[AlertNotification, AlertSubscription, Alert, int]]:
    """Failed rows to retry, each with the `attempts` value read now (the compare-and-set basis)."""
    rows = session.execute(
        select(AlertNotification, AlertSubscription, Alert, AlertNotification.attempts)
        .join(AlertSubscription, AlertSubscription.id == AlertNotification.subscription_id)
        .join(Alert, Alert.id == AlertNotification.alert_id)
        .where(
            AlertNotification.kind == "alert",
            AlertNotification.status == "failed",
            AlertNotification.error.is_not(None),  # NULL = in flight: never retried
            AlertNotification.attempts < MAX_ATTEMPTS,
            AlertSubscription.status == "active",
            Alert.status == "open",
        )
        .order_by(AlertNotification.created_at)
    ).all()
    return [(n, s, a, k) for n, s, a, k in rows]


def dispatch(session: Session, issued_at: datetime, now: datetime, counts: Counter) -> None:
    first_tries: set[str] = set()  # rows sent in this run: retried by later runs, not this one
    for sub, alert in _pending_pairs(session):
        if _capped(session, sub.id, now):
            counts["skipped"] += 1
            continue
        notification_id = uuid7()
        inserted = session.execute(
            pg_insert(AlertNotification)
            .values(
                id=notification_id,
                subscription_id=sub.id,
                alert_id=alert.id,
                kind="alert",
                status="failed",
                attempts=1,
                error=None,
            )
            .on_conflict_do_nothing(constraint="uq_alert_notifications_subscription_alert")
            .returning(AlertNotification.id)
        ).scalar_one_or_none()
        session.commit()  # the unique row exists before anything is sent
        if inserted is None:
            counts["skipped"] += 1
            continue
        first_tries.add(notification_id)
        ok = _finish_send(session, sub, alert, issued_at, notification_id, now)
        counts["sent" if ok else "failed"] += 1

    for note, sub, alert, seen_attempts in _retry_rows(session):
        if note.id in first_tries:
            continue
        if _capped(session, sub.id, now):
            counts["skipped"] += 1
            continue
        claimed = session.execute(  # compare-and-set, so two workers never retry the same row
            update(AlertNotification)
            .where(
                AlertNotification.id == note.id,
                AlertNotification.status == "failed",
                AlertNotification.error.is_not(None),
                AlertNotification.attempts == seen_attempts,
            )
            .values(attempts=seen_attempts + 1, error=None)
        ).rowcount
        session.commit()
        if not claimed:
            counts["skipped"] += 1
            continue
        ok = _finish_send(session, sub, alert, issued_at, note.id, now)
        counts["sent" if ok else "failed"] += 1


def _preview(session: Session, counts: Counter, now: datetime) -> None:
    """Dry run: what dispatch would try, without writing a row or sending."""
    for sub, _alert in _pending_pairs(session):
        counts["skipped" if _capped(session, sub.id, now) else "would_send"] += 1
    for _note, sub, _alert, _seen in _retry_rows(session):
        counts["skipped" if _capped(session, sub.id, now) else "would_send"] += 1


def run_alerts(session_factory, run_id: str, now: datetime | None = None) -> dict:
    """Evaluate episodes for a finished run and email once. Raises only for infrastructure
    errors (so Celery retries the job); a failed email is recorded, never raised."""
    now = now or utc_now()
    dry = settings.alerts_dry_run()
    with session_factory() as session:
        run = session.get(PipelineRun, run_id)
        if run is None or run.status != "success":
            logger.warning("alerts skipped for run %s: run is not successful", run_id)
            return {"skipped": True}
        issued_at = run.issued_at
        runner._set_stage(session, run, "alerts", status="running", dry_run=dry)
        counts: Counter = Counter()
        try:
            opened = evaluate(session, issued_at)
            counts["opened"] = len(opened)
            counts["resolved"] = session.scalar(
                select(func.count()).select_from(Alert).where(Alert.resolved_at == issued_at)
            )
            counts["points_evaluated"] = session.scalar(
                select(func.count())
                .select_from(ForecastPoint)
                .where(ForecastPoint.kind == "grid_cell", ForecastPoint.active.is_(True))
            )
            if dry:
                _preview(session, counts, now)
                session.rollback()  # a dry run writes nothing
            else:
                session.commit()  # episodes are durable before any mail goes out
                dispatch(session, issued_at, now, counts)
                session.execute(
                    delete(AlertSubscription).where(
                        AlertSubscription.status == "pending",
                        AlertSubscription.confirm_expires_at < now,
                    )
                )
                session.commit()
        except Exception as exc:
            session.rollback()
            run = session.get(PipelineRun, run_id)
            runner._set_stage(session, run, "alerts", status="failed", error=safe_error(exc))
            logger.error("alert job for run %s failed: %s", run_id, safe_error(exc))
            raise
        result = {
            k: counts.get(k, 0)
            for k in ("points_evaluated", "opened", "resolved", "sent", "skipped", "failed")
        }
        if dry:
            result["would_send"] = counts.get("would_send", 0)
        run = session.get(PipelineRun, run_id)
        runner._set_stage(session, run, "alerts", status="success", **result)
        logger.info("alert job for run %s%s: %s", run_id, " (dry run)" if dry else "", result)
        return result
