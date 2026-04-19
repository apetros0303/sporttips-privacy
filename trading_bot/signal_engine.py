"""
Signal engine.

Combines:
  1. Percentage-based position management rules (from config.BUY_RULES / SELL_RULES)
  2. Market structure confirmation (BOS / CHOCH from StructureAnalyzer)

Only emits actionable signals when BOTH layers agree.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Optional

import pandas as pd

from config import (
    BUY_RULES,
    HOLD_ON_DROP_PCT,
    HOLD_ON_RISE_PCT,
    HOLD_ON_RISE_PCT2,
    SELL_RULES,
    BuyRule,
    SellRule,
)
from position_manager import Position
from structure_analyzer import StructureAnalyzer, StructureResult, StructureSignal

logger = logging.getLogger(__name__)


class Action(Enum):
    BUY  = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    NONE = "NONE"


@dataclass
class Signal:
    action: Action
    symbol: str
    capital_pct: float        # fraction of available cash (BUY) or position (SELL)
    reason: str               # human-readable explanation
    structure: StructureResult


class SignalEngine:
    """
    Evaluates the latest price against open position state and recent bars
    to produce a single Signal per call.
    """

    def __init__(self):
        self._structure = StructureAnalyzer()

    def evaluate(
        self,
        symbol: str,
        current_price: float,
        bars: pd.DataFrame,
        position: Position,
        current_trend: str = "neutral",
    ) -> Signal:
        """
        symbol        : ticker
        current_price : latest trade price
        bars          : OHLCV DataFrame (oldest first, ≥ STRUCTURE_LOOKBACK rows)
        position      : current Position object (may be empty)
        current_trend : "bullish" | "bearish" | "neutral"
        """
        structure = self._structure.analyze(bars, current_trend)

        # ----------------------------------------------------------------
        # Case 1: No existing position — only enter on confirmed BOS
        # ----------------------------------------------------------------
        if not position.is_open:
            return self._entry_signal(symbol, current_price, structure, current_trend)

        # ----------------------------------------------------------------
        # Case 2: Existing position — apply % rules filtered by structure
        # ----------------------------------------------------------------
        ref_price = position.reference_price if position.reference_price > 0 else position.avg_cost
        if ref_price <= 0:
            return Signal(Action.NONE, symbol, 0.0, "No valid reference price", structure)

        change_pct = (current_price - ref_price) / ref_price

        # --- SELL side ---
        if change_pct > 0:
            rule = self._matching_sell_rule(change_pct)
            if rule:
                if self._structure_allows_sell(structure):
                    reason = (
                        f"SELL {rule.position_pct*100:.0f}% — price +{change_pct*100:.1f}% "
                        f"from ref {ref_price:.2f}; {structure.description}"
                    )
                    logger.info("%s: %s", symbol, reason)
                    return Signal(Action.SELL, symbol, rule.position_pct, reason, structure)
                else:
                    reason = (
                        f"HOLD — sell rule triggered (+{change_pct*100:.1f}%) but structure "
                        f"not confirmed: {structure.description}"
                    )
                    return Signal(Action.HOLD, symbol, 0.0, reason, structure)

        # --- BUY (average down) side ---
        if change_pct < 0:
            rule = self._matching_buy_rule(change_pct)
            if rule:
                if self._structure_allows_buy(structure):
                    reason = (
                        f"BUY {rule.capital_pct*100:.0f}% of cash — price {change_pct*100:.1f}% "
                        f"from ref {ref_price:.2f}; {structure.description}"
                    )
                    logger.info("%s: %s", symbol, reason)
                    return Signal(Action.BUY, symbol, rule.capital_pct, reason, structure)
                else:
                    reason = (
                        f"HOLD — buy rule triggered ({change_pct*100:.1f}%) but structure "
                        f"not confirmed: {structure.description}"
                    )
                    return Signal(Action.HOLD, symbol, 0.0, reason, structure)

        # --- Plain HOLD ---
        abs_chg = abs(change_pct)
        if abs_chg <= HOLD_ON_DROP_PCT or abs_chg <= HOLD_ON_RISE_PCT2:
            reason = f"HOLD — change {change_pct*100:.2f}% within hold band"
            return Signal(Action.HOLD, symbol, 0.0, reason, structure)

        return Signal(Action.NONE, symbol, 0.0, "No rule matched", structure)

    # ------------------------------------------------------------------
    # Entry logic (no existing position)
    # ------------------------------------------------------------------

    def _entry_signal(
        self,
        symbol: str,
        current_price: float,
        structure: StructureResult,
        trend: str,
    ) -> Signal:
        if structure.signal in (StructureSignal.BULLISH_BOS, StructureSignal.BULLISH_CHOCH):
            if structure.volume_confirmed:
                reason = (
                    f"Initial BUY entry — {structure.description}"
                )
                return Signal(Action.BUY, symbol, 0.05, reason, structure)
            else:
                return Signal(
                    Action.HOLD, symbol, 0.0,
                    f"Bullish structure but volume unconfirmed — waiting",
                    structure,
                )
        return Signal(Action.NONE, symbol, 0.0, "No entry signal — waiting for BOS", structure)

    # ------------------------------------------------------------------
    # Rule matching
    # ------------------------------------------------------------------

    @staticmethod
    def _matching_buy_rule(change_pct: float) -> Optional[BuyRule]:
        """Return the highest-priority buy rule that applies (largest drop first)."""
        triggered = [r for r in BUY_RULES if change_pct <= -r.drop_pct]
        if not triggered:
            return None
        return max(triggered, key=lambda r: r.drop_pct)

    @staticmethod
    def _matching_sell_rule(change_pct: float) -> Optional[SellRule]:
        """Return the highest-priority sell rule that applies (largest rise first)."""
        triggered = [r for r in SELL_RULES if change_pct >= r.rise_pct]
        if not triggered:
            return None
        return max(triggered, key=lambda r: r.rise_pct)

    # ------------------------------------------------------------------
    # Structure filters
    # ------------------------------------------------------------------

    @staticmethod
    def _structure_allows_buy(structure: StructureResult) -> bool:
        """BUY is allowed when structure is NOT actively bearish."""
        blocked = {StructureSignal.BEARISH_BOS, StructureSignal.BEARISH_CHOCH, StructureSignal.FAKEOUT}
        return structure.signal not in blocked

    @staticmethod
    def _structure_allows_sell(structure: StructureResult) -> bool:
        """SELL is allowed when structure shows bearish confirmation OR is neutral."""
        allowed = {
            StructureSignal.BEARISH_BOS,
            StructureSignal.BEARISH_CHOCH,
            StructureSignal.NONE,
        }
        return structure.signal in allowed
