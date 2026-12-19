"""Read the bundled Chicago data once per process into an in-memory database."""
import csv
import sqlite3
from pathlib import Path
from threading import Lock

DATA = Path(__file__).resolve().parent
_connection = None
_lock = Lock()


class OwnerNames:
    def __init__(self):
        self.names = []

    def step(self, name):
        if name:
            self.names.append(name)

    def finalize(self):
        return ", ".join(self.names)


def _load():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.create_function("concat", 3, lambda first, space, last: first + space + last)
    db.create_aggregate("owner_names", 1, OwnerNames)
    try:
        for table, filename in (
            ("business_licenses", "Business_Licenses_-_Current_Active_20261213.csv"),
            ("business_owners", "Business_Owners_20261213.csv"),
            ("bizcodes_descriptions", "BizCodes_Descriptions.csv"),
        ):
            with (DATA / filename).open(encoding="utf-8-sig", newline="") as source:
                rows = csv.reader(source)
                headers = next(rows)
                columns = ", ".join('"' + h.replace('"', '""') + '" TEXT COLLATE NOCASE' for h in headers)
                db.execute(f"CREATE TABLE {table} ({columns})")
                placeholders = ", ".join("?" for _ in headers)
                db.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
        db.execute("CREATE INDEX owner_account ON business_owners (`Account Number`)")
        db.commit()
        db.execute("PRAGMA query_only = ON")
        return db
    except Exception:
        db.close()
        raise


def query(sql, params):
    global _connection
    with _lock:
        if _connection is None:
            _connection = _load()
        return [dict(row) for row in _connection.execute(sql.replace("%s", "?"), params)]
