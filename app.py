"""
Chicago Business Search - Flask + MariaDB/MySQL
Install: pip install flask pymysql
Run:     start.cmd (set DB_PASSWORD for MySQL, otherwise use bundled CSVs)
Open:    http://127.0.0.1:5000/health  then  http://127.0.0.1:5000
"""
import csv
import io
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pymysql
from flask import Flask, Response, abort, redirect, render_template, request, url_for

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3307,
    "user": "flaskapp",              # read-only app user (see setup SQL); use "root" only if that works
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": "businessdb",
    "charset": "utf8mb4",
    "cursorclass": pymysql.cursors.DictCursor,  # rows come back as dicts
}
PAGE_SIZE = 50

app = Flask(__name__)
app.config["CONTACT_DB"] = Path(app.instance_path) / "contacts.sqlite3"
LOCAL_DATA = not DB_CONFIG["password"]
app.jinja_env.globals["local_data"] = LOCAL_DATA


def query(sql, params=()):
    """Return rows from the configured database or the local CSV snapshot."""
    if LOCAL_DATA:
        import local_data
        return local_data.query(sql, params)
    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


# MySQL/MariaDB uses `backticks` around names with spaces.
# (In MySQL, "double quotes" mean a text string, not a column name.)
# Owners are rolled up with GROUP_CONCAT so a business with 3 owners
# still shows up as ONE row, not 3.
OWNER_LIST = ("owner_names(DISTINCT CONCAT(o.`Owner First Name`, ' ', o.`Owner Last Name`))"
              if LOCAL_DATA else
              "GROUP_CONCAT(DISTINCT CONCAT(o.`Owner First Name`, ' ', o.`Owner Last Name`) SEPARATOR ', ')")
BASE_SQL = f"""
SELECT DISTINCT
    l.`ACCOUNT NUMBER`         AS account_number,
    l.`LEGAL NAME`             AS legal_name,
    l.`DOING BUSINESS AS NAME` AS dba_name,
    l.`ADDRESS`                AS address,
    l.`ZIP CODE`               AS zip_code,
    a.`Description`            AS activity_name,
    (SELECT {OWNER_LIST}
       FROM business_owners o
      WHERE o.`Account Number` = l.`ACCOUNT NUMBER`) AS owners
FROM business_licenses l
LEFT JOIN bizcodes_descriptions a
    ON a.`BUSINESS ACTIVITY ID` = l.`BUSINESS ACTIVITY ID`
"""


def selected_activity(args):
    value = args.get("activity", "").strip()
    if value.isdigit():  # Support existing links that used individual IDs.
        rows = query("SELECT TRIM(`Description`) AS label FROM bizcodes_descriptions "
                     "WHERE `BUSINESS ACTIVITY ID` = %s", [value])
        if rows:
            return rows[0]["label"]
    return value


def outreach_db():
    path = app.config["CONTACT_DB"]
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS contacted (account TEXT PRIMARY KEY)")
    return db


def contacted_accounts():
    with closing(outreach_db()) as db:
        return {row[0] for row in db.execute("SELECT account FROM contacted")}


@app.post("/contacted/<account>")
def set_contacted(account):
    if request.origin != request.host_url.rstrip("/"):
        abort(403)
    body = request.get_json()
    if not isinstance(body, dict) or not isinstance(body.get("contacted"), bool):
        abort(400)
    if not query("SELECT 1 FROM business_licenses WHERE `ACCOUNT NUMBER` = %s LIMIT 1", [account]):
        abort(404)
    with closing(outreach_db()) as db, db:
        if body["contacted"]:
            db.execute("INSERT OR IGNORE INTO contacted VALUES (?)", (account,))
        else:
            db.execute("DELETE FROM contacted WHERE account = ?", (account,))
    return "", 204


def build_filters(args, activity, contacted):
    """Turn form inputs into a WHERE clause + parameters.
    %s placeholders keep user input out of the SQL text (stops SQL injection)."""
    where, params = [], []
    if args.get("contacted") == "1":
        placeholders = ",".join(["%s"] * len(contacted))
        where.append(f"l.`ACCOUNT NUMBER` IN ({placeholders})" if contacted else "1=0")
        params.extend(contacted)

    name = args.get("name", "").strip()
    if name:
        where.append("(l.`LEGAL NAME` LIKE %s OR l.`DOING BUSINESS AS NAME` LIKE %s)")
        params += [f"%{name}%", f"%{name}%"]

    if activity:
        where.append("TRIM(a.`Description`) = %s")
        params.append(activity)

    zip_code = args.get("zip", "").strip()
    if zip_code:
        where.append("l.`ZIP CODE` LIKE %s")
        params.append(f"{zip_code}%")

    owner = args.get("owner", "").strip()
    if owner:
        where.append("""EXISTS (SELECT 1 FROM business_owners o
                                WHERE o.`Account Number` = l.`ACCOUNT NUMBER`
                                  AND CONCAT(o.`Owner First Name`, ' ', o.`Owner Last Name`) LIKE %s)""")
        params.append(f"%{owner}%")

    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


@app.route("/")
def index():
    page = request.args.get("page", 1, type=int)  # non-numeric input falls back to 1
    activity = selected_activity(request.args)
    contacted = contacted_accounts()
    clause, params = build_filters(request.args, activity, contacted)

    activities = query("""
        SELECT DISTINCT TRIM(`Description`) AS activity_name
        FROM bizcodes_descriptions
        WHERE TRIM(`Description`) <> ''
        ORDER BY activity_name
    """)
    # Count unique businesses, not license records (renewals repeat the same business)
    total = query(f"""
        SELECT COUNT(*) AS n FROM (
            SELECT DISTINCT l.`ACCOUNT NUMBER`, l.`LEGAL NAME`, l.`DOING BUSINESS AS NAME`,
                            l.`ADDRESS`, l.`ZIP CODE`, a.`Description`
            FROM business_licenses l
            LEFT JOIN bizcodes_descriptions a
                ON a.`BUSINESS ACTIVITY ID` = l.`BUSINESS ACTIVITY ID`
            {clause}
        ) AS unique_businesses
    """, params)[0]["n"]
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    page = min(max(page, 1), pages)

    rows = query(
        f"{BASE_SQL}{clause} ORDER BY legal_name LIMIT %s OFFSET %s",
        params + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
    )

    return render_template(
        "index.html",
        contacted=contacted, only_contacted=request.args.get("contacted") == "1",
        rows=rows, activities=activities, activity=activity, total=total,
        page=page, pages=pages, args=request.args,
    )


@app.route("/contacts/<account>", methods=["GET", "POST"])
def contacts(account):
    if request.method == "POST" and request.origin != request.host_url.rstrip("/"):
        abort(403)
    businesses = query("SELECT `LEGAL NAME` AS business FROM business_licenses "
                       "WHERE `ACCOUNT NUMBER` = %s LIMIT 1", [account])
    if not businesses:
        abort(404)
    owners = query("SELECT `Owner First Name` AS first_name, `Owner Last Name` AS last_name "
                   "FROM business_owners WHERE `Account Number` = %s", [account])
    names = {}
    for row in owners:
        name = " ".join(part.strip() for part in row.values() if part and part.strip())
        if name:
            names[name.casefold()] = name
    filters = {k: request.args[k] for k in ("name", "owner", "zip", "activity", "page", "contacted")
               if request.args.get(k)}
    path = app.config["CONTACT_DB"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS contacts (
            account TEXT, owner_key TEXT, owner TEXT, email TEXT, phone TEXT,
            conversation TEXT, follow_up TEXT, PRIMARY KEY(account, owner_key))""")
        if request.method == "POST":
            name = " ".join(request.form["contact"].split())
            fields = [request.form[key].strip() for key in
                      ("email", "phone", "conversation", "follow_up")]
            if not name or any(len(v) > limit for v, limit in
                               zip([name, *fields], [200, 254, 50, 10000, 10000])):
                abort(400)
            if request.form.get("new") and db.execute(
                    "SELECT 1 FROM contacts WHERE account=? AND owner_key=?",
                    (account, name.casefold())).fetchone():
                abort(409, "This owner already has a saved contact. Go back and select their name to edit it.")
            db.execute("""INSERT INTO contacts VALUES (?, ?, ?, ?, ?, ?, ?)
                          ON CONFLICT(account, owner_key) DO UPDATE SET
                          owner=excluded.owner, email=excluded.email, phone=excluded.phone,
                          conversation=excluded.conversation, follow_up=excluded.follow_up""",
                       (account, name.casefold(), name, *fields))
            db.commit()
            return redirect(url_for("contacts", account=account, contact=name, saved=1, **filters), 303)
        records = {row["owner_key"]: row for row in db.execute(
            "SELECT * FROM contacts WHERE account=?", (account,))}
    names.update({key: row["owner"] for key, row in records.items()})
    selected = request.args.get("contact", next(iter(names.values()), "")).casefold()
    return render_template("contacts.html", business=businesses[0]["business"], account=account,
                           names=names, selected=selected, records=records, filters=filters,
                           contact=records.get(selected, {})), 200, {"Cache-Control": "no-store"}


@app.route("/export")
def export():
    """Download every matching row (not just the current page) as CSV."""
    clause, params = build_filters(request.args, selected_activity(request.args), contacted_accounts())
    rows = query(f"{BASE_SQL}{clause} ORDER BY legal_name", params)

    buf = io.StringIO()
    writer = csv.writer(buf)
    if rows:
        writer.writerow(rows[0].keys())
        writer.writerows([list(r.values()) for r in rows])
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=business_results.csv"},
    )


@app.route("/stats")
def stats():
    """Top activities by number of licenses - quick market overview."""
    rows = query("""
        SELECT a.`Description` AS activity_name,
               COUNT(DISTINCT l.`ACCOUNT NUMBER`) AS num_licenses
        FROM business_licenses l
        JOIN bizcodes_descriptions a
            ON a.`BUSINESS ACTIVITY ID` = l.`BUSINESS ACTIVITY ID`
        GROUP BY a.`Description`
        ORDER BY num_licenses DESC
        LIMIT 25
    """)
    return render_template("stats.html", rows=rows)


@app.route("/health")
def health():
    """Visit /health first to confirm the database connection works."""
    try:
        n = query("SELECT COUNT(*) AS n FROM business_licenses")[0]["n"]
        if LOCAL_DATA:
            return f"Local CSV snapshot. business_licenses has {n:,} rows."
        return f"Connected as {DB_CONFIG['user']}. business_licenses has {n:,} rows."
    except Exception as e:
        return f"Connection failed: {e}", 500


if __name__ == "__main__":
    app.run()
