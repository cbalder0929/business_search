# Chicago Business Search

Search Chicago business license records by business name, owner, ZIP code, or activity. You can download matching records as a CSV or see which activities have the most distinct business accounts.

## Quick start on Windows

With the project virtual environment installed, double-click `start.cmd` or run `.\start.cmd` in PowerShell. Open [Chicago Business Search](http://127.0.0.1:5000/). Press Ctrl+C in the server window to stop it.

With no `DB_PASSWORD`, the first request loads the bundled December 13, 2026 CSVs into memory. Restart to reload those files. Setting `DB_PASSWORD` selects MySQL or MariaDB. Check [health](http://127.0.0.1:5000/health) to confirm the active source.

## 1. Install the Python dependencies

Install Python 3. From the project directory in PowerShell, run the following commands. Calling the virtual environment's Python directly also works when PowerShell script activation is disabled.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For CSV mode, run `.\start.cmd` now. The remaining setup only applies to MySQL or MariaDB.

## 2. Load the business data into MySQL or MariaDB

Connect to your database server as an administrator and create the database.

```sql
CREATE DATABASE businessdb CHARACTER SET utf8mb4;
```

In a database client with a CSV import wizard, such as MySQL Workbench, select `businessdb` and import each file below into a new table with the exact name shown. Use the first row as column names, a comma as the delimiter, and double quotes around quoted fields. Preserve spaces in column names. Importing columns as text preserves ZIP codes and avoids date conversion during import.

| CSV file | Destination table |
| --- | --- |
| `Business_Licenses_-_Current_Active_20261213.csv` | `business_licenses` |
| `Business_Owners_20261213.csv` | `business_owners` |
| `BizCodes_Descriptions.csv` | `bizcodes_descriptions` |

`BizCodes.csv` contains activity IDs alone. The app uses the descriptions file for both the activity menu and the results.

After importing, run the following SQL as the administrator. The index speeds up owner lookups by account number. Replace the password placeholder with a local password of your choice.

```sql
USE businessdb;
CREATE INDEX idx_owner_account ON business_owners (`Account Number`(32));
CREATE USER 'flaskapp'@'127.0.0.1' IDENTIFIED BY 'your-local-password';
GRANT SELECT ON businessdb.* TO 'flaskapp'@'127.0.0.1';
```

The index statement assumes you imported `Account Number` as text. If you chose an integer type, omit the prefix length `(32)`.

## 3. Configure and start Flask

Check `DB_CONFIG` in [app.py](app.py). It defaults to host `127.0.0.1`, port `3307`, user `flaskapp`, and database `businessdb`. Set the port to the one your server listens on. The password is read from the `DB_PASSWORD` environment variable.

Set the password for this PowerShell session and start the local development server.

```powershell
$env:DB_PASSWORD = 'your-local-password'
.\.venv\Scripts\python.exe app.py
```

Open [the health check](http://127.0.0.1:5000/health). It should show the database user and a nonzero license row count. Then open [the search page](http://127.0.0.1:5000/) and try a ZIP prefix such as `606`. If the health check succeeds but search fails, verify the owners and activity table names and CSV headers. The health check only queries `business_licenses`.

## Owner contacts

Check **Contacted** on a result to highlight every listing for that account. The **Contacted** tab shows marked listings and supports search and CSV downloads. Unchecking a business removes the highlight and keeps its owner notes. This status is stored in the same local file as owner contacts.

Choose **Owner contacts** in a search result, select a listed owner or **Add owner**, then enter email, phone, last conversation and follow-up steps. **Save contact** updates the current details for that name on that account. Use a distinct name or middle initial for people with identical names. Follow-up steps are notes and do not schedule reminders.

Both data modes store contacts locally in `instance/contacts.sqlite3`. Back up this file with the app stopped. Contact details are excluded from Git and business CSV downloads. Anyone with access to the running app or database file can read the records. Keep the server local.

## How it works

- **Search** (`/`) updates as you type and combines the filled-in filters. Business name matches part of either the legal name or the doing-business-as name. Owner matches part of the full name and ZIP matches a prefix. Each activity appears once and includes all IDs with that description.
- **Results** join licenses to activity descriptions by activity ID and collect distinct owner names by account number. Repeated license rows with identical displayed details collapse into one row. An account can still appear at several addresses or under several activities. Results are sorted by legal name and displayed 50 per page.
- **Download CSV** (`/export`) applies the same filters and exports every matching row to `business_results.csv`, including matches beyond the current page.
- **Top activities** (`/stats`) ranks up to 25 activity descriptions by distinct account count across the full database. An account with several licenses in one activity counts once for that activity.
