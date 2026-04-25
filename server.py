"""
server.py — FastAPI server
Exposes the bot's state, controls, and live Binance data to the HTML dashboard.
Run:  python server.py
Then open:  http://localhost:8000
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from binance import AsyncClient

from core.config_manager import ConfigManager
from core.state import BotState
from core.bot import TradingBot
from backtest.engine import BacktestEngine

# ── Logging ─────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/server.log", encoding="utf-8"),
    ]
)
logger = logging.getLogger("server")

# ── Global singletons ────────────────────────────────────────
config = ConfigManager("config/settings.yaml")
state  = BotState()
bot    = TradingBot(config, state)

# Shared Binance client for price feeds (always on, not tied to bot)
_price_client: Optional[AsyncClient] = None


async def get_price_client() -> AsyncClient:
    global _price_client
    if _price_client is None:
        _price_client = await AsyncClient.create(
            api_key=config.get("binance.api_key", ""),
            api_secret=config.get("binance.api_secret", ""),
        )
    return _price_client


# ── App lifespan ─────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs("logs", exist_ok=True)
    logger.info("NEXUS server starting up...")
    try:
        await get_price_client()
        state.add_log("Server started — price feed connected", "success")
    except Exception as e:
        logger.warning(f"Binance connect failed (check API keys): {e}")
        state.add_log(f"Binance connect failed: {e} — add keys to config/settings.yaml", "error")
    yield
    if _price_client:
        await _price_client.close_connection()
    await bot.stop()
    logger.info("Server shut down.")


app = FastAPI(title="NEXUS Trading Bot API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve the dashboard HTML at root
@app.get("/")
async def dashboard():
    return FileResponse("static/dashboard.html")


# ════════════════════════════════════════════════════════════
# LIVE MARKET DATA endpoints
# ════════════════════════════════════════════════════════════

@app.get("/api/prices")
async def get_prices():
    """Live prices for all configured pairs."""
    pairs = config.get("trading.pairs") or ["BTCUSDT", "ETHUSDT"]
    try:
        client = await get_price_client()
        result = {}
        for pair in pairs:
            ticker = await client.get_symbol_ticker(symbol=pair)
            stats  = await client.get_ticker(symbol=pair)
            result[pair] = {
                "price":     float(ticker["price"]),
                "change24h": float(stats["priceChangePercent"]),
                "high24h":   float(stats["highPrice"]),
                "low24h":    float(stats["lowPrice"]),
                "volume24h": float(stats["volume"]),
            }
        return result
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Price fetch failed: {e}")


@app.get("/api/klines/{symbol}")
async def get_klines(symbol: str, interval: str = "15m", limit: int = 100):
    """OHLCV candle data for charting."""
    try:
        client = await get_price_client()
        raw = await client.get_klines(symbol=symbol, interval=interval, limit=limit)
        return [
            {
                "time":   k[0] // 1000,
                "open":   float(k[1]),
                "high":   float(k[2]),
                "low":    float(k[3]),
                "close":  float(k[4]),
                "volume": float(k[5]),
            }
            for k in raw
        ]
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.get("/api/orderbook/{symbol}")
async def get_orderbook(symbol: str):
    try:
        client = await get_price_client()
        book = await client.get_order_book(symbol=symbol, limit=10)
        return {
            "bids": [[float(p), float(q)] for p, q in book["bids"][:5]],
            "asks": [[float(p), float(q)] for p, q in book["asks"][:5]],
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


# ════════════════════════════════════════════════════════════
# BOT STATUS endpoints
# ════════════════════════════════════════════════════════════

@app.get("/api/status")
async def get_status():
    """Full bot status snapshot."""
    positions = {}
    try:
        client = await get_price_client()
        for sym, pos in state.open_positions.items():
            try:
                ticker = await client.get_symbol_ticker(symbol=sym)
                cur = float(ticker["price"])
            except:
                cur = pos.entry_price
            if pos.side == "BUY":
                pnl = (cur - pos.entry_price) * pos.quantity
            else:
                pnl = (pos.entry_price - cur) * pos.quantity
            positions[sym] = {
                "symbol":      sym,
                "side":        pos.side,
                "entry_price": pos.entry_price,
                "current_price": cur,
                "quantity":    pos.quantity,
                "pnl":         round(pnl, 2),
                "pnl_pct":     round(pnl / (pos.entry_price * pos.quantity) * 100, 2),
                "stop_loss":   pos.stop_loss,
                "take_profit": pos.take_profit,
                "entry_time":  pos.entry_time,
            }
    except Exception:
        pass

    return {
        "running":        state.bot_running,
        "mode":           state.bot_mode,
        "strategy":       state.strategy_name or config.get("strategy.type", "—"),
        "emergency_stop": state.emergency_stop,
        "uptime":         state.get_uptime(),
        "balance":        round(state.current_balance, 2),
        "initial_balance": round(state.initial_balance or 0, 2),
        "total_pnl":      round(state.get_total_pnl(), 2),
        "win_rate":       round(state.get_win_rate(), 1),
        "drawdown":       round(state.get_drawdown_pct(), 2),
        "open_positions": positions,
        "trade_count":    len(state.trade_history),
        "consecutive_losses": state.consecutive_losses,
    }


@app.get("/api/trades")
async def get_trades(limit: int = 50):
    trades = state.trade_history[:limit]
    return [
        {
            "time":     t.time,
            "symbol":   t.symbol,
            "side":     t.side,
            "price":    t.price,
            "quantity": round(t.quantity, 6),
            "pnl":      t.pnl,
            "status":   t.status,
        }
        for t in trades
    ]


@app.get("/api/log")
async def get_log(limit: int = 100):
    return list(reversed(state.log_entries[-limit:]))


# ════════════════════════════════════════════════════════════
# BOT CONTROL endpoints
# ════════════════════════════════════════════════════════════

class StartRequest(BaseModel):
    mode: Optional[str] = None   # paper | live
    strategy: Optional[str] = None

@app.post("/api/bot/start")
async def start_bot(req: StartRequest = StartRequest()):
    if state.bot_running:
        return {"ok": False, "msg": "Bot already running"}
    if req.mode:
        config.set("trading.mode", req.mode)
    if req.strategy:
        config.set("strategy.type", req.strategy)
    try:
        await bot.start()
        return {"ok": True, "msg": f"Bot started — {config.get('trading.mode').upper()} mode"}
    except Exception as e:
        return {"ok": False, "msg": str(e)}


@app.post("/api/bot/stop")
async def stop_bot():
    await bot.stop()
    return {"ok": True, "msg": "Bot stopped"}


@app.post("/api/bot/emergency")
async def emergency_stop():
    await bot.emergency_stop()
    return {"ok": True, "msg": "Emergency stop executed"}


@app.post("/api/positions/{symbol}/close")
async def close_position(symbol: str):
    result = await bot.close_position(symbol)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# ════════════════════════════════════════════════════════════
# SETTINGS endpoints
# ════════════════════════════════════════════════════════════

@app.get("/api/settings")
async def get_settings():
    return {
        "strategy": {
            "type":      config.get("strategy.type"),
            "timeframe": config.get("strategy.timeframe"),
            "params":    config.get("strategy.params") or {},
        },
        "risk": config.get("risk") or {},
        "trading": {
            "pairs": config.get("trading.pairs"),
            "mode":  config.get("trading.mode"),
        },
    }


class SettingsUpdate(BaseModel):
    section: str  # "strategy" | "risk"
    key:     str
    value:   object

@app.post("/api/settings")
async def update_settings(req: SettingsUpdate):
    config.set(f"{req.section}.{req.key}", req.value)
    if bot.risk_manager:
        bot.risk_manager.reload()
    return {"ok": True, "msg": f"Updated {req.section}.{req.key}"}


# ════════════════════════════════════════════════════════════
# BACKTEST endpoint
# ════════════════════════════════════════════════════════════

class BacktestRequest(BaseModel):
    symbol:          Optional[str]   = None
    interval:        Optional[str]   = None
    start_date:      Optional[str]   = None
    initial_capital: Optional[float] = None
    commission_pct:  Optional[float] = None

@app.post("/api/backtest")
async def run_backtest(req: BacktestRequest):
    engine = BacktestEngine(config)
    overrides = {k: v for k, v in req.dict().items() if v is not None}
    try:
        results = await engine.run(overrides)
        return results
    except Exception as e:
        logger.error(f"Backtest error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ════════════════════════════════════════════════════════════
# ACCOUNT info
# ════════════════════════════════════════════════════════════

@app.get("/api/account")
async def get_account():
    """Real Binance account balances (if API keys set)."""
    try:
        client = await get_price_client()
        info = await client.get_account()
        balances = [
            {"asset": b["asset"], "free": float(b["free"]), "locked": float(b["locked"])}
            for b in info["balances"]
            if float(b["free"]) > 0 or float(b["locked"]) > 0
        ]
        return {"balances": balances}
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


if __name__ == "__main__":
    host = config.get("server.host", "0.0.0.0")
    port = int(config.get("server.port", 8000))
    logger.info(f"Starting NEXUS server at http://localhost:{port}")
    uvicorn.run("server:app", host=host, port=port, reload=False, log_level="info")
