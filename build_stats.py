r"""
F.O.C.U.S.(c) OSOK Statistics - build_stats.py
Jachbit 2026

Reads NinjaTrader 8's own log files (Documents\NinjaTrader 8\log\log.*.en.txt), finds every timed OSOK trade
(entry = BuyStop / SellStop fill from an OSOK No SL or With SL strategy, exit = the next TakeProfit / StopLoss /
StopLossMkt fill on the same account + instrument; MTP strategies: TP1-3 / SL1-3 fills until every contract is closed)
and writes the OSOK Stats page in the F.O.C.U.S. page template style.

The page has a filter bar - OSOK Time (the times in osok_times.txt + Other times), Strategy (No SL / With SL /
ATM Entry), Account (Paper / Live / one account), News (CPI / PPI / ... from news_events.txt) and a date range.
Every number, the curve and the tables recalculate in the browser when a filter is clicked.

OSOK times: osok_times.txt next to this script, one line per OSOK time (PC time):  05:30 8:30 News
           An entry filled within 15 minutes of a listed time gets its name (the nearest one wins);
           anything else is "Other times".
News tags: news_events.txt next to this script, one line per release:  2026-11-13 PPI
           (applies to that date's trades at the OSOK times with "News" in their name; to tag one time only,
           put the time after the date:  2026-12-01 07:00 ISM;  lines starting with # are notes)

Writes TWO copies:
  local\OSOK_Stats.html  - your copy, real account names (never uploaded - local\ is in .gitignore)
  docs\index.html        - the GitHub Pages copy, account names masked (Paper 1, Paper 2, Live 1 ...)
  docs\trades.json       - the masked trade data
The account list is local\accounts.txt (never uploaded), one line per account:
  real account name = public name = paper / live
Edit the public name to rename an account on the GitHub copy; the last part forces Paper or Live (otherwise a name
starting with Sim / Demo / Playback is Paper, anything else Live). A new account that trades is added by itself.

The page also has PDF (prints the filtered view in the ink-saving PDF style), CSV export (the filtered
trades) and CSV import (merge trades from a CSV in the same format; kept in that browser, Clear imported).

Run:  python build_stats.py     or double-click make_stats.bat (re-run after each session)
"""
import glob, html, json, os, re, shutil, sqlite3, tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(os.path.expanduser("~"), "Documents", "NinjaTrader 8", "log")
# NinjaTrader's own database keeps every order + fill for much longer than the log folder: the history before the
# first log day comes from here (read from a temporary COPY - NinjaTrader's file is never opened or changed)
DB_FILE = os.path.join(os.path.expanduser("~"), "Documents", "NinjaTrader 8", "db", "NinjaTrader.sqlite")
HISTORY_STRAT = ("OSOK history", "history (NT8 database)")
# the older strategy versions / a manual close also ended OSOK trades with these orders
HISTORY_EXIT_NAMES = {"TakeProfit", "StopLoss", "StopLossMkt", "Close", "Exit", "Exit on session close"}
HISTORY_UNNAMED_EXIT_SEC = 30 * 60   # an unnamed fill (manual / prop-platform close) counts as the exit only this soon
DB_ACTIONS = {0: "Buy", 1: "Buy to cover", 2: "Sell", 3: "Sell short"}
LOCAL_OUT = os.path.join(HERE, "local", "OSOK_Stats.html")
# NinjaTrader deletes old log files after a few weeks: every build copies them here first (local\ is never uploaded,
# the logs carry real account names) and reads the archive + the live folder, so a trade keeps its exact strategy.
LOG_ARCHIVE = os.path.join(HERE, "local", "nt8_logs")
# Trade charts - LOCAL copy only (the bars are Databento / Tastytrade data from FOCUS-FUTURES-EDGE: never published).
# Read-only: the bar cache files are only read, never written. Missing files = no charts, the page still builds.
EDGE_CACHE = os.path.join(os.path.dirname(HERE), "FOCUS-FUTURES-EDGE", "data", "cache")
CHART_FILES = {"MNQ": "NQ", "NQ": "NQ", "MES": "ES", "ES": "ES"}     # instrument root -> <ticker>_1m.parquet
CHART_LIB = os.path.join(HERE, "vendor", "lightweight-charts.standalone.production.js")   # Apache 2.0, TradingView
CHART_BEFORE_MIN, CHART_AFTER_MIN, CHART_MAX_MIN = 15, 20, 180
MONTH_CODE = "FGHJKMNQUVXZ"
ORDER_LOG = []      # every state line of the OSOK orders (filled by parse_logs) -> price lines on the charts
DOCS_OUT = os.path.join(HERE, "docs", "index.html")
DOCS_JSON = os.path.join(HERE, "docs", "trades.json")
ACCOUNTS_FILE = os.path.join(HERE, "local", "accounts.txt")
OLD_ALIAS_FILE = os.path.join(HERE, "local", "account_aliases.json")   # before 2026-11-20: moved into accounts.txt once
ACCOUNTS_HEADER = (
    "# F.O.C.U.S. OSOK Statistics - your accounts (this file stays on your PC; local\\ is never uploaded)\n"
    "# One line per account:   real account name = public name = paper / live\n"
    "#   public name  = what the GitHub page shows instead of the real name - change it to rename the account\n"
    "#                  (never put any part of the real name in it - the build stops if you do)\n"
    "#   paper / live = forces the account type; leave it off to use the name rule\n"
    "#                  (Sim / Demo / Playback at the start = paper, anything else = live)\n"
    "# Add a line for a new account any time; an account that trades before it is listed is added by itself.\n"
    "# Run make_stats.bat after a change.\n")
NEWS_FILE = os.path.join(HERE, "news_events.txt")
TIMES_FILE = os.path.join(HERE, "osok_times.txt")

POINT_VALUE = {"MNQ": 2.0, "MES": 5.0, "NQ": 20.0, "ES": 50.0, "M2K": 5.0, "RTY": 50.0, "MYM": 0.5, "YM": 5.0,
               "GC": 100.0, "MGC": 10.0, "CL": 1000.0, "MCL": 100.0, "SI": 5000.0, "SIL": 1000.0}
ENTRY_NAMES = {"BuyStop", "SellStop"}
EXIT_NAMES = {"TakeProfit", "StopLoss", "StopLossMkt"}
STRATS = {  # strategy name prefix -> (Strategy filter value, version label); MTP first (it shares the prefix)
    "OSOK_AutoStopOrder_OCO_NoSL_MTP":   ("No SL MTP",   "No SL MTP v1.x"),
    "OSOK_AutoStopOrder_OCO_WithSL_MTP": ("With SL MTP", "With SL MTP v1.x"),
    "AutoStopOrderOCOGV6_NoSL":      ("No SL",   "No SL v1.0 (V6)"),
    "OSOK_AutoStopOrder_OCO_NoSL":   ("No SL",   "No SL v1.x"),
    "AutoStopOrderOCOGV7_WithSL":    ("With SL", "With SL v1.0 (V7)"),
    "OSOK_AutoStopOrder_OCO_WithSL": ("With SL", "With SL v1.x"),
}
# OSOK ATM Level Entry (the floating window): its BRACKET entries are 'Entry' orders whose OCO starts with OSOKATM_
# (manual Chart Trader trades are also named 'Entry' but have no such OCO, so they are never counted).
ATM_OCO = "OSOKATM_"
ATM_STRAT = ("ATM Entry", "ATM Level Entry")
ATM_EXIT_RE = re.compile(r"^(Target[1-3]|Stop[1-3]?|StopMkt|Close)$")
# Multi TP (MTP) strategies: one TP<n> + SL<n> pair per leg, StopLossMkt = exit at market; closed leg by leg
MTP_EXIT_NAMES = {"TP1", "TP2", "TP3", "SL1", "SL2", "SL3", "StopLossMkt"}
# start time (PC / Pacific) -> OSOK Time
# default list - the real list is osok_times.txt (written with these lines the first time)
DEFAULT_SESSIONS = [("05:30", "8:30 News"), ("06:30", "9:30 NY Open"), ("15:00", "18:00 Globex"), ("15:05", "18:00 Globex")]
SESSION_WINDOW_MIN = 15
SESSIONS = list(DEFAULT_SESSIONS)


def load_times():
    """osok_times.txt -> [(HH:MM, name)]; bad lines are reported and skipped"""
    if not os.path.exists(TIMES_FILE):
        with open(TIMES_FILE, "w", encoding="utf-8") as fh:
            fh.write("# F.O.C.U.S. OSOK Statistics - OSOK times (one line per OSOK time, in YOUR PC's time)\n"
                     "# HH:MM NAME      e.g.  07:00 10:00 News      (Pacific PC: ET minus 3 hours)\n"
                     "# An entry filled within 15 minutes of a time gets that name (nearest wins); the same name\n"
                     "# may be listed twice (18:00 Globex below). Names with \"News\" get the news_events.txt tags.\n"
                     "# Anything not listed shows under Other times. Re-run make_stats.bat after a change.\n")
            for hhmm, label in DEFAULT_SESSIONS:
                fh.write("{} {}\n".format(hhmm, label))
    out = []
    with open(TIMES_FILE, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            m = re.match(r"^(\d{1,2}):(\d{2})$", parts[0])
            if len(parts) != 2 or not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
                print("  [skipped] osok_times.txt line {}: {!r} - use HH:MM NAME, e.g. 07:00 10:00 News".format(n, line))
                continue
            out.append(("{:02d}:{}".format(int(m.group(1)), m.group(2)), parts[1].strip()))
    return out or list(DEFAULT_SESSIONS)


def is_news_time(label):
    return "news" in label.lower()

ORDER_RE = re.compile(r"Order='[^/]+/([^']+)' Name='([^']+)' New state='Filled' Instrument='([^']+)' Action='([^']+)' "
                      r"Limit price=([\d.]+) Stop price=([\d.]+) Quantity=(\d+) Type='([^']+)'.*?Filled=(\d+) Fill price=([\d.]+)")
ENABLE_RE = re.compile(r"Enabling NinjaScript strategy '([^'/]+)/(\d+)'")
SUBMIT_RE = re.compile(r"NinjaScript strategy '[^'/]*/(\d+)' submitting order")
SUBMITTED_RE = re.compile(r"Order='([0-9a-f]+)/[^']*' Name='[^']*' New state='Submitted'")
GUID_RE = re.compile(r"Order='([0-9a-f]+)/")
# v1.x.1+ strategies write 'OSOK VERSION <class>/<id> v<version>' to the NT8 log when they go live (exact version)
VERSION_RE = re.compile(r"OSOK VERSION (\S+)/(\d+) v([\d.]+)")
VERSIONS_FILE = os.path.join(HERE, "versions.txt")   # make_versions.py: version in NT8 until each deploy (estimate)
ATM_CLASS = "OSOK_ATM_Level_Entry"


def load_versions():
    """{class: [(until datetime or None for 'now', version)]} from versions.txt."""
    out = {}
    if not os.path.exists(VERSIONS_FILE):
        return out
    with open(VERSIONS_FILE, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split("#")[0].split()
            if len(parts) >= 4 and parts[2] == "until":
                when = None if parts[3] == "now" else datetime.strptime(parts[3] + " " + parts[4], "%Y-%m-%d %H:%M:%S")
                out.setdefault(parts[0], []).append((when, parts[1]))
    return out


def estimate_version(table, cls, ts):
    for until, ver in table.get(cls, []):
        if until is None or ts < until:
            return ver
    return None
STATE_RE = re.compile(r"Order='([0-9a-f]+)/([^']+)' Name='([^']*)' New state='([^']+)' Instrument='([^']+)' Action='[^']+' "
                      r"Limit price=([\d.]+) Stop price=([\d.]+)")
OCO_RE = re.compile(r"Oco='([^']*)'")


def is_paper(acct):
    a = acct.lower()
    return a.startswith("sim") or a.startswith("demo") or a.startswith("playback")


def strat_of(name):
    for k, v in STRATS.items():
        if name.startswith(k):
            return v
    return None


def load_news():
    if not os.path.exists(NEWS_FILE):
        with open(NEWS_FILE, "w", encoding="utf-8") as fh:
            fh.write("# F.O.C.U.S. OSOK Statistics - news releases (that date's News trades get the tag)\n"
                     "# One line per release:  YYYY-MM-DD NAME     e.g.  2026-12-10 CPI\n"
                     "# Only one OSOK time that day:  YYYY-MM-DD HH:MM NAME   e.g.  2026-12-01 07:00 ISM\n"
                     "# Add each release as it happens; a wrong date puts trades under the wrong release.\n"
                     "2026-11-13 PPI\n")
    tags = {}
    with open(NEWS_FILE, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) == 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", parts[0]):
                rest = parts[1].strip()
                m = re.match(r"^(\d{1,2}):(\d{2})\s+(.+)$", rest)
                if m:   # date + time + name: only the trades at that OSOK time
                    tags[(parts[0], "{:02d}:{}".format(int(m.group(1)), m.group(2)))] = m.group(3).strip()
                else:   # date + name: every News time that day
                    tags[(parts[0], None)] = rest
    return tags


def archive_logs():
    """Copy NinjaTrader's log.*.en.txt files into local\\nt8_logs (new or grown files only; nothing is ever deleted
    there). NinjaTrader's own files are only read."""
    os.makedirs(LOG_ARCHIVE, exist_ok=True)
    n = 0
    for src in glob.glob(os.path.join(LOG_DIR, "log.*.en.txt")):
        dst = os.path.join(LOG_ARCHIVE, os.path.basename(src))
        if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copy2(src, dst)
            n += 1
    return n


def log_files():
    """Archive + live log files by name; the live copy wins when both exist (today's file is still growing)."""
    files = {os.path.basename(p): p for p in glob.glob(os.path.join(LOG_ARCHIVE, "log.*.en.txt"))}
    files.update({os.path.basename(p): p for p in glob.glob(os.path.join(LOG_DIR, "log.*.en.txt"))})
    return [files[k] for k in sorted(files)]


def parse_logs():
    """Each fill is tagged with the strategy that placed the order: the log names the strategy instance in
    'Enabling NinjaScript strategy NAME/ID' and writes 'strategy /ID submitting order' just before that order's
    Submitted line. Fallback (older logs / no match): the strategy enabled last in that file."""
    events, inst_name, order_strat = [], {}, {}
    inst_ver, order_ver, atm_ver = {}, {}, {}
    for path in log_files():
        strat, pending = None, []
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if len(line) < 24 or not line[:4].isdigit():
                    continue
                m = VERSION_RE.search(line)
                if m:
                    inst_ver[m.group(2)] = m.group(3)
                    if m.group(1) == ATM_CLASS:
                        atm_ver[line[:10]] = m.group(3)
                    continue
                m = ENABLE_RE.search(line)
                if m:
                    strat = m.group(1)
                    inst_name[m.group(2)] = m.group(1)
                    continue
                m = SUBMIT_RE.search(line)
                if m:
                    pending.append((line[:19], m.group(1)))
                    continue
                ms = STATE_RE.search(line)
                if ms and (ms.group(3) in ENTRY_NAMES or ms.group(3) in EXIT_NAMES or ms.group(3) in MTP_EXIT_NAMES
                           or ms.group(3) == "Entry" or ATM_EXIT_RE.match(ms.group(3))):
                    lp, sp = float(ms.group(6)), float(ms.group(7))
                    ORDER_LOG.append((datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S:%f"), ms.group(2), ms.group(5),
                                      ms.group(1), ms.group(3), ms.group(4), lp if lp > 0 else sp))
                if pending:
                    m = SUBMITTED_RE.search(line)
                    if m:
                        when, sid = pending.pop(0)
                        if line[:19] >= when and sid in inst_name:     # same second or later
                            order_strat[m.group(1)] = inst_name[sid]
                            if sid in inst_ver:
                                order_ver[m.group(1)] = inst_ver[sid]
                        continue
                m = ORDER_RE.search(line)
                if not m:
                    continue
                acct, name, inst, action, lmt, stp, qty, otype, filled, px = m.groups()
                mo = OCO_RE.search(line)
                oco = mo.group(1) if mo else ""
                atm_entry = name == "Entry" and oco.startswith(ATM_OCO)
                if (name not in ENTRY_NAMES and name not in EXIT_NAMES and name not in MTP_EXIT_NAMES and not atm_entry
                        and not ATM_EXIT_RE.match(name)):
                    continue
                ts = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S:%f")
                mg = GUID_RE.search(line)
                own = order_strat.get(mg.group(1)) if mg else None
                ver = atm_ver.get(line[:10]) if atm_entry else (order_ver.get(mg.group(1)) if mg else None)
                events.append(dict(ts=ts, acct=acct, name=name, inst=inst, action=action, lmt=float(lmt),
                                   stp=float(stp), qty=int(filled), px=float(px), strat=own or strat or "", atm=atm_entry,
                                   ver=ver))
    events.sort(key=lambda e: e["ts"])
    return events


def _ticks_local(v):
    """.NET ticks (UTC) -> naive PC-local datetime (daylight saving handled by Windows)"""
    utc = datetime(1, 1, 1) + timedelta(microseconds=int(v) // 10)
    return datetime.fromtimestamp(utc.replace(tzinfo=timezone.utc).timestamp())


def first_log_day():
    days = [m.group(1) for m in (re.search(r"log\.(\d{8})\.", os.path.basename(p))
                                 for p in log_files()) if m]
    return datetime.strptime(min(days), "%Y%m%d") if days else None


def parse_db(before):
    """OSOK entries + exits from NinjaTrader.sqlite for the days BEFORE `before` (the first log day; all days if None).
    Same event format as parse_logs(). Returns [] when there is no database."""
    if not os.path.exists(DB_FILE):
        return []
    tmpdir = tempfile.mkdtemp(prefix="osok_db_")
    copy = os.path.join(tmpdir, "nt.sqlite")
    events = []
    try:
        shutil.copy2(DB_FILE, copy)
        con = sqlite3.connect("file:{}?mode=ro".format(copy.replace("\\", "/")), uri=True)
        cur = con.cursor()
        acct = {r[0]: r[1] for r in cur.execute("select Id, Name from Accounts")}
        master = {r[0]: (r[1], r[2]) for r in cur.execute("select Id, Name, PointValue from MasterInstruments")}
        inst = {}
        for iid, mid, expiry in cur.execute("select Id, MasterInstrument, Expiry from Instruments"):
            name, pv = master.get(mid, ("?", 0.0))
            try:
                exp = (datetime(1, 1, 1) + timedelta(microseconds=int(expiry) // 10)).strftime("%m-%y")
            except Exception:
                exp = ""
            inst[iid] = ("{} {}".format(name, exp).strip(), float(pv or 0))
        fill_time = {}
        for oid, tm in cur.execute("select OrderId, min(Time) from Executions group by OrderId"):
            fill_time[oid] = tm
        q = """select OrderId, Account, Instrument, Name, Oco, OrderAction, LimitPrice, StopPrice, Filled, AvgFillPrice, Time
               from Orders where Filled > 0"""
        for oid, a, iid, name, oco, act, lmt, stp, filled, px, tm in cur.execute(q):
            name = name or ""
            oco = oco or ""
            atm_entry = name == "Entry" and oco.startswith(ATM_OCO)
            if (name not in ENTRY_NAMES and name not in EXIT_NAMES and not atm_entry and not ATM_EXIT_RE.match(name)
                    and name not in HISTORY_EXIT_NAMES and name != ""):
                continue
            ts = _ticks_local(fill_time.get(oid, tm))
            if before is not None and ts >= before:
                continue
            iname, pv = inst.get(iid, ("?", 0.0))
            events.append(dict(ts=ts, acct=acct.get(a, str(a)), name=name, inst=iname, action=DB_ACTIONS.get(act, str(act)),
                               lmt=float(lmt or 0), stp=float(stp or 0), qty=int(filled), px=float(px or 0),
                               strat="", atm=atm_entry, src="db", pv=pv))
        con.close()
    except Exception as ex:
        print("  [warning] NinjaTrader database not read ({}) - only the log files are used".format(ex))
        events = []
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return events


def session_for(ts):
    best = None
    for hhmm, label in SESSIONS:
        h, m = map(int, hhmm.split(":"))
        start = ts.replace(hour=h, minute=m, second=0, microsecond=0)
        d = abs((ts - start).total_seconds())
        if d <= SESSION_WINDOW_MIN * 60 and (best is None or d < best[0]):
            best = (d, hhmm, label, start)
    if best:
        return best[1], best[2], best[3]
    # other start time: nearest 5 minutes
    mins = int(round((ts.hour * 60 + ts.minute + ts.second / 60.0) / 5.0)) * 5
    start = ts.replace(hour=(mins // 60) % 24, minute=mins % 60, second=0, microsecond=0)
    hhmm = start.strftime("%H:%M")
    return hhmm, "Other times", start   # one chip / row for every other start time; the row keeps its own time


def version_label(st, e, vtable):
    """'With SL MTP v1.3.1' (exact, from the log) or 'With SL MTP v1.3?' (estimate from versions.txt)."""
    base = st[1].replace(" v1.x", "")
    if st[1].endswith("(V6)") or st[1].endswith("(V7)") or st == HISTORY_STRAT:
        return st[1]
    if e.get("ver"):
        return f"{base} v{e['ver']}"
    cls = ATM_CLASS if e.get("atm") else e.get("strat", "")
    est = estimate_version(vtable, cls, e["ts"])
    return f"{base} v{est}?" if est else st[1]


def build_trades(events, news):
    trades, used = [], set()
    vtable = load_versions()
    for i, e in enumerate(events):
        if i in used:                              # already used as the exit of an earlier trade
            continue
        hist = multi = False
        if e["atm"]:
            st = ATM_STRAT
            is_long = e["action"] == "Buy"
            exit_names = None                      # ATM: Target1-3 / Stop / Stop1-3 / StopMkt / Close
        elif e["name"] in ENTRY_NAMES and e.get("src") == "db":
            st = HISTORY_STRAT                     # the database does not say which OSOK strategy placed it
            is_long = e["name"] == "BuyStop"
            exit_names = HISTORY_EXIT_NAMES
            hist = True
        elif e["name"] in ENTRY_NAMES:
            st = strat_of(e["strat"])
            if st is None:
                continue
            is_long = e["name"] == "BuyStop"
            multi = st[0].endswith("MTP")
            exit_names = MTP_EXIT_NAMES if multi else EXIT_NAMES
        else:
            continue
        exit_actions = {"Sell"} if is_long else {"Buy to cover", "Buy"}
        xs, got = [], 0
        for j in range(i + 1, len(events)):
            c = events[j]
            if (c["ts"] - e["ts"]).total_seconds() > 8 * 3600:
                break
            if j in used or c["acct"] != e["acct"] or c["inst"] != e["inst"] or c["action"] not in exit_actions:
                continue
            if hist:
                # history: named exits, an unnamed close soon after, or the other OSOK side filling (both sides filled)
                secs = (c["ts"] - e["ts"]).total_seconds()
                ok = (c["name"] in exit_names or (c["name"] == "" and secs <= HISTORY_UNNAMED_EXIT_SEC)
                      or (c["name"] in ENTRY_NAMES and c.get("src") == "db" and secs <= HISTORY_UNNAMED_EXIT_SEC))
                if not ok:
                    continue
            elif (c["name"] not in exit_names) if exit_names is not None else (not ATM_EXIT_RE.match(c["name"])):
                continue
            xs.append(c); used.add(j); got += c["qty"]
            if (exit_names is not None and not hist and not multi) or got >= e["qty"]:
                break
        x = None
        if xs and ((exit_names is not None and not hist and not multi) or got >= e["qty"]):
            q = sum(c["qty"] for c in xs) or 1
            x = dict(px=round(sum(c["px"] * c["qty"] for c in xs) / q, 4), name="+".join(c["name"] for c in xs),
                     ts=xs[-1]["ts"], lmt=xs[0]["lmt"] if len(xs) == 1 else 0.0,
                     tp=len(xs) == 1 and (xs[0]["name"] == "TakeProfit" or xs[0]["name"].startswith("Target")))
        root = e["inst"].split(" ")[0].upper()
        pv = POINT_VALUE.get(root) or e.get("pv") or 0.0
        hhmm, sess, start = session_for(e["ts"])
        date = e["ts"].strftime("%Y-%m-%d")
        t = dict(date=date, dow=e["ts"].strftime("%a"), time=e["ts"].strftime("%H:%M:%S.%f")[:-3],
                 session=sess, start=hhmm, vs=round((e["ts"] - start).total_seconds(), 1),
                 news=news.get((date, hhmm)) or (news.get((date, None), "") if is_news_time(sess) else ""),
                 strat=st[0], version=version_label(st, e, vtable), acct=e["acct"], paper=is_paper(e["acct"]), inst=e["inst"], root=root, pv=pv,
                 side="LONG" if is_long else "SHORT", qty=e["qty"], stop=e["stp"], entry=e["px"],
                 slip=round((e["px"] - e["stp"]) if is_long else (e["stp"] - e["px"]), 2),
                 exit=None, xname=None, xtime=None, tpl=None, pts=None, usd=None, secs=None, result="OPEN",
                 legs=None, etime=e["ts"].strftime("%H:%M:%S.%f")[:-3])
        if x:
            pts = (x["px"] - e["px"]) if is_long else (e["px"] - x["px"])
            t.update(exit=x["px"], xname=x["name"], xtime=x["ts"].strftime("%H:%M:%S"),
                     tpl=x["lmt"] if x.get("tp", x["name"] == "TakeProfit") else None,
                     pts=round(pts, 2), usd=round(pts * pv * e["qty"], 2),
                     secs=round((x["ts"] - e["ts"]).total_seconds(), 1),
                     result="WIN" if pts > 0 else ("LOSS" if pts < 0 else "BE"))
            if len(xs) > 1:      # closed in parts: [name, price, contracts, time]
                t["legs"] = [[c["name"], c["px"], c["qty"], c["ts"].strftime("%H:%M:%S.%f")[:-3]] for c in xs]
        trades.append(t)
    return trades


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>OSOK Stats</title>
<style>
  :root { --bg0:#0a1628; --bg1:#0f1f3d; --bg2:#162545; --bg3:#1d2f52; --border:#2a3f62; --orange:#e65c00; --orange2:#ff8c42;
          --white:#e8e8e8; --green:#22c55e; --red:#ef4444; --amber:#fbbf24; --blue:#3b82f6;
          --font-mono:'Courier New','Lucida Console',monospace; --font-ui:-apple-system,'Segoe UI',Arial,sans-serif; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:var(--bg0); color:var(--white); font-family:var(--font-mono); font-size:13px; line-height:1.55; padding:0 0 60px; }
  .site-header { background:var(--bg1); border-bottom:2px solid var(--orange); padding:18px 32px 14px; display:flex; flex-wrap:wrap;
                 align-items:baseline; gap:18px; }
  .logo { font-size:20px; font-weight:bold; color:var(--orange); letter-spacing:2px; white-space:nowrap; }
  .logo sup { font-size:11px; }
  .site-header h1 { font-family:var(--font-ui); font-size:15px; font-weight:700; letter-spacing:1px; text-transform:uppercase; }
  .header-meta { margin-left:auto; font-size:12px; text-align:right; line-height:1.6; font-weight:bold; }
  .header-meta strong { color:var(--orange); }
  .container { max-width:1180px; margin:0 auto; padding:22px 32px; }
  .subtitle { font-size:12px; font-weight:bold; margin-bottom:14px; }
  .filters { position:sticky; top:0; z-index:10; background:var(--bg1); border:1px solid var(--border); border-left:4px solid var(--orange);
             padding:10px 14px; margin-bottom:16px; }
  .frow { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:4px 0; }
  .frow .lab { font-family:var(--font-ui); font-weight:700; color:var(--orange2); font-size:12px; text-transform:uppercase; width:96px; }
  .chip { background:var(--bg3); color:#fff; border:1px solid var(--border); font-family:var(--font-mono); font-size:12px; font-weight:bold;
          padding:4px 10px; cursor:pointer; border-radius:3px; }
  .chip.on { background:var(--orange); border-color:var(--orange); }
  .chip:hover { border-color:var(--orange2); }
  .frow input[type=date] { background:var(--bg3); color:#fff; border:1px solid var(--border); font-family:var(--font-mono); font-size:12px;
                           font-weight:bold; padding:3px 6px; color-scheme:dark; }
  h2 { font-family:var(--font-ui); font-size:17px; color:var(--orange); border-bottom:1px solid var(--border); padding-bottom:6px; margin:24px 0 12px; }
  h3 { font-family:var(--font-ui); font-size:14px; color:var(--orange2); margin:18px 0 8px; }
  .mandate { background:var(--bg2); border:1px solid var(--border); border-left:4px solid var(--orange); padding:12px 16px; margin-bottom:14px;
             font-size:13px; font-weight:bold; }
  .kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; }
  .kpi { background:var(--bg2); border:1px solid var(--border); border-top:3px solid var(--orange); padding:12px 14px; }
  .kpi .k { font-family:var(--font-ui); font-size:12px; font-weight:700; text-transform:uppercase; letter-spacing:1px; color:var(--orange2); }
  .kpi .v { font-size:24px; font-weight:bold; margin:4px 0; }
  .pos { color:var(--green) !important; } .neg { color:var(--red) !important; } .warn { color:var(--amber) !important; }
  .kpi .m { font-size:12px; font-weight:bold; }
  .chart { width:100%; height:auto; background:var(--bg1); border:1px solid var(--border); display:block; }
  .chart .curve { fill:none; stroke:var(--blue); stroke-width:2.5; }
  .chart .zero { stroke:var(--border); stroke-dasharray:4 4; }
  .chart .axis { fill:var(--white); font-size:12px; font-weight:bold; font-family:var(--font-mono); }
  .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:18px; }
  table { width:100%; border-collapse:collapse; font-size:12px; }
  th { background:var(--bg3); color:var(--orange2); font-family:var(--font-ui); font-weight:700; text-align:right; padding:7px 8px;
       border-bottom:1px solid var(--border); white-space:nowrap; }
  td { padding:6px 8px; text-align:right; border-bottom:1px solid var(--border); font-weight:bold; white-space:nowrap; }
  th.l, td.l { text-align:left; }
  tbody tr:nth-child(even) { background:var(--bg1); }
  td.math { white-space:normal; min-width:300px; }
  .scroll { overflow-x:auto; border:1px solid var(--border); }
  .scroll.tall { max-height:calc(100vh - var(--fh, 200px) - 24px); overflow:auto; scroll-margin-top:calc(var(--fh, 200px) + 12px); }
  /* the trade table breaks out of the 1180px page column and uses the whole window width */
  .scroll.tall { width:calc(100vw - 64px); margin-left:calc((100% - (100vw - 64px)) / 2); }
  .scroll.tall td.math { min-width:360px; }
  .scroll.tall thead th { position:sticky; top:0; z-index:2; box-shadow:0 1px 0 var(--border); }
  th.sk { cursor:pointer; user-select:none; } th.sk:hover { color:#fff; }
  th.sk .ar { color:#fff; font-size:11px; margin-left:3px; }
  #tradeBlock h3 .chip { margin-left:8px; vertical-align:middle; }
  .tag { display:inline-block; padding:1px 8px; font-size:12px; font-weight:bold; border-radius:3px; }
  .tag.WIN { background:#14532d; color:#bbf7d0; } .tag.LOSS { background:#7f1d1d; color:#fecaca; }
  .tag.BE, .tag.OPEN { background:var(--bg3); color:var(--white); }
  .tag.news { background:#78350f; color:#fde68a; }
  ul { margin-left:20px; } li { margin:6px 0; font-weight:bold; }
  .empty { padding:18px; font-weight:bold; background:var(--bg2); border:1px dashed var(--border); }
  footer { max-width:1180px; margin:30px auto 0; padding:14px 32px; border-top:1px solid var(--border); font-size:12px; font-weight:bold;
           text-align:center; line-height:1.8; }
  footer .verse { color:var(--orange2); }
  .chip.act { background:#14365f; }
  .inote { font-weight:bold; color:var(--amber); }
  .tag.imp { background:#1e3a8a; color:#dbeafe; }
  .tag.ch { background:#1e3a8a; color:#fff; cursor:pointer; }
  tr.hasch { cursor:pointer; } tr.hasch:hover td { background:var(--bg3); }
  #cbox { position:fixed; inset:0; background:rgba(0,0,0,.65); z-index:50; display:none; align-items:center; justify-content:center; }
  #cbox .in { background:var(--bg1); border:2px solid var(--orange); border-radius:6px; padding:12px 14px; width:min(1150px,96vw); }
  #cbox .hd { display:flex; gap:10px; align-items:center; flex-wrap:wrap; color:var(--white); font-weight:bold; font-size:15px; }
  #cbox .hd .sp { flex:1; }
  #cbox .mt { color:var(--white); font-size:13px; margin:6px 0 8px; line-height:1.5; }
  #cbox .lg { color:var(--white); font-size:12px; margin-top:6px; }
  #cplot { height:min(560px,62vh); }
  @media (max-width:640px) { .site-header, .container, footer { padding-left:16px; padding-right:16px; } .grid2 { grid-template-columns:1fr; }
                             .frow .lab { width:100%; } }
  /* PDF (print): ink-saving - white page, no accent fills; LIGHT_GREY bands + accent left bar / underline */
  @media print {
    /* _TEMPLATES\jachbit_pdf_base_template.py standard on EVERY page (CSS page margin boxes): header = title | Jachbit 2026 |
       built + thin grey rule; 3-line footer = label + Page N of M, Bible verses, copyright; Helvetica; 48 pt side margins */
    @page {
      size: letter landscape; margin: 14mm 17mm 26mm 17mm;
      @top-left { content: "F.O.C.U.S.\00A9  OSOK Stats"; font: bold 9pt Helvetica, Arial, sans-serif; color: #002b5c;
                  vertical-align: bottom; padding-bottom: 3pt; border-bottom: 0.5pt solid #d1d1d1; }
      @top-center { content: ""; border-bottom: 0.5pt solid #d1d1d1; }
      @top-right { content: "Jachbit 2026  |  __BUILT__"; font: 8pt Helvetica, Arial, sans-serif; color: #444;
                   vertical-align: bottom; padding-bottom: 3pt; border-bottom: 0.5pt solid #d1d1d1; }
      @bottom-left { content: ""; border-top: 0.4pt solid #d1d1d1; }
      @bottom-center { content: "F.O.C.U.S.\00A9   |   Jachbit 2026   |   OSOK Stats\A John 3:16   |   1 John 3:16   |   Matt 6:33   |   Jer 33:3   |   Prov 3:5-6   |   Prov 27:17\A \00A9  2026 Jachbit. All rights reserved. May not be copied or shared without express written consent of the publisher.  linktr.ee/jachbit";
                       white-space: pre; text-align: center; vertical-align: top; padding-top: 4pt; font: 6.5pt/1.6 Helvetica, Arial, sans-serif;
                       color: #000; border-top: 0.4pt solid #d1d1d1; width: 70%; }
      @bottom-right { content: "Page " counter(page) " of " counter(pages); font: bold 6.5pt Helvetica, Arial, sans-serif; color: #002b5c;
                      vertical-align: top; padding-top: 4pt; border-top: 0.4pt solid #d1d1d1; }
    }
    body, body * { font-family: Helvetica, Arial, sans-serif !important; }
    footer { display:none !important; }   /* the footer is in the page margins on every page */
    body { background:#fff !important; color:#000 !important; font-size:8.5pt; padding:0; }
    .site-header { background:#fff !important; border-bottom:1px solid #999; position:static; padding:0 0 6px; }
    .site-header h1, .header-meta { color:#002b5c !important; } .logo { color:#002b5c !important; }
    .filters, .mandate, .noprint { display:none !important; }
    body.only-trades main.container > *:not(#tradeBlock):not(.subtitle) { display:none !important; }
    .container { padding:6px 0; max-width:none; }
    .subtitle { color:#000; font-size:10px; }
    h2, h3 { background:#f0f0f0 !important; color:#002b5c !important; border-left:4px solid #002b5c; border-bottom:1px solid #002b5c;
             padding:3px 8px; page-break-after:avoid; }
    .kpi { background:#fff !important; border:1px solid #bbb !important; border-top:1px solid #bbb !important; }
    .kpi .k { color:#002b5c !important; } .kpi .v, .kpi .m { color:#000 !important; }
    .pos { color:#0d6125 !important; } .neg { color:#8c1a05 !important; } .warn { color:#8a5a00 !important; }
    .chart { background:#fff !important; border:1px solid #bbb; } .chart .axis { fill:#000 !important; } .chart .curve { stroke:#002b5c !important; }
    th { background:#f0f0f0 !important; color:#002b5c !important; } td { color:#000; border-bottom:1px solid #ddd; }
    tbody tr:nth-child(even) { background:#fafafa !important; }
    .scroll, .scroll.tall { overflow:visible; border:none; max-height:none; width:auto; margin-left:0; } .scroll.tall thead th { position:static; } th.sk .ar { display:none; } table { font-size:7.5pt; } tr { page-break-inside:avoid; }
    .tag { border:1px solid #888; background:#fff !important; color:#000 !important; }
    .empty { background:#fff !important; color:#000 !important; border:1px dashed #999 !important; padding:8px; }
    li { color:#000; }
    footer { color:#000; border-top:1px solid #999; } footer .verse { color:#000 !important; }
    * { -webkit-print-color-adjust:exact; print-color-adjust:exact; }
  }
</style></head>
<body>
<header class="site-header">
  <div class="logo">F.O.C.U.S.<sup>&copy;</sup></div>
  <h1>OSOK Stats</h1><span class="noprint" style="font-weight:bold">__COPYNOTE__</span>
  <div class="header-meta">Jachbit 2026 &middot; built <strong>__BUILT__</strong><br>source: NinjaTrader 8 logs</div>
</header>
<main class="container">
  <div class="subtitle" id="subtitle"></div>
  <div class="filters" id="filters"></div>
  <div class="frow noprint" style="margin:-6px 0 14px">
    <button class="chip act" id="bPdf" title="Print the current filtered view as a PDF (ink-saving style)">PDF</button>
    <button class="chip act" id="bCsv" title="Download the filtered trades as a CSV">CSV export</button>
    <button class="chip act" id="bImp" title="Merge trades from a CSV in the same format (kept in this browser)">CSV import</button>
    <button class="chip" id="bClr" title="Remove the imported trades from this browser">Clear imported</button>
    <input type="file" id="fImp" accept=".csv,text/csv" style="display:none">
    <span class="inote" id="impNote"></span>
  </div>
  <div class="mandate">One-Shot-One-Kill straddle: a few seconds before the start time a Buy Stop and a Sell Stop go in around the price (PAD),
  linked OCO; the first move fills one side and the exit orders go in (No SL: Take Profit only; With SL: Take Profit + Stop Loss;
  MTP: the contracts split over TP1-3, each leg with its own TP (+ SL in With SL MTP), every leg shown with its math;
  ATM Entry: the OSOK ATM window's BRACKET trades - its ATM template or TP1-3 / SL1-3, several exits shown as an average exit price).
  Times are the PC's (Pacific). Built from NinjaTrader's own log files - double-click <b>make_stats.bat</b> after each session.
  Click the filters above: every number below recalculates.</div>
  <div class="kpis" id="kpis"></div>
  <h3>Cumulative P/L (gross, $)</h3>
  <div id="chart"></div>
  <div class="grid2"><div id="bySession"></div><div id="byNews"></div></div>
  <div class="grid2"><div id="byStrat"></div><div id="bySide"></div></div>
  <div class="grid2"><div id="byAcct"></div><div id="byAcctName"></div></div>
  <div class="grid2"><div id="byVer"></div><div></div></div>
  <div id="tradeBlock">
  <h3>Every trade, with the math <button class="chip act noprint" id="bTPdf" title="Print only this table as a PDF (current filters and sort)">PDF</button>
    <button class="chip act noprint" id="bTCsv" title="Download this table as a CSV (current filters and sort, with the result math)">CSV</button></h3>
  <div class="scroll tall"><table><thead id="rowhead"><tr><th class="sk" data-k="n">#</th><th class="l sk" data-k="date">Date</th><th class="l sk" data-k="session">OSOK Time</th><th class="l sk" data-k="news">News</th><th class="sk" data-k="time">Entry fill (PT)</th>
    <th class="sk" data-k="vs">vs start</th><th class="l sk" data-k="version">Strategy</th><th class="l sk" data-k="side">Side</th><th class="sk" data-k="stop">Stop</th><th class="sk" data-k="entry">Fill</th><th class="sk" data-k="slip">Slip</th><th class="sk" data-k="exit">Exit</th>
    <th class="l sk" data-k="pts">Result math</th><th class="sk" data-k="usd">Result</th><th class="l sk" data-k="acct">Account</th></tr></thead><tbody id="rows"></tbody></table></div>
  </div>
  <h2>Read this before trusting the numbers</h2>
  <ul id="caveats"></ul>
</main>
<footer>
  F.O.C.U.S.&copy; &middot; Jachbit 2026 &middot; OSOK Stats<br>
  <span class="verse">John 3:16 | 1 John 3:16 | Matt 6:33 | Jer 33:3 | Prov 3:5-6 | Prov 27:17</span><br>
  &copy; 2026 Jachbit. All rights reserved. May not be copied or shared without express written consent of the publisher. linktr.ee/jachbit
</footer>
<div id="cbox" class="noprint"><div class="in">
  <div class="hd"><span id="cttl"></span><span class="sp"></span>
    <button class="chip" id="cb1m">1 min</button><button class="chip" id="cb1s">1 sec</button><button class="chip act" id="cbx">Close (Esc)</button></div>
  <div class="mt" id="cmath"></div>
  <div id="cplot"></div>
  <div class="lg" id="cleg"></div>
</div></div>
<!--CHART-LIB-->
<script>
const LOGDATA = __DATA__;
const IMPORT_KEY = "focus_osok_stats_imported_v1__" + "__COPYKEY__";
let DATA = [];
const BUILT = "__BUILT__";
const F = { time:"All", strat:"All", acct:"All", news:"All", from:"", to:"" };
const SESSION_ORDER = __SESSION_ORDER__;

const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const num = (v, d=2) => { if (v == null) return "-"; let s = Number(v).toFixed(d); return s.indexOf(".") >= 0 ? s.replace(/0+$/,"").replace(/\.$/,"") : s; };
const money = v => (v > 0 ? "+$" : v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", {minimumFractionDigits:2, maximumFractionDigits:2});
const cls = v => v > 0 ? "pos" : v < 0 ? "neg" : "";

function distinct(key) { return [...new Set(DATA.map(t => t[key]).filter(v => v !== ""))]; }

function chipRow(label, key, values) {
  const all = ["All", ...values];
  return `<div class="frow"><span class="lab">${label}</span>` +
    all.map(v => `<button class="chip ${F[key] === v ? "on" : ""}" data-k="${key}" data-v="${esc(v)}">${esc(v)}</button>`).join("") + `</div>`;
}

function drawFilters() {
  const sessions = distinct("session").sort((a, b) => {
    const ia = SESSION_ORDER.indexOf(a), ib = SESSION_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b); });
  const strats = ["No SL", "With SL", "No SL MTP", "With SL MTP", "ATM Entry", "OSOK history"].filter(s => DATA.some(t => t.strat === s) || s === "No SL" || s === "With SL");
  const news = distinct("news").sort();
  const dates = DATA.map(t => t.date).sort();
  // one chip per account after Paper / Live: paper accounts first, then live, natural order (Paper 2 before Paper 10)
  const accts = acctList(DATA);
  document.getElementById("filters").innerHTML =
    chipRow("OSOK Time", "time", sessions) + chipRow("Strategy", "strat", strats) + chipRow("Account", "acct", ["Paper", "Live", ...accts]) +
    chipRow("News", "news", news.length ? news : []) +
    `<div class="frow"><span class="lab">Dates</span><input type="date" id="dfrom" value="${F.from}" min="${dates[0]||""}" max="${dates[dates.length-1]||""}">
     <span>to</span><input type="date" id="dto" value="${F.to}" min="${dates[0]||""}" max="${dates[dates.length-1]||""}">
     <button class="chip" id="dclear">All dates</button></div>`;
  document.querySelectorAll(".chip[data-k]").forEach(b => b.onclick = () => { F[b.dataset.k] = b.dataset.v; drawFilters(); render(); });
  document.getElementById("dfrom").onchange = e => { F.from = e.target.value; render(); };
  document.getElementById("dto").onchange = e => { F.to = e.target.value; render(); };
  document.getElementById("dclear").onclick = () => { F.from = ""; F.to = ""; drawFilters(); render(); };
}

function acctList(ts) {
  const paperOf = {}; ts.forEach(t => { paperOf[t.acct] = t.paper; });
  return Object.keys(paperOf).filter(a => a !== "").sort((a, b) =>
    (paperOf[a] === paperOf[b] ? 0 : paperOf[a] ? -1 : 1) || a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }));
}
function acctMatch(t) {
  if (F.acct === "All") return true;
  if (F.acct === "Paper") return t.paper;
  if (F.acct === "Live") return !t.paper;
  return t.acct === F.acct;
}

function pick() {
  return DATA.filter(t =>
    (F.time === "All" || t.session === F.time) &&
    (F.strat === "All" || t.strat === F.strat) &&
    acctMatch(t) &&
    (F.news === "All" || t.news === F.news) &&
    (!F.from || t.date >= F.from) && (!F.to || t.date <= F.to));
}

function stats(ts) {
  const done = ts.filter(t => t.result !== "OPEN"), wins = done.filter(t => t.result === "WIN"), losses = done.filter(t => t.result === "LOSS");
  const sum = (a, k) => a.reduce((s, t) => s + t[k], 0);
  const med = a => { if (!a.length) return 0; const s = [...a].sort((x, y) => x - y), m = Math.floor(s.length / 2); return s.length % 2 ? s[m] : (s[m-1] + s[m]) / 2; };
  let peak = 0, cum = 0, mdd = 0;
  done.forEach(t => { cum += t.usd; peak = Math.max(peak, cum); mdd = Math.min(mdd, cum - peak); });
  const gw = sum(wins, "usd"), gl = -sum(losses, "usd");
  return { n: done.length, open: ts.length - done.length, wins: wins.length, losses: losses.length,
           winrate: done.length ? 100 * wins.length / done.length : 0, pts: sum(done, "pts"), usd: sum(done, "usd"),
           avgWin: wins.length ? gw / wins.length : 0, avgLoss: losses.length ? -gl / losses.length : 0,
           pf: gl > 0 ? gw / gl : null, mdd, slipAvg: done.length ? sum(done, "slip") / done.length : 0,
           slipMax: done.length ? Math.max(...done.map(t => t.slip)) : 0, secsMed: med(done.map(t => t.secs)),
           early: done.filter(t => t.vs < 0).length, days: new Set(done.map(t => t.date)).size };
}

function kpis(s) {
  const pf = s.n ? (s.pf === null ? (s.losses ? "-" : "no losses") : s.pf.toFixed(2)) : "-";
  const cards = [
    ["Trades", s.n, `${s.days} sessions${s.open ? ", " + s.open + " open" : ""}`, ""],
    ["Win rate", s.n ? s.winrate.toFixed(0) + "%" : "-", `${s.wins} wins / ${s.losses} losses`, ""],
    ["Net P/L (gross)", money(s.usd), `${num(s.pts)} pts, before commissions`, cls(s.usd)],
    ["Avg per trade", s.n ? money(s.usd / s.n) : "-", s.n ? `${num(s.pts / s.n)} pts avg` : "", cls(s.usd)],
    ["Avg win / loss", s.wins ? money(s.avgWin) : "-", s.losses ? "avg loss " + money(s.avgLoss) : "no losses", ""],
    ["Profit factor", pf, "gross wins / gross losses", ""],
    ["Max drawdown", money(s.mdd), "on the cumulative curve", cls(s.mdd)],
    ["Entry slippage", s.n ? num(s.slipAvg) + " pts" : "-", s.n ? `avg, worst ${num(s.slipMax)} pts (+ = against you)` : "", ""],
    ["Time to exit", s.n ? num(s.secsMed, 1) + " s" : "-", "median, entry fill to exit fill", ""],
  ];
  return cards.map(([k, v, m, c]) => `<div class="kpi"><div class="k">${k}</div><div class="v ${c}">${v}</div><div class="m">${m}</div></div>`).join("");
}

function chart(ts) {
  const done = ts.filter(t => t.result !== "OPEN");
  if (!done.length) return `<div class="empty">No closed trades for these filters.</div>`;
  const W = 900, H = 220, P = 36; let cum = 0; const pts = [0];
  done.forEach(t => { cum += t.usd; pts.push(cum); });
  const lo = Math.min(...pts, 0), hi = Math.max(...pts, 1), span = (hi - lo) || 1;
  const xs = pts.map((_, i) => P + i * (W - 2 * P) / (pts.length - 1)), ys = pts.map(v => H - P - (v - lo) / span * (H - 2 * P));
  const d = xs.map((x, i) => (i ? "L" : "M") + x.toFixed(1) + "," + ys[i].toFixed(1)).join(" ");
  const zy = H - P - (0 - lo) / span * (H - 2 * P);
  const dots = done.map((t, i) => `<circle cx="${xs[i+1].toFixed(1)}" cy="${ys[i+1].toFixed(1)}" r="3.5" fill="${t.usd > 0 ? "var(--green)" : t.usd < 0 ? "var(--red)" : "var(--white)"}"><title>#${i+1} ${t.date} ${t.session}${t.news ? " " + t.news : ""} ${t.side}: ${money(t.usd)} (total ${money(pts[i+1])})</title></circle>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Cumulative P/L"><line x1="${P}" y1="${zy.toFixed(1)}" x2="${W-P}" y2="${zy.toFixed(1)}" class="zero"/>
    <text x="${P}" y="${P-10}" class="axis">${money(hi)}</text><text x="${P}" y="${H-8}" class="axis">${money(lo)}</text><path d="${d}" class="curve"/>${dots}</svg>`;
}

function breakdown(ts, key, title, label) {
  const groups = {};
  ts.filter(t => t.result !== "OPEN").forEach(t => { const k = key === "paper" ? (t.paper ? "Paper" : "Live") : (t[key] || "untagged"); (groups[k] = groups[k] || []).push(t); });
  const keys = key === "acct" ? acctList(ts.filter(t => t.result !== "OPEN")) : Object.keys(groups).sort();
  if (!keys.length) return `<h3>${title}</h3><div class="empty">-</div>`;
  return `<h3>${title}</h3><table><thead><tr><th class="l">${label}</th><th>Trades</th><th>W/L</th><th>Win %</th><th>Pts</th><th>P/L</th><th>Avg slip</th></tr></thead><tbody>` +
    keys.map(k => { const s = stats(groups[k]);
      return `<tr><td class="l">${esc(k)}</td><td>${s.n}</td><td>${s.wins}/${s.losses}</td><td>${s.winrate.toFixed(0)}%</td><td>${num(s.pts)}</td><td class="${cls(s.usd)}">${money(s.usd)}</td><td>${num(s.slipAvg)}</td></tr>`; }).join("") +
    `</tbody></table>`;
}

// closed in parts: each leg's points x contracts, summed, x $/pt  (entry = average fill price)
function legMath(t) {
  const sg = t.side === "LONG" ? 1 : -1;
  let tot = 0;
  const parts = t.legs.map(l => { const p = Math.round(sg * (l[1] - t.entry) * 100) / 100; tot += p * l[2];
    return `${l[0]} ${num(l[1])} = ${p >= 0 ? "+" : ""}${num(p)} x ${l[2]}`; });
  return `entry ${num(t.entry)}: ${parts.join(" + ")} = ${num(tot)} pts x $${num(t.pv)} = ${money(t.usd)}`;
}

// Trade table sort: click a column title; click again to flip. Default = newest first.
let SORT = { k: "date", dir: -1 };
function sortVal(t, k) {
  if (k === "n") return t._n;
  if (k === "date") return t.date + " " + t.time;
  const v = t[k];
  return v == null ? null : v;
}
function sortRows(ts) {
  return ts.map((t, i) => (t._n = i + 1, t)).slice().sort((a, b) => {
    const x = sortVal(a, SORT.k), y = sortVal(b, SORT.k);
    if (x === y) return (b._n - a._n);
    if (x === null || x === "") return 1;
    if (y === null || y === "") return -1;
    const c = (typeof x === "number" && typeof y === "number") ? x - y : String(x).localeCompare(String(y));
    return c * SORT.dir;
  });
}
// The trade box fills the screen below the sticky filter bar, so its frozen titles stay in view
function sizeTradeBox() {
  const f = document.querySelector(".filters");
  if (f) document.documentElement.style.setProperty("--fh", f.offsetHeight + "px");
}
window.addEventListener("resize", sizeTradeBox);
function drawSortHead() {
  sizeTradeBox();
  document.querySelectorAll("#rowhead th.sk").forEach(th => {
    const ar = th.querySelector(".ar"); if (ar) ar.remove();
    if (th.dataset.k === SORT.k) th.insertAdjacentHTML("beforeend", `<span class="ar">${SORT.dir < 0 ? "&#9660;" : "&#9650;"}</span>`);
    th.onclick = () => { SORT = SORT.k === th.dataset.k ? { k: SORT.k, dir: -SORT.dir } : { k: th.dataset.k, dir: th.dataset.k === "date" || th.dataset.k === "n" ? -1 : 1 }; render(); };
  });
}
function rowMath(t) {
  if (t.result === "OPEN") return "still open (no exit fill found yet)";
  const [a, b] = t.side === "LONG" ? [t.exit, t.entry] : [t.entry, t.exit];
  let math = t.legs ? legMath(t) : `${num(a)} - ${num(b)} = ${num(t.pts)} pts x $${num(t.pv)} x ${t.qty} = ${money(t.usd)} (${t.xname})`;
  if (t.tpl && Math.abs(t.exit - t.tpl) > 1e-9) math += ` - TP limit ${num(t.tpl)}, filled better`;
  return math;
}
// CSV of the trade table exactly as shown: current filters + sort, displayed columns, the result math
function tableCsv(ts) {
  const head = ["#", "Date", "Day", "OSOK Time", "News", "Entry fill (PT)", "vs start (s)", "Strategy", "Side", "Qty", "Stop", "Fill",
                "Slip", "Exit", "Points", "P/L $", "Result", "Result math", "Account"];
  const r2 = v => v == null ? "" : Math.round(v * 100) / 100;
  const body = sortRows(ts).map(t => [t._n, t.date, t.dow, t.session, t.news, t.time, t.vs, t.version, t.side, t.qty, r2(t.stop), r2(t.entry),
                r2(t.slip), r2(t.exit), r2(t.pts), r2(t.usd), t.result, rowMath(t), t.acct].map(csvCell).join(","));
  return [head.join(",")].concat(body).join("\r\n");
}
function rows(ts) {
  if (!ts.length) return `<tr><td colspan="15" class="l">No trades for these filters.</td></tr>`;
  return sortRows(ts).map(t => { const i = t._n - 1;
    const math = rowMath(t);
    const ch = t.ch && window.LightweightCharts;
    return `<tr${ch ? ` class="hasch" data-i="${i}" title="Click for the chart"` : ""}><td>${i+1}</td><td class="l">${t.date} ${t.dow}</td><td class="l">${esc(t.session)}</td><td class="l">${t.news ? `<span class="tag news">${esc(t.news)}</span>` : ""}</td>
      <td>${t.time}</td><td class="${t.vs < 0 ? "warn" : ""}">${(t.vs > 0 ? "+" : "") + t.vs.toFixed(1)} s</td><td class="l">${esc(t.version)}</td><td class="l">${t.side}</td>
      <td>${num(t.stop)}</td><td>${num(t.entry)}</td><td>${num(t.slip)}</td><td>${num(t.exit)}</td><td class="l math">${esc(math)}</td>
      <td><span class="tag ${t.result}">${t.result}</span>${t.imported ? ' <span class="tag imp">imported</span>' : ""}${ch ? ' <span class="tag ch noprint">chart</span>' : ""}</td><td class="l">${esc(t.acct)}</td></tr>`; }).join("");
}

function caveats(ts, s) {
  const items = [];
  const nosl = ts.filter(t => t.strat === "No SL" && t.result !== "OPEN");
  if (nosl.length) items.push(`<b>No SL trades have no stop loss.</b> ${nosl.filter(t => t.result === "LOSS").length ? "" : "None of them has lost yet, but "}one release that fills a side and runs the other way can erase many wins: a 60-pt run against 1 MNQ = 60 x $2 = -$120 = 7.5 typical +8-pt wins (+$16 each). The 11/13 8:30 PPI bar swung about 110 pts in seconds.`);
  const better = ts.filter(t => t.tpl && t.exit != null && Math.abs(t.exit - t.tpl) > 1e-9);
  if (better.length) items.push(`<b>Sim fills can be generous.</b> ${better.length} target(s) filled better than their limit because the price was already past it. Live, plan on the TP points; treat the extra as a bonus.`);
  if (s.n) items.push(`<b>Entries before the start time:</b> ${s.early} of ${s.n} filled before it (yellow 'vs start') - pre-event jitter bigger than the PAD, not the event move itself.`);
  if (ts.some(t => t.date === "2026-11-08")) items.push(`<b>11/08 both sides filled</b> (No SL v1.0 / V6): the Buy Stop and the Sell Stop both filled within 0.1 s - the old version's OCO did not hold in that spike. Both reached their TP.`);
  if (ts.some(t => t.pts && Math.abs(t.pts) >= 15.5 && Math.abs(t.pts) <= 16.5)) items.push(`<b>The target was not always 8 pts</b> (e.g. 11/17 18:00 used 16). Compare like with like.`);
  if (ts.some(t => t.strat === "OSOK history")) items.push(`<b>OSOK history</b> = BuyStop / SellStop trades from NinjaTrader's own database, before the first day in the log folder. The database does not record which OSOK strategy (No SL / With SL, old or new version) placed them, so they have their own chip; the trades from the log files keep their exact strategy.`);
  if (ts.some(t => /MTP$/.test(t.strat))) items.push(`<b>MTP (Multi TP)</b> = OSOK_AutoStopOrder_OCO_NoSL_MTP / _WithSL_MTP: the contracts are split over TP1-3, each with its own SL (With SL MTP), and the stops can move to breakeven after a TP. The row shows every leg: its exit price, its points x contracts, then the total.`);
  if (ts.some(t => t.strat === "ATM Entry")) items.push(`<b>ATM Entry</b> = trades from the OSOK ATM Level Entry window in BRACKET mode (Timer, Pick, typed level or MKT). Its LONG / SHORT single entries and manual Chart Trader trades are not counted: they are not OSOK straddles. A trade closed in parts (TP1-3 / SL1-3 / FLATTEN) shows the average exit price of all its contracts.`);
  if (ts.some(t => /\?$/.test(t.version))) items.push(`<b>Versions with a '?'</b> are estimates: the version that was in NinjaTrader at that time, from the deploy copies (versions.txt). A trade right after a deploy, before NT8 recompiled, or on a restored known-good copy may have run another one. Strategies from No SL v1.9.1 / With SL v1.10.1 / No SL MTP v1.0.1 / With SL MTP v1.3.1 / ATM v1.35.1 on write their version into the NT8 log, so their trades show it exactly, without a '?'.`);
  items.push(`<b>Gross, before commissions</b>, at the instrument's $ per point (MNQ $2).`);
  items.push(`<b>Sample size:</b> ${s.n} trade(s) over ${s.days} session(s) for these filters - a start, not proof.`);
  items.push(`<b>News tags</b> come from news_events.txt (one line per release, e.g. 2026-12-10 CPI) and mark that date's trades at the OSOK times with News in their name (osok_times.txt). Add each release as it happens.`);
  return items.map(x => `<li>${x}</li>`).join("");
}

/*CSV-BEGIN*/
const CSV_COLS = ["date","dow","time","session","start","vs","news","strat","version","acct","paper","inst","root","pv","side","qty",
  "stop","entry","slip","exit","xname","xtime","tpl","pts","usd","secs","result","math"];
const CSV_NUM = new Set(["vs","pv","qty","stop","entry","slip","exit","tpl","pts","usd","secs"]);
function mathOf(t) {
  if (t.result === "OPEN" || t.exit == null) return "open";
  if (t.legs) return legMath(t);
  const a = t.side === "LONG" ? t.exit : t.entry, b = t.side === "LONG" ? t.entry : t.exit;
  return `${a} - ${b} = ${t.pts} pts x $${t.pv} x ${t.qty} = ${t.usd}`;
}
function csvCell(v) { const s = v == null ? "" : String(v); return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; }
function toCsv(rows) {
  return [CSV_COLS.join(",")].concat(rows.map(t => CSV_COLS.map(c => csvCell(c === "math" ? mathOf(t) : t[c])).join(","))).join("\r\n") + "\r\n";
}
function parseCsvText(text) {
  const out = []; let row = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (q) { if (ch === '"') { if (text[i+1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n" || ch === "\r") { if (ch === "\r" && text[i+1] === "\n") i++; row.push(cell); cell = ""; if (row.some(c => c !== "")) out.push(row); row = []; }
    else cell += ch;
  }
  row.push(cell); if (row.some(c => c !== "")) out.push(row);
  return out;
}
// CSV text -> trades (same columns as the export). Bad rows are skipped and counted.
function fromCsv(text) {
  const rows = parseCsvText(text.replace(/^\uFEFF/, ""));
  if (!rows.length) return { trades: [], skipped: 0, error: "empty file" };
  const head = rows[0].map(h => h.trim());
  const need = ["date","time","side","entry"];
  const miss = need.filter(n => head.indexOf(n) < 0);
  if (miss.length) return { trades: [], skipped: 0, error: "missing columns: " + miss.join(", ") };
  const trades = []; let skipped = 0;
  rows.slice(1).forEach(r => {
    const t = {};
    head.forEach((h, i) => { if (CSV_COLS.indexOf(h) >= 0 && h !== "math") t[h] = r[i] == null ? "" : r[i]; });
    CSV_NUM.forEach(k => { t[k] = (t[k] === "" || t[k] == null) ? null : Number(t[k]); });
    t.paper = String(t.paper).toLowerCase() === "true" || /^(sim|demo|playback|paper)/i.test(t.acct || "");
    t.side = String(t.side || "").toUpperCase();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(t.date || "") || (t.side !== "LONG" && t.side !== "SHORT") || t.entry == null || isNaN(t.entry)) { skipped++; return; }
    t.qty = t.qty || 1; t.pv = t.pv == null ? 2 : t.pv; t.slip = t.slip || 0; t.vs = t.vs || 0;
    if (t.exit != null && !isNaN(t.exit)) {
      t.pts = t.pts != null ? t.pts : Math.round(((t.side === "LONG" ? t.exit - t.entry : t.entry - t.exit)) * 100) / 100;
      t.usd = t.usd != null ? t.usd : Math.round(t.pts * t.pv * t.qty * 100) / 100;
      t.result = t.result || (t.pts > 0 ? "WIN" : t.pts < 0 ? "LOSS" : "BE");
    } else { t.result = "OPEN"; t.pts = null; t.usd = null; }
    t.session = t.session || "Other"; t.strat = t.strat || "No SL"; t.version = t.version || "imported"; t.news = t.news || "";
    t.dow = t.dow || ""; t.secs = t.secs || 0; t.imported = true;
    trades.push(t);
  });
  return { trades, skipped, error: null };
}
function tradeKey(t) { return [t.date, String(t.time).slice(0, 8), t.acct, t.side, Number(t.entry).toFixed(2)].join("|"); }
// merge: rows already in the log data (same date / time to the second / account / side / entry) are skipped
function mergeTrades(base, extra) {
  const seen = new Set(base.map(tradeKey)); const add = [];
  extra.forEach(t => { const k = tradeKey(t); if (!seen.has(k)) { seen.add(k); add.push(t); } });
  return { merged: base.concat(add).sort((a, b) => (a.date + a.time).localeCompare(b.date + b.time)), added: add.length, dup: extra.length - add.length };
}
/*CSV-END*/

function stamp() { const d = new Date(), p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth()+1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`; }
function loadImported() { try { return JSON.parse(localStorage.getItem(IMPORT_KEY) || "[]"); } catch (e) { return []; } }
function saveImported(rows) { try { localStorage.setItem(IMPORT_KEY, JSON.stringify(rows)); } catch (e) {} }
function rebuildData() {
  const imp = loadImported(); const m = mergeTrades(LOGDATA, imp); DATA = m.merged;
  document.getElementById("impNote").textContent = imp.length ? `${m.added} imported trade(s) included (marked imported)` : "";
}
function wireTools() {
  document.getElementById("bPdf").onclick = () => { const old = document.title; document.title = "FOCUS_OSOK_Stats_" + stamp(); window.print(); setTimeout(() => document.title = old, 1000); };
  document.getElementById("bCsv").onclick = () => {
    const blob = new Blob(["\uFEFF" + toCsv(pick())], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "FOCUS_OSOK_Stats_Trades_" + stamp() + ".csv";
    document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  };
  document.getElementById("bImp").onclick = () => document.getElementById("fImp").click();
  document.getElementById("bTPdf").onclick = () => {
    const old = document.title; document.title = "FOCUS_OSOK_Stats_TradeTable_" + stamp();
    document.body.classList.add("only-trades"); window.print();
    setTimeout(() => { document.title = old; document.body.classList.remove("only-trades"); }, 1000);
  };
  document.getElementById("bTCsv").onclick = () => {
    const blob = new Blob(["\uFEFF" + tableCsv(pick())], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "FOCUS_OSOK_Stats_TradeTable_" + stamp() + ".csv";
    document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  };
  document.getElementById("fImp").onchange = e => {
    const f = e.target.files[0]; if (!f) return;
    const rd = new FileReader();
    rd.onload = () => {
      const r = fromCsv(String(rd.result));
      if (r.error) { alert("CSV import: " + r.error); return; }
      const m = mergeTrades(LOGDATA.concat(loadImported()), r.trades);
      const keep = loadImported().concat(r.trades.filter(t => !LOGDATA.concat(loadImported()).some(x => tradeKey(x) === tradeKey(t))));
      saveImported(keep); rebuildData(); drawFilters(); render();
      alert(`CSV import: ${m.added} trade(s) added, ${m.dup} already there, ${r.skipped} row(s) skipped (bad date / side / entry).`);
      e.target.value = "";
    };
    rd.readAsText(f);
  };
  document.getElementById("bClr").onclick = () => {
    const n = loadImported().length; if (!n) { alert("No imported trades in this browser."); return; }
    if (!confirm(`Remove the ${n} imported trade(s) from this browser? The log trades stay.`)) return;
    saveImported([]); rebuildData(); drawFilters(); render();
  };
}

function render() {
  const ts = pick(), s = stats(ts);
  const f = [F.time, F.strat, F.acct, F.news].map((v, i) => v === "All" ? ["all times", "all strategies", "paper + live", "all news"][i] : v);
  const dates = ts.map(t => t.date).sort();
  document.getElementById("subtitle").textContent = `Jachbit 2026 · ${BUILT} · ${s.n} trades · OSOK Stats · ${f.join(" · ")} · ${F.from || dates[0] || "-"} to ${F.to || dates[dates.length-1] || "-"}`;
  document.getElementById("kpis").innerHTML = kpis(s);
  document.getElementById("chart").innerHTML = chart(ts);
  document.getElementById("bySession").innerHTML = breakdown(ts, "session", "By OSOK Time", "OSOK Time");
  document.getElementById("byNews").innerHTML = breakdown(ts.filter(t => /news/i.test(t.session) || t.news), "news", "News by release", "Release");
  document.getElementById("byStrat").innerHTML = breakdown(ts, "strat", "By strategy", "Strategy");
  document.getElementById("bySide").innerHTML = breakdown(ts, "side", "By side", "Side");
  document.getElementById("byAcct").innerHTML = breakdown(ts, "paper", "Paper vs Live", "Account");
  document.getElementById("byAcctName").innerHTML = breakdown(ts, "acct", "By account", "Account");
  document.getElementById("byVer").innerHTML = breakdown(ts, "version", "By version", "Version");
  document.getElementById("rows").innerHTML = rows(ts);
  drawSortHead();
  document.querySelectorAll("#rows tr.hasch").forEach(r => r.onclick = () => openChart(ts[+r.dataset.i]));
  document.getElementById("caveats").innerHTML = caveats(ts, s);
}

// filters can also come from the link, e.g. OSOK_Stats.html#time=8:30 News&strat=No SL&acct=Live (handy as bookmarks)
try {
  decodeURIComponent(location.hash.slice(1)).split("&").forEach(p => { const [k, v] = p.split("="); if (k in F && v != null) F[k] = v; });
} catch (e) {}

rebuildData();
wireTools();
/* Trade chart (local copy only): candles from the FOCUS-FUTURES-EDGE bar cache, price lines from the NT8 log.
   Times are the PC's (Pacific) wall clock. Price-line names sit right of the candles in the empty right margin. */
let CH = null, CT = null, CRES = "m1";
const LVC = { bracket:"#e8e8e8", tp:"#22c55e", sl:"#ef4444", move:"#fbbf24" };
function pt(date, hms) { const [y,m,d] = date.split("-").map(Number), [h,mi,s] = hms.split(":"); return Date.UTC(y, m-1, d, +h, +mi, Math.floor(+s)) / 1000; }
function closeChart() { if (CH) { CH.remove(); CH = null; } document.getElementById("cbox").style.display = "none"; }
function openChart(t) {
  CT = t; CRES = t.ch.m1 ? "m1" : "s1";
  document.getElementById("cbox").style.display = "flex";
  document.getElementById("cttl").textContent = `${t.date} ${t.dow} · ${t.session}${t.news ? " · " + t.news : ""} · ${t.version} · ${t.side} ${t.qty} ${t.inst} · ${t.acct}`;
  const [a, b] = t.side === "LONG" ? [t.exit, t.entry] : [t.entry, t.exit];
  document.getElementById("cmath").textContent = t.result === "OPEN" ? "still open" :
    "Result: " + (t.legs ? legMath(t) : `${num(a)} - ${num(b)} = ${num(t.pts)} pts x $${num(t.pv)} x ${t.qty} = ${money(t.usd)} (${t.xname})`) +
    `  |  entry stop ${num(t.stop)}, filled ${num(t.entry)} = slip ${num(t.slip)} pts at ${t.time} PT`;
  drawChart();
}
function drawChart() {
  const t = CT, bars = t.ch[CRES];
  document.getElementById("cb1m").style.display = t.ch.m1 ? "" : "none";
  document.getElementById("cb1s").style.display = t.ch.s1 ? "" : "none";
  document.getElementById("cb1m").classList.toggle("on", CRES === "m1");
  document.getElementById("cb1s").classList.toggle("on", CRES === "s1");
  if (CH) { CH.remove(); CH = null; }
  const el = document.getElementById("cplot");
  CH = LightweightCharts.createChart(el, { autoSize: true,
    layout: { background: { color: "#0a1628" }, textColor: "#e8e8e8", fontSize: 13 },
    grid: { vertLines: { color: "#1d2f52" }, horzLines: { color: "#1d2f52" } },
    rightPriceScale: { borderColor: "#2a3f62" },
    timeScale: { borderColor: "#2a3f62", timeVisible: true, secondsVisible: CRES === "s1", rightOffset: 18 },
    crosshair: { mode: 0 } });
  const cs = CH.addCandlestickSeries({ upColor:"#22c55e", downColor:"#ef4444", borderVisible:false, wickUpColor:"#22c55e", wickDownColor:"#ef4444", priceFormat:{ type:"price", precision:2, minMove:0.25 } });
  cs.setData(bars.map(r => ({ time: r[0], open: r[1], high: r[2], low: r[3], close: r[4] })));
  const res = CRES === "m1" ? 60 : 1, snap = s => s - (s % res);
  const lines = (t.lv || []).slice();
  if (!lines.some(l => l[2] === "bracket")) lines.push([(t.side === "LONG" ? "Buy" : "Sell") + " Stop", t.stop, "bracket", t.time]);
  lines.push(["Fill " + num(t.entry), t.entry, "fill", t.time]);
  lines.forEach(l => cs.createPriceLine({ price: l[1], color: l[2] === "fill" ? "#3b82f6" : LVC[l[2]], lineWidth: l[2] === "fill" || l[2] === "move" ? 2 : 1,
    lineStyle: l[2] === "bracket" ? 1 : l[2] === "fill" ? 0 : 2, axisLabelVisible: true, title: l[2] === "fill" ? l[0] : l[0] + " " + num(l[1]) }));
  const exitUp = t.side === "SHORT";               // a short is closed with buys
  const mk = [{ time: snap(pt(t.date, t.time)), position: t.side === "LONG" ? "belowBar" : "aboveBar", color: "#3b82f6",
                shape: t.side === "LONG" ? "arrowUp" : "arrowDown", text: (t.side === "LONG" ? "BUY " : "SELL ") + t.qty }];
  const xs = t.legs ? t.legs.map(l => [l[0], l[1], l[2], l[3]]) : (t.xtime ? [[t.xname, t.exit, t.qty, t.xtime]] : []);
  const grp = {};
  xs.forEach(x => { let s = pt(t.date, x[3]); if (s < pt(t.date, t.time)) s += 86400; const k = snap(s);
    (grp[k] = grp[k] || []).push(x); });
  Object.keys(grp).forEach(k => { const g = grp[k], win = g.some(x => /^(TP|Target|TakeProfit)/.test(x[0]));
    mk.push({ time: +k, position: exitUp ? "belowBar" : "aboveBar", color: win ? "#22c55e" : "#fbbf24",
      shape: exitUp ? "arrowUp" : "arrowDown", text: g.map(x => x[0]).join("+") }); });
  mk.sort((p, q) => p.time - q.time);
  cs.setMarkers(mk);
  CH.timeScale().fitContent();
  const moves = (t.lv || []).filter(l => l[2] === "move").map(l => `${l[0]} to ${num(l[1])} at ${l[3]}`);
  document.getElementById("cleg").innerHTML = `${CRES === "m1" ? "1-minute" : "1-second"} bars, PC time (PT) &middot; white dotted = bracket stops &middot; blue = fill &middot; green dashed = TP &middot; red dashed = SL &middot; amber = stop moved` +
    (moves.length ? ` &middot; <b>${esc(moves.join(", "))}</b>` : "") +
    (CRES === "m1" ? " &middot; a whole OSOK can sit inside one 1-min candle: the markers show every exit, not their order" : "") +
    ` &middot; bars: ${esc(t.ch.src)}${CRES === "s1" ? " (1-sec news window)" : ""}`;
}
document.getElementById("cbx").onclick = closeChart;
document.getElementById("cbox").onclick = e => { if (e.target.id === "cbox") closeChart(); };
document.getElementById("cb1m").onclick = () => { CRES = "m1"; drawChart(); };
document.getElementById("cb1s").onclick = () => { CRES = "s1"; drawChart(); };
document.addEventListener("keydown", e => { if (e.key === "Escape") closeChart(); });

drawFilters();
render();
</script>
</body></html>"""


def parse_account_line(line):
    """'real = public = paper' -> (real, public, 'paper' / 'live' / None); None for a bad line"""
    parts = [p.strip() for p in line.split("=")]
    if len(parts) < 2:
        return None
    kind = None
    if len(parts) >= 3 and parts[-1].lower() in ("paper", "live"):
        kind = parts[-1].lower()
        parts = parts[:-1]
    real, public = "=".join(parts[:-1]).strip(), parts[-1]
    if not real or not public:
        return None
    return real, public, kind


def load_accounts():
    """local\\accounts.txt -> (aliases {real: public}, kinds {real: 'paper' / 'live'})"""
    if not os.path.exists(ACCOUNTS_FILE):
        old = {}
        try:
            with open(OLD_ALIAS_FILE, encoding="utf-8") as fh:
                old = json.load(fh)
        except Exception:
            pass
        with open(ACCOUNTS_FILE, "w", encoding="utf-8") as fh:
            fh.write(ACCOUNTS_HEADER)
            for real, public in old.items():
                fh.write("{} = {} = {}\n".format(real, public, "paper" if is_paper(real) else "live"))
    al, kinds = {}, {}
    with open(ACCOUNTS_FILE, encoding="utf-8-sig") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            p = parse_account_line(line)
            if p is None:
                print("  [skipped] accounts.txt line {} - use: real account name = public name = paper / live".format(n))
                continue
            al[p[0]] = p[1]
            if p[2]:
                kinds[p[0]] = p[2]
    return al, kinds


def aliases_for(trades):
    """real account name -> public name from local\\accounts.txt; a new account gets the first free Paper n / Live n
    (so a renamed name never makes a new account reuse one) and is added to the file"""
    al, kinds = load_accounts()
    added = []
    for t in trades:
        if t["acct"] not in al:
            kind = "Paper" if t["paper"] else "Live"
            taken = {v.strip().lower() for v in al.values()}
            n = 1
            while "{} {}".format(kind, n).lower() in taken:
                n += 1
            al[t["acct"]] = "{} {}".format(kind, n)
            added.append(t["acct"])
    if added:
        with open(ACCOUNTS_FILE, "a", encoding="utf-8") as fh:
            for real in added:
                fh.write("{} = {} = {}\n".format(real, al[real], "paper" if is_paper(real) else "live"))
        print("  [added to accounts.txt] {} new account(s): {}".format(len(added), ", ".join(al[r] for r in added)))
    seen = {}
    for real, alias in al.items():
        seen.setdefault(alias.strip().lower(), []).append(alias)
    for k, v in seen.items():
        if len(v) > 1:
            print("  [warning] {} accounts share the name '{}' in local\\accounts.txt - they show as one "
                  "account on the page; give each its own name".format(len(v), v[0]))
    return al, kinds


def _trade_times(t):
    ets = datetime.strptime(t["date"] + " " + t["time"], "%Y-%m-%d %H:%M:%S.%f")
    if t.get("legs"):
        xt = t["legs"][-1][3]
    elif t.get("xtime"):
        xt = t["xtime"] + ".000"
    else:
        return ets, None
    xts = datetime.strptime(t["date"] + " " + xt, "%Y-%m-%d %H:%M:%S.%f")
    if xts < ets:                        # closed after midnight
        xts += timedelta(days=1)
    return ets, xts


def _short_names(names):
    """['SL2', 'SL3'] -> 'SL2/3'"""
    m = [re.match(r"^([A-Za-z]+)(\d*)$", n) for n in names]
    if all(m) and len({x.group(1) for x in m}) == 1 and all(x.group(2) for x in m):
        return m[0].group(1) + "/".join(x.group(2) for x in m)
    return "/".join(names)


def trade_levels(t, by_key):
    """Price lines for one trade from the log: the bracket's two stops at the fill, each exit order's first price,
    and every later move of it (e.g. the stops to breakeven) -> [[label, price, kind, time]]"""
    import bisect
    ets, xts = _trade_times(t)
    recs = by_key.get((t["acct"], t["inst"]))
    if not recs:
        return []
    end = (xts or ets + timedelta(hours=8)) + timedelta(seconds=1)
    tss = [r[0] for r in recs]
    orders = {}
    for r in recs[bisect.bisect_left(tss, ets - timedelta(seconds=120)):bisect.bisect_right(tss, end)]:
        o = orders.setdefault(r[3], dict(name=r[4], first=r[0], hist=[]))
        if r[6] > 0 and (not o["hist"] or o["hist"][-1][1] != r[6]):
            o["hist"].append((r[0], r[6]))
    lv = {}

    def add(label, price, kind, when):
        k = (round(price, 4), kind)
        if k in lv:
            lv[k][0].append(label)
        else:
            lv[k] = [[label], price, kind, when.strftime("%H:%M:%S.%f")[:-3]]
    for o in orders.values():
        nm, h = o["name"], o["hist"]
        if not h:
            continue
        if nm in ENTRY_NAMES or nm == "Entry":
            if o["first"] > ets:
                continue
            at = [p for ts_, p in h if ts_ <= ets + timedelta(milliseconds=50)] or [h[0][1]]
            add(nm.replace("Stop", " Stop") if nm != "Entry" else "Entry", at[-1], "bracket", ets)
        elif o["first"] >= ets - timedelta(seconds=1):
            kind = "tp" if re.match(r"^(TP|Target|TakeProfit)", nm) else "sl"
            add(nm, h[0][1], kind, h[0][0])
            for ts_, p in h[1:]:
                add(nm, p, "move", ts_)
    out = []
    for names, price, kind, when in sorted(lv.values(), key=lambda v: -v[1]):
        label = _short_names(sorted(set(names)))
        out.append([label + (" moved" if kind == "move" else ""), price, kind, when])
    return out


def _to_pt_secs(ser):
    """tz-aware bar times -> PC (Pacific) wall clock as epoch seconds (the chart shows them as they are)"""
    import pandas as pd
    pt = ser.dt.tz_convert("America/Los_Angeles").dt.tz_localize(None)
    return ((pt - pd.Timestamp(1970, 1, 1)).dt.total_seconds()).round().astype("int64").to_numpy()


def attach_charts(trades):
    """Adds ch (bars) + lv (price lines) to a COPY of each trade for the local page. Returns (trades, note)."""
    try:
        import numpy as np
        import pandas as pd
    except ImportError:
        return trades, "no charts: pandas is not installed"
    if not os.path.isdir(EDGE_CACHE):
        return trades, "no charts: " + EDGE_CACHE + " not found"
    by_key = {}
    for r in sorted(ORDER_LOG, key=lambda r: r[0]):
        by_key.setdefault((r[1], r[2]), []).append(r)
    frames = {}

    def load(tk):
        if tk not in frames:
            f1, fs = (os.path.join(EDGE_CACHE, tk + "_1m.parquet"), os.path.join(EDGE_CACHE, tk + "_1s_news.parquet"))
            m1 = s1 = None
            if os.path.exists(f1):
                d = pd.read_parquet(f1, columns=["et", "symbol", "open", "high", "low", "close"])
                d = d.sort_values("et")
                m1 = (_to_pt_secs(d["et"]), d["symbol"].to_numpy(), d[["open", "high", "low", "close"]].to_numpy())
            if os.path.exists(fs):
                d = pd.read_parquet(fs, columns=["ts", "open", "high", "low", "close"]).sort_values("ts")
                s1 = (_to_pt_secs(d["ts"]), None, d[["open", "high", "low", "close"]].to_numpy())
            frames[tk] = (m1, s1)
        return frames[tk]

    def cut(fr, a, b, code=None):
        if fr is None:
            return None
        ts, sym, ohlc = fr
        i, j = np.searchsorted(ts, a), np.searchsorted(ts, b, side="right")
        if j <= i:
            return None
        idx = np.arange(i, j)
        if code and sym is not None:
            same = [k for k in idx if str(sym[k]).endswith(code)]
            if not same:
                return None              # bars of another contract only: a chart would be off by the roll spread
            idx = same
        return [[int(ts[k])] + [float(x) for x in ohlc[k]] for k in idx]

    out, n1, ns = [], 0, 0
    epoch = datetime(1970, 1, 1)
    for t in trades:
        t = dict(t)
        tk = CHART_FILES.get(t["root"])
        if tk:
            ets, xts = _trade_times(t)
            m = re.search(r"(\d{2})-(\d{2})$", t["inst"])
            code = (MONTH_CODE[int(m.group(1)) - 1] + m.group(2)[-1]) if m else None
            e = int((ets - epoch).total_seconds())
            x = int(((xts or ets) - epoch).total_seconds())
            a, b = e - CHART_BEFORE_MIN * 60, min(x + CHART_AFTER_MIN * 60, e + CHART_MAX_MIN * 60)
            m1f, s1f = load(tk)
            m1 = cut(m1f, a - a % 60, b, code)
            s1 = cut(s1f, e - 150, min(x + 120, e + 330))
            if m1 or s1:
                t["ch"] = dict(m1=m1, s1=s1, src="{} {} (FOCUS-FUTURES-EDGE cache)".format(t["root"], tk))
                n1 += bool(m1)
                ns += bool(s1)
            t["lv"] = trade_levels(t, by_key)
        out.append(t)
    return out, "charts: {} trades with 1-min bars, {} with 1-sec news bars".format(n1, ns)


def write_page(path, trades, built, copynote, copykey):
    page = (PAGE.replace("__DATA__", json.dumps(trades, default=str)).replace("__BUILT__", built)
                .replace("__COPYNOTE__", copynote).replace("__COPYKEY__", copykey)
                .replace("__SESSION_ORDER__", json.dumps(list(dict.fromkeys(lbl for _, lbl in SESSIONS)) + ["Other times"])))
    lib = ""
    if copykey == "local" and os.path.exists(CHART_LIB):      # chart library: local copy only
        with open(CHART_LIB, encoding="utf-8") as fh:
            lib = "<script>\n" + fh.read() + "\n</script>"
    page = page.replace("<!--CHART-LIB-->", lib, 1)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)


def build():
    os.makedirs(os.path.dirname(LOCAL_OUT), exist_ok=True)
    os.makedirs(os.path.dirname(DOCS_OUT), exist_ok=True)
    global SESSIONS
    SESSIONS = load_times()
    news = load_news()
    copied = archive_logs()
    print("Log archive: {} file(s) copied, {} log files in local\\nt8_logs".format(
        copied, len(glob.glob(os.path.join(LOG_ARCHIVE, "log.*.en.txt")))))
    log_events = parse_logs()
    cutoff = first_log_day()
    db_events = parse_db(cutoff)
    events = sorted(db_events + log_events, key=lambda e: e["ts"])
    trades = build_trades(events, news)
    print("Sources: log files from {} | NinjaTrader database before that: {} order fills".format(
        cutoff.strftime("%Y-%m-%d") if cutoff else "-", len(db_events)))
    built = datetime.now().strftime("%Y-%m-%d %H:%M")

    # account list: public names + forced Paper / Live (local\\accounts.txt)
    al, kinds = aliases_for(trades)
    for tr in trades:
        if tr["acct"] in kinds:
            tr["paper"] = kinds[tr["acct"]] == "paper"

    # 1. local copy - real account names + trade charts (never uploaded)
    local_trades, chart_note = attach_charts(trades)
    write_page(LOCAL_OUT, local_trades, built, "local copy (real account names)", "local")
    print("Local charts:", chart_note)

    # 2. GitHub copy - account names masked
    masked = [dict(t, acct=al[t["acct"]]) for t in trades]
    write_page(DOCS_OUT, masked, built, "", "public")
    with open(DOCS_JSON, "w", encoding="utf-8") as fh:
        json.dump(masked, fh, indent=1, default=str)

    # safety check: no real account name may appear in the GitHub copy
    leaked = []
    for p in (DOCS_OUT, DOCS_JSON):
        with open(p, encoding="utf-8") as fh:
            body = fh.read()
        leaked += [a for a in al if a in body]
    closed = [t for t in trades if t["result"] != "OPEN"]
    print("Local page :", LOCAL_OUT)
    print("GitHub page:", DOCS_OUT, "(masked)" if not leaked else "!!! REAL ACCOUNT NAMES FOUND: " + ", ".join(sorted(set(leaked))))
    print("Trades: {} ({} closed) | No SL {} | With SL {} | MTP {} | ATM Entry {} | paper {} | live {}".format(
        len(trades), len(closed), sum(t["strat"] == "No SL" for t in trades), sum(t["strat"] == "With SL" for t in trades),
        sum(t["strat"].endswith("MTP") for t in trades),
        sum(t["strat"] == "ATM Entry" for t in trades),
        sum(t["paper"] for t in trades), sum(not t["paper"] for t in trades)))
    print("OSOK times:", ", ".join("{} {}".format(h, l) for h, l in SESSIONS))
    for sess in list(dict.fromkeys(lbl for _, lbl in SESSIONS)) + ["Other times"]:
        g = [t for t in closed if t["session"] == sess]
        print("  {:13} {:2} trades  {:+.2f}".format(sess, len(g), sum(t["usd"] for t in g)))
    print("News tags:", ", ".join(" ".join(x for x in (d, hm, v) if x)
                                  for (d, hm), v in sorted(news.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))) or "none")
    if leaked:
        raise SystemExit("Masking failed - do NOT upload docs\\ until this is fixed.")


if __name__ == "__main__":
    build()
