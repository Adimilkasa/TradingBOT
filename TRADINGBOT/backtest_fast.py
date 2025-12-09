#!/usr/bin/env python3
"""
Fast Rule-Based Backtest - Demo Version
========================================
Shows how the system would perform with simple rules (no AI calls).
Perfect for quick testing and understanding metrics.

Rules:
- LONG when: Daily=BULLISH + Tactical=BULLISH + price > SMA
- SHORT when: Daily=BEARISH + Tactical=BEARISH + price < SMA
- SL: 0.5%, TP: 1.5%
"""

import json
import logging
from datetime import datetime, timezone
from typing import List, Dict, Tuple
import argparse

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_fast")

import ccxt

# Previous backtest structures
from backtest_vision import (
    Trade, BacktestStats, 
    fetch_historical_data,
    generate_synthetic_daily_brief,
    generate_synthetic_tactical_brief,
    simulate_trade_execution
)


def run_fast_backtest(symbol: str, days: int, starting_equity: float = 1000.0) -> BacktestStats:
    """
    Fast rule-based backtest - no AI calls.
    """
    logger.info(f"{'='*80}")
    logger.info(f"FAST BACKTEST (Rules Only): {symbol} | 15m | {days} days")
    logger.info(f"{'='*80}")
    
    # Fetch data
    candles_15m = fetch_historical_data(symbol, "15m", days)
    candles_4h = fetch_historical_data(symbol, "4h", days + 14)
    
    if len(candles_15m) < 100:
        logger.error("Not enough data")
        return None
    
    # Stats
    stats = BacktestStats(
        timeframe="15m",
        symbol=symbol,
        start_ts=int(candles_15m[0][0]),
        end_ts=int(candles_15m[-1][0]),
        starting_equity=starting_equity,
        final_equity=starting_equity
    )
    
    current_equity = starting_equity
    active_trade = None
    
    # Initial daily brief
    daily_brief = generate_synthetic_daily_brief(candles_4h, symbol)
    daily_brief_age = 0
    
    logger.info(f"\nStarting fast backtest...")
    logger.info(f"Total candles: {len(candles_15m)}")
    
    signal_cooldown = 0
    check_interval = 4  # Check every hour
    
    for idx in range(100, len(candles_15m)):
        current_candle = candles_15m[idx]
        ts = int(current_candle[0])
        current_price = current_candle[4]
        
        stats.add_equity_point(ts, current_equity)
        
        # Update daily brief
        daily_brief_age += 1
        if daily_brief_age >= 96:
            daily_brief = generate_synthetic_daily_brief(candles_4h[:-(len(candles_15m)-idx)//4], symbol)
            daily_brief_age = 0
        
        # Check active trade
        if active_trade is not None:
            result = simulate_trade_execution(active_trade, candles_15m, active_trade.opened_idx, max_bars=1)
            if result.outcome is not None:
                result.pnl_usdt = (result.pnl_percent / 100.0) * (current_equity * 0.02)
                current_equity += result.pnl_usdt
                stats.final_equity = current_equity
                stats.trades.append(result)
                
                logger.info(f"[Trade #{len(stats.trades)}] {result.direction} | {result.outcome.upper()} | PNL: {result.pnl_percent:+.2f}% (${result.pnl_usdt:+.2f}) | Equity: ${current_equity:.2f}")
                active_trade = None
                signal_cooldown = 4
            continue
        
        if signal_cooldown > 0:
            signal_cooldown -= 1
            continue
        
        if idx % check_interval != 0:
            continue
        
        # Generate tactical brief
        tactical_brief = generate_synthetic_tactical_brief(candles_15m[max(0, idx-24):idx], daily_brief, symbol)
        
        # === RULE-BASED DECISION ===
        daily_bias = daily_brief.get("bias", "NEUTRAL")
        tactical_bias = tactical_brief.get("bias", "NEUTRAL")
        
        # Calculate SMA for entry filter
        recent_closes = [candles_15m[i][4] for i in range(max(0, idx-20), idx)]
        sma_20 = sum(recent_closes) / len(recent_closes) if recent_closes else current_price
        
        # LONG conditions
        if daily_bias == "BULLISH" and tactical_bias == "BULLISH" and current_price > sma_20:
            direction = "LONG"
            sl_pct = 0.5
            tp_pct = 1.5
            
            stats.decisions["GO"] += 1
            
            active_trade = Trade(
                direction=direction,
                entry_price=current_price,
                sl_price=current_price * (1 - sl_pct/100),
                tp_price=current_price * (1 + tp_pct/100),
                sl_percent=sl_pct,
                tp_percent=tp_pct,
                opened_ts=ts,
                opened_idx=idx,
                chosen_strategy="rule_based_long",
                confidence=0.7
            )
            
            logger.info(f"[Trade #{len(stats.trades)+1} OPEN] LONG @ {current_price:.2f} | SL: {active_trade.sl_price:.2f} | TP: {active_trade.tp_price:.2f}")
            
        # SHORT conditions
        elif daily_bias == "BEARISH" and tactical_bias == "BEARISH" and current_price < sma_20:
            direction = "SHORT"
            sl_pct = 0.5
            tp_pct = 1.5
            
            stats.decisions["GO"] += 1
            
            active_trade = Trade(
                direction=direction,
                entry_price=current_price,
                sl_price=current_price * (1 + sl_pct/100),
                tp_price=current_price * (1 - tp_pct/100),
                sl_percent=sl_pct,
                tp_percent=tp_pct,
                opened_ts=ts,
                opened_idx=idx,
                chosen_strategy="rule_based_short",
                confidence=0.7
            )
            
            logger.info(f"[Trade #{len(stats.trades)+1} OPEN] SHORT @ {current_price:.2f} | SL: {active_trade.sl_price:.2f} | TP: {active_trade.tp_price:.2f}")
        
        # Pre-filter blocks
        elif (daily_bias == "BULLISH" and tactical_bias == "BEARISH") or \
             (daily_bias == "BEARISH" and tactical_bias == "BULLISH"):
            stats.pre_filter_blocks += 1
            stats.decisions["NO"] += 1
        
        else:
            stats.decisions["DELAY"] += 1
    
    # Summary
    logger.info(f"\n{'='*80}")
    logger.info(f"BACKTEST COMPLETE")
    logger.info(f"{'='*80}\n")
    
    summary = stats.summary_dict()
    
    # Pretty print
    logger.info(f"📊 PERFORMANCE METRICS:")
    logger.info(f"   Period: {summary['start'][:10]} to {summary['end'][:10]}")
    logger.info(f"   Starting Equity: ${summary['starting_equity']:.2f}")
    logger.info(f"   Final Equity: ${summary['final_equity']:.2f}")
    logger.info(f"   Net P&L: ${summary['net_pnl']:+.2f} ({summary['net_pnl_pct']:+.2f}%)")
    logger.info(f"")
    logger.info(f"📈 TRADE STATISTICS:")
    logger.info(f"   Total Trades: {summary['total_trades']}")
    logger.info(f"   Wins: {summary['wins']} | Losses: {summary['losses']} | Timeouts: {summary['timeouts']}")
    logger.info(f"   Win Rate: {summary['winrate']:.1f}%")
    logger.info(f"   Profit Factor: {summary['profit_factor']:.2f}")
    logger.info(f"")
    logger.info(f"💰 P&L BREAKDOWN:")
    logger.info(f"   Gross Profit: ${summary['gross_profit']:.2f}")
    logger.info(f"   Gross Loss: ${summary['gross_loss']:.2f}")
    logger.info(f"   Max Drawdown: ${summary['max_drawdown_usdt']:.2f} ({summary['max_drawdown_pct']:.2f}%)")
    logger.info(f"")
    logger.info(f"🤖 AI DECISIONS (Rule-Based):")
    logger.info(f"   GO: {summary['ai_decisions']['GO']}")
    logger.info(f"   DELAY: {summary['ai_decisions']['DELAY']}")
    logger.info(f"   NO: {summary['ai_decisions']['NO']}")
    logger.info(f"   Pre-filter blocks: {summary['pre_filter_blocks']}")
    
    return stats


def main():
    parser = argparse.ArgumentParser(description="Fast Rule-Based Backtest")
    parser.add_argument("--symbol", default="BTC/USDT", help="Trading pair")
    parser.add_argument("--days", type=int, default=7, help="Days of history")
    parser.add_argument("--equity", type=float, default=1000.0, help="Starting equity")
    
    args = parser.parse_args()
    
    stats = run_fast_backtest(
        symbol=args.symbol,
        days=args.days,
        starting_equity=args.equity
    )
    
    if stats:
        output_file = f"backtest_fast_{args.symbol.replace('/', '')}_{args.days}d.json"
        with open(output_file, "w") as f:
            json.dump(stats.summary_dict(), f, indent=2)
        logger.info(f"\n✅ Results saved to: {output_file}")


if __name__ == "__main__":
    main()
