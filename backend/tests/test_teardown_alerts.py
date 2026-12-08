"""teardown_alerts deletes every subscriber row and keeps smoke episodes (PM-07 #116).

Runs on the *_test database (TEST_DATABASE_URL, see conftest.py); skipped without it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.ids import uuid7
from app.models import AlertNotification, AlertSubscription, ForecastPoint
from scripts.teardown_alerts import counts, teardown

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)


def test_teardown_deletes_subscriptions_and_notifications(live_db):
    with live_db() as s:
        p = ForecastPoint(
            kind="grid_cell",
            label="test cell",
            geom="SRID=4326;POINT(-121.5 38.5)",
            timezone="America/Los_Angeles",
        )
        s.add(p)
        s.flush()
        for n in range(2):
            sub = AlertSubscription(
                id=uuid7(),
                email=f"someone{n}@example.com",
                forecast_point_id=p.id,
                zip="95814",
                status="pending",
                confirm_token_hash=f"confirm-{n}",
                unsubscribe_token_hash=f"unsubscribe-{n}",
                confirm_expires_at=NOW + timedelta(hours=48),
            )
            s.add(sub)
            s.flush()
            s.add(
                AlertNotification(
                    subscription_id=sub.id,
                    kind="confirmation",
                    status="sent",
                    attempts=1,
                    sent_at=NOW,
                )
            )
        s.commit()

    with live_db() as s:
        assert counts(s) == {"alert_subscriptions": 2, "alert_notifications": 2}
        before = teardown(s)
        assert before == {"alert_subscriptions": 2, "alert_notifications": 2}
        assert counts(s) == {"alert_subscriptions": 0, "alert_notifications": 0}
        # Forecast points (and smoke episodes) are not subscriber data and stay.
        assert s.scalar(select(func.count()).select_from(ForecastPoint)) == 1


def test_teardown_on_empty_tables_is_a_no_op(live_db):
    with live_db() as s:
        assert teardown(s) == {"alert_subscriptions": 0, "alert_notifications": 0}
