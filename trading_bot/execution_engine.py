"""
Execution engine — translates Signals into Alpaca paper-trading orders.

Wraps the alpaca-trade-api (v3+) client.  All orders are market orders for
simplicity; the paper-trading endpoint guarantees no real capital is at risk.
"""

from __future__ import annotations

import logging
import math
from typing import Optional

from config import ALPACA_API_KEY, ALPACA_BASE_URL, ALPACA_SECRET_KEY
from position_manager import PositionManager
from risk_manager import RiskManager, RiskVerdict
from signal_engine import Action, Signal

logger = logging.getLogger(__name__)

try:
    import alpaca_trade_api as tradeapi
    _ALPACA_AVAILABLE = True
except ImportError:
    _ALPACA_AVAILABLE = False
    logger.warning("alpaca-trade-api not installed — running in DRY-RUN mode")


class ExecutionEngine:
    """
    Receives a Signal, validates it through RiskManager, then submits an order.

    Set dry_run=True to log orders without touching the API (useful for back-tests).
    """

    def __init__(
        self,
        position_manager: PositionManager,
        risk_manager: RiskManager,
        dry_run: bool = False,
    ):
        self._pm   = position_manager
        self._rm   = risk_manager
        self._dry  = dry_run or not _ALPACA_AVAILABLE

        if not self._dry:
            self._api = tradeapi.REST(
                ALPACA_API_KEY,
                ALPACA_SECRET_KEY,
                ALPACA_BASE_URL,
                api_version="v2",
            )
        else:
            self._api = None
            logger.info("ExecutionEngine running in DRY-RUN mode")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def execute(self, signal: Signal, current_price: float) -> bool:
        """
        Returns True if the order was submitted (or logged in dry-run), False otherwise.
        """
        if signal.action == Action.NONE:
            return False
        if signal.action == Action.HOLD:
            logger.info("%s: HOLD — %s", signal.symbol, signal.reason)
            return False

        if signal.action == Action.BUY:
            return self._execute_buy(signal, current_price)
        if signal.action == Action.SELL:
            return self._execute_sell(signal, current_price)

        return False

    def get_account(self) -> dict:
        if self._dry:
            return {"cash": 100_000.0, "portfolio_value": 100_000.0}
        acct = self._api.get_account()
        return {
            "cash": float(acct.cash),
            "portfolio_value": float(acct.portfolio_value),
        }

    def get_latest_price(self, symbol: str) -> Optional[float]:
        if self._dry:
            return None
        try:
            trade = self._api.get_latest_trade(symbol)
            return float(trade.price)
        except Exception as exc:
            logger.error("Could not fetch price for %s: %s", symbol, exc)
            return None

    def get_bars(self, symbol: str, timeframe: str = "1Day", limit: int = 100) -> Optional[object]:
        """Thin wrapper for use by MarketScanner / StructureAnalyzer."""
        if self._dry:
            return None
        try:
            import pandas as pd
            bars = self._api.get_bars(symbol, timeframe, limit=limit).df
            bars.index = pd.to_datetime(bars.index)
            return bars
        except Exception as exc:
            logger.error("Could not fetch bars for %s: %s", symbol, exc)
            return None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _execute_buy(self, signal: Signal, current_price: float) -> bool:
        acct           = self.get_account()
        cash           = acct["cash"]
        portfolio_val  = acct["portfolio_value"]
        proposed_spend = cash * signal.capital_pct

        risk = self._rm.check_buy(
            signal.symbol, proposed_spend, current_price, cash, portfolio_val
        )
        if risk.verdict != RiskVerdict.ALLOW:
            logger.warning("%s: BUY blocked — %s", signal.symbol, risk.reason)
            return False

        qty = math.floor(proposed_spend / current_price)
        if qty < 1:
            logger.warning("%s: BUY qty < 1 (spend=%.2f price=%.4f)", signal.symbol, proposed_spend, current_price)
            return False

        logger.info(
            "%s: Submitting BUY %d shares @ ~%.4f (%.0f%% of cash). Reason: %s",
            signal.symbol, qty, current_price, signal.capital_pct * 100, signal.reason,
        )

        if not self._dry:
            try:
                self._api.submit_order(
                    symbol=signal.symbol,
                    qty=qty,
                    side="buy",
                    type="market",
                    time_in_force="day",
                )
            except Exception as exc:
                logger.error("%s: Order submission failed — %s", signal.symbol, exc)
                return False

        self._pm.record_buy(signal.symbol, qty, current_price)
        self._rm.update_peak(portfolio_val)
        return True

    def _execute_sell(self, signal: Signal, current_price: float) -> bool:
        acct          = self.get_account()
        portfolio_val = acct["portfolio_value"]
        pos           = self._pm.get(signal.symbol)

        risk = self._rm.check_sell(signal.symbol, current_price, portfolio_val)

        # Stop-loss overrides the normal sell fraction — sell entire position
        if risk.verdict == RiskVerdict.STOP_LOSS:
            qty = math.floor(pos.shares)
            logger.warning(
                "%s: STOP-LOSS — selling all %d shares @ %.4f. %s",
                signal.symbol, qty, current_price, risk.reason,
            )
        elif risk.verdict == RiskVerdict.ALLOW:
            qty = math.floor(pos.shares * signal.capital_pct)
            if qty < 1:
                logger.warning("%s: SELL qty < 1, skipping", signal.symbol)
                return False
            logger.info(
                "%s: Submitting SELL %d shares @ ~%.4f (%.0f%% of position). Reason: %s",
                signal.symbol, qty, current_price, signal.capital_pct * 100, signal.reason,
            )
        else:
            logger.warning("%s: SELL blocked — %s", signal.symbol, risk.reason)
            return False

        if not self._dry:
            try:
                self._api.submit_order(
                    symbol=signal.symbol,
                    qty=qty,
                    side="sell",
                    type="market",
                    time_in_force="day",
                )
            except Exception as exc:
                logger.error("%s: SELL order failed — %s", signal.symbol, exc)
                return False

        self._pm.record_sell(signal.symbol, qty, current_price)
        self._rm.update_peak(portfolio_val)
        return True
