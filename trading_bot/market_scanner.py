"""
Daily market scanner.
Filters the watchlist for stocks that show enough momentum, volume, and
volatility to be worth monitoring by the signal engine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

import pandas as pd

from config import (
    MIN_RELATIVE_VOLUME,
    MIN_ATR_PCT,
    SCAN_WATCHLIST,
    STRUCTURE_LOOKBACK,
)

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    symbol: str
    last_price: float
    rel_volume: float       # today's volume / avg volume
    atr_pct: float          # ATR as % of price
    trend: str              # "bullish" | "bearish" | "neutral"
    swing_high: float
    swing_low: float


class MarketScanner:
    """
    Fetches daily bar data and scores each symbol in the watchlist.
    Returns a ranked list of candidates for the signal engine.
    """

    def __init__(self, data_client):
        """
        data_client: any object exposing .get_bars(symbol, timeframe, limit) -> pd.DataFrame
                     with columns: open, high, low, close, volume (DatetimeIndex)
        """
        self.data_client = data_client

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, watchlist: Optional[List[str]] = None) -> List[ScanResult]:
        symbols = watchlist or SCAN_WATCHLIST
        results: List[ScanResult] = []

        for sym in symbols:
            try:
                result = self._scan_symbol(sym)
                if result:
                    results.append(result)
            except Exception as exc:
                logger.warning("Scanner skipped %s: %s", sym, exc)

        results.sort(key=lambda r: r.rel_volume, reverse=True)
        logger.info("Scan complete — %d/%d symbols passed filters", len(results), len(symbols))
        return results

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _scan_symbol(self, symbol: str) -> Optional[ScanResult]:
        bars = self.data_client.get_bars(symbol, timeframe="1Day", limit=STRUCTURE_LOOKBACK + 20)
        if bars is None or len(bars) < STRUCTURE_LOOKBACK:
            logger.debug("%s: not enough history", symbol)
            return None

        closes  = bars["close"]
        highs   = bars["high"]
        lows    = bars["low"]
        volumes = bars["volume"]

        last_price  = float(closes.iloc[-1])
        avg_volume  = float(volumes.iloc[:-1].mean())
        today_vol   = float(volumes.iloc[-1])
        rel_volume  = today_vol / avg_volume if avg_volume > 0 else 0.0

        atr         = self._atr(bars, period=14)
        atr_pct     = atr / last_price if last_price > 0 else 0.0

        if rel_volume < MIN_RELATIVE_VOLUME:
            logger.debug("%s: rel_volume %.2f < %.2f", symbol, rel_volume, MIN_RELATIVE_VOLUME)
            return None
        if atr_pct < MIN_ATR_PCT:
            logger.debug("%s: atr_pct %.4f < %.4f", symbol, atr_pct, MIN_ATR_PCT)
            return None

        lookback_bars  = bars.iloc[-STRUCTURE_LOOKBACK:]
        swing_high     = float(lookback_bars["high"].max())
        swing_low      = float(lookback_bars["low"].min())
        trend          = self._detect_trend(closes.iloc[-STRUCTURE_LOOKBACK:])

        return ScanResult(
            symbol=symbol,
            last_price=last_price,
            rel_volume=rel_volume,
            atr_pct=atr_pct,
            trend=trend,
            swing_high=swing_high,
            swing_low=swing_low,
        )

    @staticmethod
    def _atr(bars: pd.DataFrame, period: int = 14) -> float:
        high  = bars["high"]
        low   = bars["low"]
        close = bars["close"]
        prev_close = close.shift(1)
        tr = pd.concat(
            [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
        ).max(axis=1)
        return float(tr.rolling(period).mean().iloc[-1])

    @staticmethod
    def _detect_trend(closes: pd.Series) -> str:
        """Simple HH/HL vs LL/LH trend detection on the close series."""
        if len(closes) < 10:
            return "neutral"
        mid = len(closes) // 2
        first_half_mean  = closes.iloc[:mid].mean()
        second_half_mean = closes.iloc[mid:].mean()
        delta = (second_half_mean - first_half_mean) / first_half_mean
        if delta > 0.03:
            return "bullish"
        if delta < -0.03:
            return "bearish"
        return "neutral"
