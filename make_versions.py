"""Writes versions.txt: which OSOK strategy version was in NinjaTrader at each time (an estimate for old trades).

Source: NT8-OSOK\\backups\\<class>_NT8copy_<YYYYMMDD_HHMMSS>.cs - deploy_to_nt8.bat saves the copy that was in
NinjaTrader just before it copied a new one in, so that file's version was the one in use UNTIL that time.
The copy in NinjaTrader's own Strategies folder gives the version in use after the last deploy. Times are PC time (Pacific),
the same clock as the NT8 log. A deploy only counts once NT8 compiles it (F5), so a trade a few minutes after a
deploy can still have run the older version - the stats page marks these versions with '?'.
Trades from strategies that write 'OSOK VERSION' to the NT8 log (v1.x.1 and later) do not need this file.
"""
import os, re, glob
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
OSOK = os.path.join(os.path.dirname(HERE), "NT8-OSOK")
OUT = os.path.join(HERE, "versions.txt")
NT8_STRAT = os.path.join(os.path.expanduser("~"), "Documents", "NinjaTrader 8", "bin", "Custom", "Strategies")
CLASSES = ["OSOK_AutoStopOrder_OCO_NoSL", "OSOK_AutoStopOrder_OCO_WithSL", "OSOK_AutoStopOrder_OCO_NoSL_MTP",
           "OSOK_AutoStopOrder_OCO_WithSL_MTP", "OSOK_ATM_Level_Entry"]
VER_RE = re.compile(r'StrategyVersion = "([\d.]+)"')


def version_of(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        m = VER_RE.search(fh.read())
    return m.group(1) if m else None


def main():
    lines = ["# OSOK strategy versions over time - written by make_versions.py from NT8-OSOK\\backups (deploy copies).",
             "# <class> <version> until <date> <time>  = that version was in NinjaTrader until then (PC time).",
             "# 'until now' = the version in NinjaTrader's Strategies folder today. Used for trades with no 'OSOK VERSION' line in the log;",
             "# the page marks those versions with '?' (estimate)."]
    for cls in CLASSES:
        rows = []
        for p in glob.glob(os.path.join(OSOK, "backups", cls + "_NT8copy_*.cs")):
            m = re.search(r"_NT8copy_(\d{8}_\d{6})\.cs$", p)
            if m:
                rows.append((datetime.strptime(m.group(1), "%Y%m%d_%H%M%S"), version_of(p)))
        rows.sort()
        out, last = [], None
        for ts, v in rows:
            if v is None:
                continue
            if out and out[-1][1] == v:
                out[-1] = (ts, v)              # same version deployed again: extend its 'until'
            else:
                out.append((ts, v))
        nt8 = os.path.join(NT8_STRAT, cls + ".cs")
        cur = version_of(nt8) if os.path.exists(nt8) else None
        for ts, v in out:
            lines.append(f"{cls} {v} until {ts:%Y-%m-%d %H:%M:%S}")
        if cur:
            lines.append(f"{cls} {cur} until now")
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("versions.txt:", len(lines) - 4, "lines")


if __name__ == "__main__":
    main()
