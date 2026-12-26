# kauppatiimi

A paper-trading research project: a small "team" of LLM agents (analyst + critic) that trades **simulated money only**
on daily crypto spot data, wrapped in rules enforced by code rather than by prompts.

This is a learning and portfolio project. **Nothing here is financial advice and no real money is traded.**

## What is in here

- **Risk guard in code** (`rajat.py`, `riskivahti.py`, `salkku.py`): position limits, cash buffer, daily loss stop,
  drawdown emergency brake with a manual reset, and a kill switch file. The models cannot change these.
- **Honest backtesting** (`backtest.py`, `k7.py`, `laaja.py`): walk-forward evaluation with a locked holdout period,
  a random-strategy baseline, multiple-comparison correction with a fixed hypothesis budget, and a buy-and-hold BTC benchmark.
  `laaja.py` builds a point-in-time universe that includes coins that were later delisted, to measure survivorship and selection bias.
- **Data** (`lataa.py`, `historia_lataus.py`, `lahde.py`): daily candles and funding rates from the public Binance data archive.
- **Agents** (`agentit.py`, `paiva.py`, `k7.py`): LLM calls are strictly JSON-in/JSON-out, data is passed as untrusted blocks, and
  every run is capped in calls and cost.
- **Ops** (`sykemittari.py`, `retro.py`, systemd units): health checks, weekly retrospective, Telegram notifications.
- **Verokirjanpito** (`raportti.py`): paivaraportin ja retron rivi "Realisoitunut tulos (paperi, FIFO)" + `python3 -m raportti vero 2026 [flash|pro]`. Kutsuu vain `kirjanpito.fifo` ja `vuosiyhteenveto`.

## Findings so far (October 2026)

- A simple momentum strategy looked good on a hand-picked, hindsight coin list (+68 % to +159 % out of sample),
  but lost 42 % to 72 % once the universe was rebuilt point-in-time. The selection bias was far larger than the survivorship bias.
- No tested strategy has beaten buy-and-hold BTC on both return and Sharpe ratio.

## A/B statistics

`python3 ab_tilasto.py` compares the flash and pro portfolios (read-only): daily-return difference, Sharpe, max drawdown,
paired block-bootstrap CI and the number of days needed for significance. Tests: `test_ab_tilasto.py` (synthetic data).

## Passive paper portfolio and comparison

`passiivinen_kk.py` runs the paper portfolio `passiivinen_kk` (BTC, 12 equal monthly buys of start capital / 12, never sells, real fees and slippage,
Telegram alert at -30 % from peak; alert only, nothing is changed). `passiivinen_vertailu.py` compares BTC, S&P 500 (price index, read by `indeksidata.py` from a CSV file that the owner downloads manually; the code fetches nothing from the network) and
80/20 and 50/50 mixes from 12 different start months, read-only; the holdout stays locked. Tests: `test_passiivinen_kk.py`.

## Daily portfolio report

`python3 salkkuraportti.py --salkku-db <salkku.db> [--viikko] [--ei-tg]` prints (and sends to Telegram) a read-only report of
at most 6 lines: value and change (EUR and %), trades and costs, max drawdown so far, the same starting capital as a passive
monthly purchase (`mittarit.passiiviset`), and one sentence on what the agent did. `--viikko` adds the weekly summary
(who is ahead, worst day, how often the daily trade limit was hit). Tests: `test_salkkuraportti.py`.

EUR metric (off by default): the portfolio is valued in USDT; the default labels print `€` but the amounts are USDT.
With `KAUPPA_EUR_MITTARI=1` the USDT amounts are labelled `USDT` and the report adds the value and return in EUR
(EURUSDT daily candle: closing value at the same day's close, starting capital at the start day's open), and the weekly
summary adds weekly and cumulative return in both USDT and EUR. A missing rate prints `EUR-kurssi puuttuu`, never zero.
Rates come from `python3 historia_lataus.py --eur` (same public Binance archive, separate database `KAUPPA_EUR_DB`,
default `/srv/kauppa/data/eurkurssi.db`; not `historia.db`, whose symbols form the backtest universe).
Tests: `test_eur_mittari.py`.

## Mirror portfolio (peili)

`python3 peili.py [--hae-korko] [--ei-tg]` simulates, on paper only, a portfolio with fixed weights
(USDC 77 %, BNB 16 %, SOL 6 %, BTC 1 %, start 10 000 USDT on 2026-10-15) and compares three ways from the same starting point:
(a) buy and hold, (b) buy and hold + simulated flexible Simple Earn interest on the stablecoin part, and (c) rule-based management:
rebalance when any weight drifts more than 5 percentage points or when the calendar month changes, and a 20 % max drawdown limit
(everything to USDC, locked). No leverage, no futures, no LLM, no keys. The interest rate is read from Binance's public
Simple Earn calculator endpoint and logged with its date (`--hae-korko`, `/srv/kauppa/data/peili_korko.jsonl`).
The simulation is recomputed from market data on every run (deterministic, no portfolio database). The weekly report
(`analyysi/seuranta/seuranta.py`) prints the same three comparisons. Tests: `test_peili.py`.

## Claude portfolio (weekly allocation)

`python3 claude_salkku.py [--hae-main] [--ei-tg]` runs the paper portfolio `claude` (A1387): once a week the cloud Claude
writes a target allocation to `jakauma/claude.json` (format and rules in `jakauma/README.md`); the daily run makes
no model calls and rebalances through the same simulator as flash and pro (`salkku.suorita_paiva`: same limits,
fees, slippage and emergency brake; start capital `rajat.ALKUPAOMA`). Fail closed: an invalid or missing file means no trades
and an alert; an allocation older than 9 days means hold, no new buys and an alert; trades only when some weight drifts more than
5 percentage points from the (risk-clipped) target. `--tarkista FILE` validates a file. The weekly report
(`analyysi/seuranta/seuranta.py`) compares claude, flash, pro and BTC over the same period. Tests: `test_claude_salkku.py`.

## Rule portfolio operations trial (pre-registered, paper money)

`python3 saantokoe.py --saanto a|b|c [--vertailu] [--ei-tg]` runs one of three pre-registered rules on paper, without an LLM,
on top of the same simulator as the other paper portfolios (`salkku.suorita_paiva`: same risk limits, fees, slippage and
emergency brake): (a) BTC when yesterday's close is above its 200-day average, otherwise cash; (b) fixed target weights
(BTC 15 %, ETH 15 %, cash 70 %), checked once a month, traded only when a weight drifts more than 5 percentage points;
(c) b, but a coin goes to cash while it is at or below its 200-day average. Parameters are fixed in advance and locked by tests.

The trial measures automation, not which rule is best: did it run every day, was there data, did alerts fire, and were the
trades made on time. The last day run is the latest day for which every coin of the rule has a candle; a coin whose data
is more than three days old, a gap of three days or a crash produces an alert. Without `--alku` the first run stores its
own date (UTC) as the start day, so try it by hand only with a temporary `--salkku-db`. The daily run is idempotent, a missing
price never causes a trade, and every trade is stored with a one-sentence reason (`kauppa_syy`). A systemd timer template
and install instructions (proposal, not installed) are in `ajastin-mallit/`. Pre-registration: `docs/esirekisterointi-saantokoe-2027.md`.
Tests (synthetic data, including a look-ahead test): `test_saantokoe.py`.

## Tests

```
python3 -m unittest discover -s . -p "test*.py"
```

Standard library only, Python 3.13. Code identifiers and comments are mostly Finnish (ASCII).
