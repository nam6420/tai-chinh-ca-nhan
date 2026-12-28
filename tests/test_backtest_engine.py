"""Unit tests cho bộ máy backtest v2.4 (src/backtest_engine.py)."""

from __future__ import annotations

import math
import unittest
from datetime import date, timedelta

from src.backtest_engine import (
    compute_wilder_atr,
    compute_wilder_rsi,
    prepare_symbol_bars,
    run_strategy_backtest,
)


def _make_dates(start: str, n: int) -> list[str]:
    d = date.fromisoformat(start)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _synth_row(
    d: str,
    o: float,
    h: float,
    l: float,
    c: float,
    *,
    adj: float = 1.0,
    val: float = 80_000_000_000.0,
    ceil: float | None = None,
    flr: float | None = None,
) -> dict:
    return {
        "d": d,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "ao": o * adj,
        "ah": h * adj,
        "al": l * adj,
        "ac": c * adj,
        "ceil": ceil if ceil is not None else round(c * 1.07, 2),
        "flr": flr if flr is not None else round(c * 0.93, 2),
        "val": val,
    }


def _make_breakout_series(dates: list[str], *, open_ceiling_day71: bool = False) -> list[dict]:
    """Tạo chuỗi giá có dao động tự nhiên (RSI14 ~ 55-68) và breakout hợp lệ tại phiên 70."""
    rows = []
    for i, d in enumerate(dates):
        if i < 70:
            # Xu hướng tăng nhẹ kèm dao động để RSI14 ở mức 50-65
            trend = 30.0 + i * 0.08 + math.sin(i * 1.3) * 0.6
            rows.append(_synth_row(d, trend - 0.1, trend + 0.4, trend - 0.4, trend, adj=1.0 / 1.2))
        elif i == 70:
            # Vượt đỉnh 20 phiên (< +8% trên MA20), volume >= 1.5x, không đóng cửa trần
            prev_max = max(r["c"] for r in rows[50:70])
            c = round(prev_max + 0.6, 2)
            rows.append(
                _synth_row(
                    d, c - 0.5, c + 0.2, c - 0.6, c,
                    adj=1.0 / 1.2, val=180_000_000_000.0, ceil=c + 2.0, flr=c - 2.0
                )
            )
        elif i == 71:
            c = rows[70]["c"] + 0.1
            ceil = c if open_ceiling_day71 else c + 2.5
            rows.append(
                _synth_row(
                    d, c, c + 0.2, c - 0.2, c,
                    adj=1.0 / 1.2, ceil=ceil, flr=c - 2.5
                )
            )
        elif i < 74:
            c = rows[70]["c"] + 0.1
            rows.append(_synth_row(d, c, c + 0.2, c - 0.2, c, adj=1.0 / 1.2))
        else:
            # Ngày 74: GDKHQ cổ tức cổ phiếu 20% (giá thô chia 1.2, adj_factor = 1.0)
            base = (rows[70]["c"] + 0.1) / 1.2
            if i >= 92:
                # Tăng +15% kích hoạt chốt lời sau khi cổ tức cổ phiếu 20% đã về (sau 15 phiên)
                base = base * 1.15
            elif i >= 75:
                # Tăng nhẹ +1% để không kích hoạt time-stop 15 phiên
                base = base * 1.01
            rows.append(_synth_row(d, base, base + 0.2, base - 0.2, base, adj=1.0))
    return rows


class TestBacktestEngine(unittest.TestCase):
    def test_rsi_and_atr_basic(self) -> None:
        closes = [100.0 + i for i in range(30)]
        highs = [c + 2.0 for c in closes]
        lows = [c - 2.0 for c in closes]
        rsi = compute_wilder_rsi(closes, 14)
        atr = compute_wilder_atr(highs, lows, closes, 14)
        self.assertIsNone(rsi[13])
        self.assertAlmostEqual(rsi[14], 100.0, places=4)
        self.assertAlmostEqual(atr[14], 4.0, places=4)

    def test_stock_div_preserves_nav_and_allows_odd_lot_sell(self) -> None:
        dates = _make_dates("2021-09-01", 110)
        d2i = {d: i for i, d in enumerate(dates)}

        vn_rows = [_synth_row(d, 1400 + i * 1.5, 1405 + i * 1.5, 1395 + i * 1.5, 1402 + i * 1.5, val=1e12) for i, d in enumerate(dates)]
        e1v_rows = [_synth_row(d, 20 + i * 0.04, 20.5 + i * 0.04, 19.8 + i * 0.04, 20.1 + i * 0.04, val=1e11) for i, d in enumerate(dates)]
        aaa_rows = _make_breakout_series(dates, open_ceiling_day71=False)

        res = run_strategy_backtest(
            strategy_name="v1.0-breakout",
            calendar_dates=dates,
            vnindex_bars=prepare_symbol_bars(vn_rows, d2i, multiplier=1.0),
            e1v_bars=prepare_symbol_bars(e1v_rows, d2i, multiplier=1000.0),
            stock_bars={"AAA": prepare_symbol_bars(aaa_rows, d2i, multiplier=1000.0)},
            sector_map={"AAA": "Công nghệ thông tin"},
            backtest_start=dates[65],
        )

        buy_fills = [f for f in res["fills"] if f["side"] == "BUY"]
        self.assertEqual(len(buy_fills), 1)
        self.assertEqual(buy_fills[0]["qty"] % 100, 0)

        stock_div_pending = [e for e in res["position_events"] if e["event_type"] == "STOCK_DIV_PENDING"]
        stock_div_settled = [e for e in res["position_events"] if e["event_type"] == "STOCK_DIV_SETTLED"]
        self.assertEqual(len(stock_div_pending), 1)
        self.assertEqual(len(stock_div_settled), 1)

        # Kiểm tra NAV không sụt ảo tại ngày GDKHQ
        ex_date = stock_div_pending[0]["ex_date"]
        nav_by_date = {r["trade_date"]: r for r in res["daily_nav"]}
        ex_idx = dates.index(ex_date)
        nav_before = nav_by_date[dates[ex_idx - 1]]["total_nav_vnd"]
        nav_on_ex = nav_by_date[ex_date]["total_nav_vnd"]
        self.assertLess(abs(nav_on_ex - nav_before) / nav_before, 0.002)

        # Sau khi cổ tức CP 20% về -> số lượng bán tăng đúng 20% (cho phép bán lô lẻ!)
        sell_fills = [f for f in res["fills"] if f["side"] == "SELL"]
        self.assertEqual(len(sell_fills), 1)
        self.assertEqual(sell_fills[0]["qty"], int(buy_fills[0]["qty"] * 1.2))

    def test_ceiling_open_cancels_buy_order(self) -> None:
        dates = _make_dates("2021-09-01", 110)
        d2i = {d: i for i, d in enumerate(dates)}

        vn_rows = [_synth_row(d, 1400 + i * 1.5, 1405 + i * 1.5, 1395 + i * 1.5, 1402 + i * 1.5, val=1e12) for i, d in enumerate(dates)]
        e1v_rows = [_synth_row(d, 20 + i * 0.04, 20.5 + i * 0.04, 19.8 + i * 0.04, 20.1 + i * 0.04, val=1e11) for i, d in enumerate(dates)]
        aaa_rows = _make_breakout_series(dates, open_ceiling_day71=True)

        res = run_strategy_backtest(
            strategy_name="v1.0-breakout",
            calendar_dates=dates,
            vnindex_bars=prepare_symbol_bars(vn_rows, d2i, multiplier=1.0),
            e1v_bars=prepare_symbol_bars(e1v_rows, d2i, multiplier=1000.0),
            stock_bars={"AAA": prepare_symbol_bars(aaa_rows, d2i, multiplier=1000.0)},
            sector_map={"AAA": "Công nghệ thông tin"},
            backtest_start=dates[65],
        )
        cancelled = [e for e in res["order_events"] if e["event_type"] == "CANCELLED_CEILING"]
        self.assertGreaterEqual(len(cancelled), 1)


if __name__ == "__main__":
    unittest.main()
