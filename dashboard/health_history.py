"""Persist only dashboard health measurements, independent of upstream stores."""

import sqlite3
from contextlib import closing
from pathlib import Path

DAY_SECONDS = 86400


def save_samples(path: Path, now: float, samples: list[tuple], *, restore: bool) -> list[tuple]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=2)) as conn, conn:
        conn.execute("""
            create table if not exists health_samples (
                at real not null, name text not null, status text not null,
                ok integer not null, ms real not null, primary key (at, name)
            ) without rowid
        """)
        conn.executemany("insert or ignore into health_samples values (?, ?, ?, ?, ?)", samples)
        cutoff = now - DAY_SECONDS
        # Keep the last pre-window state so an ongoing outage cannot appear as a new incident.
        conn.execute("""
            delete from health_samples where at < ? and (at, name) not in (
                select max(at), name from health_samples where at < ? group by name
            )
        """, (cutoff, cutoff))
        if restore:
            return conn.execute("select at, name, status, ok, ms from health_samples where at <= ? order by at", (now,)).fetchall()
        return []


def incident_events(statuses: dict, now: float, limit: int = 12) -> list[dict]:
    events = []
    for name, history in statuses.items():
        previous = None
        for at, status in history:
            if at < now - DAY_SECONDS:
                previous = status
                continue
            if at > now or status == previous:
                continue
            if status != "good" or previous is not None:
                events.append({"at": at, "name": name, "state": {
                    "good": "recovered", "warning": "degraded", "critical": "down",
                }[status]})
            previous = status
    return sorted(events, key=lambda event: (-event["at"], event["name"]))[:limit]
