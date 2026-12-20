# Crypto Terminal v0.7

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

![Desktop workspace with simulated prices](crypto-terminal-v0.7-1920.png)

[Full 2560 × 1440 preview](crypto-terminal-v0.7-2560.png) · Both screenshots use simulated data.

The desktop uses Inter or the system sans-serif font, plus JetBrains Mono or a system fixed-width fallback for numeric values. Keep `terminal.svg` and `terminal.qss` beside `desktop.py`.

| Control | Action |
|---|---|
| Watchlist | Select BTC, ETH, SOL or TRX. Rows show USD quotes and approximate daily changes. The small charts show hourly closes including the current quote. |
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

On normal exit Qt saves window geometry, panel widths and visibility, market, period, interval, chart type, indicators and automatic refresh in the user settings for `CryptoTerminal/Desktop`. Market data and zoom are session-only.

Each refresh uses a single worker thread. It loads the selected chart first, then each of the four quotes. Selection changes discard obsolete responses and queue only the last selection. An in-flight HTTP call may need to finish before a new selection loads or the app closes. Changing the chart type or indicators does not make a network request. Refresh keeps manually adjusted axis limits, even when a new candle arrives. Home returns to the full range. Changing the market, range, interval or chart type resets the view.

The GUI always requests 200 extra completed candles for immediate indicator toggles. A market with too little history can still work in CLI mode with fewer indicators. Watchlist quotes include the current hourly candle, while the chart ends at the last completed candle. Update times use the computer's local clock. The chart and cursor use UTC.

If a request fails, **Stale** marks the last successful data for that row or chart. Hover over a failed row for details. **Unavailable** means there is no previous snapshot. Chart snapshots are kept in memory per asset, period and interval until exit. A saved PNG contains the plotted data without the window's freshness status.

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

Desktop tests render offscreen with real Qt events and worker threads. For headless Linux environments you can explicitly run `QT_QPA_PLATFORM=offscreen python -m unittest -v`. The tests use `unittest.mock` to simulate Kraken responses and network failures. They cover parsing, percentage calculations, price formatting, diagnostics and table rendering after a pair fails.

## Project files

| File | Purpose |
|---|---|
| `main.py` | CLI, default table and desktop entry point |
| `desktop.py` | PySide6 workspace, embedded canvas, refresh worker and snapshots |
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
