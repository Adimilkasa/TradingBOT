Running tests

Prerequisites:
- Python 3.10+ (same used by your project virtualenv)
- Install dev dependencies in your project's venv (e.g. `pip install -r requirements-dev.txt`) or at least install `pytest`.

Activate your project's virtualenv (PowerShell example):

- `cd "c:\Users\mm\Downloads\TRADINGBOT_WITH_BACKTEST (1)\\TRADINGBOT"`
- `venv\Scripts\Activate.ps1`  # if you use a venv named `venv`

Run tests with pytest:

- `pytest -q tests/test_cache_ttl_pytest.py`

Notes:
- The tests modify the `utils.candles.DATA_CACHE` path to a temporary directory using pytest's `tmp_path`, so they will not overwrite your real cache files.
- If your project has additional dependencies (e.g., `ccxt`) ensure they are installed in the venv when running the full test suite.
