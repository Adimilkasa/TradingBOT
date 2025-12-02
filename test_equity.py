from account_info import fetch_total_equity_usdt

if __name__ == "__main__":
    equity = fetch_total_equity_usdt()
    print("Equity USDT:", equity)