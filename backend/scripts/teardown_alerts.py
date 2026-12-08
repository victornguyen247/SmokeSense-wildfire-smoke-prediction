"""Delete all alert subscriber data (PM-07 #116, docs/alerts.md section 7).

Run from backend. Without --yes it only prints row counts. With --yes it deletes every
alert_subscriptions row; alert_notifications rows go with them (ON DELETE CASCADE).
Smoke episodes in `alerts` hold no personal data and are kept.

    python -m scripts.teardown_alerts          # counts only
    python -m scripts.teardown_alerts --yes    # delete
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AlertNotification, AlertSubscription


def counts(session: Session) -> dict[str, int]:
    return {
        "alert_subscriptions": session.scalar(
            select(func.count()).select_from(AlertSubscription)
        ),
        "alert_notifications": session.scalar(
            select(func.count()).select_from(AlertNotification)
        ),
    }


def teardown(session: Session) -> dict[str, int]:
    """Delete every subscription (and, by cascade, every notification). Returns counts before."""
    before = counts(session)
    session.query(AlertSubscription).delete(synchronize_session=False)
    session.commit()
    after = counts(session)
    if any(after.values()):
        raise RuntimeError(f"rows left after teardown: {after}")
    return before


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="actually delete the rows")
    args = parser.parse_args()

    from app.core.database import SessionLocal

    with SessionLocal() as session:
        if not args.yes:
            print(f"dry run, nothing deleted: {counts(session)}")
            print("re-run with --yes to delete")
            return 0
        before = teardown(session)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    print(f"teardown done {stamp}: deleted {before}; 0 rows left")
    print("record this line in #116, then clear Mailpit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
