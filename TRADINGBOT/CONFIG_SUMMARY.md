# Konfiguracja par (stan bieżący)

Źródło prawdy: `multi_symbol_manager.py` (słownik `TRADING_SYMBOLS`). Każda para ma własny zestaw parametrów.

| Para (CCXT)           | Symbol Bybit | Strategia                 | TF   | Dźwignia | Trailing % | Entry body % | TP % | Max hold | Udział kapitału |
|-----------------------|--------------|---------------------------|------|---------:|-----------:|-------------:|-----:|---------:|----------------:|
| SOL/USDT:USDT         | SOLUSDT      | kameleon                  | 1h   |     10x  |       0.5% |       10%    |  –   |   –      | 25%             |
| 1000BONK/USDT:USDT    | 1000BONKUSDT | kameleon                  | 1h   |      8x  |       0.5% |       10%*   |  –   |   –      | 25%             |
| BOBBOB/USDT:USDT      | BOBBOBUSDT   | kameleon                  | 15m  |      5x  |       0.5% |       10%    |  –   |   –      | 25%             |
| XRP/USDT:USDT         | XRPUSDT      | kameleon_xrp_scalping     | 5m   |     20x  |       0.3% |        –     |  2%  | 60 min   | 25%             |

*Entry body % dla BONK nie jest jawnie ustawione, strategia używa domyślnej wartości 10%.

Notatki:
- Każda para ma własne parametry, można je zmieniać niezależnie w `TRADING_SYMBOLS`.
- `use_bybit_trailing_stop` jest włączone dla wszystkich powyższych par.
- Rezerwa kapitału: `RESERVED_CAPITAL_PCT = 10` (bufor bezpieczeństwa poza alokacjami powyżej).
