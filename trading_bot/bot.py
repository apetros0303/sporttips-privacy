"""
Main bot orchestration.

Run:
    python bot.py              # live paper-trading loop
    python bot.py --dry-run    # log decisions without submitting orders
    python bot.py --scan-only  # run daily scanner and exit

Architecture:
    ┌──────────────┐    daily     ┌────────────────┐
    │ MarketScanner│ ─────────── ▶│  watchlist     │
    └──────────────┘              └───────┬────────┘
                                          │ per-symbol loop (every 60s)
                                          ▼
    ┌──────────────────────────────────────────────────────┐
    │ SignalEngine                                          │
    │  ├─ % rules (BUY_RULES / SELL_RULES)                 │
    │  └─ StructureAnalyzer (BOS / CHOCH / fakeout)        │
    └───────────────────────────┬──────────────────────────┘
                                │
                                ▼
    ┌──────────────┐    check   ┌────────────────┐
    │  RiskManager │ ◀──────── │ExecutionEngine  │──▶ Alpaca paper API
    └──────────────┘           └────────────────┘
                                        │
                                        ▼
                               ┌────────────────┐
                               │ PositionManager│ (state persisted to JSON)
                               └────────────────┘
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone
from typing import List, Optional

from config import (
    LOG_FILE,
    PRICE_CHECK_INTERVAL_SEC,
    SCAN_INTERVAL_HOURS,
    SCAN_WATCHLIST,
)
from execution_engine import ExecutionEngine
from market_scanner import MarketScanner, ScanResult
from position_manager import PositionManager
from risk_manager import RiskManager
from signal_engine import Action, SignalEngine

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    fmt   = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=level,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
        ],
    )

logger = logging.getLogger("bot")


# ---------------------------------------------------------------------------
# Trading Bot
# ---------------------------------------------------------------------------

class TradingBot:
    def __init__(self, dry_run: bool = False):
        self.pm      = PositionManager()
        self.rm      = RiskManager(self.pm)
        self.engine  = ExecutionEngine(self.pm, self.rm, dry_run=dry_run)
        self.signals = SignalEngine()
        self.scanner = MarketScanner(data_client=self.engine)

        self._active_symbols: List[str] = list(SCAN_WATCHLIST)
        self._last_scan_time: Optional[datetime] = None

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def run_scan_only(self) -> None:
        logger.info("=== DAILY MARKET SCAN ===")
        results = self.scanner.run()
        for r in results:
            logger.info(
                "  %s | price=%.2f | rel_vol=%.2f | atr=%.2f%% | trend=%s",
                r.symbol, r.last_price, r.rel_volume, r.atr_pct * 100, r.trend,
            )
        self._active_symbols = [r.symbol for r in results] or list(SCAN_WATCHLIST)

    def run(self) -> None:
        logger.info("Trading bot started — paper mode")
        try:
            while True:
                self._maybe_run_scan()
                self._process_symbols()
                time.sleep(PRICE_CHECK_INTERVAL_SEC)
        except KeyboardInterrupt:
            logger.info("Bot stopped by user")
        finally:
            self._print_summary()

    # ------------------------------------------------------------------
    # Core loop helpers
    # ------------------------------------------------------------------

    def _maybe_run_scan(self) -> None:
        now = datetime.now(timezone.utc)
        if (
            self._last_scan_time is None
            or (now - self._last_scan_time).total_seconds() >= SCAN_INTERVAL_HOURS * 3600
        ):
            logger.info("Running daily market scan …")
            results = self.scanner.run()
            if results:
                self._active_symbols = [r.symbol for r in results]
                logger.info("Active watchlist updated: %s", self._active_symbols)
            self._last_scan_time = now

    def _process_symbols(self) -> None:
        if not self._is_market_open():
            return

        for symbol in self._active_symbols:
            try:
                self._process_symbol(symbol)
            except Exception as exc:
                logger.error("Error processing %s: %s", symbol, exc, exc_info=True)

    def _process_symbol(self, symbol: str) -> None:
        price = self.engine.get_latest_price(symbol)
        if price is None:
            return

        bars = self.engine.get_bars(symbol, timeframe="1Day", limit=100)
        if bars is None:
            return

        position = self.pm.get(symbol)

        # Determine trend from scanner result cache or default
        trend = "neutral"

        signal = self.signals.evaluate(
            symbol=symbol,
            current_price=price,
            bars=bars,
            position=position,
            current_trend=trend,
        )

        logger.info(
            "%s | price=%.4f | action=%s | %s",
            symbol, price, signal.action.value, signal.reason,
        )

        if signal.action in (Action.BUY, Action.SELL):
            self.engine.execute(signal, price)

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _is_market_open() -> bool:
        now = datetime.now(timezone.utc)
        # US market: Mon–Fri, 14:30–21:00 UTC (9:30–16:00 ET)
        if now.weekday() >= 5:
            return False
        market_open  = now.replace(hour=14, minute=30, second=0, microsecond=0)
        market_close = now.replace(hour=21, minute=0,  second=0, microsecond=0)
        return market_open <= now <= market_close

    def _print_summary(self) -> None:
        logger.info("=== SESSION SUMMARY ===")
        logger.info("Realized PnL: $%.2f", self.pm.total_realized_pnl())
        for sym, pos in self.pm.all_positions().items():
            logger.info(
                "  %s: %.4f shares | avg_cost=%.4f | realized_pnl=%.2f",
                sym, pos.shares, pos.avg_cost, pos.realized_pnl,
            )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Rule-based paper trading bot")
    parser.add_argument("--dry-run",   action="store_true", help="Log without placing orders")
    parser.add_argument("--scan-only", action="store_true", help="Run daily scan and exit")
    parser.add_argument("--verbose",   action="store_true", help="Debug logging")
    args = parser.parse_args()

    _setup_logging(args.verbose)

    bot = TradingBot(dry_run=args.dry_run)

    if args.scan_only:
        bot.run_scan_only()
    else:
        bot.run()


if __name__ == "__main__":
    main()
