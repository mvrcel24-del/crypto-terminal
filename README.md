# Crypto Terminal v0.9

Crypto Terminal prints a single color-coded snapshot of BTC, ETH, SOL and TRX prices in USD. It also plots historical prices using candles from [Kraken’s public OHLC endpoint](https://docs.kraken.com/api-reference/market-data/get-ohlc-data). No account or API key is required. The application cannot place orders.

## Quick start

Use Python 3.14 (tested with 3.14.10) and an internet connection. From the project root on Linux or macOS, run

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

On Windows PowerShell, create the environment with `py -3.14 -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1`. Then run the same installation and launch commands.

For an existing uv-managed virtual environment without pip, use `uv pip install --python .venv/bin/python -r requirements.txt`.

The application uses Requests, Rich, Matplotlib and PySide6 (Essentials). The pinned requirements also include packages from the development environment.

## Desktop mode

Run from the activated virtual environment on a graphical desktop.

```sh
python main.py --gui
```

The desktop uses PySide6 Widgets and Matplotlib QtAgg. Start with `--gui` alone. Without arguments the CLI still prints the table. The first launch opens BTC in 24h line mode with automatic refresh enabled.

### Portfolio Analytics

Open **Portfolio** in the top navigation. This is an educational simulator using virtual USD. It has no exchange login, deposits, borrowing, leverage, private API or real orders.

![Portfolio Analytics with simulated quotes and trades](crypto-terminal-v0.9.png)

1. Select **New portfolio**, enter a unique name, a positive starting balance and a percentage fee. The editable examples are USD 10,000 and 0.10%. Use a decimal point. Each portfolio has independent cash, positions, fees and records.
2. Add markets through **Markets**. In **Portfolio**, select **Simulate trade**, choose a market and BUY or SELL, enter units and review the quote, fee and cash change. Confirmation records a simulated fill at the public last price. If the quote changes while the form is open, review the new price and confirm again.
3. Use **Fee** to change the rate for future trades. Valid rates are at least 0% and below 100%, with up to six decimal places. Capital and quantity inputs support up to twelve decimal places.
4. Switch between **Positions** and **Transactions**. **Export CSV** writes the selected portfolio's transactions in execution order with UTC timestamps, symbol, pair, side, quantity, price, rate, commission, realized P&L and remaining cash.

#### Accounting and valuation

- Commission is quantity × price × fee percentage / 100. A purchase reduces cash by the gross amount plus commission and adds that amount to open cost basis. The weighted average is remaining basis divided by units held.
- A sale releases a proportional share of basis. Net proceeds equal the gross amount less commission. Realized P&L is net proceeds less released basis. A final sale releases all remaining basis. The simulator rejects insufficient cash, including fees, and sales above available units.
- Portfolio value is cash plus the marked value of open positions. Unrealized P&L is the market value of open positions less their remaining basis. Total return is 100 × (portfolio value − starting capital) / starting capital. Position returns use remaining basis. Hypothetical future sale fees are excluded.
- The allocation chart includes cash and up to five individual holdings by value. Additional positions are grouped under **Other**. The table still lists every position.
- A single public Ticker response covers the watchlist and holdings in every portfolio, even after a symbol is removed from the watchlist. The 90-second freshness window measures time since retrieval, not the age of the exchange's last trade. Cached prices after restart, failed requests and missing prices cannot authorize fills. Use **Refresh** to request a new quote.
- If any open position lacks a fresh price, the page labels the affected rows **Missing** or **Stale**. It hides total value, allocation, aggregate unrealized P&L and return. Cash, cost basis and realized results remain available. Missing observations create gaps in the history. No pre-creation values are generated.
- The application writes observations at creation, after trades and on accepted quote refreshes. The chart connects recorded points. It does not reconstruct market movements while the app was closed. This simple simulation does not model bid/ask spreads, slippage, liquidity, taxes or exchange trading rules.

The same local `markets.sqlite3` stores portfolios, positions, trades and valuations. Decimal amounts use text columns. Each fill, cash change, basis adjustment and valuation commits in one SQLite transaction. Quote text is converted directly to Decimal for accounting. Floating-point plotting is separate. The CLI remains read-only and independent of the simulator.

### Markets workspace


![Four simulated markets in the v0.8 comparison workspace](crypto-terminal-v0.8.png)

The preview uses simulated data.

The desktop uses Inter or the system sans-serif font, plus JetBrains Mono or a system fixed-width fallback for numeric values. Keep `terminal.svg` and `terminal.qss` beside `desktop.py`.

| Control | Action |
|---|---|
| Watchlist | Click a market to show its individual chart. Rows show USD quotes and approximate daily changes. The small charts show hourly closes including the current quote. |
| Splitters / Statistics | Drag between panels to resize. Toggle the right panel to see range statistics and the latest indicator values. |
| Chart toolbar | Choose range, candle interval, Line or Candle, and open the Indicators menu. |
| Indicator checkboxes | Toggle the six indicators independently using cached history. |
| Refresh / Auto refresh · 60 s | Refresh now or toggle the 60-second timer. Busy ticks are skipped. |
| Zoom / Pan | Select Zoom and drag a rectangle, or select Pan and drag the chart. Click again to leave the tool. |
| Home / Back / Forward | Reset the view or navigate zoom history. |
| Pointer | Inspect OHLCV for the nearest candle. The crosshair shows UTC time and price. Over a lower panel the price label follows the corresponding close. The dashed blue line marks the latest completed close. |
| Export PNG | Save the current chart with its panels and viewport. |

| Range | Available desktop intervals | Default |
|---|---|---|
| 24h | 5m, 15m, 30m, 1h | 5m |
| 7d | 30m, 1h, 4h | 1h |
| 30d | 4h, 24h | 4h |

The statistics panel uses the entire selected period, independent of zoom. The starting close is the baseline for percentage change. High, low, bar count and total base-asset volume exclude the candle that ended at that baseline. The blue range marker shows the latest close between low and high. Indicator values use the selected candle interval.

### Watchlist and market discovery

Press **Ctrl+K**, enter a ticker or USD pair and click a match or press Enter. Search uses Kraken's public [AssetPairs directory](https://docs.kraken.com/api-reference/market-data/get-tradable-asset-pairs), filtered to online spot markets quoted in USD. Bitcoin and Dogecoin use BTC and DOGE in the UI. Search also supports a small dictionary of full names. Where a name is missing, use the symbol. USDT-quoted pairs and other quote currencies are outside this workspace.

Select a row to remove it or move it with the arrow buttons. Keep at least one asset as the active market. The menu sorts by display name (symbol fallback), numeric USD price or approximate 24-hour change in either direction. Missing values appear last. Manual order is saved separately. Moving an asset switches to Manual mode.

### Comparing markets

Choose the primary market, click **Compare**, then select one to three additional watchlist assets. Each line uses **100 × close / first visible close**. For example, 103 represents a 3% increase from the first close. All lines must have matching UTC timestamps. The app rejects mismatched grids and does not fill gaps. Moving the pointer shows indexed values. The statistics panel still describes the primary asset in USD. The selected period remains the normalization baseline when zooming. The chart type displays Line while comparing markets. Click any watchlist row to restore the previous chart type and indicators.

### Keyboard shortcuts

| Keys | Action |
|---|---|
| Ctrl+K / Enter | Focus search / add the highlighted result |
| Ctrl+Delete | Remove the selected market |
| Alt+Up / Alt+Down | Move in manual order |
| Ctrl+M | Choose comparison markets |
| F5 | Refresh, including the selected chart history |
| Ctrl+S | Export PNG |
| Ctrl+I | Open the individual chart's indicators |
| Ctrl+B | Toggle statistics |
| Ctrl+0 | Reset chart view |

### Local data and refresh behavior

The desktop creates `markets.sqlite3` in Qt's per-user application data directory (`QStandardPaths.AppLocalDataLocation`). It saves watchlist edits immediately and retains the most recent quote snapshots, market directory and OHLC history per market and interval. Removing an asset leaves cached history available for reuse. On normal exit, QSettings stores the selected market, sort mode, geometry, layout, period, interval, chart type, indicator switches and refresh preference. Comparison selection and zoom are session-only. The CLI keeps its original four assets and does not use this database.

- Search runs locally. The directory refreshes after 24 hours. An older fallback is marked **Stale catalog**.
- A single worker serializes requests, discards obsolete selections and skips overlapping timer ticks. Current completed candles are reused until the next candle boundary. Manual refresh bypasses that chart cache. Changing indicators, chart type or sort order does not request new data.
- One [Ticker request](https://docs.kraken.com/api-reference/market-data/get-ticker-information) provides last prices for the entire watchlist. The approximate 24-hour change uses a separate hourly baseline. At most six missing hourly histories are filled per refresh. **24h pending** means the price is available but the change and sparkline are waiting for data. Additional cycles can be needed with a large list. With automatic refresh disabled, use F5.
- Desktop requests are spaced at least 1.05 seconds apart, following [Kraken public rate guidance](https://support.kraken.com/gb/articles/206548367-what-are-the-api-rate-limits-). Rate-limit responses trigger a cooldown. Other applications on the same IP may share the limit.
- **Stale** marks old data after errors, quotes older than 90 seconds or missing new closed candles. Hover over the row or status to see details. **Unavailable** means there is no usable snapshot. A stale chart export includes a warning. Timestamps for updates are local. Chart times use UTC.
- The GUI uses 200 extra candles to initialize indicators. A market with too little history can still show a quote. Automatic refresh preserves manually adjusted axes. Home returns to full range. An in-flight HTTP call may finish before a selection change or shutdown completes.

## Historical charts

Run without arguments for the original table. Use `--chart` with BTC, ETH, SOL or TRX (case-insensitive) to open a Matplotlib window. The default chart covers 24 hours.

```sh
python main.py --chart BTC
python main.py --chart ETH --period 7d
python main.py --chart SOL --period 30d --save sol.png
python main.py --chart TRX --period 24h --save trx.png
python main.py --help
python main.py --version
```

### Candles and optional indicators

Choose `--type line` (default) or `--type candle`. All indicator switches are independent and off by default. For example, compare two moving averages on a line chart or export the full candlestick view.

```sh
python main.py --chart ETH --period 7d --type line --sma20 --sma50
python main.py --chart BTC --period 30d --type candle --sma20 --sma50 --ema20 --rsi --volume --volatility --save btc.png
```

Green candles close at or above the open. Red candles close below it. The body spans open to close, and the wick spans low to high. All panels share the UTC close-time axis. These are descriptive statistics only.

| Flag | Calculation and display |
|---|---|
| `--sma20`, `--sma50` | Trailing arithmetic mean of 20 or 50 closes, overlaid on price |
| `--ema20` | First 20 closes averaged, then updated with weight 2/21, overlaid on price |
| `--rsi` | Wilder RSI 14 in a separate panel. Initialize average gains and losses from 14 price changes. Update each average as (13 × previous + current) / 14. RSI = 100 × average gain / (average gain + average loss). A completely flat series gives 50. |
| `--volume` | Volume per candle in units of the base asset, in a separate panel |
| `--volatility` | Separate panel showing 100 times the sample standard deviation (divisor 19 for variance) of 20 simple returns, each computed as close / previous close − 1. Values are percentages per candle without annualization. |

Periods count candles. A 20-period window spans 100 minutes on 24h charts, 20 hours on 7d charts and 80 hours on 30d charts. Volatility values across these intervals have different time scales.

### Export and history

Use `--save FILE.png` to write a PNG without opening a window. The base image is 1650 × 825 pixels and grows taller for additional panels. This works on a headless server. The parent directory must exist. Saving replaces any existing file at that path. Interactive viewing requires a desktop and a GUI backend such as TkAgg.

| Period | Candle interval | Closing prices plotted |
|---|---:|---:|
| `24h` | 5 minutes | 289 |
| `7d` | 1 hour | 169 |
| `30d` | 4 hours | 181 |

[Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) provides up to 720 completed candles plus the current unfinished candle. A full 30-day span with both endpoints would need 721 hourly closes, so the 30-day chart uses four-hour candles. Each chart uses one request and ends at the latest completed close. Its last price can differ from the live table.

Before plotting, the program validates the visible and preceding candles. OHLC prices must be finite and positive, both open and close must lie between low and high, and volume must be finite and nonnegative. It keeps 19 preceding closes for SMA 20, 49 for SMA 50, 20 for volatility, or 200 for EMA and RSI. Only the longest requested history is needed. With all indicators, the three periods require 489, 369 and 381 completed candles respectively. The chart fails if required history is missing. Recursive indicators can differ slightly from calculations seeded on a longer series.

The CLI chart uses the Tokyo Night palette and labels prices in USD and closing times in UTC. The program checks the selected window for consecutive, aligned timestamps ending in the current interval. It rejects missing history and invalid closing prices instead of filling gaps. Check your system clock if timestamps are rejected. A request crossing an interval boundary may need a retry.

Chart errors return exit code 1. Invalid arguments return 2. A table run returns 0 even when individual rows are unavailable.

## Reading the table

Example with simulated data and one unavailable market

```text
            CRYPTO TERMINAL
┏━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┓
┃ Asset ┃       Price ┃ 24H Change (~) ┃
┡━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━┩
│ BTC   │  $99,000.00 │        +10.00% │
│ ETH   │ Unavailable │              - │
│ SOL   │     $145.23 │         -3.42% │
│ TRX   │     $0.2837 │         +1.24% │
└───────┴─────────────┴────────────────┘
```

Green indicates a gain or no change. Red indicates a loss. Run the command again for a new snapshot.

**Why the tilde?** The calculation compares the latest close of the current unfinished candle with the close 24 hourly entries earlier. With continuous data, the elapsed time is about 23–24 hours. The table requires 25 consecutive hourly timestamps.

| USD price | Display |
|---|---|
| At least 1 | 2 decimal places |
| At least 0.01 and below 1 | 4 decimal places |
| At least 0.00000001 and below 0.01 | 8 decimal places |
| Below 0.00000001 | Scientific notation |

## Troubleshooting

A failed market displays `Unavailable`. Each warning on standard error includes the asset, the requested pair and the reason. To save diagnostics separately, run

```sh
python main.py 2> diagnostics.log
```

- **Timeout or connection error** — check your connection and retry. Requests run sequentially with a 15-second timeout setting per request. Total runtime can exceed 15 seconds.
- **HTTP or Kraken error** — check the reported status or exchange message.
- **Missing candles or invalid price** — the calculation needs at least 25 entries and two positive, finite closing prices. The application skips the affected calculation and continues.

## Tests

Run the offline suite from the project root with the virtual environment active.

```sh
python -m unittest -v
```

Desktop tests render offscreen with real Qt events and worker threads. For headless Linux environments you can explicitly run `QT_QPA_PLATFORM=offscreen python -m unittest -v`. The tests use `unittest.mock` to simulate Kraken responses and network failures. They cover market data, charts, portfolio forms, accounting, SQLite isolation and rollback, stale prices and export. Portfolio tests use temporary databases.

## Project files

| File | Purpose |
|---|---|
| `main.py` | CLI, default table and desktop entry point |
| `desktop.py` | Markets / Portfolio navigation, embedded canvas and comparison charts |
| `portfolio.py` | Decimal ledger, positions, transaction history, valuations and CSV |
| `portfolio_ui.py` | Simulator forms, portfolio charts, tables and freshness indicators |
| `test_portfolio.py` | Accounting, SQLite rollback, concurrency, restart and export tests |
| `report-v0.9.md` | Portfolio Analytics implementation and verification report in Polish |
| `markets.py` | SQLite storage, public market API, pacing and normalization |
| `market_worker.py` | Serialized requests and hourly history queue |
| `watchlist.py` | Search, editing, sorting, shortcuts and comparison selection |
| `test_markets.py` | Cache, rate limit, batching and normalization tests |
| `report-v0.8.md` | v0.8 implementation and verification report in Polish |
| `workspace_ui.py` | Watchlist, sparklines, crosshair and range marker |
| `terminal.qss`, `terminal.svg` | Desktop theme and original application icon |
| `report-v0.7.md` | Redesign and verification report in Polish |
| `test_desktop.py` | Desktop integration tests |
| `report-v0.6.md` | Desktop implementation and verification report in Polish |
| `kraken.py` | Public API, OHLCV validation and time windows |
| `indicators.py` | Moving averages, RSI and volatility |
| `charts.py` | Shared plotting logic and CLI PNG export |
| `test_indicators.py` | Mathematical reference cases |
| `report-v0.5.md` | v0.5 verification report in Polish |
| `test_main.py` | Offline table and API tests |
| `test_charts.py` | Chart, CLI, timestamp and PNG tests |
| `report-v0.4.md` | v0.4 verification report in Polish |
| `requirements.txt` | Pinned environment dependencies |
| `analysis.md` | Initial review in Polish |
| `report.md` | Implementation and verification report in Polish |
