# Crypto Terminal

Crypto Terminal prints a single color-coded snapshot of BTC, ETH, SOL and TRX prices in USD. It reads hourly candles from [Kraken’s public OHLC endpoint](https://docs.kraken.com/api-reference/market-data/get-ohlc-data). No account or API key is required. The application cannot place orders.

## Quick start

Use Python 3.14 (tested with 3.14.10) and an internet connection. From the project root on Linux or macOS, run

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

On Windows PowerShell, create the environment with `py -3.14 -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1`. Then run the same installation and launch commands.

The application uses Requests and Rich. The pinned requirements also include packages from the development environment.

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

**Why the tilde?** The calculation compares the latest close of the current unfinished candle with the close 24 hourly entries earlier. With continuous data, the elapsed time is about 23–24 hours. The program does not check for gaps in timestamps.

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
| `test_main.py` | Offline tests |
| `requirements.txt` | Pinned environment dependencies |
| `analysis.md` | Initial review in Polish |
| `report.md` | Implementation and verification report in Polish |
