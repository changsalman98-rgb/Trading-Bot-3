# NEXUS Trading Bot — Full Stack Setup

## How It Works

```
dashboard.html  ←→  server.py (FastAPI)  ←→  Binance API
   (browser)          (Python)               (live market)
```

- The **dashboard** is a browser UI that talks to the Python server
- The **server** connects to Binance for live prices, executes trades, runs backtests
- All data is **real** — live prices, real orders (in live mode), actual historical data

---

## Setup (5 minutes)

### 1. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 2. Add your Binance API keys
Edit `config/settings.yaml`:
```yaml
binance:
  api_key:    "YOUR_REAL_KEY_HERE"
  api_secret: "YOUR_REAL_SECRET_HERE"
  testnet:    false   # true = safe testnet mode
```

> **Get Binance API keys**: binance.com → Account → API Management → Create API  
> Enable: Read Info + Spot Trading. Do NOT enable withdrawals.

### 3. Start the server
```bash
python server.py
```
You'll see:
```
INFO — Starting NEXUS server at http://localhost:8000
INFO — Connected to Binance
```

### 4. Open the dashboard
Open your browser and go to:
```
http://localhost:8000
```

The dashboard connects automatically. You'll see:
- ✅ Live BTC/ETH prices ticking in the topbar
- ✅ "Binance Connected" pill turns green
- ✅ Real price chart loads

---

## Running the Bot

1. Go to **Overview** tab → Bot Control panel
2. Select **Paper Trading** (safe) or **Live Trading** (real money)
3. Click **▶ Start Bot**
4. Watch the **Log** tab for real-time activity

---

## Paper vs Live Mode

| | Paper | Live |
|---|---|---|
| Prices | Real Binance prices | Real Binance prices |
| Orders | Simulated | **Real orders placed** |
| Balance | Virtual | Your real USDT balance |
| Risk | None | Real financial risk |

**Always run in Paper mode first** until you're satisfied with the strategy.

---

## Backtest

1. Go to **Backtest** tab
2. Set date range, capital, strategy, symbol
3. Click **▶ Run Backtest**

The bot fetches real historical Binance OHLCV data, runs the full strategy simulation, and returns real metrics (Sharpe, drawdown, win rate, monthly returns, equity curve).

---

## Changing Strategy / Risk

- **Strategy tab** — change strategy type, parameters, entry/exit rules → click Deploy
- **Risk tab** — adjust all risk parameters → click Save
- Changes apply immediately (no restart needed)

---

## Project Structure

```
nexus_v2/
├── server.py              ← Run this: python server.py
├── requirements.txt
├── config/
│   └── settings.yaml      ← All config here
├── core/
│   ├── bot.py             ← Trading engine
│   ├── config_manager.py
│   └── state.py           ← Live bot state
├── strategies/
│   └── factory.py         ← EMA, RSI, BB, MACD
├── risk/
│   └── manager.py         ← Risk engine
├── backtest/
│   └── engine.py          ← Backtester (pulls real Binance data)
└── static/
    └── dashboard.html     ← The browser UI
```
