"""
scripts/pool_monitor.py - read-only Postgres connection monitor for a trading day (not part of the app or pytest).

    python scripts/pool_monitor.py --until 15:40

Samples pg_stat_activity 10 times a second (09:00 to --until, IST) on the app's database and writes one row a minute
to backend/data/pool_monitor/<day>.csv: the peak number of client connections (this monitor's own excluded), the
peak in "active" state, the sample count, and the distinct (user, application, client address) seen, so another
project's connections on the same database would show. The app's pools keep 1 idle connection each (shared + Tight)
and close any extra one when it is returned, so the open count above that is connections in use. A sample can miss
a spike shorter than ~100 ms; the backend log's "connection pool exhausted" count is the exact measure of running out.
Uses its own single read-only connection; changes nothing.
"""
import argparse
import csv
import os
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
IST = timezone(timedelta(hours=5, minutes=30))
SQL = ("SELECT state, coalesce(usename, ''), coalesce(application_name, ''), coalesce(host(client_addr), 'local') "
       "FROM pg_stat_activity WHERE backend_type = 'client backend' AND datname = current_database() AND pid <> pg_backend_pid()")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="frm", default="09:00")
    ap.add_argument("--until", default="15:40")
    ap.add_argument("--every", type=float, default=0.1, help="seconds between samples")
    a = ap.parse_args()
    import psycopg2

    from envfile import load_env_file
    load_env_file(os.path.join(HERE, ".env.local"))
    con = psycopg2.connect(os.environ["DATABASE_URL"])
    con.set_session(readonly=True, autocommit=True)
    cur = con.cursor()
    out_dir = os.path.join(HERE, "data", "pool_monitor")
    os.makedirs(out_dir, exist_ok=True)
    start = datetime.now(IST)
    t_from = datetime.combine(start.date(), datetime.strptime(a.frm, "%H:%M").time(), IST)
    t_until = datetime.combine(start.date(), datetime.strptime(a.until, "%H:%M").time(), IST)
    if start >= t_until:  # started after today's window: tomorrow's
        t_from, t_until = t_from + timedelta(days=1), t_until + timedelta(days=1)
    while datetime.now(IST) < t_from:
        time.sleep(min(30, (t_from - datetime.now(IST)).total_seconds()))
    path = os.path.join(out_dir, f"{t_from.date().isoformat()}.csv")
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if f.tell() == 0:
            w.writerow(["minute", "samples", "peak_clients", "peak_active", "clients_seen"])
        minute, n, peak, peak_act, seen = None, 0, 0, 0, set()
        while True:
            now = datetime.now(IST)
            m = now.strftime("%H:%M")
            if m != minute:
                if minute is not None:
                    w.writerow([minute, n, peak, peak_act, "; ".join(sorted(seen))])
                    f.flush()
                minute, n, peak, peak_act, seen = m, 0, 0, 0, set()
            if now >= t_until:
                break
            try:
                cur.execute(SQL)
                rows = cur.fetchall()
            except Exception as e:  # e.g. Postgres restarted: wait and go on
                print("sample failed:", e, file=sys.stderr)
                time.sleep(1)
                continue
            n += 1
            peak = max(peak, len(rows))
            peak_act = max(peak_act, sum(1 for r in rows if r[0] == "active"))
            seen |= {f"{r[1]}|{r[2] or '-'}|{r[3]}" for r in rows}
            time.sleep(a.every)
    con.close()


if __name__ == "__main__":
    main()
