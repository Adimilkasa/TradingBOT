"""
Near-Miss Analysis for C-E-S-T Strategy
========================================

Analyzes moments where conditions were ALMOST met:
- What filters blocked the trade?
- What would the outcome have been if we entered?
- Which filters should be relaxed?

Usage:
    python analyze_near_misses.py --symbol BTCUSDT --days 30
"""

import argparse
import json
import logging
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import List, Dict, Any, Optional
import time

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("near_miss_analysis")

import ccxt
from strategies.cest_4h import CEST4hStrategy


# Initialize exchange
exchange = ccxt.bybit({
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})


@dataclass
class NearMiss:
    """Record of a near-miss opportunity"""
    timestamp: int
    price: float
    direction: str
    
    # What blocked it
    blocking_filter: str
    blocking_reason: str
    
    # How close was it
    filters_passed: List[str]
    filters_failed: List[str]
    
    # What would have happened
    hypothetical_sl: float
    hypothetical_tp: float
    outcome_if_entered: str  # 'would_win', 'would_lose', 'would_timeout'
    hypothetical_pnl: float
    bars_to_exit: int
    
    # Context
    trend_state: str
    pattern_found: Optional[str] = None
    confidence: float = 0.0


def fetch_historical_data(symbol: str, start_timestamp: int, end_timestamp: int) -> Dict[str, List[List]]:
    """Fetch D1 + 4H candles"""
    logger.info(f"Fetching historical data for {symbol}...")
    
    try:
        exchange_symbol = symbol.replace("USDT", "/USDT:USDT")
        
        # D1 candles (60 days before for EMA50)
        since_1d = (start_timestamp - 60 * 86400) * 1000
        candles_1d = exchange.fetch_ohlcv(
            symbol=exchange_symbol,
            timeframe='1d',
            since=since_1d,
            limit=1000
        )
        
        # 4H candles
        since_4h = start_timestamp * 1000
        candles_4h = exchange.fetch_ohlcv(
            symbol=exchange_symbol,
            timeframe='4h',
            since=since_4h,
            limit=1000
        )
        
        end_timestamp_ms = end_timestamp * 1000
        candles_4h_filtered = [c for c in candles_4h if c[0] <= end_timestamp_ms]
        
        logger.info(f"Loaded {len(candles_1d)} D1 candles, {len(candles_4h_filtered)} 4H candles")
        
        return {
            "1d": candles_1d,
            "4h": candles_4h_filtered
        }
    
    except Exception as e:
        logger.error(f"Failed to fetch historical data: {e}")
        raise


def simulate_hypothetical_trade(
    entry_price: float,
    direction: str,
    sl_price: float,
    tp_price: float,
    future_candles: List[List],
    max_bars: int = 50
) -> tuple:
    """
    Simulates what would happen if we entered this trade.
    Returns: (outcome, pnl_percent, bars_to_exit)
    """
    
    for i, candle in enumerate(future_candles):
        if i >= max_bars:
            return ('would_timeout', 0.0, max_bars)
        
        timestamp, open_, high, low, close, volume = candle
        
        if direction == "LONG":
            # Check SL hit
            if low <= sl_price:
                pnl = ((sl_price - entry_price) / entry_price) * 100
                return ('would_lose', pnl, i + 1)
            
            # Check TP hit
            if high >= tp_price:
                pnl = ((tp_price - entry_price) / entry_price) * 100
                return ('would_win', pnl, i + 1)
        
        else:  # SHORT
            # Check SL hit
            if high >= sl_price:
                pnl = ((entry_price - sl_price) / entry_price) * 100
                return ('would_lose', pnl, i + 1)
            
            # Check TP hit
            if low <= tp_price:
                pnl = ((entry_price - tp_price) / entry_price) * 100
                return ('would_win', pnl, i + 1)
    
    # No exit found
    if len(future_candles) > 0:
        last_close = future_candles[-1][4]
        if direction == "LONG":
            pnl = ((last_close - entry_price) / entry_price) * 100
        else:
            pnl = ((entry_price - last_close) / entry_price) * 100
        return ('would_timeout', pnl, len(future_candles))
    
    return ('would_timeout', 0.0, 0)


def analyze_near_misses(
    symbol: str,
    days: int = 30
) -> Dict[str, Any]:
    """
    Main analysis: find near-misses and evaluate their outcomes.
    """
    
    logger.info(f"Starting near-miss analysis: {symbol}, {days} days")
    
    # Initialize strategy
    strategy = CEST4hStrategy()
    
    # Date range
    end_time = int(time.time())
    start_time = end_time - (days * 24 * 60 * 60)
    
    start_date = datetime.fromtimestamp(start_time).strftime("%Y-%m-%d")
    end_date = datetime.fromtimestamp(end_time).strftime("%Y-%m-%d")
    
    logger.info(f"Period: {start_date} to {end_date}")
    
    # Fetch data
    try:
        data = fetch_historical_data(symbol, start_time, end_time)
    except Exception as e:
        logger.error(f"Failed to fetch data: {e}")
        return {"error": str(e)}
    
    candles_1d = data["1d"]
    candles_4h = data["4h"]
    
    if len(candles_4h) < 50:
        logger.error(f"Insufficient 4H data: {len(candles_4h)} candles")
        return {"error": "insufficient_data"}
    
    # Convert to dict format
    def convert_candles(candles: List[List]) -> List[Dict]:
        return [
            {
                "timestamp": c[0],
                "open": c[1],
                "high": c[2],
                "low": c[3],
                "close": c[4],
                "volume": c[5]
            }
            for c in candles
        ]
    
    candles_1d_dict = convert_candles(candles_1d)
    candles_4h_dict = convert_candles(candles_4h)
    
    # Analysis state
    near_misses: List[NearMiss] = []
    check_interval = 4  # Check every 16 hours
    
    logger.info(f"Analyzing {len(candles_4h_dict)} 4H candles for near-misses...")
    
    for idx in range(60, len(candles_4h_dict) - 50):
        
        # Skip most candles
        if idx % check_interval != 0:
            continue
        
        current_candle = candles_4h_dict[idx]
        current_time = current_candle["timestamp"]
        current_price = current_candle["close"]
        
        # Get historical data up to current point
        historical_1d = candles_1d_dict[:idx // 6 + 60]
        historical_4h = candles_4h_dict[:idx + 1]
        
        if len(historical_1d) < 60:
            continue
        
        # Mock strategic context
        strategic_context = {
            "daily_perspective": {
                "bias": "NEUTRAL",
                "confidence": 0.7,
                "trend": "mixed",
                "key_levels": {"support": [], "resistance": []},
                "summary": "Mock context"
            },
            "tactical_perspective": {
                "bias": "NEUTRAL",
                "confidence": 0.6,
                "entry_setup": {"type": "wait"},
                "immediate_levels": {}
            }
        }
        
        # Test both LONG and SHORT
        for direction in ["LONG", "SHORT"]:
            
            # Run strategy analysis
            try:
                analysis = strategy.analyze(
                    symbol=symbol,
                    direction=direction,
                    candles={
                        "1d": historical_1d,
                        "4h": historical_4h
                    },
                    strategic_context=strategic_context
                )
            except Exception as e:
                continue
            
            # Get filter results
            filters_passed = analysis.get("filters_passed", [])
            filters_failed = analysis.get("filters_failed", [])
            should_trade = analysis.get("should_trade", False)
            
            # If already trading, skip (not a near-miss)
            if should_trade:
                continue
            
            # Check if it's a near-miss:
            # Option 1: At least 1 filter passed (close to entry)
            # Option 2: Failed only 1-2 filters (almost qualified)
            # Option 3: Has patterns detected but blocked by value zone
            
            is_near_miss = False
            
            if len(filters_passed) >= 1:
                is_near_miss = True  # Some filters passed
            elif len(filters_failed) <= 2 and len(filters_failed) > 0:
                is_near_miss = True  # Only 1-2 things blocked it
            
            # Check if pattern detected (even if value zone failed)
            metadata = analysis.get("metadata", {})
            entry_pattern = metadata.get("entry_pattern", {})
            if entry_pattern and entry_pattern.get("valid", False):
                is_near_miss = True  # Had pattern but something else blocked
            
            if not is_near_miss:
                continue
            
            # This is a near-miss!
            # Calculate hypothetical SL/TP
            sl_percent = 1.8  # Default from strategy
            tp_percent = 5.4  # 3:1 RR
            
            if direction == "LONG":
                sl_price = current_price * (1 - sl_percent / 100)
                tp_price = current_price * (1 + tp_percent / 100)
            else:
                sl_price = current_price * (1 + sl_percent / 100)
                tp_price = current_price * (1 - tp_percent / 100)
            
            # Simulate what would happen
            future_candles = [[c["timestamp"], c["open"], c["high"], c["low"], c["close"], c["volume"]] 
                             for c in candles_4h_dict[idx + 1:]]
            
            outcome, pnl, bars = simulate_hypothetical_trade(
                current_price, direction, sl_price, tp_price, future_candles
            )
            
            # Extract blocking filter
            blocking_filter = filters_failed[0] if filters_failed else "Unknown"
            reasoning = analysis.get("reasoning", "")
            
            # Get trend state
            metadata = analysis.get("metadata", {})
            trend_details = metadata.get("trend_details", {})
            trend_state = trend_details.get("state", "UNKNOWN")
            
            # Get pattern if any
            entry_pattern = metadata.get("entry_pattern", {})
            pattern_type = entry_pattern.get("pattern_type") if entry_pattern else None
            
            near_miss = NearMiss(
                timestamp=current_time,
                price=current_price,
                direction=direction,
                blocking_filter=blocking_filter,
                blocking_reason=reasoning,
                filters_passed=filters_passed,
                filters_failed=filters_failed,
                hypothetical_sl=sl_price,
                hypothetical_tp=tp_price,
                outcome_if_entered=outcome,
                hypothetical_pnl=pnl,
                bars_to_exit=bars,
                trend_state=trend_state,
                pattern_found=pattern_type,
                confidence=analysis.get("confidence", 0.0)
            )
            
            near_misses.append(near_miss)
            
            logger.info(
                f"Near-miss: {direction} @ {current_price:.0f} | "
                f"Blocked by: {blocking_filter} | "
                f"Would {outcome}: {pnl:+.2f}% in {bars} bars"
            )
    
    # Analyze results
    logger.info(f"\nFound {len(near_misses)} near-misses")
    
    # Group by blocking filter
    blocked_by = {}
    for nm in near_misses:
        key = nm.blocking_filter
        if key not in blocked_by:
            blocked_by[key] = []
        blocked_by[key].append(nm)
    
    # Calculate statistics per filter
    filter_stats = {}
    for filter_name, misses in blocked_by.items():
        would_win = [m for m in misses if m.outcome_if_entered == 'would_win']
        would_lose = [m for m in misses if m.outcome_if_entered == 'would_lose']
        would_timeout = [m for m in misses if m.outcome_if_entered == 'would_timeout']
        
        avg_pnl = sum(m.hypothetical_pnl for m in misses) / len(misses) if misses else 0
        
        filter_stats[filter_name] = {
            "total_blocked": len(misses),
            "would_win": len(would_win),
            "would_lose": len(would_lose),
            "would_timeout": len(would_timeout),
            "win_rate_if_relaxed": (len(would_win) / len(misses) * 100) if misses else 0,
            "avg_pnl_if_relaxed": avg_pnl,
            "example_blocks": [
                {
                    "time": datetime.fromtimestamp(m.timestamp / 1000).strftime("%Y-%m-%d %H:%M"),
                    "price": m.price,
                    "direction": m.direction,
                    "outcome": m.outcome_if_entered,
                    "pnl": m.hypothetical_pnl,
                    "reason": m.blocking_reason[:100]
                }
                for m in misses[:5]  # First 5 examples
            ]
        }
    
    # Print report
    print("\n" + "=" * 80)
    print("NEAR-MISS ANALYSIS REPORT")
    print("=" * 80)
    print(f"Symbol: {symbol}")
    print(f"Period: {start_date} to {end_date}")
    print(f"Total Near-Misses Found: {len(near_misses)}")
    print()
    
    # Sort by potential profitability
    sorted_filters = sorted(
        filter_stats.items(),
        key=lambda x: x[1]['avg_pnl_if_relaxed'],
        reverse=True
    )
    
    print("FILTER ANALYSIS (sorted by potential profit):")
    print("-" * 80)
    
    for filter_name, stats in sorted_filters:
        print(f"\n🔒 BLOCKED BY: {filter_name}")
        print(f"   Total blocks: {stats['total_blocked']}")
        print(f"   If relaxed:")
        print(f"      ✅ Would win: {stats['would_win']} ({stats['win_rate_if_relaxed']:.1f}%)")
        print(f"      ❌ Would lose: {stats['would_lose']}")
        print(f"      ⏱️  Would timeout: {stats['would_timeout']}")
        print(f"      💰 Avg P&L: {stats['avg_pnl_if_relaxed']:+.2f}%")
        
        # Recommendation
        if stats['win_rate_if_relaxed'] > 55 and stats['avg_pnl_if_relaxed'] > 1.0:
            print(f"      🟢 RECOMMENDATION: Consider relaxing this filter (good win rate + positive avg P&L)")
        elif stats['win_rate_if_relaxed'] > 45 and stats['avg_pnl_if_relaxed'] > 0:
            print(f"      🟡 RECOMMENDATION: Cautiously relax (marginal improvement)")
        else:
            print(f"      🔴 RECOMMENDATION: Keep strict (would hurt performance)")
        
        # Show examples
        print(f"\n   Examples:")
        for ex in stats['example_blocks'][:3]:
            print(f"      • {ex['time']} | {ex['direction']} @ ${ex['price']:.0f} → {ex['outcome']} ({ex['pnl']:+.2f}%)")
    
    print("\n" + "=" * 80)
    print("\nSUMMARY RECOMMENDATIONS:")
    print("-" * 80)
    
    # Overall recommendations
    profitable_filters = [
        (name, stats) for name, stats in sorted_filters
        if stats['win_rate_if_relaxed'] > 50 and stats['avg_pnl_if_relaxed'] > 1.0
    ]
    
    if profitable_filters:
        print("\n✅ FILTERS TO RELAX (likely to improve performance):")
        for name, stats in profitable_filters:
            print(f"   • {name}: {stats['win_rate_if_relaxed']:.1f}% win rate, {stats['avg_pnl_if_relaxed']:+.2f}% avg P&L")
    else:
        print("\n⚠️  No filters found that would clearly improve performance if relaxed.")
        print("   Current strategy is well-tuned for this period.")
    
    print("\n" + "=" * 80)
    
    # Save detailed results
    output_file = f"near_miss_analysis_{symbol}_{days}d.json"
    result = {
        "summary": {
            "symbol": symbol,
            "period": f"{start_date} to {end_date}",
            "total_near_misses": len(near_misses),
            "filter_stats": filter_stats
        },
        "near_misses": [asdict(nm) for nm in near_misses]
    }
    
    with open(output_file, 'w') as f:
        json.dump(result, f, indent=2)
    
    logger.info(f"Detailed results saved to {output_file}")
    
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Analyze near-miss trading opportunities")
    parser.add_argument("--symbol", default="BTCUSDT", help="Symbol to analyze")
    parser.add_argument("--days", type=int, default=30, help="Days to analyze")
    
    args = parser.parse_args()
    
    analyze_near_misses(
        symbol=args.symbol,
        days=args.days
    )
