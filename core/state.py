from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional
import threading


@dataclass
class Position:
    symbol: str
    side: str
    entry_price: float
    quantity: float
    entry_time: str = ""
    stop_loss: float = 0.0
    take_profit: float = 0.0


@dataclass
class TradeRecord:
    time: str
    symbol: str
    side: str
    price: float
    quantity: float
    pnl: float
    status: str


class BotState:
    def __init__(self):
        self._lock = threading.Lock()
        self.open_positions: Dict[str, Position] = {}
        self.trade_history: List[TradeRecord] = []
        self.log_entries: List[dict] = []
        self.consecutive_losses: int = 0
        self.emergency_stop: bool = False
        self.emergency_reason: str = ""
        self.daily_start_balance: float = 0.0
        self.peak_balance: float = 0.0
        self.bot_running: bool = False
        self.bot_mode: str = "paper"
        self.strategy_name: str = ""
        self.start_time: Optional[datetime] = None
        self.initial_balance: float = 0.0
        self.current_balance: float = 0.0

    def add_log(self, msg: str, level: str = "info"):
        with self._lock:
            self.log_entries.append({
                "time": datetime.now().strftime("%H:%M:%S"),
                "msg": msg,
                "level": level,
            })
            if len(self.log_entries) > 500:
                self.log_entries.pop(0)

    def add_trade(self, record: TradeRecord):
        with self._lock:
            self.trade_history.insert(0, record)
            if len(self.trade_history) > 200:
                self.trade_history.pop()

    def get_position(self, symbol: str) -> Optional[Position]:
        return self.open_positions.get(symbol)

    def set_position(self, symbol: str, pos: Optional[Position]):
        with self._lock:
            if pos is None:
                self.open_positions.pop(symbol, None)
            else:
                self.open_positions[symbol] = pos

    def set_emergency_stop(self, reason: str = ""):
        self.emergency_stop = True
        self.emergency_reason = reason
        self.add_log(f"EMERGENCY STOP: {reason}", "error")

    def get_drawdown_pct(self) -> float:
        if not self.peak_balance or not self.current_balance:
            return 0.0
        return max(0, (self.peak_balance - self.current_balance) / self.peak_balance * 100)

    def get_total_pnl(self) -> float:
        return sum(t.pnl for t in self.trade_history)

    def get_win_rate(self) -> float:
        if not self.trade_history:
            return 0.0
        wins = sum(1 for t in self.trade_history if t.pnl > 0)
        return wins / len(self.trade_history) * 100

    def get_uptime(self) -> str:
        if not self.start_time:
            return "—"
        delta = datetime.now() - self.start_time
        h = int(delta.total_seconds() // 3600)
        m = int((delta.total_seconds() % 3600) // 60)
        s = int(delta.total_seconds() % 60)
        return f"{h:02d}h {m:02d}m {s:02d}s"
