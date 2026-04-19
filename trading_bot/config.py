"""
Central configuration for the trading bot.
All thresholds, limits, and API settings live here.
"""

import os
from dataclasses import dataclass, field
from typing import List

# ---------------------------------------------------------------------------
# Alpaca paper-trading credentials (set via .env or environment variables)
# ---------------------------------------------------------------------------
ALPACA_API_KEY    = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "")
ALPACA_BASE_URL   = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

# ---------------------------------------------------------------------------
# Percentage-based position management thresholds
# All values are decimal fractions relative to the reference price.
# ---------------------------------------------------------------------------
@dataclass
class BuyRule:
    drop_pct: float    # price must have dropped by this fraction
    capital_pct: float # fraction of available cash to deploy

@dataclass
class SellRule:
    rise_pct: float      # price must have risen by this fraction from avg cost
    position_pct: float  # fraction of current position to sell

BUY_RULES: List[BuyRule] = [
    BuyRule(drop_pct=0.15, capital_pct=0.10),
    BuyRule(drop_pct=0.25, capital_pct=0.25),
]

SELL_RULES: List[SellRule] = [
    SellRule(rise_pct=0.25, position_pct=0.10),
    SellRule(rise_pct=0.35, position_pct=0.20),
    SellRule(rise_pct=0.45, position_pct=0.30),
    SellRule(rise_pct=0.60, position_pct=0.40),
    SellRule(rise_pct=1.00, position_pct=0.50),
]

# Price drop that triggers a HOLD (no action, just monitor)
HOLD_ON_DROP_PCT  = 0.05
# Price rise that triggers a HOLD (trend continuation — stay in)
HOLD_ON_RISE_PCT  = 0.05
HOLD_ON_RISE_PCT2 = 0.15

# ---------------------------------------------------------------------------
# Risk management
# ---------------------------------------------------------------------------
MAX_POSITION_PCT        = 0.20   # max 20 % of total portfolio in one stock
STOP_LOSS_PCT           = 0.30   # hard stop-loss: -30 % from average cost
MAX_DRAWDOWN_PCT        = 0.25   # pause all trading if portfolio drawdown > 25 %
MIN_CASH_RESERVE_PCT    = 0.10   # always keep at least 10 % cash

# ---------------------------------------------------------------------------
# Market structure (BOS / CHOCH) detection
# ---------------------------------------------------------------------------
STRUCTURE_LOOKBACK      = 50     # candles to look back when identifying swing highs/lows
FAKEOUT_CLOSE_TOLERANCE = 0.003  # 0.3 % — breakout must close this far beyond the level
MIN_VOLUME_RATIO        = 1.2    # breakout volume must be ≥ 1.2× the rolling average

# ---------------------------------------------------------------------------
# Market scanner
# ---------------------------------------------------------------------------
SCAN_WATCHLIST: List[str] = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL",
    "META", "TSLA", "AMD", "PLTR", "SOFI",
]
SCAN_INTERVAL_HOURS    = 24      # run scanner once a day
MIN_RELATIVE_VOLUME    = 1.5     # scanner filter: rel-volume above this
MIN_ATR_PCT            = 0.015   # scanner filter: ATR/price ≥ 1.5 %

# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
PRICE_CHECK_INTERVAL_SEC = 60    # poll price every 60 seconds during market hours
LOG_FILE = "trading_bot.log"
STATE_FILE = "portfolio_state.json"
