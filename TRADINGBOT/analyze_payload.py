from tactical_executor import build_tactical_payload
import json

payload = build_tactical_payload('BTC/USDT', 'SHORT', '15m')

if payload:
    json_str = json.dumps(payload, indent=2)
    
    # Rough token estimate: ~4 chars = 1 token
    chars = len(json_str)
    tokens_estimate = chars // 4
    
    print('\n=== PAYLOAD SIZE ANALYSIS ===')
    print(f'Characters: {chars:,}')
    print(f'Estimated tokens: {tokens_estimate:,}')
    print(f'\n=== CONTENTS ===')
    print(f'Candles 1m: {len(payload["candles"]["1m"])} candles')
    print(f'Candles 5m: {len(payload["candles"]["5m"])} candles')
    print(f'Strategic Brief: {"daily_perspective" in payload["strategic_context"]}')
    print(f'Tactical Brief: {"tactical_perspective" in payload["strategic_context"]}')
    print(f'Equity: {payload["capital_profile"]["total_equity"]:.2f} USDT')
    print(f'\n=== STRATEGIC CONTEXT ===')
    print(f'Daily Bias: {payload["strategic_context"]["daily_perspective"]["bias"]} ({payload["strategic_context"]["daily_perspective"]["confidence"]})')
    print(f'Tactical Bias: {payload["strategic_context"]["tactical_perspective"]["bias"]} ({payload["strategic_context"]["tactical_perspective"]["confidence"]})')
    print(f'Entry Setup: {payload["strategic_context"]["tactical_perspective"]["entry_setup"]["type"]} {payload["strategic_context"]["tactical_perspective"]["entry_setup"]["direction"]}')
    print(f'Trigger Zone: {payload["strategic_context"]["tactical_perspective"]["entry_setup"]["trigger_zone"]}')
