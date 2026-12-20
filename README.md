# Crypto Terminal v0.4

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

The application uses Requests, Rich and Matplotlib. The pinned requirements also include packages from the development environment.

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

Use `--save FILE.png` to write a 1650 × 825 PNG without opening a window. This works on a headless server. The parent directory must exist. Saving replaces any existing file at that path. Interactive viewing requires a desktop and a GUI backend such as TkAgg.

| Period | Candle interval | Closing prices plotted |
|---|---:|---:|
| `24h` | 5 minutes | 289 |
| `7d` | 1 hour | 169 |
| `30d` | 4 hours | 181 |

[Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) provides up to 720 completed candles plus the current unfinished candle. A full 30-day span with both endpoints would need 721 hourly closes, so the 30-day chart uses four-hour candles. Each chart uses one request and ends at the latest completed close. Its last price can differ from the live table.

The Tokyo Night line chart labels prices in USD and closing times in UTC. The program checks the selected window for consecutive, aligned timestamps ending in the current interval. It rejects missing history and invalid closing prices instead of filling gaps. Check your system clock if timestamps are rejected. A request crossing an interval boundary may need a retry.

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

The tests use `unittest.mock` to simulate Kraken responses and network failures. They cover parsing, percentage calculations, price formatting, diagnostics and table rendering after a pair fails.

## Project files

| File | Purpose |
|---|---|
| `main.py` | HTTP requests, validation, calculations and terminal output |
| `test_main.py` | Offline table and API tests |
| `test_charts.py` | Chart, CLI, timestamp and PNG tests |
| `report-v0.4.md` | v0.4 verification report in Polish |
| `requirements.txt` | Pinned environment dependencies |
| `analysis.md` | Initial review in Polish |
| `report.md` | Implementation and verification report in Polish |
