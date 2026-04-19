"""
Risk management layer.

Enforces hard limits before any order is sent to the execution engine:
  - Maximum position size per symbol (% of portfolio)
  - Minimum cash reserve
  - Hard stop-loss per position (-30% from avg cost by default)
  - Portfolio-level drawdown circuit-breaker
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Dict

from config import (
    MAX_DRAWDOWN_PCT,
    MAX_POSITION_PCT,
    MIN_CASH_RESERVE_PCT,
    STOP_LOSS_PCT,
)
from position_manager import Position, PositionManager

logger = logging.getLogger(__name__)


class RiskVerdict(Enum):
    ALLOW   = "ALLOW"
    BLOCK   = "BLOCK"
    STOP_LOSS = "STOP_LOSS"


@dataclass
class RiskCheck:
    verdict: RiskVerdict
    reason: str


class RiskManager:
    """
    Call .check_buy() or .check_sell() before submitting any order.
    Both return a RiskCheck; only execute if verdict == ALLOW.
    """

    def __init__(self, position_manager: PositionManager):
        self._pm = position_manager
        self._trading_halted = False
        self._portfolio_peak: float = 0.0  # tracks highest portfolio value seen

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def check_buy(
        self,
        symbol: str,
        proposed_spend: float,
        current_price: float,
        cash_available: float,
        portfolio_value: float,
    ) -> RiskCheck:
        if self._trading_halted:
            return RiskCheck(RiskVerdict.BLOCK, "Trading halted — drawdown circuit-breaker active")

        # Drawdown check
        dd_check = self._drawdown_check(portfolio_value)
        if dd_check:
            return dd_check

        # Cash reserve check
        reserve_needed = portfolio_value * MIN_CASH_RESERVE_PCT
        if cash_available - proposed_spend < reserve_needed:
            return RiskCheck(
                RiskVerdict.BLOCK,
                f"Insufficient cash: spend={proposed_spend:.2f} would breach "
                f"{MIN_CASH_RESERVE_PCT*100:.0f}% reserve",
            )

        # Position concentration check
        pos = self._pm.get(symbol)
        current_exposure = pos.shares * current_price
        new_exposure     = current_exposure + proposed_spend
        if new_exposure > portfolio_value * MAX_POSITION_PCT:
            return RiskCheck(
                RiskVerdict.BLOCK,
                f"{symbol}: new exposure {new_exposure:.2f} exceeds "
                f"{MAX_POSITION_PCT*100:.0f}% of portfolio ({portfolio_value:.2f})",
            )

        return RiskCheck(RiskVerdict.ALLOW, "Risk checks passed")

    def check_sell(
        self,
        symbol: str,
        current_price: float,
        portfolio_value: float,
    ) -> RiskCheck:
        if self._trading_halted:
            return RiskCheck(RiskVerdict.BLOCK, "Trading halted — drawdown circuit-breaker active")

        dd_check = self._drawdown_check(portfolio_value)
        if dd_check:
            return dd_check

        pos = self._pm.get(symbol)
        if not pos.is_open:
            return RiskCheck(RiskVerdict.BLOCK, f"{symbol}: no open position to sell")

        # Hard stop-loss
        if pos.avg_cost > 0 and current_price < pos.avg_cost * (1 - STOP_LOSS_PCT):
            logger.warning(
                "%s STOP-LOSS triggered: price=%.4f avg_cost=%.4f (%.1f%% loss)",
                symbol, current_price, pos.avg_cost,
                (current_price - pos.avg_cost) / pos.avg_cost * 100,
            )
            return RiskCheck(
                RiskVerdict.STOP_LOSS,
                f"{symbol}: stop-loss hit at {current_price:.4f} "
                f"(avg_cost={pos.avg_cost:.4f}, -{STOP_LOSS_PCT*100:.0f}% threshold)",
            )

        return RiskCheck(RiskVerdict.ALLOW, "Risk checks passed")

    def update_peak(self, portfolio_value: float) -> None:
        if portfolio_value > self._portfolio_peak:
            self._portfolio_peak = portfolio_value

    def reset_halt(self) -> None:
        """Manually re-enable trading (e.g., after human review)."""
        self._trading_halted = False
        logger.info("Trading halt manually cleared")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _drawdown_check(self, portfolio_value: float):
        if self._portfolio_peak <= 0:
            self.update_peak(portfolio_value)
            return None
        drawdown = (self._portfolio_peak - portfolio_value) / self._portfolio_peak
        if drawdown >= MAX_DRAWDOWN_PCT:
            self._trading_halted = True
            logger.critical(
                "DRAWDOWN CIRCUIT-BREAKER: %.1f%% drawdown from peak %.2f. Trading halted.",
                drawdown * 100, self._portfolio_peak,
            )
            return RiskCheck(
                RiskVerdict.BLOCK,
                f"Portfolio drawdown {drawdown*100:.1f}% exceeds "
                f"{MAX_DRAWDOWN_PCT*100:.0f}% limit — all trading halted",
            )
        return None
