import sys
from pathlib import Path

import pytest

# Ensure we can import from TRADINGBOT/
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from strategies.kameleon import KameleonStrategy


def _make_ha_candle(*, color: str, body_pct: float, total_size: float = 100.0, is_doji: bool = False):
    """Build a synthetic Heikin-Ashi-like candle dict with a controlled body%.

    body_pct is expressed in percent of total_size (0-100).
    """
    body_size = (float(body_pct) / 100.0) * float(total_size)
    open_ = 100.0

    if is_doji:
        close = open_ + min(body_size, float(total_size) * 0.001)
        is_green = False
        is_red = False
    else:
        if color.lower() == "green":
            close = open_ + body_size
            is_green = True
            is_red = False
        elif color.lower() == "red":
            close = open_ - body_size
            is_green = False
            is_red = True
        else:
            raise ValueError("color must be 'green' or 'red'")

    body_high = max(open_, close)
    body_low = min(open_, close)

    wick_extra = max(0.0, (float(total_size) - abs(close - open_)) / 2.0)
    wick_high = body_high + wick_extra
    wick_low = body_low - wick_extra

    return {
        "timestamp": 0,
        "open": float(open_),
        "close": float(close),
        "high": float(wick_high),
        "low": float(wick_low),
        "volume": 0.0,
        "is_green": bool(is_green),
        "is_red": bool(is_red),
        "is_doji": bool(is_doji),
        "body_high": float(body_high),
        "body_low": float(body_low),
        "wick_high": float(wick_high),
        "wick_low": float(wick_low),
        "body_size": float(abs(close - open_)),
        "total_size": float(max(wick_high - wick_low, 0.0001)),
    }


def _make_strategy_strict(*, first_pct: float = 12.0, second_pct: float = 18.0) -> KameleonStrategy:
    s = KameleonStrategy(
        timeframe="5m",
        trailing_stop_pct=0.5,
        risk_pct=1.0,
        min_confidence=0.0,
        atr_filter=False,
        entry_threshold=0.3,
        max_sl_pct=3.0,
        min_sl_pct=1.0,
        take_profit_pct=None,
        atr_multiplier=1.5,
        strict_correction_entry=True,
        strict_first_body_pct=float(first_pct),
        strict_second_body_pct_after_doji=float(second_pct),
        strict_confirm_real_candles=False,
    )
    s.strict_correction_entry = True
    s.strict_first_body_pct = float(first_pct)
    s.strict_second_body_pct_after_doji = float(second_pct)
    s.strict_confirm_real_candles = False
    return s


@pytest.mark.parametrize(
    "body_pct, expected",
    [
        (13.0, True),
        (12.0, True),
        (11.99, False),
    ],
)
def test_strict_long_first_flip_threshold(body_pct, expected):
    s = _make_strategy_strict(first_pct=12.0, second_pct=18.0)

    before_prev = _make_ha_candle(color="red", body_pct=25.0)
    prev = _make_ha_candle(color="red", body_pct=25.0)
    signal = _make_ha_candle(color="green", body_pct=float(body_pct))

    ha = [before_prev, prev, signal]
    ema50 = [1.0, 1.0, 1.0]

    res = s._detect_signal_candle(ha, ema50, "LONG", raw_candles=None)
    assert bool(res.get("found")) is expected


@pytest.mark.parametrize(
    "body_pct, expected",
    [
        (19.0, True),
        (18.0, True),
        (17.99, False),
    ],
)
def test_strict_long_second_after_doji_threshold(body_pct, expected):
    s = _make_strategy_strict(first_pct=12.0, second_pct=18.0)

    before_prev = _make_ha_candle(color="red", body_pct=25.0)
    prev = _make_ha_candle(color="green", body_pct=1.0, is_doji=True)
    signal = _make_ha_candle(color="green", body_pct=float(body_pct))

    ha = [before_prev, prev, signal]
    ema50 = [1.0, 1.0, 1.0]

    res = s._detect_signal_candle(ha, ema50, "LONG", raw_candles=None)
    assert bool(res.get("found")) is expected


@pytest.mark.parametrize(
    "body_pct, expected",
    [
        (13.0, True),
        (12.0, True),
        (11.99, False),
    ],
)
def test_strict_short_first_flip_threshold(body_pct, expected):
    s = _make_strategy_strict(first_pct=12.0, second_pct=18.0)

    before_prev = _make_ha_candle(color="green", body_pct=25.0)
    prev = _make_ha_candle(color="green", body_pct=25.0)
    signal = _make_ha_candle(color="red", body_pct=float(body_pct))

    ha = [before_prev, prev, signal]
    ema50 = [1.0, 1.0, 1.0]

    res = s._detect_signal_candle(ha, ema50, "SHORT", raw_candles=None)
    assert bool(res.get("found")) is expected


@pytest.mark.parametrize(
    "body_pct, expected",
    [
        (19.0, True),
        (18.0, True),
        (17.99, False),
    ],
)
def test_strict_short_second_after_doji_threshold(body_pct, expected):
    s = _make_strategy_strict(first_pct=12.0, second_pct=18.0)

    before_prev = _make_ha_candle(color="green", body_pct=25.0)
    prev = _make_ha_candle(color="red", body_pct=1.0, is_doji=True)
    signal = _make_ha_candle(color="red", body_pct=float(body_pct))

    ha = [before_prev, prev, signal]
    ema50 = [1.0, 1.0, 1.0]

    res = s._detect_signal_candle(ha, ema50, "SHORT", raw_candles=None)
    assert bool(res.get("found")) is expected


def test_strict_rejects_doji_as_signal():
    s = _make_strategy_strict(first_pct=12.0, second_pct=18.0)

    before_prev = _make_ha_candle(color="red", body_pct=25.0)
    prev = _make_ha_candle(color="red", body_pct=25.0)
    signal = _make_ha_candle(color="green", body_pct=50.0, is_doji=True)

    ha = [before_prev, prev, signal]
    ema50 = [1.0, 1.0, 1.0]

    res = s._detect_signal_candle(ha, ema50, "LONG", raw_candles=None)
    assert bool(res.get("found")) is False
