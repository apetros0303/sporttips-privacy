"""
Persistent position state management.

Tracks: shares held, average cost, realized PnL, and the reference price
used for percentage-based rule evaluation.  State is serialized to JSON so
it survives bot restarts.
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import asdict, dataclass, field
from typing import Dict, Optional

from config import STATE_FILE

logger = logging.getLogger(__name__)


@dataclass
class Position:
    symbol: str
    shares: float = 0.0
    avg_cost: float = 0.0          # average entry price per share
    reference_price: float = 0.0   # last buy/anchor price for % calculations
    realized_pnl: float = 0.0
    total_invested: float = 0.0    # gross capital deployed (for drawdown calc)

    @property
    def is_open(self) -> bool:
        return self.shares > 0.001

    @property
    def market_value(self) -> float:
        return self.shares * self.avg_cost  # approximate; caller should use live price

    def unrealized_pnl(self, current_price: float) -> float:
        return (current_price - self.avg_cost) * self.shares

    def pnl_pct(self, current_price: float) -> float:
        if self.avg_cost <= 0:
            return 0.0
        return (current_price - self.avg_cost) / self.avg_cost

    def add_shares(self, qty: float, price: float) -> None:
        """Update average cost after a BUY fill."""
        total_cost = self.avg_cost * self.shares + price * qty
        self.shares += qty
        self.avg_cost = total_cost / self.shares if self.shares > 0 else 0.0
        self.reference_price = price
        self.total_invested += price * qty
        logger.info(
            "%s BUY %.4f shares @ %.4f — avg_cost=%.4f shares=%.4f",
            self.symbol, qty, price, self.avg_cost, self.shares,
        )

    def remove_shares(self, qty: float, price: float) -> None:
        """Update state after a SELL fill and book realized PnL."""
        qty = min(qty, self.shares)
        pnl = (price - self.avg_cost) * qty
        self.realized_pnl += pnl
        self.shares -= qty
        if self.shares < 0.001:
            self.shares = 0.0
            self.avg_cost = 0.0
            self.reference_price = 0.0
        logger.info(
            "%s SELL %.4f shares @ %.4f — realized_pnl=%.2f remaining=%.4f",
            self.symbol, qty, price, pnl, self.shares,
        )


class PositionManager:
    """
    Manages a dict of Position objects and persists state to disk.
    """

    def __init__(self, state_file: str = STATE_FILE):
        self._file = state_file
        self._positions: Dict[str, Position] = {}
        self._load()

    # ------------------------------------------------------------------
    # Public accessors
    # ------------------------------------------------------------------

    def get(self, symbol: str) -> Position:
        if symbol not in self._positions:
            self._positions[symbol] = Position(symbol=symbol)
        return self._positions[symbol]

    def all_positions(self) -> Dict[str, Position]:
        return {s: p for s, p in self._positions.items() if p.is_open}

    def record_buy(self, symbol: str, qty: float, price: float) -> None:
        self.get(symbol).add_shares(qty, price)
        self._save()

    def record_sell(self, symbol: str, qty: float, price: float) -> None:
        self.get(symbol).remove_shares(qty, price)
        self._save()

    def total_realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self._positions.values())

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save(self) -> None:
        data = {sym: asdict(pos) for sym, pos in self._positions.items()}
        try:
            with open(self._file, "w") as fh:
                json.dump(data, fh, indent=2)
        except OSError as exc:
            logger.error("Could not save state: %s", exc)

    def _load(self) -> None:
        if not os.path.exists(self._file):
            return
        try:
            with open(self._file) as fh:
                data = json.load(fh)
            for sym, raw in data.items():
                self._positions[sym] = Position(**raw)
            logger.info("Loaded %d positions from %s", len(self._positions), self._file)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            logger.error("Could not load state (%s) — starting fresh", exc)
