from __future__ import annotations
import pandas as pd
import pandas_ta as ta
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class Signal:
    direction: Literal["BUY", "SELL", "HOLD"] = "HOLD"
    confidence: float = 0.0
    meta: dict = field(default_factory=dict)


class BaseStrategy:
    name: str = "base"
    def generate_signal(self, df: pd.DataFrame) -> Signal:
        raise NotImplementedError


class EMACrossStrategy(BaseStrategy):
    name = "EMA Crossover"
    def __init__(self, fast: int = 12, slow: int = 26, trend_filter: bool = True):
        self.fast = fast
        self.slow = slow
        self.trend_filter = trend_filter

    def generate_signal(self, df: pd.DataFrame) -> Signal:
        df = df.copy()
        df["ema_fast"] = ta.ema(df["close"], length=self.fast)
        df["ema_slow"] = ta.ema(df["close"], length=self.slow)
        if self.trend_filter and len(df) >= 200:
            df["ema_200"] = ta.ema(df["close"], length=200)
        last, prev = df.iloc[-1], df.iloc[-2]
        price = last["close"]
        bullish = (not self.trend_filter) or (price > last.get("ema_200", price))
        bearish = (not self.trend_filter) or (price < last.get("ema_200", price))
        if last["ema_fast"] > last["ema_slow"] and prev["ema_fast"] <= prev["ema_slow"] and bullish:
            gap = abs(last["ema_fast"] - last["ema_slow"]) / last["ema_slow"]
            return Signal("BUY", min(gap * 100, 1.0), meta={"cross": "golden"})
        if last["ema_fast"] < last["ema_slow"] and prev["ema_fast"] >= prev["ema_slow"] and bearish:
            gap = abs(last["ema_fast"] - last["ema_slow"]) / last["ema_slow"]
            return Signal("SELL", min(gap * 100, 1.0), meta={"cross": "death"})
        return Signal()


class RSIMeanReversionStrategy(BaseStrategy):
    name = "RSI Mean Reversion"
    def __init__(self, period: int = 14, oversold: float = 30, overbought: float = 70):
        self.period = period
        self.oversold = oversold
        self.overbought = overbought

    def generate_signal(self, df: pd.DataFrame) -> Signal:
        df = df.copy()
        df["rsi"] = ta.rsi(df["close"], length=self.period)
        last = df.iloc[-1]
        rsi = last["rsi"]
        if rsi < self.oversold:
            return Signal("BUY", (self.oversold - rsi) / self.oversold, meta={"rsi": rsi})
        if rsi > self.overbought:
            return Signal("SELL", (rsi - self.overbought) / (100 - self.overbought), meta={"rsi": rsi})
        return Signal()


class BollingerBreakoutStrategy(BaseStrategy):
    name = "Bollinger Breakout"
    def __init__(self, period: int = 20, std: float = 2.0, volume_multiplier: float = 1.5):
        self.period = period
        self.std = std
        self.vol_mult = volume_multiplier

    def generate_signal(self, df: pd.DataFrame) -> Signal:
        df = df.copy()
        bb = ta.bbands(df["close"], length=self.period, std=self.std)
        df = pd.concat([df, bb], axis=1)
        df["avg_vol"] = df["volume"].rolling(20).mean()
        last = df.iloc[-1]
        price = last["close"]
        vol_ok = last["volume"] > last["avg_vol"] * self.vol_mult
        upper = last.get(f"BBU_{self.period}_{self.std}", price * 1.02)
        lower = last.get(f"BBL_{self.period}_{self.std}", price * 0.98)
        if price > upper and vol_ok:
            return Signal("BUY", 0.8)
        if price < lower and vol_ok:
            return Signal("SELL", 0.8)
        return Signal()


class MACDMomentumStrategy(BaseStrategy):
    name = "MACD Momentum"
    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9):
        self.fast = fast
        self.slow = slow
        self.signal = signal

    def generate_signal(self, df: pd.DataFrame) -> Signal:
        df = df.copy()
        macd_df = ta.macd(df["close"], fast=self.fast, slow=self.slow, signal=self.signal)
        df = pd.concat([df, macd_df], axis=1)
        last, prev = df.iloc[-1], df.iloc[-2]
        mc = f"MACD_{self.fast}_{self.slow}_{self.signal}"
        sc = f"MACDs_{self.fast}_{self.slow}_{self.signal}"
        hc = f"MACDh_{self.fast}_{self.slow}_{self.signal}"
        if last[mc] > last[sc] and prev[mc] <= prev[sc] and last[hc] > 0:
            return Signal("BUY", 0.75)
        if last[mc] < last[sc] and prev[mc] >= prev[sc] and last[hc] < 0:
            return Signal("SELL", 0.75)
        return Signal()


class StrategyFactory:
    REGISTRY = {
        "ema":  EMACrossStrategy,
        "rsi":  RSIMeanReversionStrategy,
        "bb":   BollingerBreakoutStrategy,
        "macd": MACDMomentumStrategy,
    }

    @classmethod
    def create(cls, config) -> BaseStrategy:
        name = config.get("strategy.type", "ema")
        params = config.get("strategy.params", {}) or {}
        klass = cls.REGISTRY.get(name)
        if not klass:
            raise ValueError(f"Unknown strategy '{name}'")
        return klass(**params)

    @classmethod
    def names(cls):
        return list(cls.REGISTRY.keys())
