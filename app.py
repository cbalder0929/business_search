"""
Chicago Business Search - Flask + MariaDB/MySQL
Install: pip install flask pymysql
Run:     $env:DB_PASSWORD="your password"   (PowerShell, same terminal)
         python app.py
Open:    http://127.0.0.1:5000/health  then  http://127.0.0.1:5000
"""
import csv
import io
import os

import pymysql
from flask import Flask, Response, render_template, request

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "127.0.0.1"),
    "port": int(os.environ.get("DB_PORT", "3307")),
    "user": os.environ.get("DB_USER", "flaskapp"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "businessdb"),
    "charset": "utf8mb4",
    "cursorclass": pymysql.cursors.DictCursor,  # rows come back as dicts
}
PAGE_SIZE = 50

app = Flask(__name__)


def query(sql, params=()):
    """Open a connection, run one query, return all rows, close it."""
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
BASE_SQL = """
SELECT DISTINCT
    l.`ACCOUNT NUMBER`         AS account_number,
    l.`LEGAL NAME`             AS legal_name,
    l.`DOING BUSINESS AS NAME` AS dba_name,
    l.`ADDRESS`                AS address,
    l.`ZIP CODE`               AS zip_code,
    a.`Description`            AS activity_name,
    (SELECT GROUP_CONCAT(DISTINCT CONCAT(o.`Owner First Name`, ' ', o.`Owner Last Name`) SEPARATOR ', ')
       FROM business_owners o
      WHERE o.`Account Number` = l.`ACCOUNT NUMBER`) AS owners
FROM business_licenses l
LEFT JOIN bizcodes_descriptions a
    ON a.`BUSINESS ACTIVITY ID` = l.`BUSINESS ACTIVITY ID`
"""


def build_filters(args):
    """Turn form inputs into a WHERE clause + parameters.
    %s placeholders keep user input out of the SQL text (stops SQL injection)."""
    where, params = [], []

    name = args.get("name", "").strip()
    if name:
        where.append("(l.`LEGAL NAME` LIKE %s OR l.`DOING BUSINESS AS NAME` LIKE %s)")
        params += [f"%{name}%", f"%{name}%"]

    activity = args.get("activity", "").strip()
    if activity:
        where.append("l.`BUSINESS ACTIVITY ID` = %s")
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
    page = max(int(request.args.get("page", 1) or 1), 1)
    clause, params = build_filters(request.args)

    activities = query("""
        SELECT `BUSINESS ACTIVITY ID` AS activity_id, `Description` AS activity_name
        FROM bizcodes_descriptions
        ORDER BY `Description`
    """)
    # Count unique businesses, not license records (renewals repeat the same business)
    total = query(f"""
        SELECT COUNT(*) AS n FROM (
            SELECT DISTINCT l.`ACCOUNT NUMBER`, l.`LEGAL NAME`, l.`DOING BUSINESS AS NAME`,
                            l.`ADDRESS`, l.`ZIP CODE`, l.`BUSINESS ACTIVITY ID`
            FROM business_licenses l{clause}
        ) AS unique_businesses
    """, params)[0]["n"]
    rows = query(
        f"{BASE_SQL}{clause} ORDER BY legal_name LIMIT %s OFFSET %s",
        params + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
    )

    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render_template(
        "index.html",
        rows=rows, activities=activities, total=total,
        page=page, pages=pages, args=request.args,
    )


@app.route("/export")
def export():
    """Download every matching row (not just the current page) as CSV."""
    clause, params = build_filters(request.args)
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
    if not DB_CONFIG["password"]:
        return "DB_PASSWORD is empty - set it in the same terminal before running python app.py", 500
    try:
        n = query("SELECT COUNT(*) AS n FROM business_licenses")[0]["n"]
        return f"Connected as {DB_CONFIG['user']}. business_licenses has {n:,} rows."
    except Exception as e:
        return f"Connection failed: {e}", 500


if __name__ == "__main__":
    app.run(debug=True)
