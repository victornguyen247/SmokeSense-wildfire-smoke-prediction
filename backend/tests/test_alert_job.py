"""OPS-06 post-run alert job: send once, never double-send, never fail the forecast run.

Runs on the *_test database (TEST_DATABASE_URL, see conftest.py); skipped without it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from itertools import count

import pytest
from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.core.ids import uuid7
from app.models import PipelineRun
from app.models.alerts import AlertNotification, AlertSubscription
from app.models.predictions import Alert, Forecast
from app.services import email
from app.services.email import memory_backend
from pipeline import alerts as job
from pipeline import tasks
from test_alert_engine import HORIZONS, START, make_model

EMAIL = "reader@example.com"
_n = count()


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    monkeypatch.setenv("EMAIL_BACKEND", "memory")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ALERTS_TOKEN_SECRET", "s" * 32)
    monkeypatch.delenv("ALERTS_ENABLED", raising=False)
    monkeypatch.delenv("ALERTS_DRY_RUN", raising=False)
    get_settings.cache_clear()
    memory_backend.outbox.clear()
    yield
    memory_backend.outbox.clear()
    get_settings.cache_clear()


@pytest.fixture
def db(live_db):
    with live_db() as s:
        s.execute(text("""
            INSERT INTO forecast_points (id, kind, label, geom, timezone, active)
            VALUES ('p', 'grid_cell', 'Chico', ST_Point(-121, 39, 4326)::geography, 'UTC', true)
        """))
        s.add(make_model())
        s.commit()
    return live_db


def cycle(db, hour: int, pm25: float = 40.0) -> str:
    """A successful run for START + hour, with grid forecasts over the cut-off; returns its id."""
    when = START + timedelta(hours=hour)
    run_id = f"r{hour}"
    with db() as s:
        s.add(PipelineRun(id=run_id, issued_at=when, started_at=when, finished_at=when,
                          status="success", model_key="model/1", stages={}))
        for h in HORIZONS:
            s.add(Forecast(id=f"f{hour}-{h}", forecast_point_id="p", model_key="model/1",
                           issued_at=when, horizon_hours=h, target_time=when + timedelta(hours=h),
                           pm25_predicted=pm25, source="idw", nearest_monitor_dist_km=5.0))
        s.commit()
    return run_id


def subscribe(db, email_address: str = EMAIL) -> str:
    n = next(_n)
    sub_id = uuid7()
    with db() as s:
        s.add(AlertSubscription(
            id=sub_id, email=email_address, forecast_point_id="p", zip="95928", status="active",
            confirm_token_hash=f"c{n}", unsubscribe_token_hash=f"u{n}", confirmed_at=START,
            confirm_expires_at=START + timedelta(days=2)))
        s.commit()
    return sub_id


def go(db, run_id: str, hour: int = 0) -> dict:
    return job.run_alerts(db, run_id, now=START + timedelta(hours=hour, minutes=50))


def notifications(db):
    with db() as s:
        return s.scalars(select(AlertNotification)).all()


def test_sends_one_email_and_records_counts(db):
    subscribe(db)
    result = go(db, cycle(db, 0))
    assert (result["opened"], result["sent"], result["failed"]) == (1, 1, 0)
    assert len(memory_backend.outbox) == 1 and memory_backend.outbox[0].to == EMAIL
    (note,) = notifications(db)
    assert (note.status, note.attempts, note.error) == ("sent", 1, None) and note.sent_at
    with db() as s:
        stage = s.get(PipelineRun, "r0").stages["alerts"]
        assert stage["status"] == "success" and stage["sent"] == 1
        assert s.get(PipelineRun, "r0").status == "success"


def test_rerunning_a_run_sends_nothing_new(db):
    subscribe(db)
    run_id = cycle(db, 0)
    go(db, run_id)
    again = go(db, run_id)
    assert again["sent"] == 0 and again["opened"] == 0
    assert len(memory_backend.outbox) == 1 and len(notifications(db)) == 1


def test_ongoing_episode_over_five_runs_sends_one_email(db):
    subscribe(db)
    for hour in range(5):
        go(db, cycle(db, hour), hour)
    assert len(memory_backend.outbox) == 1 and len(notifications(db)) == 1
    with db() as s:
        assert s.scalar(select(func.count()).select_from(Alert)) == 1


def test_subscription_confirmed_during_open_episode_gets_one_email(db):
    go(db, cycle(db, 0))  # episode opens, nobody subscribed
    subscribe(db)
    go(db, cycle(db, 1), 1)
    go(db, cycle(db, 2), 2)
    assert len(memory_backend.outbox) == 1


def test_crash_between_insert_and_send_never_double_sends(db, monkeypatch):
    subscribe(db)
    run_id = cycle(db, 0)

    class WorkerKilled(BaseException):  # not an Exception: nothing in the job may swallow it
        pass

    def die(_message):
        raise WorkerKilled

    monkeypatch.setattr(email, "send", die)
    with pytest.raises(WorkerKilled):
        go(db, run_id)
    (note,) = notifications(db)
    assert note.status == "failed" and note.error is None  # in flight: outcome unknown
    monkeypatch.undo()

    go(db, run_id)
    go(db, cycle(db, 1), 1)
    assert memory_backend.outbox == []  # at most once: the unknown row is not retried
    assert len(notifications(db)) == 1


def test_send_failure_keeps_run_successful_and_retries_without_new_row(db, monkeypatch):
    subscribe(db)
    run_id = cycle(db, 0)
    real_send = email.send

    def broken(_message):
        raise email.EmailSendError("SMTP delivery failed (OSError)")

    monkeypatch.setattr(email, "send", broken)
    result = go(db, run_id)
    assert result["failed"] == 1 and result["sent"] == 0
    (note,) = notifications(db)
    assert (note.status, note.attempts) == ("failed", 1)
    assert note.error == "SMTP delivery failed (OSError)" and EMAIL not in note.error
    with db() as s:
        assert s.get(PipelineRun, run_id).status == "success"  # forecast run unaffected

    monkeypatch.setattr(email, "send", real_send)
    result = go(db, cycle(db, 1), 1)
    assert result["sent"] == 1
    (note,) = notifications(db)  # same row, not a second one
    assert (note.status, note.attempts, note.error) == ("sent", 2, None)
    assert len(memory_backend.outbox) == 1


def test_failed_send_is_not_retried_within_the_same_run(db, monkeypatch):
    subscribe(db)
    calls = []

    def broken(_message):
        calls.append(1)
        raise email.EmailSendError("SMTP delivery failed (OSError)")

    monkeypatch.setattr(email, "send", broken)
    go(db, cycle(db, 0))
    assert len(calls) == 1  # the retry waits for the next run


def test_gives_up_after_three_failed_attempts(db, monkeypatch):
    subscribe(db)

    def broken(_message):
        raise email.EmailSendError("down")

    monkeypatch.setattr(email, "send", broken)
    for hour in range(5):
        go(db, cycle(db, hour), hour)
    (note,) = notifications(db)
    assert (note.status, note.attempts) == ("failed", 3)


def test_one_alert_email_per_subscription_per_24h(db):
    subscribe(db)
    go(db, cycle(db, 0))
    with db() as s:  # the episode ends and a new one opens for the same subscriber
        s.execute(text("UPDATE alerts SET status = 'resolved', resolved_at = :t"), {"t": START})
        s.commit()
    result = go(db, cycle(db, 1), 1)
    assert result["opened"] == 1 and result["sent"] == 0 and result["skipped"] == 1
    assert len(memory_backend.outbox) == 1
    assert len(notifications(db)) == 1  # nothing is written for a capped send


def test_dry_run_writes_and_sends_nothing(db, monkeypatch):
    subscribe(db)
    monkeypatch.setenv("ALERTS_DRY_RUN", "1")
    run_id = cycle(db, 0)
    result = go(db, run_id)
    assert result["opened"] == 1 and result["would_send"] == 1 and result["sent"] == 0
    assert memory_backend.outbox == [] and notifications(db) == []
    with db() as s:
        assert s.scalar(select(func.count()).select_from(Alert)) == 0
        assert s.get(PipelineRun, run_id).stages["alerts"]["dry_run"] is True


def test_failed_run_is_not_evaluated(db):
    subscribe(db)
    run_id = cycle(db, 0)
    with db() as s:
        s.get(PipelineRun, run_id).status = "failed"
        s.commit()
    assert go(db, run_id) == {"skipped": True}
    assert memory_backend.outbox == [] and notifications(db) == []


def test_expired_pending_subscriptions_are_deleted(db):
    with db() as s:
        s.add(AlertSubscription(
            id=uuid7(), email="old@example.com", forecast_point_id="p", zip="95928", status="pending",
            confirm_token_hash="cx", unsubscribe_token_hash="ux",
            confirm_expires_at=START - timedelta(hours=1)))
        s.commit()
    go(db, cycle(db, 0))
    with db() as s:
        assert s.scalar(select(func.count()).select_from(AlertSubscription)) == 0


def test_logs_hold_no_address(db, caplog):
    subscribe(db)
    caplog.set_level(logging.DEBUG)
    go(db, cycle(db, 0))
    assert EMAIL not in caplog.text and "reader" not in caplog.text


def test_finish_queues_alerts_only_when_enabled(monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.runner, "finish_run", lambda *_: None)
    monkeypatch.setattr(tasks.alerts, "si", lambda run_id: type("S", (), {"apply_async": lambda self: queued.append(run_id)})())
    tasks.finish("r1")
    assert queued == []  # off by default: the pipeline behaves as before
    monkeypatch.setenv("ALERTS_ENABLED", "true")
    tasks.finish("r1")
    assert queued == ["r1"]


def test_finish_does_not_queue_alerts_when_the_run_did_not_finish(monkeypatch):
    queued = []
    monkeypatch.setenv("ALERTS_ENABLED", "true")

    def boom(*_):
        raise RuntimeError("finish failed")

    monkeypatch.setattr(tasks.runner, "finish_run", boom)
    monkeypatch.setattr(tasks.alerts, "si", lambda run_id: queued.append(run_id))
    with pytest.raises(RuntimeError):
        tasks.finish("r1")
    assert queued == []
