import time
from account_info import create_bybit_client

symbol = "1000BONKUSDT"
leverage = 5
margin_usdt = 5
sl_pct = 0.35  # 35%

exchange = create_bybit_client()

# 1) set leverage
print({"step": "set_leverage", "symbol": symbol, "leverage": leverage})
try:
    exchange.set_leverage(leverage, symbol)
except Exception as e:
    print({"step": "set_leverage", "status": "warning", "error": str(e)})

# 2) fetch price
ticker = exchange.fetch_ticker(symbol)
price = float(ticker.get("last") or ticker.get("close"))
print({"step": "price", "price": price})

# 3) qty calc
notional = margin_usdt * leverage
qty = notional / price
qty = round(qty, 0)
if qty <= 0:
    qty = 1
print({"step": "qty", "notional": notional, "qty": qty})

sl_price = price * (1 + sl_pct)
print({"step": "sl", "sl_price": sl_price})

# 4) open short market with stopLoss
order = exchange.create_order(symbol=symbol, type="market", side="sell", amount=qty, params={"stopLoss": sl_price})
print({"step": "opened", "order_id": order.get("id"), "avg": order.get("average"), "fee": order.get("fee")})

# 5) wait
print({"step": "waiting", "seconds": 30})
time.sleep(30)

# 6) close with market buy
close_order = exchange.create_order(symbol=symbol, type="market", side="buy", amount=qty)
print({"step": "closed", "order_id": close_order.get("id"), "avg": close_order.get("average"), "fee": close_order.get("fee")})
