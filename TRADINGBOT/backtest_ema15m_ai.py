"""
Backtest for EMA+BXTrender M15 strategy WITH AI CONSULTATION.

This backtest:
1. Uses EMA+BXTrender strategy to generate preliminary signals
2. Consults AI for final GO/DELAY/NO decision
3. Respects AI's SL/TP adjustments
4. Tracks performance with AI filtering
"""

import ccxt
from typing import List, Dict, Any
from dataclasses import dataclass
import json
from datetime import datetime, timedelta
import argparse
from openai import RateLimitError

from strategies.ema_bxtrender_15m import EMABxTrender15mStrategy
from ai_call import call_ai_module
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)


@dataclass
class Trade:
    entry_time: str
    entry_price: float
    direction: str
    sl_price: float
    tp_price: float
    exit_time: str = None
    exit_price: float = None
    exit_reason: str = None
    pnl: float = 0.0
    bars_held: int = 0
    pattern: str = ""
    trend: str = ""
    ai_decision: str = ""
    ai_confidence: float = 0.0


@dataclass
class BacktestStats:
    starting_equity: float
    final_equity: float
    net_pnl: float
    net_pnl_pct: float
    total_candles: int
    total_trades: int
    wins: int
    losses: int
    timeouts: int
    win_rate: float
    profit_factor: float
    gross_profit: float
    gross_loss: float
    avg_win: float
    avg_loss: float
    avg_bars_held: float
    max_drawdown: float
    max_drawdown_pct: float
    trend_distribution: Dict[str, int]
    ai_stats: Dict[str, Any]


def fetch_historical_data(symbol: str, days: int = 30) -> Dict[str, List[Dict]]:
    """Fetch M15 candles for backtest period."""
    exchange = ccxt.bybit()
    
    # Calculate timestamps
    end_time = datetime.now()
    start_time = end_time - timedelta(days=days)
    
    since_ms = int(start_time.timestamp() * 1000)
    
    logger.info(f"Fetching {days} days of M15 data for {symbol}...")
    logger.info(f"Period: {start_time.strftime('%Y-%m-%d')} to {end_time.strftime('%Y-%m-%d')}")
    
    # Fetch M15 candles
    all_candles_15m = []
    current_since = since_ms
    
    while True:
        candles = exchange.fetch_ohlcv(
            symbol=symbol,
            timeframe="15m",
            since=current_since,
            limit=1000
        )
        
        if not candles:
            break
        
        all_candles_15m.extend(candles)
        current_since = candles[-1][0] + 1
        
        if candles[-1][0] >= int(end_time.timestamp() * 1000):
            break
    
    logger.info(f"Fetched {len(all_candles_15m)} M15 candles")
    
    # Convert to dict format
    candles_15m_dict = []
    for c in all_candles_15m:
        candles_15m_dict.append({
            "timestamp": datetime.fromtimestamp(c[0] / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            "open": c[1],
            "high": c[2],
            "low": c[3],
            "close": c[4],
            "volume": c[5]
        })
    
    return {"15m": candles_15m_dict}


def build_ai_payload(
    symbol: str,
    direction: str,
    candles_dict: Dict[str, List[Dict]],
    analysis: Dict[str, Any],
    equity: float
) -> Dict[str, Any]:
    """
    Build AI payload from strategy analysis and candle data.
    """
    # Get latest candles
    candles_15m = candles_dict.get("15m", [])
    
    # Build market data
    market_data = {
        "candles_15m": [candles_15m[-100:][i] if i < len(candles_15m[-100:]) else None 
                        for i in range(len(candles_15m[-100:]))]
    }
    
    # Build indicators from analysis metadata
    metadata = analysis.get("metadata", {})
    indicators = {
        "ema21_15m": metadata.get("ema21", 0),
        "ema89_15m": metadata.get("ema89", 0),
        "ema200_15m": metadata.get("ema200", 0),
        "trend_strength": metadata.get("trend_strength", 0),
        "bx_momentum": metadata.get("bx_momentum", 0),
        "bx_trend_strength": metadata.get("bx_trend_strength", 0),
        "bx_body_ratio": metadata.get("bx_body_ratio", 0),
    }
    
    # Capital profile
    capital_profile = {
        "starting_balance": 1000.0,
        "current_equity": equity,
        "daily_pl": 0.0,
        "daily_trades": 0,
        "daily_loss_limit_hit": False,
        "daily_trades_limit_hit": False,
        "three_losses_in_session": False
    }
    
    # Position context
    position_context = {
        "has_open_position": False,
        "active_positions_count": 0,
        "open_position_direction": None
    }
    
    # Trend context (simplified - no higher timeframes in this backtest)
    trend_context = {
        "trend_1h_last_2h": "unknown",
        "trend_1h_last_4h": "unknown",
        "trend_1h_last_8h": "unknown"
    }
    
    payload = {
        "signal": {
            "direction": direction,
            "timeframe": "15m",
            "source": "EMA_BXTRENDER_15M",
            "confidence": analysis.get("confidence", 0.5),
            "reason": analysis.get("reasoning", "")
        },
        "market": {
            "candles": market_data,
            "indicators": indicators
        },
        "trend_context": trend_context,
        "capital_profile": capital_profile,
        "position_context": position_context
    }
    
    return payload


def run_backtest_ema15m_ai(symbol: str, days: int = 30, use_ai: bool = True) -> BacktestStats:
    """
    Run backtest for EMA+BXTrender M15 strategy with AI consultation.
    """
    logger.info(f"Starting backtest: {symbol} | Period: {days} days | AI: {use_ai}")
    
    # Fetch data
    candles_data = fetch_historical_data(symbol, days)
    candles_15m_dict = candles_data["15m"]
    
    if len(candles_15m_dict) < 250:
        logger.error(f"Not enough candles: {len(candles_15m_dict)}")
        return None
    
    # Initialize strategy
    strategy = EMABxTrender15mStrategy()
    
    # Backtest state
    equity = 1000.0
    peak_equity = equity
    trades: List[Trade] = []
    in_position = False
    current_trade = None
    
    # AI tracking
    ai_stats = {
        "signals_generated": 0,
        "ai_go": 0,
        "ai_delay": 0,
        "ai_no": 0,
        "ai_errors": 0
    }
    
    check_interval = 1  # Check every M15 candle
    max_bars = 200  # Max hold: ~50 hours
    
    # Mock strategic context
    strategic_context = {
        "daily_perspective": {"bias": "NEUTRAL"},
        "tactical_perspective": {"bias": "NEUTRAL"}
    }
    
    logger.info(f"[BACKTEST] Processing {len(candles_15m_dict)} M15 candles...")
    
    for idx in range(220, len(candles_15m_dict) - 50):  # Need 220 for EMA200
        
        if idx % check_interval != 0:
            continue
        
        current_candle = candles_15m_dict[idx]
        current_time = current_candle["timestamp"]
        current_price = current_candle["close"]
        
        # === CHECK EXIT CONDITIONS ===
        if in_position and current_trade:
            # Check SL/TP hit
            for bar_idx in range(idx, min(idx + max_bars, len(candles_15m_dict))):
                bar = candles_15m_dict[bar_idx]
                
                if current_trade.direction == "LONG":
                    # Check SL
                    if bar["low"] <= current_trade.sl_price:
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.sl_price
                        current_trade.exit_reason = "sl_hit"
                        current_trade.pnl = ((current_trade.exit_price - current_trade.entry_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"[TRADE #{len(trades)}] {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: SL @ {current_trade.exit_price:.2f} | PnL: {current_trade.pnl:.2f}% | "
                            f"AI: {current_trade.ai_decision}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                    
                    # Check TP
                    elif bar["high"] >= current_trade.tp_price:
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.tp_price
                        current_trade.exit_reason = "tp_hit"
                        current_trade.pnl = ((current_trade.exit_price - current_trade.entry_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"[TRADE #{len(trades)}] {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: TP @ {current_trade.exit_price:.2f} | PnL: {current_trade.pnl:.2f}% | "
                            f"AI: {current_trade.ai_decision}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                
                else:  # SHORT
                    # Check SL
                    if bar["high"] >= current_trade.sl_price:
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.sl_price
                        current_trade.exit_reason = "sl_hit"
                        current_trade.pnl = ((current_trade.entry_price - current_trade.exit_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"[TRADE #{len(trades)}] {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: SL @ {current_trade.exit_price:.2f} | PnL: {current_trade.pnl:.2f}% | "
                            f"AI: {current_trade.ai_decision}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                    
                    # Check TP
                    elif bar["low"] <= current_trade.tp_price:
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.tp_price
                        current_trade.exit_reason = "tp_hit"
                        current_trade.pnl = ((current_trade.entry_price - current_trade.exit_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"[TRADE #{len(trades)}] {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: TP @ {current_trade.exit_price:.2f} | PnL: {current_trade.pnl:.2f}% | "
                            f"AI: {current_trade.ai_decision}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
            
            # Timeout if still in position
            if in_position and current_trade:
                timeout_idx = min(idx + max_bars, len(candles_15m_dict) - 1)
                timeout_candle = candles_15m_dict[timeout_idx]
                
                current_trade.exit_time = timeout_candle["timestamp"]
                current_trade.exit_price = timeout_candle["close"]
                current_trade.exit_reason = "timeout"
                current_trade.bars_held = max_bars
                
                if current_trade.direction == "LONG":
                    current_trade.pnl = ((current_trade.exit_price - current_trade.entry_price) / current_trade.entry_price) * 100
                else:
                    current_trade.pnl = ((current_trade.entry_price - current_trade.exit_price) / current_trade.entry_price) * 100
                
                equity *= (1 + current_trade.pnl / 100)
                trades.append(current_trade)
                
                logger.info(
                    f"[TRADE #{len(trades)}] {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                    f"Exit: TIMEOUT @ {current_trade.exit_price:.2f} | PnL: {current_trade.pnl:.2f}% | "
                    f"AI: {current_trade.ai_decision}"
                )
                
                in_position = False
                current_trade = None
        
        # Skip if already in position
        if in_position:
            continue
        
        # === LOOK FOR NEW SIGNALS ===
        historical_15m = candles_15m_dict[:idx + 1]
        
        for direction in ["LONG", "SHORT"]:
            
            # Run strategy analysis
            try:
                analysis = strategy.analyze(
                    symbol=symbol,
                    direction=direction,
                    candles={"15m": historical_15m},
                    strategic_context=strategic_context
                )
            except Exception as e:
                logger.warning(f"Strategy analysis error: {e}")
                continue
            
            # Check if trade signal
            if not analysis.get("should_trade", False):
                continue
            
            ai_stats["signals_generated"] += 1
            
            # === AI CONSULTATION ===
            ai_decision_str = "NO_AI"
            ai_confidence = analysis.get("confidence", 0.5)
            
            if use_ai and analysis.get("consult_ai", False):
                try:
                    # Build payload for AI
                    ai_payload = build_ai_payload(
                        symbol=symbol,
                        direction=direction,
                        candles_dict={"15m": historical_15m},
                        analysis=analysis,
                        equity=equity
                    )
                    
                    # Call AI
                    ai_decision = call_ai_module(ai_payload)
                    ai_decision_str = (ai_decision.get("decision") or "").upper()
                    
                    logger.info(
                        f"[AI] {direction} @ {current_price:.2f} | Decision: {ai_decision_str} | "
                        f"Reason: {ai_decision.get('reason', 'N/A')[:50]}"
                    )
                    
                    # Track AI decisions
                    if ai_decision_str == "GO":
                        ai_stats["ai_go"] += 1
                    elif ai_decision_str == "DELAY":
                        ai_stats["ai_delay"] += 1
                    elif ai_decision_str == "NO":
                        ai_stats["ai_no"] += 1
                    
                    # Respect AI decision
                    if ai_decision_str == "NO":
                        logger.info(f"[AI REJECT] {direction} signal rejected by AI")
                        continue
                    elif ai_decision_str == "DELAY":
                        logger.info(f"[AI DELAY] {direction} signal delayed by AI")
                        continue
                    elif ai_decision_str != "GO":
                        logger.warning(f"[AI UNKNOWN] Unknown AI decision: {ai_decision_str}")
                        continue
                    
                    # AI said GO - use AI's SL/TP if provided
                    ai_sl = ai_decision.get("sl_percent")
                    ai_tp = ai_decision.get("tp_percent")
                    
                    if ai_sl and ai_sl > 0:
                        analysis["sl_params"]["percent"] = ai_sl
                        if direction == "LONG":
                            analysis["sl_params"]["price"] = current_price * (1 - ai_sl / 100)
                        else:
                            analysis["sl_params"]["price"] = current_price * (1 + ai_sl / 100)
                    
                    if ai_tp and ai_tp > 0:
                        analysis["tp_params"]["percent"] = ai_tp
                        if direction == "LONG":
                            analysis["tp_params"]["price"] = current_price * (1 + ai_tp / 100)
                        else:
                            analysis["tp_params"]["price"] = current_price * (1 - ai_tp / 100)
                    
                except RateLimitError as e:
                    logger.error(f"[AI] Rate limit hit: {e}")
                    logger.error("[BACKTEST] Stopping due to rate limit")
                    ai_stats["ai_errors"] += 1
                    break
                except Exception as e:
                    logger.warning(f"[AI] Error consulting AI: {e}")
                    logger.info(f"[AI] Proceeding with strategy defaults")
                    ai_stats["ai_errors"] += 1
                    ai_decision_str = "STRATEGY_DEFAULT"
            
            # === EXECUTE TRADE ===
            sl_params = analysis.get("sl_params", {})
            tp_params = analysis.get("tp_params", {})
            
            current_trade = Trade(
                entry_time=current_time,
                entry_price=current_price,
                direction=direction,
                sl_price=sl_params.get("price", current_price * 0.98),
                tp_price=tp_params.get("price", current_price * 1.06),
                pattern="EMA_BXTRENDER",
                trend=analysis.get("metadata", {}).get("trend", {}).get("type", "UNKNOWN"),
                ai_decision=ai_decision_str,
                ai_confidence=ai_confidence
            )
            
            in_position = True
            
            logger.info(
                f"[ENTRY] {direction} @ {current_price:.2f} | SL: {current_trade.sl_price:.2f} | "
                f"TP: {current_trade.tp_price:.2f} | AI: {ai_decision_str}"
            )
            
            break  # Only one trade at a time
    
    # === CALCULATE STATISTICS ===
    logger.info("[BACKTEST] Calculating statistics...")
    
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl < 0]
    timeouts = [t for t in trades if t.exit_reason == "timeout"]
    
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else 0.0
    
    # Calculate max drawdown
    running_equity = 1000.0
    max_dd = 0.0
    peak = running_equity
    
    for trade in trades:
        running_equity *= (1 + trade.pnl / 100)
        if running_equity > peak:
            peak = running_equity
        dd = peak - running_equity
        if dd > max_dd:
            max_dd = dd
    
    # Trend distribution
    trend_dist = {}
    for t in trades:
        trend = t.trend
        trend_dist[trend] = trend_dist.get(trend, 0) + 1
    
    stats = BacktestStats(
        starting_equity=1000.0,
        final_equity=equity,
        net_pnl=equity - 1000.0,
        net_pnl_pct=((equity - 1000.0) / 1000.0) * 100,
        total_candles=len(candles_15m_dict),
        total_trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        timeouts=len(timeouts),
        win_rate=(len(wins) / len(trades) * 100) if trades else 0.0,
        profit_factor=profit_factor,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        avg_win=(sum(t.pnl for t in wins) / len(wins)) if wins else 0.0,
        avg_loss=(sum(t.pnl for t in losses) / len(losses)) if losses else 0.0,
        avg_bars_held=(sum(t.bars_held for t in trades) / len(trades)) if trades else 0.0,
        max_drawdown=max_dd,
        max_drawdown_pct=(max_dd / 1000.0) * 100,
        trend_distribution=trend_dist,
        ai_stats=ai_stats
    )
    
    return stats


def print_backtest_results(stats: BacktestStats, symbol: str):
    """Print backtest results in formatted way."""
    print("\n" + "=" * 70)
    print("EMA + BX TRENDER M15 BACKTEST RESULTS (WITH AI)")
    print("=" * 70)
    print(f"Symbol: {symbol}")
    print(f"Strategy: M15 EMA21/89/200 + BX Trender + AI consultation")
    print()
    print(f"Starting Equity: ${stats.starting_equity:,.2f}")
    print(f"Final Equity: ${stats.final_equity:,.2f}")
    print(f"Net P&L: ${stats.net_pnl:,.2f} ({stats.net_pnl_pct:+.2f}%)")
    print()
    print(f"Total Candles: {stats.total_candles} (M15)")
    print(f"Total Trades: {stats.total_trades}")
    print(f"Wins: {stats.wins} | Losses: {stats.losses} | Timeouts: {stats.timeouts}")
    print(f"Win Rate: {stats.win_rate:.1f}%")
    print(f"Profit Factor: {stats.profit_factor:.2f}")
    print()
    print(f"Gross Profit: ${stats.gross_profit:.2f}")
    print(f"Gross Loss: ${stats.gross_loss:.2f}")
    print(f"Avg Win: ${stats.avg_win:.2f}")
    print(f"Avg Loss: ${stats.avg_loss:.2f}")
    print(f"Avg Bars Held: {stats.avg_bars_held:.1f} (M15 candles)")
    print()
    print(f"Max Drawdown: ${stats.max_drawdown:.2f} ({stats.max_drawdown_pct:.2f}%)")
    print()
    print("AI Statistics:")
    print(f"  Signals Generated: {stats.ai_stats['signals_generated']}")
    print(f"  AI GO: {stats.ai_stats['ai_go']}")
    print(f"  AI DELAY: {stats.ai_stats['ai_delay']}")
    print(f"  AI NO: {stats.ai_stats['ai_no']}")
    print(f"  AI Errors: {stats.ai_stats['ai_errors']}")
    ai_accept_rate = (stats.ai_stats['ai_go'] / stats.ai_stats['signals_generated'] * 100) if stats.ai_stats['signals_generated'] > 0 else 0
    print(f"  AI Accept Rate: {ai_accept_rate:.1f}%")
    print()
    print("Trend Distribution:")
    for trend, count in stats.trend_distribution.items():
        print(f"  {trend}: {count}")
    print("=" * 70)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest EMA+BXTrender M15 with AI")
    parser.add_argument("--symbol", type=str, default="BTCUSDT", help="Trading symbol")
    parser.add_argument("--days", type=int, default=30, help="Number of days to backtest")
    parser.add_argument("--no-ai", action="store_true", help="Disable AI consultation")
    
    args = parser.parse_args()
    
    use_ai = not args.no_ai
    
    stats = run_backtest_ema15m_ai(
        symbol=args.symbol,
        days=args.days,
        use_ai=use_ai
    )
    
    if stats:
        print_backtest_results(stats, args.symbol)
