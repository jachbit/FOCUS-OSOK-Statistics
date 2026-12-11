# F.O.C.U.S.© OSOK Statistics

Jachbit 2026

Results of the timed **OSOK** (One Shot One Kill) straddle on NinjaTrader 8: a buy stop and a sell stop
placed a few seconds before a set time, one side fills, the other is cancelled (OCO).

**Live page:** the `docs/` folder, published with GitHub Pages.

## What the page shows

- **Filters:** OSOK Time (8:30 News / 9:30 NY Open / 18:00 Globex / Other times), Strategy
  (No SL / With SL / ATM Entry), Account (Paper, Live or one account), News release (CPI, PPI, ...)
  and a date range. Every number, the equity curve and the tables recalculate when a filter is clicked.
  Filters also work as a link, e.g. `#strat=ATM Entry&acct=Paper 2`.
- **Breakdowns:** by OSOK time, 8:30 News by release, by strategy, by side, paper vs live, by account,
  by version.
- **Every trade with its math:** `exit - entry = pts x $/pt x contracts = result`.
- **PDF:** prints the current filtered view in the ink-saving F.O.C.U.S. style
  (save as `FOCUS_OSOK_Stats_YYYYMMDD_HHMMSS.pdf`).
- **CSV export:** the filtered trades, `FOCUS_OSOK_Stats_Trades_YYYYMMDD_HHMMSS.csv`.
- **CSV import:** merges trades from a CSV in the same format. Duplicates (same date, time, account,
  side and entry) are skipped; imported rows are marked *imported* and kept in that browser only.
  **Clear imported** removes them.

Account names are masked on the public page (Paper 1, Paper 2, Live 1 ...).

## Build (local)

1. Tag news releases in `news_events.txt`, one per line: `2026-12-10 CPI`.
   It tags that date's trades at every OSOK time with *News* in its name. For one time only, put the
   time after the date: `2026-12-01 07:00 ISM`. News tags are never automatic.
2. Run `make_stats.bat` (or `python build_stats.py`).
   - `local/OSOK_Stats.html` - your copy with the real account names (never uploaded).
   - `docs/index.html` + `docs/trades.json` - the public copy, account names masked.
   - The build stops with an error if a real account name is found in `docs/`.
3. Commit and push `docs/` to update the live page.

The data comes from NinjaTrader's own log files (`Documents\NinjaTrader 8\log\log.*.en.txt`):

| Strategy | Entry in the log | Exit in the log |
|---|---|---|
| No SL / With SL | BuyStop / SellStop fills from `OSOK_AutoStopOrder_OCO_NoSL` / `_WithSL` (and the older `AutoStopOrderOCOGV6_NoSL` / `GV7_WithSL`) | the next TakeProfit / StopLoss / StopLossMkt fill |
| No SL MTP / With SL MTP | BuyStop / SellStop fills from `OSOK_AutoStopOrder_OCO_NoSL_MTP` / `_WithSL_MTP` | TP1-3 / SL1-3 / StopLossMkt fills until every contract is closed; the row shows every leg with its math |
| ATM Entry | `Entry` fills whose OCO starts with `OSOKATM_` - the BRACKET trades of the `OSOK_ATM_Level_Entry` window | Target1-3 / Stop / Stop1-3 / StopMkt / Close fills until the position is closed (average exit price) |

Exits are matched on the same account and instrument. Manual Chart Trader trades are never counted.
Each fill is tagged with the strategy that placed the order (the log's `strategy '/ID' submitting order` line, matched
to the `Enabling NinjaScript strategy NAME/ID` line), so two OSOK strategies running on the same day are kept apart.

### Strategy version on each trade (2026-12-11)

- **Exact:** from No SL v1.9.1, With SL v1.10.1, No SL MTP v1.0.1, With SL MTP v1.3.1 and ATM Level Entry v1.35.1 on, each
  strategy writes one Information line to the NT8 log when it goes live: `OSOK VERSION <class>/<strategy id> v<version>`.
  The build matches it to the trade's orders by strategy id (ATM Level Entry: that day's line), e.g. `With SL MTP v1.3.1`.
- **Estimate, marked `?`:** older trades get the version that was in NinjaTrader at that time, from `versions.txt`.
  `make_versions.py` (run by make_stats.bat) writes it from `NT8-OSOK\backups\<class>_NT8copy_<time>.cs`: deploy_to_nt8.bat
  saves the copy that was in NT8 just before each deploy, so that version was in use until then. E.g. 12-10 8:30 CPI = With SL MTP v1.1?, 9:30 = v1.2?.

### Trade table: sort, frozen titles, PDF / CSV (2026-12-11)

- Newest first by default; click any column title to sort, click again to flip (arrow shows the column). The # column keeps the date order.
- The table scrolls in its own box, the full window width, with the column titles frozen at the top.
- **PDF** next to the title prints only this table (current filters and sort, page subtitle on top): `FOCUS_OSOK_Stats_TradeTable_<date>_<time>`.
- **CSV** next to the title downloads the table as shown, with the result math: `FOCUS_OSOK_Stats_TradeTable_<date>_<time>.csv`.
  (The CSV in the filter bar is the re-importable trade file, unchanged.)

### Trade charts (local copy only)

`local\OSOK_Stats.html` has a **chart** tag on each trade: click the row for its chart (Esc closes).
- Candles: 1-minute bars of the traded contract (MNQ / MES) from 15 min before the entry to 20 min after the exit,
  and 1-second bars on news days (8:28-8:35 ET). They are read from `FOCUS-FUTURES-EDGE\data\cache`
  (`NQ_1m.parquet`, `ES_1m.parquet`, `*_1s_news.parquet`) - so a trade gets its chart once Futures Edge has
  that day's bars (its daily update).
- Price lines from the NT8 log: both bracket stops at the fill, the fill, every TP / SL, and each stop move
  (e.g. `SL2/3 moved` to breakeven). Names sit in the empty right margin, never on the candles.
- Markers: the entry and every exit. A whole OSOK can fit in one 1-minute candle - switch to 1 sec where there is one.
- The bars are licensed market data (Databento / Tastytrade): they and the chart library (`vendor\`, TradingView
  Lightweight Charts, Apache 2.0) go into the local copy only. `docs\` never contains them.

**Log archive:** NinjaTrader deletes its log files after a few weeks. Every build first copies them into
`local\nt8_logs\` (new or grown files only, nothing there is ever deleted; `local\` is never uploaded because the
logs carry real account names) and reads the archive together with the live log folder. So a trade keeps its exact
strategy (No SL / With SL / MTP / ATM) after NinjaTrader has removed its log. The archive started on 2026-12-10 with the
logs from 2026-11-17 on; the days before that were already gone and stay **OSOK history** (from the database below).

**History before the log folder:** NinjaTrader keeps only recent log files, but its own database
(`Documents\NinjaTrader 8\db\NinjaTrader.sqlite`) keeps every order and fill. For the days before the first log
file the build reads the BuyStop / SellStop fills from a temporary **copy** of that database (NinjaTrader's file
is never opened or changed). The database does not record which OSOK strategy placed an order, so these trades
show as **OSOK history**. Their exit is the next TakeProfit / StopLoss / Close / Exit fill, an unnamed fill
within 30 minutes (a manual or prop-platform close), or the other OSOK side filling (both sides filled).

### Accounts (`local\accounts.txt`)

Your account list stays on your PC (`local\` is never uploaded), one line per account:

```
# real account name = public name = paper / live
SimMyTest = Paper 4 = paper
SimEval_0000 = Eval 1 = paper
123456 = Live 1 = live
```

- **Rename** an account on the public page: change the public name, run `make_stats.bat`, push `docs/`.
  The public name must not contain any part of the real name - the build stops if it does.
- **Paper or Live:** the last part forces the type. Without it, a name starting with Sim / Demo / Playback
  is Paper and anything else is Live.
- **Add** an account by adding a line. An account that trades before it is listed is added by itself as the
  first free *Paper n* / *Live n*.
- Two accounts with the same public name are merged on the page; the build warns about it.
- The public page can't rename accounts itself: that would need the real names online.

### OSOK times (`osok_times.txt`)

The OSOK time of a trade comes from its entry fill time in the log (the PC's clock - the Start Time you
set in the strategy is not in the log). `osok_times.txt` lists the times, one per line, `HH:MM NAME`:

```
05:30 8:30 News
06:30 9:30 NY Open
07:00 10:00 News
15:00 18:00 Globex
```

- A fill within 15 minutes of a listed time gets its name; when two times are close, the nearest wins.
- The same name can be listed twice (e.g. `15:00` and `15:05` for 18:00 Globex).
- Names containing *News* get the `news_events.txt` tags.
- Anything else shows under **Other times**, with its real fill time on the row.
- Each name gets its own filter chip and row in *By OSOK Time*. Re-run `make_stats.bat` after a change.

## Use it with your own NinjaTrader 8

The live page shows the owner's trades. To see **your own** trades, build the page on your own PC -
it reads your NinjaTrader logs and nothing leaves your computer.

1. **Permission:** this project is all rights reserved (see `LICENSE`) - ask the owner before using it.
2. **Python 3:** install it from python.org and tick *Add python.exe to PATH*. No extra packages are needed.
3. **Download:** on this repo page click **Code > Download ZIP** and unzip it anywhere, e.g. `C:\OSOK-Stats`.
4. **The OSOK strategies:** the page only counts trades from the strategies in the table above, found by
   their names in the log. Import them into your NinjaTrader 8 (ask the owner for the `.cs` files; they are
   not in this repo) and trade with them. Trades from other strategies or by hand are not found.
5. **News days:** open `news_events.txt`, delete the example lines and add your own releases, one per line:
   `2026-12-10 CPI`.
6. **Build:** after each session double-click `make_stats.bat`. It opens your page,
   `local\OSOK_Stats.html`, with your real account names.
   - Your NinjaTrader must be the standard install (logs in `Documents\NinjaTrader 8\log`).
   - The page is only as complete as the log folder: if old log files are deleted, their trades drop off
     the page - export a CSV now and then and keep it.
   - The `docs\` folder is rebuilt with your trades (account names masked), replacing the owner's copy
     from the ZIP. Publish it on your own GitHub Pages only if you want a public page.
7. **Times** are your PC's time zone. The starting `osok_times.txt` is set for a Pacific PC
   (05:30 / 06:30 / 15:00). On a PC in another time zone, change those times to your clock - e.g. an
   Eastern PC: `08:30 8:30 News`, `09:30 9:30 NY Open`, `18:00 18:00 Globex`.

**CSV import** only reads a CSV in this page's own export format (the CSV export button), not
NinjaTrader's Trade Performance export.

Not financial advice. Paper results are not live results.

© 2026 Jachbit 2026. All rights reserved - see `LICENSE`.
