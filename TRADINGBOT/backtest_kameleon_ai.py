"""
Backtest for Kameleon Strategy WITH AI CONSULTATION.

This backtest:
1. Uses Kameleon strategy (Heikin-Ashi + EMA50 + Breakout filters) to generate signals
2. Consults AI for final GO/DELAY/NO decision before entry
3. Respects AI's SL/TP adjustments
4. Tracks performance with AI filtering
5. Uses confidence + ATR expansion filters from Kameleon
"""

import ccxt
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
import json
from datetime import datetime, timedelta
import argparse
from openai import RateLimitError

from strategies.kameleon import KameleonStrategy
from ai_call import call_ai_module
from ai_payload import build_ai_payload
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
    pnl_pct: float = 0.0
    bars_held: int = 0
    pattern: str = ""
    trend: str = ""
    ai_decision: str = ""
    ai_confidence: float = 0.0
    confidence: float = 0.0
    atr_expansion: float = 0.0


@dataclass
class BacktestStats:
    starting_equity: float
    final_equity: float
    net_pnl: float
    net_pnl_pct: float
    total_candles: int
    signals_generated: int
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
    exit_distribution: Dict[str, int]
    ai_stats: Dict[str, Any]
    leverage: float


def fetch_historical_data(symbol: str, days: int = 30) -> List[Dict]:
    """Fetch 15m candles for backtest period."""
    exchange = ccxt.bybit()
    
    # Calculate timestamps
    end_time = datetime.now()
    start_time = end_time - timedelta(days=days)
    
    since_ms = int(start_time.timestamp() * 1000)
    
    logger.info(f"Fetching {days} days of 15m data for {symbol}...")
    logger.info(f"Period: {start_time.strftime('%Y-%m-%d')} to {end_time.strftime('%Y-%m-%d')}")
    
    # Fetch 15m candles
    all_candles = []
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
            
        all_candles.extend(candles)
        
        # Check if we got less than limit (end of data)
        if len(candles) < 1000:
            break
            
        # Update since to last candle time + 1ms
        current_since = candles[-1][0] + 1
        
        # Safety: don't fetch future data
        if current_since >= int(end_time.timestamp() * 1000):
            break
    
    # Convert to dict format
    candles_dict = [
        {
            "timestamp": c[0],
            "datetime": datetime.fromtimestamp(c[0] / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            "open": c[1],
            "high": c[2],
            "low": c[3],
            "close": c[4],
            "volume": c[5]
        }
        for c in all_candles
    ]
    
    logger.info(f"Fetched {len(candles_dict)} candles (15m)")
    
    return candles_dict


def run_backtest_kameleon_ai(
    symbol: str = "BTCUSDT",
    days: int = 7,
    risk_pct: float = 1.0,
    max_bars_hold: int = 1000,
    trailing_mode: str = "adaptive",
    adaptive_width: Optional[str] = "MEDIUM",
    leverage: float = 5.0,
    use_ai: bool = True,
    min_confidence: float = 0.75,
    atr_filter: bool = True
) -> Dict:
    """
    Run backtest for Kameleon strategy with AI consultation.
    
    Args:
        symbol: Trading pair (e.g., BTCUSDT)
        days: Number of days to backtest
        risk_pct: Risk per trade as % of equity
        max_bars_hold: Maximum bars to hold position
        trailing_mode: Trailing stop mode (current/adaptive)
        adaptive_width: Width for adaptive trailing (NARROW/MEDIUM/WIDE)
        leverage: Leverage multiplier for P&L calculations
        use_ai: Enable AI consultation
        min_confidence: Minimum confidence for Kameleon signals (0.75 default)
        atr_filter: Enable ATR expansion filter
    
    Returns:
        Dictionary with backtest results
    """
    
    # Initialize
    equity = 1000.0
    starting_equity = equity
    peak_equity = equity
    max_drawdown = 0.0
    
    trades = []
    active_trade = None
    
    # AI statistics
    ai_stats = {
        "signals_generated": 0,
        "ai_go": 0,
        "ai_delay": 0,
        "ai_no": 0,
        "ai_errors": 0,
        "trades_with_ai": 0,
        "trades_without_ai": 0
    }
    
    trend_distribution = {"UPTREND": 0, "DOWNTREND": 0, "RANGING": 0}
    exit_distribution = {}
    
    # Fetch data
    historical_15m = fetch_historical_data(symbol, days)
    
    if len(historical_15m) < 100:
        logger.error("Insufficient data for backtest")
        return {}
    
    # Initialize strategy
    strategy = KameleonStrategy(
        timeframe="15m",
        trailing_stop_pct=0.5,
        risk_pct=risk_pct,
        min_confidence=min_confidence,
        atr_filter=atr_filter
    )
    
    logger.info(f"Starting backtest: {symbol} | {days} days | Leverage: {leverage}x")
    logger.info(f"AI Consultation: {'ENABLED' if use_ai else 'DISABLED'}")
    logger.info(f"Kameleon Filters: Confidence >= {min_confidence}, ATR Expansion = {atr_filter}")
    logger.info(f"Trailing: {trailing_mode.upper()}" + 
                (f" ({adaptive_width})" if trailing_mode == "adaptive" else ""))
    logger.info(f"Total candles: {len(historical_15m)}")
    logger.info("=" * 70)
    
    # Backtest loop
    for i in range(100, len(historical_15m)):
        current_candle = historical_15m[i]
        current_price = current_candle["close"]
        current_time = current_candle["datetime"]
        
        # Get lookback window
        lookback_candles = historical_15m[max(0, i-100):i+1]
        
        # === MANAGE ACTIVE TRADE ===
        if active_trade:
            active_trade.bars_held += 1
            
            # Update trailing stop for adaptive mode
            if trailing_mode == "adaptive" and adaptive_width:
                # Calculate current profit
                if active_trade.direction == "LONG":
                    profit_pct = ((current_price - active_trade.entry_price) / active_trade.entry_price) * 100
                else:
                    profit_pct = ((active_trade.entry_price - current_price) / active_trade.entry_price) * 100
                
                # Adaptive trailing logic (matching backtest_kameleon.py)
                if adaptive_width == "NARROW":
                    widths = [1.0, 0.7, 0.5]
                    thresholds = [0.5, 1.0]
                elif adaptive_width == "WIDE":
                    widths = [2.0, 1.5, 1.0]
                    thresholds = [1.0, 2.0]
                else:  # MEDIUM
                    widths = [1.5, 1.0, 0.7]
                    thresholds = [0.5, 1.0]
                
                if profit_pct > thresholds[1]:
                    trailing_pct = widths[2]
                elif profit_pct > thresholds[0]:
                    trailing_pct = widths[1]
                else:
                    trailing_pct = widths[0]
                
                # Update SL with new trailing
                if active_trade.direction == "LONG":
                    new_sl = current_price * (1 - trailing_pct / 100)
                    if new_sl > active_trade.sl_price:
                        active_trade.sl_price = new_sl
                else:
                    new_sl = current_price * (1 + trailing_pct / 100)
                    if new_sl < active_trade.sl_price:
                        active_trade.sl_price = new_sl
            
            # Check exit conditions
            exit_triggered = False
            exit_reason = None
            exit_price = current_price
            
            # 1. Stop Loss
            if active_trade.direction == "LONG" and current_price <= active_trade.sl_price:
                exit_triggered = True
                exit_reason = "sl_hit"
                exit_price = active_trade.sl_price
            elif active_trade.direction == "SHORT" and current_price >= active_trade.sl_price:
                exit_triggered = True
                exit_reason = "sl_hit"
                exit_price = active_trade.sl_price
            
            # 2. Take Profit (if set)
            if not exit_triggered and active_trade.tp_price:
                if active_trade.direction == "LONG" and current_price >= active_trade.tp_price:
                    exit_triggered = True
                    exit_reason = "tp_hit"
                    exit_price = active_trade.tp_price
                elif active_trade.direction == "SHORT" and current_price <= active_trade.tp_price:
                    exit_triggered = True
                    exit_reason = "tp_hit"
                    exit_price = active_trade.tp_price
            
            # 3. ATR Exit (conditional - only if profitable)
            if not exit_triggered and trailing_mode == "adaptive":
                if active_trade.direction == "LONG":
                    current_profit_pct = ((current_price - active_trade.entry_price) / active_trade.entry_price) * 100
                else:
                    current_profit_pct = ((active_trade.entry_price - current_price) / active_trade.entry_price) * 100
                
                # Only check ATR exit if profit > 0.5%
                if current_profit_pct > 0.5:
                    # Calculate ATR
                    atr_values = strategy.calculate_indicator(lookback_candles, "atr", period=14)
                    if atr_values and len(atr_values) >= 20:
                        ema_atr = strategy._ema(atr_values, 20)
                        if ema_atr and atr_values[-1] < ema_atr[-1]:
                            exit_triggered = True
                            exit_reason = "atr_exit"
            
            # 4. Timeout
            if not exit_triggered and active_trade.bars_held >= max_bars_hold:
                exit_triggered = True
                exit_reason = "timeout"
            
            # Execute exit
            if exit_triggered:
                active_trade.exit_time = current_time
                active_trade.exit_price = exit_price
                active_trade.exit_reason = exit_reason
                
                # Calculate P&L
                if active_trade.direction == "LONG":
                    pnl_pct = ((exit_price - active_trade.entry_price) / active_trade.entry_price) * 100
                else:
                    pnl_pct = ((active_trade.entry_price - exit_price) / active_trade.entry_price) * 100
                
                active_trade.pnl_pct = pnl_pct
                
                # Update equity with leverage
                equity_change = (pnl_pct / 100) * equity * (risk_pct / 100) * 100 * leverage
                equity += equity_change
                
                # Track peak and drawdown
                if equity > peak_equity:
                    peak_equity = equity
                drawdown = peak_equity - equity
                if drawdown > max_drawdown:
                    max_drawdown = drawdown
                
                # Log trade
                logger.info(
                    f"Trade #{len(trades) + 1} | {active_trade.direction} @ {active_trade.entry_price:.2f} | "
                    f"Exit: {exit_reason} @ {exit_price:.2f} | PnL: {pnl_pct:+.2f}% | "
                    f"Bars: {active_trade.bars_held} | Equity: ${equity:.2f}"
                )
                
                # Track statistics
                exit_distribution[exit_reason] = exit_distribution.get(exit_reason, 0) + 1
                
                trades.append(active_trade)
                active_trade = None
        
        # === CHECK FOR NEW SIGNALS (only if no active trade) ===
        if not active_trade:
            # Test both directions
            for direction in ["LONG", "SHORT"]:
                try:
                    # Get Kameleon analysis
                    analysis = strategy.analyze(
                        symbol=symbol,
                        direction=direction,
                        candles={"15m": lookback_candles},
                        strategic_context={},  # Empty for now
                        consult_ai=False  # We handle AI consultation separately
                    )
                    
                    # Check if signal generated
                    if not analysis.get("should_trade", False):
                        continue
                    
                    ai_stats["signals_generated"] += 1
                    
                    confidence = analysis.get("confidence", 0.0)
                    metadata = analysis.get("metadata", {})
                    atr_data = metadata.get("atr_filter", {})
                    atr_expansion_pct = atr_data.get("atr_expansion_pct", 0.0)
                    
                    logger.info(
                        f"[SIGNAL] {direction} setup detected | "
                        f"Entry: {current_price:.2f} | Confidence: {confidence:.2f} | "
                        f"ATR Expansion: {atr_expansion_pct:+.1f}%"
                    )
                    
                    # === AI CONSULTATION ===
                    ai_decision_str = "NO_AI"
                    
                    if use_ai:
                        try:
                            # Build simplified payload for backtest (manual construction)
                            # We bypass build_ai_payload since it checks TTL on live data
                            ai_payload = {
                                "timestamp": int(lookback_candles[-1]["timestamp"]),
                                "symbol": symbol,
                                "signal": {
                                    "direction": direction,
                                    "timeframe": "15m",
                                    "confidence": confidence,
                                    "atr_expansion_pct": atr_expansion_pct,
                                },
                                "market": {
                                    "last_price": current_price,
                                    "candles_15m": lookback_candles[-50:],  # Last 50 candles
                                    "trend": metadata.get("trend", "UNKNOWN"),
                                },
                                "capital_profile": {
                                    "equity_usdt": equity,
                                    "risk_per_trade_pct": risk_pct,
                                    "max_position_size_usdt": equity * (risk_pct / 100),
                                },
                                "position_context": {
                                    "has_open_position": False,
                                    "trades_today": len(trades),
                                },
                                "strategy_params": {
                                    "entry_price": current_price,
                                    "sl_price": analysis.get("sl_params", {}).get("price"),
                                    "tp_price": analysis.get("tp_params", {}).get("price"),
                                    "sl_distance_pct": abs((analysis.get("sl_params", {}).get("price", current_price) - current_price) / current_price * 100),
                                }
                            }
                            
                            # Call AI
                            ai_decision = call_ai_module(ai_payload)
                            ai_decision_str = (ai_decision.get("decision") or "").upper()
                            
                            logger.info(
                                f"[AI] {direction} @ {current_price:.2f} | Decision: {ai_decision_str} | "
                                f"Reason: {ai_decision.get('reason', 'N/A')[:60]}"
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
                                if direction == "LONG":
                                    analysis["sl_params"]["price"] = current_price * (1 - ai_sl / 100)
                                else:
                                    analysis["sl_params"]["price"] = current_price * (1 + ai_sl / 100)
                                logger.info(f"[AI] Using AI SL: {ai_sl:.2f}%")
                            
                            if ai_tp and ai_tp > 0:
                                if direction == "LONG":
                                    analysis["tp_params"]["price"] = current_price * (1 + ai_tp / 100)
                                else:
                                    analysis["tp_params"]["price"] = current_price * (1 - ai_tp / 100)
                                logger.info(f"[AI] Using AI TP: {ai_tp:.2f}%")
                            
                            ai_stats["trades_with_ai"] += 1
                            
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
                            ai_stats["trades_without_ai"] += 1
                    else:
                        ai_stats["trades_without_ai"] += 1
                    
                    # === EXECUTE TRADE ===
                    sl_params = analysis.get("sl_params", {})
                    tp_params = analysis.get("tp_params", {})
                    
                    active_trade = Trade(
                        entry_time=current_time,
                        entry_price=current_price,
                        direction=direction,
                        sl_price=sl_params.get("price", current_price * 0.98 if direction == "LONG" else current_price * 1.02),
                        tp_price=tp_params.get("price"),
                        pattern=metadata.get("pattern", ""),
                        trend=metadata.get("trend", ""),
                        ai_decision=ai_decision_str,
                        confidence=confidence,
                        atr_expansion=atr_expansion_pct
                    )
                    
                    trend_distribution[active_trade.trend] = trend_distribution.get(active_trade.trend, 0) + 1
                    
                    logger.info(
                        f"[ENTRY] {direction} @ {current_price:.2f} | SL: {active_trade.sl_price:.2f} | "
                        f"Confidence: {confidence:.2f} | AI: {ai_decision_str}"
                    )
                    
                    break  # Only one trade at a time
                    
                except Exception as e:
                    logger.warning(f"Strategy analysis error: {e}")
                    continue
    
    # === CALCULATE STATISTICS ===
    if not trades:
        logger.error("No trades executed during backtest")
        return {}
    
    wins = [t for t in trades if t.pnl_pct > 0]
    losses = [t for t in trades if t.pnl_pct < 0]
    timeouts = [t for t in trades if t.exit_reason == "timeout"]
    
    gross_profit = sum(t.pnl_pct for t in wins)
    gross_loss = abs(sum(t.pnl_pct for t in losses))
    
    win_rate = len(wins) / len(trades) * 100 if trades else 0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
    
    avg_win = gross_profit / len(wins) if wins else 0
    avg_loss = gross_loss / len(losses) if losses else 0
    avg_bars_held = sum(t.bars_held for t in trades) / len(trades)
    
    net_pnl = equity - starting_equity
    net_pnl_pct = (net_pnl / starting_equity) * 100
    max_drawdown_pct = (max_drawdown / peak_equity) * 100 if peak_equity > 0 else 0
    
    stats = BacktestStats(
        starting_equity=starting_equity,
        final_equity=equity,
        net_pnl=net_pnl,
        net_pnl_pct=net_pnl_pct,
        total_candles=len(historical_15m),
        signals_generated=ai_stats["signals_generated"],
        total_trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        timeouts=len(timeouts),
        win_rate=win_rate,
        profit_factor=profit_factor,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        avg_win=avg_win,
        avg_loss=avg_loss,
        avg_bars_held=avg_bars_held,
        max_drawdown=max_drawdown,
        max_drawdown_pct=max_drawdown_pct,
        trend_distribution=trend_distribution,
        exit_distribution=exit_distribution,
        ai_stats=ai_stats,
        leverage=leverage
    )
    
    return {
        "stats": stats,
        "trades": trades
    }


def print_backtest_results(results: Dict):
    """Print formatted backtest results."""
    if not results:
        print("No results to display")
        return
    
    stats = results["stats"]
    trades = results["trades"]
    
    print("\n" + "=" * 70)
    print("STRATEGIA KAMELEON + AI - WYNIKI BACKTESTINGU")
    print("=" * 70)
    print(f"Symbol: BTCUSDT")
    print(f"Timeframe: 15m")
    print(f"Strategy: Heikin-Ashi + EMA50 + Breakout + AI Consultation")
    print(f"Leverage: {stats.leverage}x")
    print(f"\nStarting Equity: ${stats.starting_equity:.2f}")
    print(f"Final Equity: ${stats.final_equity:.2f}")
    print(f"Net P&L: ${stats.net_pnl:+.2f} ({stats.net_pnl_pct:+.2f}%)")
    
    print(f"\nTotal Candles: {stats.total_candles} (15m)")
    print(f"Signals Generated: {stats.signals_generated}")
    print(f"Trades Executed: {stats.total_trades}")
    print(f"\nWins: {stats.wins} | Losses: {stats.losses} | Timeouts: {stats.timeouts}")
    print(f"Win Rate: {stats.win_rate:.1f}%")
    print(f"Profit Factor: {stats.profit_factor:.2f}")
    
    print(f"\nGross Profit: {stats.gross_profit:+.2f}%")
    print(f"Gross Loss: {stats.gross_loss:.2f}%")
    print(f"Avg Win: {stats.avg_win:.2f}%")
    print(f"Avg Loss: {stats.avg_loss:.2f}%")
    print(f"Avg Bars Held: {stats.avg_bars_held:.1f} (15m candles)")
    
    print(f"\nMax Drawdown: ${stats.max_drawdown:.2f} ({stats.max_drawdown_pct:.2f}%)")
    
    print(f"\nTrend Distribution:")
    for trend, count in stats.trend_distribution.items():
        print(f"  {trend}: {count}")
    
    print(f"\nExit Reasons:")
    for reason, count in stats.exit_distribution.items():
        print(f"  {reason}: {count} ({count/stats.total_trades*100:.0f}%)")
    
    # AI Statistics
    ai_stats = stats.ai_stats
    print(f"\n{'=' * 70}")
    print("AI CONSULTATION STATISTICS")
    print("=" * 70)
    print(f"Signals Generated: {ai_stats['signals_generated']}")
    print(f"AI Decisions:")
    print(f"  GO: {ai_stats['ai_go']} ({ai_stats['ai_go']/ai_stats['signals_generated']*100:.1f}%)")
    print(f"  DELAY: {ai_stats['ai_delay']} ({ai_stats['ai_delay']/ai_stats['signals_generated']*100:.1f}%)")
    print(f"  NO: {ai_stats['ai_no']} ({ai_stats['ai_no']/ai_stats['signals_generated']*100:.1f}%)")
    print(f"  Errors: {ai_stats['ai_errors']}")
    print(f"\nTrades with AI: {ai_stats['trades_with_ai']}")
    print(f"Trades without AI: {ai_stats['trades_without_ai']}")
    
    # AI filter effectiveness
    if ai_stats['ai_go'] > 0:
        ai_trades = [t for t in trades if t.ai_decision == "GO"]
        ai_wins = [t for t in ai_trades if t.pnl_pct > 0]
        ai_win_rate = len(ai_wins) / len(ai_trades) * 100 if ai_trades else 0
        print(f"\nAI-Approved Trades Win Rate: {ai_win_rate:.1f}%")
    
    print("=" * 70 + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest Kameleon Strategy with AI")
    parser.add_argument("--symbol", type=str, default="BTCUSDT", help="Trading pair")
    parser.add_argument("--days", type=int, default=7, help="Days to backtest")
    parser.add_argument("--risk", type=float, default=1.0, help="Risk per trade (percent)")
    parser.add_argument("--max-bars", type=int, default=1000, help="Max bars to hold")
    parser.add_argument("--mode", type=str, default="adaptive", choices=["current", "adaptive"],
                        help="Trailing stop mode")
    parser.add_argument("--width", type=str, default="MEDIUM", choices=["NARROW", "MEDIUM", "WIDE"],
                        help="Adaptive trailing width")
    parser.add_argument("--leverage", type=float, default=5.0, help="Leverage multiplier")
    parser.add_argument("--no-ai", action="store_true", help="Disable AI consultation")
    parser.add_argument("--confidence", type=float, default=0.75, help="Min confidence threshold")
    parser.add_argument("--no-atr-filter", action="store_true", help="Disable ATR expansion filter")
    
    args = parser.parse_args()
    
    results = run_backtest_kameleon_ai(
        symbol=args.symbol,
        days=args.days,
        risk_pct=args.risk,
        max_bars_hold=args.max_bars,
        trailing_mode=args.mode,
        adaptive_width=args.width if args.mode == "adaptive" else None,
        leverage=args.leverage,
        use_ai=not args.no_ai,
        min_confidence=args.confidence,
        atr_filter=not args.no_atr_filter
    )
    
    if results:
        print_backtest_results(results)
