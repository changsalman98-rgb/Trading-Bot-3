import asyncio
import logging
import numpy as np
import pandas as pd
from binance import AsyncClient
from strategies.factory import StrategyFactory, Signal

logger = logging.getLogger("backtest")


class BacktestEngine:
    def __init__(self, config):
        self.config = config

    async def run(self, overrides: dict = None) -> dict:
        cfg = self.config.get("backtest") or {}
        risk = self.config.get("risk") or {}

        symbol       = (overrides or {}).get("symbol",   cfg.get("symbol",   "BTCUSDT"))
        interval     = (overrides or {}).get("interval", cfg.get("interval", "15m"))
        start_str    = (overrides or {}).get("start_date", cfg.get("start_date", "1 Jan, 2024"))
        initial_cap  = float((overrides or {}).get("initial_capital", cfg.get("initial_capital", 10000)))
        commission   = float((overrides or {}).get("commission_pct",  cfg.get("commission_pct",  0.1))) / 100
        sl_pct       = float(risk.get("stop_loss_pct",   2.5)) / 100
        tp_pct       = float(risk.get("take_profit_pct", 5.0)) / 100
        risk_pct     = float(risk.get("risk_per_trade_pct", 1.5)) / 100

        # Fetch
        client = await AsyncClient.create(
            api_key=self.config.get("binance.api_key", ""),
            api_secret=self.config.get("binance.api_secret", ""),
        )
        try:
            raw = await client.get_historical_klines(symbol, interval, start_str)
        finally:
            await client.close_connection()

        df = pd.DataFrame(raw, columns=[
            "open_time","open","high","low","close","volume",
            "close_time","quote_vol","trades","taker_buy_base","taker_buy_quote","ignore",
        ])
        for col in ["open","high","low","close","volume"]:
            df[col] = df[col].astype(float)
        df["open_time"] = pd.to_datetime(df["open_time"], unit="ms")
        df.set_index("open_time", inplace=True)

        strategy = StrategyFactory.create(self.config)

        balance = initial_cap
        equity  = [initial_cap]
        dates   = [str(df.index[0].date())]
        trades  = []
        open_trade = None
        lookback = 60

        for i in range(lookback, len(df)):
            window = df.iloc[i - lookback: i + 1]
            price  = df["close"].iloc[i]
            high   = df["high"].iloc[i]
            low    = df["low"].iloc[i]
            date   = str(df.index[i].date())

            if open_trade:
                t = open_trade
                closed = False
                if t["side"] == "BUY":
                    if low  <= t["sl"]: t["exit"] = t["sl"]; t["reason"] = "SL"; closed = True
                    elif high >= t["tp"]: t["exit"] = t["tp"]; t["reason"] = "TP"; closed = True
                else:
                    if high >= t["sl"]: t["exit"] = t["sl"]; t["reason"] = "SL"; closed = True
                    elif low  <= t["tp"]: t["exit"] = t["tp"]; t["reason"] = "TP"; closed = True

                if closed:
                    pnl = (t["exit"] - t["entry"]) * t["qty"] if t["side"] == "BUY" \
                          else (t["entry"] - t["exit"]) * t["qty"]
                    pnl -= abs(pnl) * commission * 2
                    t["pnl"] = pnl
                    t["date"] = date
                    balance += pnl
                    trades.append(t)
                    open_trade = None

            if not open_trade:
                sig: Signal = strategy.generate_signal(window)
                if sig.direction != "HOLD" and sig.confidence > 0.3:
                    qty = balance * risk_pct * sig.confidence / price
                    sl = price * (1 - sl_pct) if sig.direction == "BUY" else price * (1 + sl_pct)
                    tp = price * (1 + tp_pct) if sig.direction == "BUY" else price * (1 - tp_pct)
                    open_trade = {"side": sig.direction, "entry": price, "qty": qty, "sl": sl, "tp": tp, "pnl": 0}

            equity.append(round(balance, 2))
            dates.append(date)

        if open_trade:
            t = open_trade
            t["exit"] = df["close"].iloc[-1]
            pnl = (t["exit"] - t["entry"]) * t["qty"] if t["side"] == "BUY" \
                  else (t["entry"] - t["exit"]) * t["qty"]
            t["pnl"] = pnl
            balance += pnl
            trades.append(t)

        return self._metrics(trades, equity, dates, initial_cap, balance, strategy.name)

    def _metrics(self, trades, equity, dates, initial_cap, final_balance, strategy_name):
        eq   = np.array(equity)
        rets = np.diff(eq) / np.maximum(eq[:-1], 1)

        wins  = [t for t in trades if t.get("pnl", 0) > 0]
        loses = [t for t in trades if t.get("pnl", 0) <= 0]

        total_return  = (final_balance - initial_cap) / initial_cap * 100
        win_rate      = len(wins) / len(trades) * 100 if trades else 0
        avg_win       = float(np.mean([t["pnl"] for t in wins]))  if wins  else 0
        avg_loss      = float(np.mean([t["pnl"] for t in loses])) if loses else 0
        profit_factor = (sum(t["pnl"] for t in wins) / abs(sum(t["pnl"] for t in loses))
                         if loses and sum(t["pnl"] for t in loses) != 0 else 999)

        peak = np.maximum.accumulate(eq)
        dd   = (eq - peak) / np.maximum(peak, 1) * 100
        max_dd = float(dd.min())

        bars_per_year = {"1m":525600,"5m":105120,"15m":35040,"1h":8760,"4h":2190,"1d":365}.get("15m", 35040)
        sharpe  = float(rets.mean() / (rets.std() + 1e-9) * np.sqrt(bars_per_year))
        neg     = rets[rets < 0]
        sortino = float(rets.mean() / (neg.std() + 1e-9) * np.sqrt(bars_per_year)) if len(neg) > 0 else 0

        # Monthly returns (sample from equity)
        monthly = []
        if len(dates) > 30:
            step = max(1, len(dates) // 12)
            for i in range(0, min(len(dates) - step, step * 12), step):
                r = (equity[i + step] - equity[i]) / equity[i] * 100
                monthly.append({"month": dates[i][:7], "return": round(r, 2)})

        return {
            "strategy":      strategy_name,
            "total_trades":  len(trades),
            "win_rate":      round(win_rate, 1),
            "total_return":  round(total_return, 2),
            "final_balance": round(final_balance, 2),
            "max_drawdown":  round(max_dd, 2),
            "sharpe":        round(sharpe, 2),
            "sortino":       round(sortino, 2),
            "profit_factor": round(profit_factor, 2),
            "avg_win":       round(avg_win, 2),
            "avg_loss":      round(avg_loss, 2),
            "monthly":       monthly,
            "equity_curve":  equity[::max(1, len(equity)//200)],  # downsample to 200 pts
        }
