#!/usr/bin/env python3
"""
Vision-Enhanced Backtest System
================================
Tests the full tactical trading system:
- Generates synthetic Vision briefs from price structure
- Uses tactical_executor.py + ai_call_tactical.py
- Simulates trades with position_monitor logic
- Provides detailed performance metrics

Usage:
    python backtest_vision.py --symbol BTC/USDT --days 10 --timeframe 15m
"""

import os
import sys
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
import argparse

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_vision")

import ccxt
from tactical_executor import build_tactical_payload
from ai_call_tactical import call_tactical_ai
from trade_planner import build_trade_plan


# =============================================================================
# DATA STRUCTURES
# =============================================================================

@dataclass
class Trade:
    direction: str
    entry_price: float
    sl_price: float
    tp_price: float
    sl_percent: float
    tp_percent: float
    opened_ts: int
    opened_idx: int
    chosen_strategy: str
    confidence: float
    exit_price: Optional[float] = None
    exit_ts: Optional[int] = None
    exit_idx: Optional[int] = None
    outcome: Optional[str] = None  # "win" / "loss" / "timeout"
    pnl_usdt: float = 0.0
    pnl_percent: float = 0.0
    reason: str = ""


@dataclass
class BacktestStats:
    timeframe: str
    symbol: str
    start_ts: int
    end_ts: int
    starting_equity: float
    final_equity: float
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[Tuple[int, float]] = field(default_factory=list)
    decisions: Dict[str, int] = field(default_factory=lambda: {"GO": 0, "DELAY": 0, "NO": 0})
    pre_filter_blocks: int = 0

    def add_equity_point(self, ts: int, equity: float):
        self.equity_curve.append((ts, equity))

    def summary_dict(self) -> Dict[str, Any]:
        n_trades = len(self.trades)
        wins = sum(1 for t in self.trades if t.outcome == "win")
        losses = sum(1 for t in self.trades if t.outcome == "loss")
        timeouts = sum(1 for t in self.trades if t.outcome == "timeout")

        gross_profit = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt > 0)
        gross_loss = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt < 0)
        net_pnl = gross_profit + gross_loss
        winrate = (wins / n_trades * 100.0) if n_trades > 0 else 0.0

        # Max drawdown
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd
        max_dd_pct = (max_dd / peak * 100.0) if peak > 0 else 0.0

        return {
            "timeframe": self.timeframe,
            "symbol": self.symbol,
            "start": datetime.fromtimestamp(self.start_ts / 1000, tz=timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(self.end_ts / 1000, tz=timezone.utc).isoformat(),
            "starting_equity": self.starting_equity,
            "final_equity": self.final_equity,
            "net_pnl": net_pnl,
            "net_pnl_pct": ((self.final_equity - self.starting_equity) / self.starting_equity * 100.0),
            "total_trades": n_trades,
            "wins": wins,
            "losses": losses,
            "timeouts": timeouts,
            "winrate": winrate,
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "profit_factor": (gross_profit / abs(gross_loss)) if gross_loss != 0 else 0.0,
            "max_drawdown_usdt": max_dd,
            "max_drawdown_pct": max_dd_pct,
            "ai_decisions": self.decisions,
            "pre_filter_blocks": self.pre_filter_blocks,
        }


# =============================================================================
# SYNTHETIC VISION BRIEF GENERATION
# =============================================================================

def generate_synthetic_daily_brief(candles_4h: List[List[float]], symbol: str) -> Dict[str, Any]:
    """
    Generates a mock daily Vision brief based on 4H candle structure.
    Analyzes last 2 weeks to determine trend/bias.
    """
    if len(candles_4h) < 84:  # 2 weeks = 84 4h candles
        logger.warning(f"Not enough 4h candles for daily analysis: {len(candles_4h)}")
        return create_neutral_brief("daily", symbol)
    
    recent = candles_4h[-84:]  # Last 2 weeks
    closes = [c[4] for c in recent]
    highs = [c[2] for c in recent]
    lows = [c[3] for c in recent]
    
    # Trend analysis
    sma_20 = sum(closes[-20:]) / 20
    sma_50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else sma_20
    current_price = closes[-1]
    
    # Structure detection (simplified HH/LL)
    recent_highs = highs[-20:]
    recent_lows = lows[-20:]
    
    max_high = max(recent_highs)
    min_low = min(recent_lows)
    
    # Determine bias
    if current_price > sma_20 > sma_50:
        bias = "BULLISH"
        confidence = 0.75
        trend = "strong_uptrend"
        structure = "HH-HL forming"
    elif current_price < sma_20 < sma_50:
        bias = "BEARISH"
        confidence = 0.75
        trend = "downtrend"
        structure = "LH-LL confirmed"
    else:
        bias = "NEUTRAL"
        confidence = 0.6
        trend = "sideways"
        structure = "no clear structure"
    
    # Key levels (recent swing high/low)
    resistance = [max_high, max_high * 1.01]
    support = [min_low, min_low * 0.99]
    
    brief = {
        "timeframe": "daily",
        "bias": bias,
        "confidence": confidence,
        "trend": trend,
        "structure": structure,
        "key_levels": {
            "resistance": resistance,
            "support": support
        },
        "patterns_detected": [],
        "momentum": "stable",
        "summary": f"{bias} structure with {trend}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "type": "synthetic"
    }
    
    logger.info(f"[Synthetic Daily] {symbol} | Bias: {bias} {confidence} | Trend: {trend}")
    return brief


def generate_synthetic_tactical_brief(candles_15m: List[List[float]], daily_brief: Dict, symbol: str) -> Dict[str, Any]:
    """
    Generates mock tactical (15m) Vision brief.
    Uses last 4-6 hours of 15m candles + daily context.
    """
    if len(candles_15m) < 24:  # Need at least 6 hours
        logger.warning(f"Not enough 15m candles for tactical analysis: {len(candles_15m)}")
        return create_neutral_brief("15m", symbol)
    
    recent = candles_15m[-24:]  # Last 6 hours
    closes = [c[4] for c in recent]
    highs = [c[2] for c in recent]
    lows = [c[3] for c in recent]
    current_price = closes[-1]
    
    # Micro trend
    sma_8 = sum(closes[-8:]) / 8
    sma_20 = sum(closes[-20:]) / 20
    
    daily_bias = daily_brief.get("bias", "NEUTRAL")
    
    # Determine tactical bias (should align with daily)
    if sma_8 > sma_20:
        micro_bias = "BULLISH"
    elif sma_8 < sma_20:
        micro_bias = "BEARISH"
    else:
        micro_bias = "NEUTRAL"
    
    # Align with daily or weaken
    if micro_bias == daily_bias:
        tactical_bias = daily_bias
        confidence = 0.7
    elif micro_bias == "NEUTRAL":
        tactical_bias = daily_bias
        confidence = 0.5
    else:
        # Counter-trend = lower confidence
        tactical_bias = micro_bias
        confidence = 0.4
    
    # Setup detection
    recent_high = max(highs[-12:])
    recent_low = min(lows[-12:])
    
    if tactical_bias == "BEARISH":
        setup_type = "rejection"
        entry_zone = [recent_high * 0.998, recent_high]
        invalidation = recent_high * 1.002
    elif tactical_bias == "BULLISH":
        setup_type = "pullback"
        entry_zone = [recent_low, recent_low * 1.002]
        invalidation = recent_low * 0.998
    else:
        setup_type = "none"
        entry_zone = []
        invalidation = current_price
    
    brief = {
        "timeframe": "15m",
        "bias": tactical_bias,
        "confidence": confidence,
        "micro_structure": f"{micro_bias} on 15m",
        "setup_type": setup_type,
        "entry_zone": entry_zone,
        "invalidation_price": invalidation,
        "confluence_factors": ["daily_bias_alignment"] if tactical_bias == daily_bias else [],
        "summary": f"{setup_type} setup for {tactical_bias} bias",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "type": "synthetic"
    }
    
    logger.info(f"[Synthetic Tactical] {symbol} | Bias: {tactical_bias} {confidence} | Setup: {setup_type}")
    return brief


def create_neutral_brief(timeframe: str, symbol: str) -> Dict[str, Any]:
    """Fallback neutral brief when not enough data."""
    return {
        "timeframe": timeframe,
        "bias": "NEUTRAL",
        "confidence": 0.5,
        "trend": "sideways",
        "structure": "insufficient data",
        "key_levels": {"resistance": [], "support": []},
        "summary": "Neutral - insufficient data for analysis",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "type": "synthetic"
    }


# =============================================================================
# DATA FETCHING
# =============================================================================

def fetch_historical_data(symbol: str, timeframe: str, days: int) -> List[List[float]]:
    """Fetch historical OHLCV data from Bybit."""
    logger.info(f"Fetching {symbol} {timeframe} data for last {days} days...")
    
    exchange = ccxt.bybit({
        'enableRateLimit': True,
        'options': {'defaultType': 'linear'}
    })
    
    end_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ts = end_ts - (days * 24 * 60 * 60 * 1000)
    
    all_candles = []
    since = start_ts
    
    while since < end_ts:
        try:
            candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not candles:
                break
            all_candles.extend(candles)
            since = candles[-1][0] + 1
        except Exception as e:
            logger.error(f"Error fetching data: {e}")
            break
    
    logger.info(f"Fetched {len(all_candles)} candles total")
    return all_candles


# =============================================================================
# TRADE SIMULATION
# =============================================================================

def simulate_trade_execution(trade: Trade, candles: List[List[float]], start_idx: int, max_bars: int = 100) -> Trade:
    """
    Simulates trade execution over subsequent candles.
    Checks SL/TP hit or timeout.
    """
    direction = trade.direction
    entry = trade.entry_price
    sl = trade.sl_price
    tp = trade.tp_price
    
    for offset in range(1, min(max_bars, len(candles) - start_idx)):
        idx = start_idx + offset
        ts, o, h, l, c, v = candles[idx]
        
        if direction == "LONG":
            # Check SL first
            if l <= sl:
                trade.exit_price = sl
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "loss"
                trade.pnl_percent = -trade.sl_percent
                return trade
            # Then TP
            if h >= tp:
                trade.exit_price = tp
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "win"
                trade.pnl_percent = trade.tp_percent
                return trade
                
        elif direction == "SHORT":
            # Check SL first
            if h >= sl:
                trade.exit_price = sl
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "loss"
                trade.pnl_percent = -trade.sl_percent
                return trade
            # Then TP
            if l <= tp:
                trade.exit_price = tp
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "win"
                trade.pnl_percent = trade.tp_percent
                return trade
    
    # Timeout - no SL/TP hit
    trade.exit_price = candles[start_idx + max_bars - 1][4] if start_idx + max_bars < len(candles) else entry
    trade.exit_ts = int(candles[start_idx + max_bars - 1][0]) if start_idx + max_bars < len(candles) else int(candles[-1][0])
    trade.exit_idx = start_idx + max_bars - 1 if start_idx + max_bars < len(candles) else len(candles) - 1
    trade.outcome = "timeout"
    
    # Calculate timeout PNL
    if direction == "LONG":
        trade.pnl_percent = ((trade.exit_price - entry) / entry) * 100
    else:
        trade.pnl_percent = ((entry - trade.exit_price) / entry) * 100
    
    return trade


# =============================================================================
# BACKTEST ENGINE
# =============================================================================

def run_backtest_vision(symbol: str, timeframe: str, days: int, starting_equity: float = 1000.0) -> BacktestStats:
    """
    Main backtest loop with Vision-enhanced tactical system.
    """
    logger.info(f"=" * 80)
    logger.info(f"VISION BACKTEST: {symbol} | {timeframe} | {days} days")
    logger.info(f"=" * 80)
    
    # Fetch data
    candles_15m = fetch_historical_data(symbol, "15m", days)
    candles_4h = fetch_historical_data(symbol, "4h", days + 14)  # Extra for daily context
    
    if len(candles_15m) < 100:
        logger.error("Not enough 15m data for backtest")
        return None
    
    # Initialize stats
    stats = BacktestStats(
        timeframe=timeframe,
        symbol=symbol,
        start_ts=int(candles_15m[0][0]),
        end_ts=int(candles_15m[-1][0]),
        starting_equity=starting_equity,
        final_equity=starting_equity
    )
    
    current_equity = starting_equity
    active_trade = None
    
    # Generate initial daily brief
    daily_brief = generate_synthetic_daily_brief(candles_4h, symbol)
    daily_brief_age = 0
    
    # Walk forward through 15m candles
    logger.info(f"\nStarting backtest walk-forward simulation...")
    logger.info(f"Total candles to process: {len(candles_15m)}")
    
    signal_cooldown = 0  # Prevent overtrading
    check_interval = 4  # Check for signals every 4 candles (1 hour) - reduces AI calls by 75%
    
    for idx in range(100, len(candles_15m)):  # Need history for indicators
        current_candle = candles_15m[idx]
        ts = int(current_candle[0])
        current_price = current_candle[4]
        
        # Add equity point
        stats.add_equity_point(ts, current_equity)
        
        # Update daily brief every 24h (96 candles)
        daily_brief_age += 1
        if daily_brief_age >= 96:
            daily_brief = generate_synthetic_daily_brief(candles_4h[:-(len(candles_15m)-idx)//4], symbol)
            daily_brief_age = 0
        
        # Skip if trade is active
        if active_trade is not None:
            # Check if trade closed
            result = simulate_trade_execution(active_trade, candles_15m, active_trade.opened_idx, max_bars=1)
            if result.outcome is not None:
                # Trade closed
                result.pnl_usdt = (result.pnl_percent / 100.0) * (current_equity * 0.02)  # 2% risk per trade
                current_equity += result.pnl_usdt
                stats.final_equity = current_equity
                stats.trades.append(result)
                
                logger.info(f"[Trade Closed] {result.direction} | Outcome: {result.outcome} | PNL: {result.pnl_percent:.2f}% (${result.pnl_usdt:.2f}) | Equity: ${current_equity:.2f}")
                active_trade = None
                signal_cooldown = 4  # Wait 1 hour before next signal
            continue
        
        # Cooldown countdown
        if signal_cooldown > 0:
            signal_cooldown -= 1
            continue
        
        # Only check for signals periodically (reduce AI calls)
        if idx % check_interval != 0:
            continue
        
        # Generate tactical brief every 30min (2 candles)
        if idx % 2 == 0:
            tactical_brief = generate_synthetic_tactical_brief(candles_15m[max(0, idx-24):idx], daily_brief, symbol)
        
        # Simulate webhook signal (test both LONG and SHORT)
        for test_direction in ["LONG", "SHORT"]:
            # Build tactical payload (uses synthetic briefs)
            try:
                # Mock payload with synthetic briefs
                payload = create_mock_payload(
                    symbol=symbol,
                    direction=test_direction,
                    timeframe=timeframe,
                    candles_1m=candles_15m[max(0, idx-30):idx],  # Use 15m as 1m mock
                    candles_5m=candles_15m[max(0, idx-12):idx],
                    daily_brief=daily_brief,
                    tactical_brief=tactical_brief
                )
                
                # Pre-filter check
                tactical_bias = tactical_brief.get("bias", "NEUTRAL")
                if (test_direction == "LONG" and tactical_bias == "BEARISH") or \
                   (test_direction == "SHORT" and tactical_bias == "BULLISH"):
                    stats.pre_filter_blocks += 1
                    continue
                
                # Call tactical AI
                decision = call_tactical_ai(payload)
                stats.decisions[decision.get("decision", "NO")] += 1
                
                if decision.get("decision") != "GO":
                    continue
                
                # Build trade plan
                trade_plan = build_trade_plan(payload, decision)
                
                if trade_plan.get("status") != "ok":
                    logger.warning(f"[idx={idx}] Trade plan invalid: {trade_plan.get('reason')}")
                    continue
                
                # Open trade
                active_trade = Trade(
                    direction=test_direction,
                    entry_price=trade_plan["entry_price"],
                    sl_price=trade_plan["sl_price"],
                    tp_price=trade_plan["tp_price"],
                    sl_percent=trade_plan["sl_percent"],
                    tp_percent=trade_plan["tp_percent"],
                    opened_ts=ts,
                    opened_idx=idx,
                    chosen_strategy=decision.get("chosen_strategy", "unknown"),
                    confidence=decision.get("confidence_score", 0.5),
                    reason=decision.get("reason", "")
                )
                
                logger.info(f"[Trade Opened] {test_direction} @ {current_price:.2f} | SL: {active_trade.sl_price:.2f} | TP: {active_trade.tp_price:.2f} | Strategy: {active_trade.chosen_strategy}")
                break  # Only one trade at a time
            
            except Exception as e:
                logger.error(f"Error processing signal at idx={idx}: {e}", exc_info=True)
                continue
    
    # Final stats
    logger.info(f"\n{'='*80}")
    logger.info(f"BACKTEST COMPLETE")
    logger.info(f"{'='*80}")
    summary = stats.summary_dict()
    for k, v in summary.items():
        logger.info(f"{k}: {v}")
    
    return stats


def create_mock_payload(symbol: str, direction: str, timeframe: str, 
                        candles_1m: List, candles_5m: List,
                        daily_brief: Dict, tactical_brief: Dict) -> Dict:
    """Creates mock tactical payload with synthetic briefs."""
    
    # Convert candles to expected format
    formatted_1m = [
        {
            "timestamp": int(c[0]),
            "open": c[1],
            "high": c[2],
            "low": c[3],
            "close": c[4],
            "volume": c[5]
        }
        for c in candles_1m[-30:]  # Last 30
    ]
    
    formatted_5m = [
        {
            "timestamp": int(c[0]),
            "open": c[1],
            "high": c[2],
            "low": c[3],
            "close": c[4],
            "volume": c[5]
        }
        for c in candles_5m[-12:]  # Last 12
    ]
    
    payload = {
        "symbol": symbol,
        "direction": direction,
        "timeframe": timeframe,
        "candles": {
            "1m": formatted_1m,
            "5m": formatted_5m
        },
        "strategic_context": {
            "daily_brief": daily_brief,
            "tactical_brief": tactical_brief
        },
        "generated_at": datetime.now(timezone.utc).isoformat()
    }
    
    return payload


# =============================================================================
# MAIN
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Vision-Enhanced Backtest")
    parser.add_argument("--symbol", default="BTC/USDT", help="Trading pair")
    parser.add_argument("--days", type=int, default=10, help="Days of history")
    parser.add_argument("--timeframe", default="15m", help="Timeframe")
    parser.add_argument("--equity", type=float, default=1000.0, help="Starting equity")
    
    args = parser.parse_args()
    
    stats = run_backtest_vision(
        symbol=args.symbol,
        timeframe=args.timeframe,
        days=args.days,
        starting_equity=args.equity
    )
    
    if stats:
        # Save results
        output_file = f"backtest_vision_{args.symbol.replace('/', '')}_{args.days}d.json"
        with open(output_file, "w") as f:
            json.dump(stats.summary_dict(), f, indent=2)
        logger.info(f"\nResults saved to: {output_file}")


if __name__ == "__main__":
    main()
