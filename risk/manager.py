from __future__ import annotations
import logging
import pandas as pd
from typing import Tuple
from core.state import BotState
from strategies.factory import Signal

logger = logging.getLogger("risk")


class RiskManager:
    def __init__(self, config, state: BotState):
        self.config = config
        self.state = state
        self._load()

    def _load(self):
        r = self.config.get("risk") or {}
        self.risk_per_trade_pct   = float(r.get("risk_per_trade_pct",   1.5))
        self.max_position_pct     = float(r.get("max_position_pct",    20.0))
        self.max_open_positions   = int(r.get("max_open_positions",       5))
        self.daily_loss_limit_pct = float(r.get("daily_loss_limit_pct",  5.0))
        self.max_drawdown_pct     = float(r.get("max_drawdown_pct",     15.0))
        self.max_consecutive_loss = int(r.get("max_consecutive_loss",     5))
        self.leverage             = float(r.get("leverage",               1))
        self.stop_loss_pct        = float(r.get("stop_loss_pct",         2.5))
        self.take_profit_pct      = float(r.get("take_profit_pct",       5.0))
        self.sizing_model         = r.get("sizing_model", "kelly")

    def reload(self):
        self.config.reload()
        self._load()

    def approve_trade(self, symbol, direction, current_position, account_balance) -> Tuple[bool, str]:
        if self.state.emergency_stop:
            return False, "Emergency stop active"
        if current_position and current_position.side == direction:
            return False, f"Already {direction} {symbol}"
        if len(self.state.open_positions) >= self.max_open_positions:
            return False, f"Max positions ({self.max_open_positions}) reached"
        if self.state.consecutive_losses >= self.max_consecutive_loss:
            return False, f"Consecutive loss limit ({self.max_consecutive_loss}) hit"
        if self.state.daily_start_balance:
            daily_pnl = (account_balance - self.state.daily_start_balance) / self.state.daily_start_balance * 100
            if daily_pnl <= -self.daily_loss_limit_pct:
                self.state.set_emergency_stop("Daily loss limit hit")
                return False, f"Daily loss limit hit ({daily_pnl:.1f}%)"
        dd = self.state.get_drawdown_pct()
        if dd >= self.max_drawdown_pct:
            self.state.set_emergency_stop("Max drawdown breached")
            return False, f"Max drawdown breached ({dd:.1f}%)"
        return True, "OK"

    def calculate_position_size(self, symbol, signal: Signal, account_balance, candles) -> float:
        if self.sizing_model == "kelly":
            effective = self.risk_per_trade_pct * signal.confidence
        else:
            effective = self.risk_per_trade_pct
        risk_amount = account_balance * (effective / 100) * self.leverage
        price = candles["close"].iloc[-1]
        qty = risk_amount / price
        max_qty = (account_balance * self.max_position_pct / 100) / price
        return min(qty, max_qty)

    def get_exit_prices(self, side: str, entry_price: float) -> Tuple[float, float]:
        if side == "BUY":
            sl = entry_price * (1 - self.stop_loss_pct / 100)
            tp = entry_price * (1 + self.take_profit_pct / 100)
        else:
            sl = entry_price * (1 + self.stop_loss_pct / 100)
            tp = entry_price * (1 - self.take_profit_pct / 100)
        return round(sl, 2), round(tp, 2)
