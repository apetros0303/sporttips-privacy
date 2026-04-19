"""
Market structure analysis: Break of Structure (BOS) and Change of Character (CHOCH).

BOS  — price closes beyond the most recent confirmed swing high/low,
       confirming trend continuation.
CHOCH — price breaks structure in the OPPOSITE direction to the prevailing
        trend, signalling a potential reversal.
Fakeout — price touches beyond a level but closes back inside the range.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Tuple

import pandas as pd

from config import FAKEOUT_CLOSE_TOLERANCE, MIN_VOLUME_RATIO, STRUCTURE_LOOKBACK


class StructureSignal(Enum):
    BULLISH_BOS   = "BULLISH_BOS"
    BEARISH_BOS   = "BEARISH_BOS"
    BULLISH_CHOCH = "BULLISH_CHOCH"
    BEARISH_CHOCH = "BEARISH_CHOCH"
    FAKEOUT       = "FAKEOUT"
    NONE          = "NONE"


@dataclass
class StructureResult:
    signal: StructureSignal
    broken_level: float          # the price level that was broken
    volume_confirmed: bool
    retest_held: Optional[bool]  # None = no retest observed yet
    description: str


class StructureAnalyzer:
    """
    Identifies swing highs / lows and classifies the most recent candle's
    price action against those levels.

    Usage:
        analyzer = StructureAnalyzer()
        result   = analyzer.analyze(bars, current_trend="bullish")
    """

    def analyze(
        self,
        bars: pd.DataFrame,
        current_trend: str = "neutral",
    ) -> StructureResult:
        """
        bars: DataFrame with columns high, low, close, volume (oldest first).
              Must have at least STRUCTURE_LOOKBACK rows.
        current_trend: "bullish" | "bearish" | "neutral"
        """
        if len(bars) < STRUCTURE_LOOKBACK:
            return StructureResult(
                signal=StructureSignal.NONE,
                broken_level=0.0,
                volume_confirmed=False,
                retest_held=None,
                description="Not enough data for structure analysis",
            )

        working = bars.iloc[-STRUCTURE_LOOKBACK:].copy().reset_index(drop=True)
        swing_highs = self._find_swing_highs(working)
        swing_lows  = self._find_swing_lows(working)

        last_close  = float(working["close"].iloc[-1])
        last_high   = float(working["high"].iloc[-1])
        last_low    = float(working["low"].iloc[-1])
        last_vol    = float(working["volume"].iloc[-1])
        avg_vol     = float(working["volume"].iloc[:-1].mean())
        vol_ratio   = last_vol / avg_vol if avg_vol > 0 else 0.0
        vol_ok      = vol_ratio >= MIN_VOLUME_RATIO

        # Key levels: most recent confirmed swing high and low
        key_high = swing_highs[-1] if swing_highs else None
        key_low  = swing_lows[-1]  if swing_lows  else None

        # ----------------------------------------------------------------
        # Bullish BOS: close above key swing high
        # ----------------------------------------------------------------
        if key_high and last_close > key_high * (1 + FAKEOUT_CLOSE_TOLERANCE):
            if current_trend in ("bullish", "neutral"):
                signal = StructureSignal.BULLISH_BOS
                desc   = (
                    f"Bullish BOS: close {last_close:.2f} broke key high {key_high:.2f} "
                    f"(vol_ratio={vol_ratio:.2f})"
                )
            else:
                # Was bearish — now breaking up → CHOCH
                signal = StructureSignal.BULLISH_CHOCH
                desc   = (
                    f"Bullish CHOCH: price {last_close:.2f} broke above key high {key_high:.2f} "
                    f"against bearish trend (vol_ratio={vol_ratio:.2f})"
                )
            return StructureResult(
                signal=signal,
                broken_level=key_high,
                volume_confirmed=vol_ok,
                retest_held=None,
                description=desc,
            )

        # ----------------------------------------------------------------
        # Bearish BOS: close below key swing low
        # ----------------------------------------------------------------
        if key_low and last_close < key_low * (1 - FAKEOUT_CLOSE_TOLERANCE):
            if current_trend in ("bearish", "neutral"):
                signal = StructureSignal.BEARISH_BOS
                desc   = (
                    f"Bearish BOS: close {last_close:.2f} broke key low {key_low:.2f} "
                    f"(vol_ratio={vol_ratio:.2f})"
                )
            else:
                # Was bullish — now breaking down → CHOCH
                signal = StructureSignal.BEARISH_CHOCH
                desc   = (
                    f"Bearish CHOCH: price {last_close:.2f} broke below key low {key_low:.2f} "
                    f"against bullish trend (vol_ratio={vol_ratio:.2f})"
                )
            return StructureResult(
                signal=signal,
                broken_level=key_low,
                volume_confirmed=vol_ok,
                retest_held=None,
                description=desc,
            )

        # ----------------------------------------------------------------
        # Fakeout: candle wick pierced but close stayed inside range
        # ----------------------------------------------------------------
        fakeout_up   = (
            key_high
            and last_high > key_high
            and last_close <= key_high
        )
        fakeout_down = (
            key_low
            and last_low < key_low
            and last_close >= key_low
        )
        if fakeout_up or fakeout_down:
            level = key_high if fakeout_up else key_low
            return StructureResult(
                signal=StructureSignal.FAKEOUT,
                broken_level=level,
                volume_confirmed=vol_ok,
                retest_held=None,
                description=f"Fakeout detected at {level:.2f} — wick broke but close held inside",
            )

        return StructureResult(
            signal=StructureSignal.NONE,
            broken_level=0.0,
            volume_confirmed=False,
            retest_held=None,
            description="No structure signal on latest candle",
        )

    def check_retest(
        self,
        bars: pd.DataFrame,
        broken_level: float,
        signal: StructureSignal,
    ) -> Optional[bool]:
        """
        After a BOS, monitor whether price retests the broken level and holds.
        Returns True (held), False (failed), or None (no retest yet).
        """
        recent = bars.iloc[-5:]
        for _, row in recent.iterrows():
            if signal in (StructureSignal.BULLISH_BOS, StructureSignal.BULLISH_CHOCH):
                # Price dipped back to the level (support retest)
                if row["low"] <= broken_level * 1.005:
                    # Did it close back above?
                    return row["close"] > broken_level
            elif signal in (StructureSignal.BEARISH_BOS, StructureSignal.BEARISH_CHOCH):
                if row["high"] >= broken_level * 0.995:
                    return row["close"] < broken_level
        return None

    # ------------------------------------------------------------------
    # Swing detection helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _find_swing_highs(bars: pd.DataFrame, left: int = 3, right: int = 3) -> List[float]:
        highs = bars["high"].values
        result = []
        for i in range(left, len(highs) - right):
            if all(highs[i] > highs[i - j] for j in range(1, left + 1)) and \
               all(highs[i] > highs[i + j] for j in range(1, right + 1)):
                result.append(float(highs[i]))
        return result

    @staticmethod
    def _find_swing_lows(bars: pd.DataFrame, left: int = 3, right: int = 3) -> List[float]:
        lows = bars["low"].values
        result = []
        for i in range(left, len(lows) - right):
            if all(lows[i] < lows[i - j] for j in range(1, left + 1)) and \
               all(lows[i] < lows[i + j] for j in range(1, right + 1)):
                result.append(float(lows[i]))
        return result
