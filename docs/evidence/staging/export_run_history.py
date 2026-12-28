"""Print the hourly pipeline's run history as CSV (read-only; no personal data or secrets).

pipeline_runs exists only in the staging database, so export it before teardown. Run from the repo root:

    ssh deploy@<host> 'cd /opt/smokesense && docker compose --env-file .env \
        --env-file image.env exec -T backend python -' \
        < docs/evidence/staging/export_run_history.py > docs/evidence/staging/pipeline_runs.csv

Error text is left out on purpose: only the status is exported.
"""

import csv
import sys

from sqlalchemy import text

from app.core.database import SessionLocal

with SessionLocal() as session:
    session.execute(text("SET TRANSACTION READ ONLY"))
    rows = session.execute(
        text(
            "SELECT issued_at, started_at, finished_at, status, model_key "
            "FROM pipeline_runs ORDER BY issued_at, started_at"
        )
    ).all()

out = csv.writer(sys.stdout, lineterminator="\n")
out.writerow(["issued_at", "started_at", "finished_at", "status", "model_key"])
for row in rows:
    out.writerow([v.isoformat() if hasattr(v, "isoformat") else v for v in row])
print(f"{len(rows)} runs exported", file=sys.stderr)
