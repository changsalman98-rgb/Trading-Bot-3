import asyncio
import logging
from datetime import datetime
from typing import Optional
import pandas as pd
from binance import AsyncClient
from core.config_manager import ConfigManager
from core.state import BotState, Position, TradeRecord
from strategies.factory import StrategyFactory
from risk.manager import RiskManager

logger = logging.getLogger("bot")


class TradingBot:
    def __init__(self, config: ConfigManager, state: BotState):
        self.config = config
        self.state  = state
        self.client: Optional[AsyncClient] = None
        self.risk_manager: Optional[RiskManager] = None
        self.strategy = None
        self._task: Optional[asyncio.Task] = None

    async def start(self):
        if self.state.bot_running:
            return
        mode = self.config.get("trading.mode", "paper")
        testnet = self.config.get("binance.testnet", False)

        self.client = await AsyncClient.create(
            api_key=self.config.get("binance.api_key", ""),
            api_secret=self.config.get("binance.api_secret", ""),
            testnet=testnet,
        )
        self.strategy = StrategyFactory.create(self.config)
        self.risk_manager = RiskManager(self.config, self.state)

        self.state.bot_running = True
        self.state.bot_mode = mode
        self.state.strategy_name = self.strategy.name
        self.state.start_time = datetime.now()
        self.state.emergency_stop = False

        # Grab initial balance
        bal = await self._get_balance()
        self.state.current_balance = bal
        self.state.daily_start_balance = bal
        self.state.peak_balance = bal
        if not self.state.initial_balance:
            self.state.initial_balance = bal

        self.state.add_log(f"Bot started — mode={mode.upper()} strategy={self.strategy.name}", "success")
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self.state.bot_running = False
        if self._task:
            self._task.cancel()
        if self.client:
            await self.client.close_connection()
        self.state.add_log("Bot stopped", "warning")

    async def emergency_stop(self):
        self.state.set_emergency_stop("Manual emergency stop")
        await self.stop()

    async def close_position(self, symbol: str):
        pos = self.state.get_position(symbol)
        if not pos:
            return {"error": "No position"}
        price = await self._get_price(symbol)
        if pos.side == "BUY":
            pnl = (price - pos.entry_price) * pos.quantity
        else:
            pnl = (pos.entry_price - price) * pos.quantity
        self.state.add_trade(TradeRecord(
            time=datetime.now().strftime("%H:%M:%S"),
            symbol=symbol,
            side="CLOSE",
            price=price,
            quantity=pos.quantity,
            pnl=round(pnl, 2),
            status="Closed",
        ))
        self.state.set_position(symbol, None)
        self.state.current_balance += pnl
        self.state.add_log(f"Position closed: {symbol} PnL=${pnl:.2f}", "success" if pnl > 0 else "warning")
        return {"ok": True, "pnl": pnl}

    async def _loop(self):
        pairs = self.config.get("trading.pairs") or ["BTCUSDT"]
        tf = self.config.get("strategy.timeframe", "15m")
        secs = {"1m":60,"5m":300,"15m":900,"1h":3600,"4h":14400,"1d":86400}.get(tf, 900)

        while self.state.bot_running:
            try:
                for pair in pairs:
                    await self._process(pair, tf)
                # Update balance
                bal = await self._get_balance()
                self.state.current_balance = bal
                self.state.peak_balance = max(self.state.peak_balance, bal)
                await asyncio.sleep(secs)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Loop error: {e}", exc_info=True)
                self.state.add_log(f"Loop error: {e}", "error")
                await asyncio.sleep(30)

    async def _process(self, symbol: str, tf: str):
        candles = await self._fetch_candles(symbol, tf)
        if candles is None:
            return
        signal = self.strategy.generate_signal(candles)
        self.state.add_log(f"{symbol} signal={signal.direction} conf={signal.confidence:.2f}")
        if signal.direction == "HOLD":
            return

        pos = self.state.get_position(symbol)
        bal = self.state.current_balance
        ok, reason = self.risk_manager.approve_trade(symbol, signal.direction, pos, bal)
        if not ok:
            self.state.add_log(f"{symbol} blocked: {reason}", "warning")
            return

        # Close opposing position first
        if pos and pos.side != signal.direction:
            await self.close_position(symbol)

        qty = self.risk_manager.calculate_position_size(symbol, signal, bal, candles)
        price = candles["close"].iloc[-1]
        sl, tp = self.risk_manager.get_exit_prices(signal.direction, price)

        mode = self.config.get("trading.mode", "paper")
        if mode == "live":
            await self._place_live_order(symbol, signal.direction, qty)

        new_pos = Position(
            symbol=symbol, side=signal.direction,
            entry_price=price, quantity=qty,
            entry_time=datetime.now().strftime("%H:%M:%S"),
            stop_loss=sl, take_profit=tp,
        )
        self.state.set_position(symbol, new_pos)
        self.state.add_trade(TradeRecord(
            time=datetime.now().strftime("%H:%M:%S"),
            symbol=symbol, side=signal.direction,
            price=price, quantity=qty, pnl=0.0, status="Open",
        ))
        self.state.add_log(f"{'[PAPER] ' if mode=='paper' else ''}ENTERED {signal.direction} {qty:.6f} {symbol} @ ${price:,.2f} SL=${sl} TP=${tp}", "success")

    async def _place_live_order(self, symbol, side, qty):
        from binance.enums import SIDE_BUY, SIDE_SELL, ORDER_TYPE_MARKET
        try:
            order = await self.client.create_order(
                symbol=symbol,
                side=SIDE_BUY if side == "BUY" else SIDE_SELL,
                type=ORDER_TYPE_MARKET,
                quantity=round(qty, 6),
            )
            self.state.add_log(f"Live order placed: {order.get('orderId')}", "success")
        except Exception as e:
            self.state.add_log(f"Live order failed: {e}", "error")
            raise

    async def _fetch_candles(self, symbol: str, interval: str, limit: int = 200):
        try:
            raw = await self.client.get_klines(symbol=symbol, interval=interval, limit=limit)
            df = pd.DataFrame(raw, columns=[
                "open_time","open","high","low","close","volume",
                "close_time","quote_vol","trades","taker_buy_base","taker_buy_quote","ignore",
            ])
            for col in ["open","high","low","close","volume"]:
                df[col] = df[col].astype(float)
            df["open_time"] = pd.to_datetime(df["open_time"], unit="ms")
            return df.iloc[:-1]
        except Exception as e:
            self.state.add_log(f"Candle fetch failed {symbol}: {e}", "error")
            return None

    async def _get_price(self, symbol: str) -> float:
        try:
            t = await self.client.get_symbol_ticker(symbol=symbol)
            return float(t["price"])
        except:
            return 0.0

    async def _get_balance(self) -> float:
        mode = self.config.get("trading.mode", "paper")
        if mode == "paper":
            return self.state.current_balance or float(self.config.get("backtest.initial_capital", 10000))
        try:
            info = await self.client.get_account()
            usdt = next((a for a in info["balances"] if a["asset"] == "USDT"), None)
            return float(usdt["free"]) if usdt else 0.0
        except:
            return self.state.current_balance or 0.0
