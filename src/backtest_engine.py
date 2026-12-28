"""Bộ máy Backtest 5 năm (2022–2026) cho Ví 2 theo đúng Mục 5 Kế hoạch v2.4.

Hỗ trợ 2 phiên bản chiến lược:
  - `v1.0-breakout`
  - `v1.0-pullback`

Đặc tính bảo đảm không nhìn trước tương lai (zero look-ahead bias):
  - Mọi chỉ báo (MA10/20/50, ADTV20, RSI14, ATR14, high_20d_prev, ret_20d/60d)
    tính thuần túy tới hết ngày tín hiệu `t`.
  - Lệnh đặt cuối ngày `t`, khớp mở cửa `t+1` với trượt giá 0,20%/chiều,
    phí 0,15%/chiều, thuế bán 0,10%; chặn mở cửa trần (BUY) và mở cửa sàn (SELL).
  - Chu kỳ thanh toán T+2,5: cổ phiếu mua ngày `t_exec` phát lệnh bán sớm nhất
    cuối ngày `t_exec + 2` (khớp mở cửa `t_exec + 3`); tiền bán về trước mở cửa `t_exec + 3`.
  - Đóng băng `stop_dist_pct` từ `signal_date` vào `fills`; cắt lỗ theo
    `adj_ret(t) = ad_close(t) / (exec_price_raw * adj_factor(exec_date)) - 1`.
  - Cho phép bán lô lẻ sau cổ tức cổ phiếu (`position_events`).
  - Ngắt mạch 3 mốc đỉnh độc lập (`all_time_peak_nav`, `cb_anchor_peak_nav`, `half_size_peak_nav`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

FEE_RATE = 0.0015
SELL_TAX_RATE = 0.0010
SLIPPAGE_RATE = 0.0020
DIV_TAX_RATE = 0.05  # Thuế TNCN cổ tức tiền mặt 5%
INITIAL_CASH_VND = 50_000_000.0
ADTV20_MIN_VND = 50_000_000_000.0
STOP_MIN_PCT = 0.04
STOP_MAX_PCT = 0.07
RISK_PER_TRADE_PCT = 0.012
MAX_WEIGHT_PER_POS = 0.25
MAX_POS_PER_SECTOR = 2
ENTITLEMENT_SETTLE_SESSIONS = 15


def _round2(x: float) -> float:
    return round(float(x), 2)


def compute_wilder_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        diff = closes[i] - closes[i - 1]
        g = diff if diff > 0 else 0.0
        l = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def compute_wilder_atr(
    highs: list[float], lows: list[float], closes: list[float], period: int = 14
) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    trs = [highs[0] - lows[0]]
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    atr = sum(trs[1 : period + 1]) / period
    out[period] = atr
    for i in range(period + 1, n):
        atr = (atr * (period - 1) + trs[i]) / period
        out[i] = atr
    return out


def compute_sma(values: list[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if n < window:
        return out
    s = sum(values[:window])
    out[window - 1] = s / window
    for i in range(window, n):
        s += values[i] - values[i - window]
        out[i] = s / window
    return out


@dataclass
class Bar:
    date: str
    cal_idx: int
    open_raw: float
    high_raw: float
    low_raw: float
    close_raw: float
    ceiling_raw: float
    floor_raw: float
    ad_open: float
    ad_high: float
    ad_low: float
    ad_close: float
    adj_factor: float
    nm_value: float
    # Chỉ báo tính tới hết phiên `date`
    ma10: float | None = None
    ma20: float | None = None
    ma50: float | None = None
    ma50_prev10: float | None = None
    adtv20: float | None = None
    avg_nm_val20_prev: float | None = None
    high_20d_prev: float | None = None
    low_3d: float | None = None
    rsi14: float | None = None
    atr14: float | None = None
    ret_20d: float | None = None
    ret_60d: float | None = None
    prev_adj_factor: float | None = None
    prev_close_raw: float | None = None


def prepare_symbol_bars(
    rows: list[dict[str, Any]],
    date_to_cal_idx: dict[str, int],
    *,
    multiplier: float = 1000.0,
) -> dict[int, Bar]:
    """Chuyển dữ liệu giá ngày thành map `cal_idx -> Bar` kèm đầy đủ chỉ báo không look-ahead."""
    valid_rows = [
        r for r in rows
        if r.get("d") in date_to_cal_idx
        and r.get("c") is not None
        and float(r["c"]) > 0
        and r.get("o") is not None
        and float(r["o"]) > 0
    ]
    valid_rows.sort(key=lambda r: r["d"])
    n = len(valid_rows)
    if n == 0:
        return {}

    ad_opens: list[float] = []
    ad_highs: list[float] = []
    ad_lows: list[float] = []
    ad_closes: list[float] = []
    nm_vals: list[float] = []
    bars_list: list[Bar] = []

    for r in valid_rows:
        o_raw = float(r["o"]) * multiplier
        h_raw = float(r["h"] if r.get("h") is not None else r["c"]) * multiplier
        l_raw = float(r["l"] if r.get("l") is not None else r["c"]) * multiplier
        c_raw = float(r["c"]) * multiplier
        ceil_raw = float(r["ceil"]) * multiplier if r.get("ceil") is not None else 0.0
        flr_raw = float(r["flr"]) * multiplier if r.get("flr") is not None else 0.0

        ac_v = float(r["ac"]) * multiplier if r.get("ac") is not None else c_raw
        adj_f = ac_v / c_raw if c_raw > 0 else 1.0
        if adj_f <= 0:
            adj_f = 1.0
        ao_v = float(r["ao"]) * multiplier if r.get("ao") is not None else o_raw * adj_f
        ah_v = float(r["ah"]) * multiplier if r.get("ah") is not None else h_raw * adj_f
        al_v = float(r["al"]) * multiplier if r.get("al") is not None else l_raw * adj_f

        nm_v = float(r.get("val") or 0.0)
        ad_opens.append(ao_v)
        ad_highs.append(ah_v)
        ad_lows.append(al_v)
        ad_closes.append(ac_v)
        nm_vals.append(nm_v)

        bars_list.append(
            Bar(
                date=r["d"],
                cal_idx=date_to_cal_idx[r["d"]],
                open_raw=o_raw,
                high_raw=h_raw,
                low_raw=l_raw,
                close_raw=c_raw,
                ceiling_raw=ceil_raw,
                floor_raw=flr_raw,
                ad_open=ao_v,
                ad_high=ah_v,
                ad_low=al_v,
                ad_close=ac_v,
                adj_factor=adj_f,
                nm_value=nm_v,
            )
        )

    ma10 = compute_sma(ad_closes, 10)
    ma20 = compute_sma(ad_closes, 20)
    ma50 = compute_sma(ad_closes, 50)
    adtv20 = compute_sma(nm_vals, 20)
    rsi14 = compute_wilder_rsi(ad_closes, 14)
    atr14 = compute_wilder_atr(ad_highs, ad_lows, ad_closes, 14)

    out: dict[int, Bar] = {}
    for k, bar in enumerate(bars_list):
        bar.ma10 = ma10[k]
        bar.ma20 = ma20[k]
        bar.ma50 = ma50[k]
        bar.ma50_prev10 = ma50[k - 10] if k >= 10 else None
        bar.adtv20 = adtv20[k]
        bar.avg_nm_val20_prev = adtv20[k - 1] if k >= 20 else None
        bar.high_20d_prev = max(ad_closes[k - 20 : k]) if k >= 20 else None
        bar.low_3d = min(ad_lows[k - 2 : k + 1]) if k >= 2 else None
        bar.rsi14 = rsi14[k]
        bar.atr14 = atr14[k]
        bar.ret_20d = (ad_closes[k] / ad_closes[k - 20] - 1.0) if k >= 20 and ad_closes[k - 20] > 0 else None
        bar.ret_60d = (ad_closes[k] / ad_closes[k - 60] - 1.0) if k >= 60 and ad_closes[k - 60] > 0 else None
        if k >= 1:
            bar.prev_adj_factor = bars_list[k - 1].adj_factor
            bar.prev_close_raw = bars_list[k - 1].close_raw
        out[bar.cal_idx] = bar

    return out


def compute_vnindex_regimes(vnindex_bars: dict[int, Bar], cal_indices: list[int]) -> dict[int, str]:
    """Xác định Regime thị trường (`BULL` / `NEUTRAL` / `BEAR`) theo VNINDEX MA20 & MA50."""
    regimes: dict[int, str] = {}
    for idx in cal_indices:
        bar = vnindex_bars.get(idx)
        if not bar or bar.ma20 is None or bar.ma50 is None:
            regimes[idx] = "NEUTRAL"
        elif bar.ad_close > bar.ma50 and bar.ma20 > bar.ma50:
            regimes[idx] = "BULL"
        elif bar.ad_close < bar.ma50 and bar.ma20 < bar.ma50:
            regimes[idx] = "BEAR"
        else:
            regimes[idx] = "NEUTRAL"
    return regimes


@dataclass
class PendingOrder:
    order_seq: int
    signal_seq: int | None
    symbol: str
    side: str  # BUY | SELL
    order_date: str
    exec_target_idx: int
    target_qty: int
    est_price_vnd: float
    stop_dist_pct: float | None = None
    target_pct: float | None = None
    reason: str = ""


@dataclass
class OpenPosition:
    symbol: str
    sector_l2: str
    shares: int
    entry_date: str
    entry_idx: int
    exec_price_raw_vnd: float
    entry_ad_price: float
    stop_dist_pct: float
    target_pct: float
    earliest_exit_signal_idx: int
    max_adj_ret: float = 0.0
    total_buy_cost_vnd: float = 0.0  # gross + buy_fee
    buy_fee_vnd: float = 0.0
    buy_slip_vnd: float = 0.0
    cash_div_received_vnd: float = 0.0


@dataclass
class PendingCash:
    amount_vnd: float
    settle_idx: int


@dataclass
class PendingEntitlement:
    symbol: str
    ex_date: str
    settle_idx: int
    event_type: str  # STOCK_DIV | CASH_DIV
    bonus_shares: int = 0
    cash_amount_vnd: float = 0.0
    pos_entry_date: str = ""
    closed_trade_idx: int | None = None


@dataclass
class ClosedTrade:
    symbol: str
    entry_date: str
    exit_date: str
    buy_qty: int
    sell_qty: int
    buy_cost_vnd: float
    sell_net_vnd: float
    cash_div_vnd: float
    total_fee_vnd: float
    total_tax_vnd: float
    total_slip_vnd: float
    gross_pnl_vnd: float
    net_pnl_vnd: float
    exit_reason: str


def run_strategy_backtest(
    *,
    strategy_name: str,
    calendar_dates: list[str],
    vnindex_bars: dict[int, Bar],
    e1v_bars: dict[int, Bar],
    stock_bars: dict[str, dict[int, Bar]],
    sector_map: dict[str, str],
    backtest_start: str = "2022-01-01",
    initial_cash_vnd: float = INITIAL_CASH_VND,
) -> dict[str, Any]:
    """Chạy backtest toàn bộ giai đoạn cho `v1.0-breakout` hoặc `v1.0-pullback`."""
    if strategy_name not in ("v1.0-breakout", "v1.0-pullback"):
        raise ValueError(f"Chiến lược không hợp lệ: {strategy_name}")

    target_pct = 0.12 if strategy_name == "v1.0-breakout" else 0.09
    n_cal = len(calendar_dates)
    cal_indices = list(range(n_cal))
    regimes = compute_vnindex_regimes(vnindex_bars, cal_indices)

    # Tìm ngày cuối cùng giao dịch của từng mã để xử lý mã hủy niêm yết nếu lỡ đang giữ
    last_bar_idx_by_sym = {sym: max(bars.keys()) for sym, bars in stock_bars.items() if bars}

    # Index nhanh: cal_idx -> list[(sym, Bar)]
    bars_by_day: dict[int, list[tuple[str, Bar]]] = {i: [] for i in cal_indices}
    for sym, bmap in stock_bars.items():
        for cidx, bar in bmap.items():
            bars_by_day[cidx].append((sym, bar))

    bt_indices = [i for i, d in enumerate(calendar_dates) if d >= backtest_start]
    if not bt_indices:
        raise RuntimeError(f"Không có phiên nào từ {backtest_start}")

    cash_available = float(initial_cash_vnd)
    pending_cash_list: list[PendingCash] = []
    pending_entitlements: list[PendingEntitlement] = []
    positions: dict[str, OpenPosition] = {}
    pending_orders: list[PendingOrder] = []

    # 3 mốc đỉnh Ngắt mạch độc lập
    cb_state = "FULL_SIZE"
    all_time_peak_nav = float(initial_cash_vnd)
    cb_anchor_peak_nav = float(initial_cash_vnd)
    half_size_peak_nav: float | None = None
    half_size_start_nav: float | None = None
    half_size_sessions = 0
    half_size_min_dd = 0.0
    pause_until_idx = -1

    # Benchmarks E1VFVN30
    e1v_100_nav = 1.0
    e1v_matched_nav = 1.0
    prev_e1v_ad_close: float | None = None
    prev_equity_weight = 0.0
    prev_total_nav = float(initial_cash_vnd)

    # Nhật ký xuất lên Supabase
    signal_records: list[dict[str, Any]] = []
    order_records: list[dict[str, Any]] = []
    order_event_records: list[dict[str, Any]] = []
    fill_records: list[dict[str, Any]] = []
    position_event_records: list[dict[str, Any]] = []
    daily_nav_records: list[dict[str, Any]] = []
    closed_trades: list[ClosedTrade] = []

    signal_seq = 0
    order_seq = 0
    last_known_close: dict[str, float] = {}
    delisted_forced_exits = 0

    for idx in bt_indices:
        today = calendar_dates[idx]
        regime = regimes[idx]

        # Cập nhật giá biết gần nhất cho các mã có giao dịch hôm nay
        for sym, bar in bars_by_day[idx]:
            last_known_close[sym] = bar.close_raw

        # ==============================================================
        # BƯỚC -1: Thanh toán, khớp lệnh mở cửa, sự kiện quyền, NAV & CB
        # ==============================================================

        # -1a) Thanh toán tiền bán về trước mở cửa
        still_pending_cash: list[PendingCash] = []
        for pc in pending_cash_list:
            if pc.settle_idx <= idx:
                cash_available += pc.amount_vnd
            else:
                still_pending_cash.append(pc)
        pending_cash_list = still_pending_cash

        # -1b) Thanh toán quyền cổ tức tiền/cổ phiếu đến hạn
        still_pending_ent: list[PendingEntitlement] = []
        settled_orphan_bonus: list[tuple[str, int, int | None]] = []
        for ent in pending_entitlements:
            if ent.settle_idx <= idx:
                if ent.event_type == "CASH_DIV":
                    cash_available += ent.cash_amount_vnd
                    if ent.symbol in positions and positions[ent.symbol].entry_date == ent.pos_entry_date:
                        positions[ent.symbol].cash_div_received_vnd += ent.cash_amount_vnd
                    elif ent.closed_trade_idx is not None and 0 <= ent.closed_trade_idx < len(closed_trades):
                        ct = closed_trades[ent.closed_trade_idx]
                        ct.cash_div_vnd += ent.cash_amount_vnd
                        ct.gross_pnl_vnd += ent.cash_amount_vnd
                        ct.net_pnl_vnd += ent.cash_amount_vnd
                    position_event_records.append(
                        {
                            "symbol": ent.symbol,
                            "ex_date": ent.ex_date,
                            "settle_date": today,
                            "event_type": "CASH_DIV_SETTLED",
                            "delta_shares": 0,
                            "entitlement_val_vnd": _round2(ent.cash_amount_vnd),
                        }
                    )
                else:
                    if ent.symbol in positions and positions[ent.symbol].entry_date == ent.pos_entry_date:
                        positions[ent.symbol].shares += ent.bonus_shares
                    elif ent.bonus_shares > 0:
                        settled_orphan_bonus.append((ent.symbol, ent.bonus_shares, ent.closed_trade_idx))
                    position_event_records.append(
                        {
                            "symbol": ent.symbol,
                            "ex_date": ent.ex_date,
                            "settle_date": today,
                            "event_type": "STOCK_DIV_SETTLED",
                            "delta_shares": ent.bonus_shares,
                            "entitlement_val_vnd": 0.0,
                        }
                    )
            else:
                still_pending_ent.append(ent)
        pending_entitlements = still_pending_ent

        # Nếu cổ phiếu thưởng về sau khi vị thế gốc đã bán -> thanh lý ngay lô lẻ mở cửa
        # và cộng tiền thu về vào đúng ClosedTrade gốc để Profit Factor phản ánh đúng kinh tế
        for sym, b_shares, ct_idx in settled_orphan_bonus:
            bar = stock_bars.get(sym, {}).get(idx)
            raw_px = bar.open_raw if bar else last_known_close.get(sym, 0.0)
            px = raw_px * (1.0 - SLIPPAGE_RATE)
            if px > 0 and b_shares > 0:
                gross = b_shares * px
                fee = gross * FEE_RATE
                tax = gross * SELL_TAX_RATE
                slip = b_shares * raw_px * SLIPPAGE_RATE
                net_c = gross - fee - tax
                settle_i = min(idx + 3, n_cal - 1)
                pending_cash_list.append(PendingCash(amount_vnd=net_c, settle_idx=settle_i))
                if ct_idx is not None and 0 <= ct_idx < len(closed_trades):
                    ct = closed_trades[ct_idx]
                    ct.sell_qty += b_shares
                    ct.sell_net_vnd += net_c
                    ct.total_fee_vnd += fee
                    ct.total_tax_vnd += tax
                    ct.total_slip_vnd += slip
                    ct.gross_pnl_vnd += gross
                    ct.net_pnl_vnd += net_c

        # -1c) QUAN TRỌNG: Chốt quyền GDKHQ (ex_date == today) TRƯỚC khi khớp lệnh SELL mở cửa!
        # Người nắm giữ cuối phiên t-1 vẫn được hưởng quyền ngay cả khi bán ở mở cửa ngày GDKHQ.
        for sym, pos in positions.items():
            if pos.entry_idx >= idx:
                continue
            bar = stock_bars.get(sym, {}).get(idx)
            if not bar or bar.prev_adj_factor is None or bar.prev_adj_factor <= 0:
                continue
            ratio = bar.adj_factor / bar.prev_adj_factor
            if ratio <= 1.0005:
                continue

            settle_i = min(idx + ENTITLEMENT_SETTLE_SESSIONS, n_cal - 1)
            if ratio >= 1.08:
                bonus_exact = pos.shares * (ratio - 1.0)
                bonus_int = int(math.floor(bonus_exact + 1e-9))
                ent_val = bonus_int * bar.close_raw
                pending_entitlements.append(
                    PendingEntitlement(
                        symbol=sym,
                        ex_date=today,
                        settle_idx=settle_i,
                        event_type="STOCK_DIV",
                        bonus_shares=bonus_int,
                        pos_entry_date=pos.entry_date,
                    )
                )
                position_event_records.append(
                    {
                        "symbol": sym,
                        "ex_date": today,
                        "settle_date": calendar_dates[settle_i],
                        "event_type": "STOCK_DIV_PENDING",
                        "delta_shares": 0,
                        "entitlement_val_vnd": _round2(ent_val),
                    }
                )
            else:
                prev_c = bar.prev_close_raw or bar.close_raw
                gross_div = pos.shares * prev_c * (1.0 - 1.0 / ratio)
                net_div = gross_div * (1.0 - DIV_TAX_RATE)
                pending_entitlements.append(
                    PendingEntitlement(
                        symbol=sym,
                        ex_date=today,
                        settle_idx=settle_i,
                        event_type="CASH_DIV",
                        cash_amount_vnd=net_div,
                        pos_entry_date=pos.entry_date,
                    )
                )
                position_event_records.append(
                    {
                        "symbol": sym,
                        "ex_date": today,
                        "settle_date": calendar_dates[settle_i],
                        "event_type": "CASH_DIV_PENDING",
                        "delta_shares": 0,
                        "entitlement_val_vnd": _round2(net_div),
                    }
                )

        # -1d) Khớp lệnh mở cửa: SELL trước, BUY sau
        next_day_orders: list[PendingOrder] = []
        sell_orders = [o for o in pending_orders if o.side == "SELL" and o.exec_target_idx <= idx]
        buy_orders = [o for o in pending_orders if o.side == "BUY" and o.exec_target_idx <= idx]
        future_orders = [o for o in pending_orders if o.exec_target_idx > idx]
        next_day_orders.extend(future_orders)

        for ord_obj in sell_orders:
            pos = positions.get(ord_obj.symbol)
            if pos is None or pos.shares <= 0:
                continue
            bar = stock_bars.get(ord_obj.symbol, {}).get(idx)
            if bar is None:
                # Nếu mã đã rời sàn HOSE vĩnh viễn -> buộc tất toán tại giá biết gần nhất
                if idx > last_bar_idx_by_sym.get(ord_obj.symbol, -1):
                    px = last_known_close.get(ord_obj.symbol, pos.exec_price_raw_vnd) * (1.0 - SLIPPAGE_RATE)
                    qty = pos.shares
                    gross = qty * px
                    fee = gross * FEE_RATE
                    tax = gross * SELL_TAX_RATE
                    slip = qty * last_known_close.get(ord_obj.symbol, pos.exec_price_raw_vnd) * SLIPPAGE_RATE
                    net_c = gross - fee - tax
                    settle_i = min(idx + 3, n_cal - 1)
                    pending_cash_list.append(PendingCash(amount_vnd=net_c, settle_idx=settle_i))
                    order_event_records.append(
                        {
                            "order_seq": ord_obj.order_seq,
                            "event_date": today,
                            "event_type": "FILLED",
                            "adjusted_qty": qty,
                            "reason": "Tất toán cuối do rời sàn HOSE",
                        }
                    )
                    fill_records.append(
                        {
                            "order_seq": ord_obj.order_seq,
                            "symbol": ord_obj.symbol,
                            "side": "SELL",
                            "exec_date": today,
                            "exec_price_raw_vnd": _round2(px),
                            "qty": qty,
                            "gross_value_vnd": _round2(gross),
                            "fee_vnd": _round2(fee),
                            "tax_vnd": _round2(tax),
                            "slippage_est_vnd": _round2(slip),
                            "net_cash_impact_vnd": _round2(net_c),
                            "stop_dist_pct": None,
                            "target_pct": None,
                            "earliest_exit_signal_date": None,
                            "cash_settle_date": calendar_dates[settle_i],
                        }
                    )
                    gross_pnl = (gross - (pos.total_buy_cost_vnd - pos.buy_fee_vnd)) + pos.cash_div_received_vnd
                    net_pnl = net_c + pos.cash_div_received_vnd - pos.total_buy_cost_vnd
                    closed_trades.append(
                        ClosedTrade(
                            symbol=ord_obj.symbol,
                            entry_date=pos.entry_date,
                            exit_date=today,
                            buy_qty=qty,
                            sell_qty=qty,
                            buy_cost_vnd=pos.total_buy_cost_vnd,
                            sell_net_vnd=net_c,
                            cash_div_vnd=pos.cash_div_received_vnd,
                            total_fee_vnd=pos.buy_fee_vnd + fee,
                            total_tax_vnd=tax,
                            total_slip_vnd=pos.buy_slip_vnd + slip,
                            gross_pnl_vnd=gross_pnl,
                            net_pnl_vnd=net_pnl,
                            exit_reason=f"{ord_obj.reason}|DELIST_FORCED",
                        )
                    )
                    ct_idx = len(closed_trades) - 1
                    for ent in pending_entitlements:
                        if ent.symbol == ord_obj.symbol and ent.pos_entry_date == pos.entry_date and ent.closed_trade_idx is None:
                            ent.closed_trade_idx = ct_idx
                    delisted_forced_exits += 1
                    del positions[ord_obj.symbol]
                else:
                    order_event_records.append(
                        {
                            "order_seq": ord_obj.order_seq,
                            "event_date": today,
                            "event_type": "PENDING_FLOOR_ROLLOVER",
                            "adjusted_qty": pos.shares,
                            "reason": "Tạm ngừng giao dịch phiên hiện tại, chuyển sang phiên kế tiếp",
                        }
                    )
                    ord_obj.exec_target_idx = idx + 1
                    next_day_orders.append(ord_obj)
                continue

            # Chặn mở cửa giá sàn
            if bar.floor_raw > 0 and bar.open_raw <= bar.floor_raw + 1e-6:
                order_event_records.append(
                    {
                        "order_seq": ord_obj.order_seq,
                        "event_date": today,
                        "event_type": "PENDING_FLOOR_ROLLOVER",
                        "adjusted_qty": pos.shares,
                        "reason": f"Mở cửa sàn ({bar.open_raw:.0f} <= {bar.floor_raw:.0f}), dời sang phiên kế tiếp",
                    }
                )
                ord_obj.exec_target_idx = idx + 1
                next_day_orders.append(ord_obj)
                continue

            # Khớp bán toàn bộ vị thế (kể cả lô lẻ sau cổ tức cổ phiếu!)
            qty = pos.shares
            exec_px = bar.open_raw * (1.0 - SLIPPAGE_RATE)
            gross = qty * exec_px
            fee = gross * FEE_RATE
            tax = gross * SELL_TAX_RATE
            slip = qty * bar.open_raw * SLIPPAGE_RATE
            net_c = gross - fee - tax
            settle_i = min(idx + 3, n_cal - 1)
            pending_cash_list.append(PendingCash(amount_vnd=net_c, settle_idx=settle_i))

            order_event_records.append(
                {
                    "order_seq": ord_obj.order_seq,
                    "event_date": today,
                    "event_type": "FILLED",
                    "adjusted_qty": qty,
                    "reason": ord_obj.reason or "Khớp bán mở cửa",
                }
            )
            fill_records.append(
                {
                    "order_seq": ord_obj.order_seq,
                    "symbol": ord_obj.symbol,
                    "side": "SELL",
                    "exec_date": today,
                    "exec_price_raw_vnd": _round2(exec_px),
                    "qty": qty,
                    "gross_value_vnd": _round2(gross),
                    "fee_vnd": _round2(fee),
                    "tax_vnd": _round2(tax),
                    "slippage_est_vnd": _round2(slip),
                    "net_cash_impact_vnd": _round2(net_c),
                    "stop_dist_pct": None,
                    "target_pct": None,
                    "earliest_exit_signal_date": None,
                    "cash_settle_date": calendar_dates[settle_i],
                }
            )
            gross_pnl = (gross - (pos.total_buy_cost_vnd - pos.buy_fee_vnd)) + pos.cash_div_received_vnd
            net_pnl = net_c + pos.cash_div_received_vnd - pos.total_buy_cost_vnd
            closed_trades.append(
                ClosedTrade(
                    symbol=ord_obj.symbol,
                    entry_date=pos.entry_date,
                    exit_date=today,
                    buy_qty=ord_obj.target_qty,
                    sell_qty=qty,
                    buy_cost_vnd=pos.total_buy_cost_vnd,
                    sell_net_vnd=net_c,
                    cash_div_vnd=pos.cash_div_received_vnd,
                    total_fee_vnd=pos.buy_fee_vnd + fee,
                    total_tax_vnd=tax,
                    total_slip_vnd=pos.buy_slip_vnd + slip,
                    gross_pnl_vnd=gross_pnl,
                    net_pnl_vnd=net_pnl,
                    exit_reason=ord_obj.reason,
                )
            )
            ct_idx = len(closed_trades) - 1
            for ent in pending_entitlements:
                if ent.symbol == ord_obj.symbol and ent.pos_entry_date == pos.entry_date and ent.closed_trade_idx is None:
                    ent.closed_trade_idx = ct_idx
            del positions[ord_obj.symbol]

        for ord_obj in buy_orders:
            bar = stock_bars.get(ord_obj.symbol, {}).get(idx)
            if bar is None:
                order_event_records.append(
                    {
                        "order_seq": ord_obj.order_seq,
                        "event_date": today,
                        "event_type": "EXPIRED",
                        "adjusted_qty": 0,
                        "reason": "Không có dữ liệu giao dịch mở cửa",
                    }
                )
                continue

            if bar.ceiling_raw > 0 and bar.open_raw >= bar.ceiling_raw - 1e-6:
                order_event_records.append(
                    {
                        "order_seq": ord_obj.order_seq,
                        "event_date": today,
                        "event_type": "CANCELLED_CEILING",
                        "adjusted_qty": 0,
                        "reason": f"Mở cửa trần ({bar.open_raw:.0f} >= {bar.ceiling_raw:.0f})",
                    }
                )
                continue

            exec_px = bar.open_raw * (1.0 + SLIPPAGE_RATE)
            unit_cost = exec_px * (1.0 + FEE_RATE)
            qty = ord_obj.target_qty
            if qty * unit_cost > cash_available:
                reduced = int((cash_available // unit_cost) // 100) * 100
                if reduced <= 0:
                    order_event_records.append(
                        {
                            "order_seq": ord_obj.order_seq,
                            "event_date": today,
                            "event_type": "CANCELLED_INSUFFICIENT_CASH",
                            "adjusted_qty": 0,
                            "reason": "Thiếu tiền mặt khả dụng khi mở cửa",
                        }
                    )
                    continue
                qty = reduced
                order_event_records.append(
                    {
                        "order_seq": ord_obj.order_seq,
                        "event_date": today,
                        "event_type": "QTY_REDUCED_CASH",
                        "adjusted_qty": qty,
                        "reason": "Hạ xuống bội số 100 vừa tiền mặt khả dụng",
                    }
                )

            gross = qty * exec_px
            fee = gross * FEE_RATE
            slip = qty * bar.open_raw * SLIPPAGE_RATE
            total_cost = gross + fee
            cash_available -= total_cost
            earliest_exit_idx = min(idx + 2, n_cal - 1)

            order_event_records.append(
                {
                    "order_seq": ord_obj.order_seq,
                    "event_date": today,
                    "event_type": "FILLED",
                    "adjusted_qty": qty,
                    "reason": "Khớp mua mở cửa",
                }
            )
            fill_records.append(
                {
                    "order_seq": ord_obj.order_seq,
                    "symbol": ord_obj.symbol,
                    "side": "BUY",
                    "exec_date": today,
                    "exec_price_raw_vnd": _round2(exec_px),
                    "qty": qty,
                    "gross_value_vnd": _round2(gross),
                    "fee_vnd": _round2(fee),
                    "tax_vnd": 0.0,
                    "slippage_est_vnd": _round2(slip),
                    "net_cash_impact_vnd": _round2(-total_cost),
                    "stop_dist_pct": round(ord_obj.stop_dist_pct or 0.07, 4),
                    "target_pct": round(ord_obj.target_pct or target_pct, 4),
                    "earliest_exit_signal_date": calendar_dates[earliest_exit_idx],
                    "cash_settle_date": None,
                }
            )

            positions[ord_obj.symbol] = OpenPosition(
                symbol=ord_obj.symbol,
                sector_l2=sector_map.get(ord_obj.symbol, "Khác"),
                shares=qty,
                entry_date=today,
                entry_idx=idx,
                exec_price_raw_vnd=exec_px,
                entry_ad_price=exec_px * bar.adj_factor,
                stop_dist_pct=ord_obj.stop_dist_pct or 0.07,
                target_pct=ord_obj.target_pct or target_pct,
                earliest_exit_signal_idx=earliest_exit_idx,
                max_adj_ret=0.0,
                total_buy_cost_vnd=total_cost,
                buy_fee_vnd=fee,
                buy_slip_vnd=slip,
            )

        pending_orders = next_day_orders

        # -1e) Chốt NAV ngày `t`, 3 mốc đỉnh Ngắt mạch & 2 mốc so sánh E1VFVN30
        cash_pending_val = sum(pc.amount_vnd for pc in pending_cash_list)
        holdings_val = 0.0
        for sym, pos in positions.items():
            bar = stock_bars.get(sym, {}).get(idx)
            px = bar.close_raw if bar else last_known_close.get(sym, pos.exec_price_raw_vnd)
            holdings_val += pos.shares * px

        pending_ent_val = 0.0
        for ent in pending_entitlements:
            if ent.event_type == "CASH_DIV":
                pending_ent_val += ent.cash_amount_vnd
            else:
                bar = stock_bars.get(ent.symbol, {}).get(idx)
                px = bar.close_raw if bar else last_known_close.get(ent.symbol, 0.0)
                pending_ent_val += ent.bonus_shares * px

        total_nav = cash_available + cash_pending_val + pending_ent_val + holdings_val
        equity_weight = (holdings_val + pending_ent_val) / total_nav if total_nav > 0 else 0.0

        # Cập nhật all_time_peak_nav (KHÔNG BAO GIỜ RESET)
        if total_nav > all_time_peak_nav:
            all_time_peak_nav = total_nav
        mdd_from_ath = total_nav / all_time_peak_nav - 1.0

        # Cập nhật máy trạng thái Ngắt mạch 3 mốc đỉnh (Mục 5.2)
        if cb_state == "FULL_SIZE":
            if total_nav > cb_anchor_peak_nav:
                cb_anchor_peak_nav = total_nav
            if total_nav / cb_anchor_peak_nav - 1.0 <= -0.08:
                cb_state = "PAUSED"
                pause_until_idx = idx + 10
        elif cb_state == "PAUSED":
            if idx >= pause_until_idx and regime != "BEAR":
                cb_state = "HALF_SIZE"
                half_size_peak_nav = total_nav
                half_size_start_nav = total_nav
                half_size_sessions = 0
                half_size_min_dd = 0.0
        elif cb_state == "HALF_SIZE":
            half_size_sessions += 1
            assert half_size_peak_nav is not None and half_size_start_nav is not None
            if total_nav > half_size_peak_nav:
                half_size_peak_nav = total_nav
            dd_half = total_nav / half_size_peak_nav - 1.0
            if dd_half < half_size_min_dd:
                half_size_min_dd = dd_half
            if dd_half <= -0.05:
                cb_state = "PAUSED"
                pause_until_idx = idx + 10
                half_size_peak_nav = None
            elif (
                total_nav >= cb_anchor_peak_nav
                or (
                    half_size_sessions >= 20
                    and half_size_min_dd > -0.03
                    and total_nav > half_size_start_nav
                )
            ):
                cb_state = "FULL_SIZE"
                cb_anchor_peak_nav = total_nav
                half_size_peak_nav = None

        # Cập nhật 2 benchmark E1VFVN30
        e1v_bar = e1v_bars.get(idx)
        e1v_ret = 0.0
        if e1v_bar and prev_e1v_ad_close is not None and prev_e1v_ad_close > 0:
            e1v_ret = e1v_bar.ad_close / prev_e1v_ad_close - 1.0
        if e1v_bar:
            prev_e1v_ad_close = e1v_bar.ad_close
        e1v_100_nav *= 1.0 + e1v_ret
        e1v_matched_nav *= 1.0 + prev_equity_weight * e1v_ret

        daily_ret = total_nav / prev_total_nav - 1.0 if prev_total_nav > 0 else 0.0
        cum_ret = total_nav / initial_cash_vnd - 1.0

        daily_nav_records.append(
            {
                "trade_date": today,
                "cash_available_vnd": _round2(cash_available),
                "cash_pending_vnd": _round2(cash_pending_val),
                "pending_entitlements_vnd": _round2(pending_ent_val),
                "holdings_value_vnd": _round2(holdings_val),
                "total_nav_vnd": _round2(total_nav),
                "equity_weight_pct": round(equity_weight, 4),
                "daily_return_pct": round(daily_ret, 6),
                "cum_return_pct": round(cum_ret, 6),
                "max_drawdown_pct": round(mdd_from_ath, 6),
                "circuit_breaker_state": cb_state,
                "all_time_peak_nav": _round2(all_time_peak_nav),
                "cb_anchor_peak_nav": _round2(cb_anchor_peak_nav),
                "half_size_peak_nav": _round2(half_size_peak_nav) if half_size_peak_nav is not None else None,
                "e1vfvn30_100_cum_pct": round(e1v_100_nav - 1.0, 6),
                "e1vfvn30_matched_weight_cum_pct": round(e1v_matched_nav - 1.0, 6),
                "regime": regime,
            }
        )
        prev_total_nav = total_nav
        prev_equity_weight = equity_weight

        # Không đặt lệnh mới vào ngày cuối cùng của tập dữ liệu (vì không có t+1)
        if idx >= n_cal - 1:
            continue

        # ==============================================================
        # BƯỚC 0: Quản trị & Thoát vị thế mở (KHÔNG bị S1 chặn)
        # ==============================================================
        pending_sell_syms = {o.symbol for o in pending_orders if o.side == "SELL"}
        for sym, pos in list(positions.items()):
            if sym in pending_sell_syms:
                continue
            if idx < pos.earliest_exit_signal_idx:
                continue
            bar = stock_bars.get(sym, {}).get(idx)
            if bar is None:
                # Nếu mã đã rời HOSE -> tạo lệnh bán tất toán
                if idx >= last_bar_idx_by_sym.get(sym, -1):
                    order_seq += 1
                    order_records.append(
                        {
                            "order_seq": order_seq,
                            "signal_seq": None,
                            "symbol": sym,
                            "side": "SELL",
                            "order_date": today,
                            "exec_target_date": calendar_dates[idx + 1],
                            "target_qty": pos.shares,
                            "est_price_vnd": _round2(last_known_close.get(sym, pos.exec_price_raw_vnd)),
                        }
                    )
                    order_event_records.append(
                        {
                            "order_seq": order_seq,
                            "event_date": today,
                            "event_type": "SUBMITTED",
                            "adjusted_qty": pos.shares,
                            "reason": "DELIST_EXIT",
                        }
                    )
                    pending_orders.append(
                        PendingOrder(
                            order_seq=order_seq,
                            signal_seq=None,
                            symbol=sym,
                            side="SELL",
                            order_date=today,
                            exec_target_idx=idx + 1,
                            target_qty=pos.shares,
                            est_price_vnd=last_known_close.get(sym, pos.exec_price_raw_vnd),
                            reason="DELIST_EXIT",
                        )
                    )
                continue

            adj_ret = bar.ad_close / pos.entry_ad_price - 1.0
            if adj_ret > pos.max_adj_ret:
                pos.max_adj_ret = adj_ret

            exit_reason: str | None = None
            if adj_ret <= -pos.stop_dist_pct:
                exit_reason = "STOP_LOSS"
            elif strategy_name == "v1.0-breakout":
                if adj_ret >= 0.12:
                    exit_reason = "TAKE_PROFIT_12"
                elif pos.max_adj_ret >= 0.05 and bar.ma10 is not None and bar.ad_close < bar.ma10:
                    exit_reason = "TRAILING_MA10"
            elif strategy_name == "v1.0-pullback":
                if adj_ret >= 0.09:
                    exit_reason = "TAKE_PROFIT_9"

            if exit_reason is None and (idx - pos.entry_idx) >= 15 and adj_ret <= 0.0:
                exit_reason = "TIME_STOP_15D"

            if exit_reason is not None:
                order_seq += 1
                order_records.append(
                    {
                        "order_seq": order_seq,
                        "signal_seq": None,
                        "symbol": sym,
                        "side": "SELL",
                        "order_date": today,
                        "exec_target_date": calendar_dates[idx + 1],
                        "target_qty": pos.shares,
                        "est_price_vnd": _round2(bar.close_raw * (1.0 - SLIPPAGE_RATE)),
                    }
                )
                order_event_records.append(
                    {
                        "order_seq": order_seq,
                        "event_date": today,
                        "event_type": "SUBMITTED",
                        "adjusted_qty": pos.shares,
                        "reason": exit_reason,
                    }
                )
                pending_orders.append(
                    PendingOrder(
                        order_seq=order_seq,
                        signal_seq=None,
                        symbol=sym,
                        side="SELL",
                        order_date=today,
                        exec_target_idx=idx + 1,
                        target_qty=pos.shares,
                        est_price_vnd=bar.close_raw * (1.0 - SLIPPAGE_RATE),
                        reason=exit_reason,
                    )
                )

        # ==============================================================
        # CỔNG S1 – S4: Chọn ứng viên mua mới cho mở cửa t+1
        # ==============================================================
        regime_mult = 1.0 if regime == "BULL" else (0.5 if regime == "NEUTRAL" else 0.0)
        cb_mult = 1.0 if cb_state == "FULL_SIZE" else (0.5 if cb_state == "HALF_SIZE" else 0.0)
        effective_mult = min(regime_mult, cb_mult)
        if effective_mult <= 0.0:
            continue

        max_positions = 2 if regime == "NEUTRAL" else 4
        # Vị thế đang giữ (không tính mã đã có lệnh bán chờ khớp) + lệnh mua chờ khớp
        pending_sell_syms = {o.symbol for o in pending_orders if o.side == "SELL"}
        pending_buy_syms = {o.symbol for o in pending_orders if o.side == "BUY"}
        active_syms = {s for s in positions.keys() if s not in pending_sell_syms} | pending_buy_syms
        if len(active_syms) >= max_positions:
            continue

        sector_counts: dict[str, int] = {}
        for s in active_syms:
            sec = sector_map.get(s, "Khác")
            sector_counts[sec] = sector_counts.get(sec, 0) + 1

        # Quét ứng viên qua S2 & S3
        candidates: list[tuple[float, str, Bar, float]] = []
        for sym, bar in bars_by_day[idx]:
            if sym in positions or sym in pending_buy_syms:
                continue
            # S2: Thanh khoản >= 50 tỷ VND/phiên, không đóng cửa trần/sàn
            if bar.adtv20 is None or bar.adtv20 < ADTV20_MIN_VND:
                continue
            if bar.ceiling_raw > 0 and bar.close_raw >= bar.ceiling_raw - 1e-6:
                continue
            if bar.floor_raw > 0 and bar.close_raw <= bar.floor_raw + 1e-6:
                continue

            # Kiểm tra đủ chỉ báo
            if (
                bar.ma20 is None
                or bar.ma50 is None
                or bar.rsi14 is None
                or bar.atr14 is None
                or bar.avg_nm_val20_prev is None
                or bar.avg_nm_val20_prev <= 0
            ):
                continue

            # S3: Điều kiện setup
            if strategy_name == "v1.0-breakout":
                if (
                    bar.high_20d_prev is None
                    or bar.ret_20d is None
                    or not (bar.ad_close > bar.ma50)
                    or not (bar.ma20 > bar.ma50)
                    or not (bar.ad_close > bar.high_20d_prev)
                    or not (bar.nm_value >= 1.5 * bar.avg_nm_val20_prev)
                    or not ((bar.ad_close / bar.ma20 - 1.0) <= 0.08)
                    or not (bar.rsi14 <= 75.0)
                ):
                    continue
                rank_score = bar.ret_20d
            else:  # v1.0-pullback
                if (
                    bar.ma50_prev10 is None
                    or bar.low_3d is None
                    or bar.ret_60d is None
                    or not (bar.ad_close > bar.ma50)
                    or not (bar.ma50 > bar.ma50_prev10)
                    or not (bar.low_3d <= bar.ma20 * 1.015)
                    or not (bar.ad_close >= bar.ma20 * 0.97)
                    or not (bar.ad_close > bar.ad_open)  # bật xanh
                    or not (40.0 <= bar.rsi14 <= 62.0)
                    or not (bar.nm_value >= 0.9 * bar.avg_nm_val20_prev)
                ):
                    continue
                rank_score = bar.ret_60d

            raw_stop = (2.0 * bar.atr14) / bar.ad_close if bar.ad_close > 0 else STOP_MAX_PCT
            stop_dist = min(max(raw_stop, STOP_MIN_PCT), STOP_MAX_PCT)
            candidates.append((rank_score, sym, bar, stop_dist))

        if not candidates:
            continue

        candidates.sort(key=lambda x: x[0], reverse=True)

        # S4: Định cỡ & Lô 100 sau S4 với buying_power_next_open
        cash_settling_next_open = sum(
            pc.amount_vnd for pc in pending_cash_list if pc.settle_idx <= idx + 1
        )
        reserved_buy_cash = sum(
            o.target_qty * o.est_price_vnd * (1.0 + FEE_RATE)
            for o in pending_orders
            if o.side == "BUY"
        )
        remaining_bp = max(0.0, cash_available + cash_settling_next_open - reserved_buy_cash)
        open_slots = max_positions - len(active_syms)

        for rank_score, sym, bar, stop_dist in candidates:
            if open_slots <= 0:
                break
            sec = sector_map.get(sym, "Khác")
            if sector_counts.get(sec, 0) >= MAX_POS_PER_SECTOR:
                signal_seq += 1
                signal_records.append(
                    {
                        "signal_seq": signal_seq,
                        "signal_date": today,
                        "symbol": sym,
                        "setup_tag": strategy_name,
                        "regime": regime,
                        "cb_state": cb_state,
                        "gate_result": "REJECT_SECTOR_CAP",
                        "stop_dist_pct": round(stop_dist, 4),
                        "target_pct": target_pct,
                        "raw_rank_score": round(rank_score, 6),
                    }
                )
                continue

            raw_pos = min(
                MAX_WEIGHT_PER_POS * total_nav * effective_mult,
                (RISK_PER_TRADE_PCT * total_nav * effective_mult) / stop_dist,
                remaining_bp,
            )
            est_px = bar.close_raw * (1.0 + SLIPPAGE_RATE)
            unit_cost = est_px * (1.0 + FEE_RATE)
            qty = int((raw_pos // unit_cost) // 100) * 100 if unit_cost > 0 else 0

            signal_seq += 1
            if qty <= 0:
                signal_records.append(
                    {
                        "signal_seq": signal_seq,
                        "signal_date": today,
                        "symbol": sym,
                        "setup_tag": strategy_name,
                        "regime": regime,
                        "cb_state": cb_state,
                        "gate_result": "REJECT_LOT_SIZE_AFTER_S4",
                        "stop_dist_pct": round(stop_dist, 4),
                        "target_pct": target_pct,
                        "raw_rank_score": round(rank_score, 6),
                    }
                )
                continue

            signal_records.append(
                {
                    "signal_seq": signal_seq,
                    "signal_date": today,
                    "symbol": sym,
                    "setup_tag": strategy_name,
                    "regime": regime,
                    "cb_state": cb_state,
                    "gate_result": "PASS_ALL",
                    "stop_dist_pct": round(stop_dist, 4),
                    "target_pct": target_pct,
                    "raw_rank_score": round(rank_score, 6),
                }
            )
            order_seq += 1
            order_records.append(
                {
                    "order_seq": order_seq,
                    "signal_seq": signal_seq,
                    "symbol": sym,
                    "side": "BUY",
                    "order_date": today,
                    "exec_target_date": calendar_dates[idx + 1],
                    "target_qty": qty,
                    "est_price_vnd": _round2(est_px),
                }
            )
            order_event_records.append(
                {
                    "order_seq": order_seq,
                    "event_date": today,
                    "event_type": "SUBMITTED",
                    "adjusted_qty": qty,
                    "reason": f"Tín hiệu {strategy_name}",
                }
            )
            pending_orders.append(
                PendingOrder(
                    order_seq=order_seq,
                    signal_seq=signal_seq,
                    symbol=sym,
                    side="BUY",
                    order_date=today,
                    exec_target_idx=idx + 1,
                    target_qty=qty,
                    est_price_vnd=est_px,
                    stop_dist_pct=stop_dist,
                    target_pct=target_pct,
                    reason=strategy_name,
                )
            )
            remaining_bp = max(0.0, remaining_bp - qty * unit_cost)
            sector_counts[sec] = sector_counts.get(sec, 0) + 1
            active_syms.add(sym)
            open_slots -= 1

    metrics = evaluate_backtest_metrics(
        strategy_name=strategy_name,
        daily_nav=daily_nav_records,
        closed_trades=closed_trades,
        fills=fill_records,
        initial_cash_vnd=initial_cash_vnd,
        delisted_forced_exits=delisted_forced_exits,
    )

    return {
        "strategy_name": strategy_name,
        "signals": signal_records,
        "orders": order_records,
        "order_events": order_event_records,
        "fills": fill_records,
        "position_events": position_event_records,
        "daily_nav": daily_nav_records,
        "closed_trades": closed_trades,
        "metrics": metrics,
    }


def _cagr(start_val: float, end_val: float, start_date_str: str, end_date_str: str) -> float:
    d0 = date.fromisoformat(start_date_str)
    d1 = date.fromisoformat(end_date_str)
    years = max((d1 - d0).days / 365.25, 1.0 / 365.25)
    if start_val <= 0 or end_val <= 0:
        return -1.0
    return (end_val / start_val) ** (1.0 / years) - 1.0


def _max_dd_series(values: list[float]) -> float:
    if not values:
        return 0.0
    peak = values[0]
    mdd = 0.0
    for v in values:
        if v > peak:
            peak = v
        dd = v / peak - 1.0 if peak > 0 else 0.0
        if dd < mdd:
            mdd = dd
    return mdd


def _profit_factor(trades: list[ClosedTrade]) -> float:
    gross_win = sum(t.net_pnl_vnd for t in trades if t.net_pnl_vnd > 0)
    gross_loss = abs(sum(t.net_pnl_vnd for t in trades if t.net_pnl_vnd < 0))
    if gross_loss == 0:
        return float("inf") if gross_win > 0 else 0.0
    return gross_win / gross_loss


def evaluate_backtest_metrics(
    *,
    strategy_name: str,
    daily_nav: list[dict[str, Any]],
    closed_trades: list[ClosedTrade],
    fills: list[dict[str, Any]],
    initial_cash_vnd: float,
    delisted_forced_exits: int = 0,
) -> dict[str, Any]:
    """Chấm điểm độc lập theo đúng 5 ngưỡng Đạt/Trượt Mục 5.4 Kế hoạch v2.4."""
    start_dt = daily_nav[0]["trade_date"]
    end_dt = daily_nav[-1]["trade_date"]

    nav_series = [r["total_nav_vnd"] for r in daily_nav]
    e1v_100_series = [1.0 + r["e1vfvn30_100_cum_pct"] for r in daily_nav]
    e1v_matched_series = [1.0 + r["e1vfvn30_matched_weight_cum_pct"] for r in daily_nav]

    full_cagr = _cagr(initial_cash_vnd, nav_series[-1], start_dt, end_dt)
    e1v_100_cagr = _cagr(1.0, e1v_100_series[-1], start_dt, end_dt)
    e1v_matched_cagr = _cagr(1.0, e1v_matched_series[-1], start_dt, end_dt)

    full_mdd = min(r["max_drawdown_pct"] for r in daily_nav)
    e1v_100_mdd = _max_dd_series(e1v_100_series)
    e1v_matched_mdd = _max_dd_series(e1v_matched_series)

    full_calmar = full_cagr / abs(full_mdd) if full_mdd < 0 else 0.0
    e1v_matched_calmar = e1v_matched_cagr / abs(e1v_matched_mdd) if e1v_matched_mdd < 0 else 0.0
    full_pf = _profit_factor(closed_trades)

    # Pseudo-OOS 2025-2026
    oos_rows = [r for r in daily_nav if r["trade_date"] >= "2025-01-01"]
    pre_oos_rows = [r for r in daily_nav if r["trade_date"] < "2025-01-01"]
    oos_trades = [t for t in closed_trades if t.exit_date >= "2025-01-01"]
    if oos_rows:
        oos_base_nav = pre_oos_rows[-1]["total_nav_vnd"] if pre_oos_rows else initial_cash_vnd
        oos_base_e1v_m = (1.0 + pre_oos_rows[-1]["e1vfvn30_matched_weight_cum_pct"]) if pre_oos_rows else 1.0
        oos_base_e1v_100 = (1.0 + pre_oos_rows[-1]["e1vfvn30_100_cum_pct"]) if pre_oos_rows else 1.0

        oos_nav_series = [oos_base_nav] + [r["total_nav_vnd"] for r in oos_rows]
        oos_e1v_m_series = [oos_base_e1v_m] + [1.0 + r["e1vfvn30_matched_weight_cum_pct"] for r in oos_rows]
        oos_e1v_100_series = [oos_base_e1v_100] + [1.0 + r["e1vfvn30_100_cum_pct"] for r in oos_rows]

        oos_cagr = _cagr(oos_base_nav, oos_nav_series[-1], oos_rows[0]["trade_date"], oos_rows[-1]["trade_date"])
        oos_e1v_m_cagr = _cagr(oos_base_e1v_m, oos_e1v_m_series[-1], oos_rows[0]["trade_date"], oos_rows[-1]["trade_date"])
        oos_e1v_100_cagr = _cagr(oos_base_e1v_100, oos_e1v_100_series[-1], oos_rows[0]["trade_date"], oos_rows[-1]["trade_date"])
        oos_mdd = _max_dd_series(oos_nav_series)
        oos_pf = _profit_factor(oos_trades)
    else:
        oos_cagr = 0.0
        oos_e1v_m_cagr = 0.0
        oos_e1v_100_cagr = 0.0
        oos_mdd = 0.0
        oos_pf = 0.0

    # Chi phí ma sát theo quý
    quarter_friction: dict[str, float] = {}
    quarter_nav_sum: dict[str, list[float]] = {}
    for r in daily_nav:
        y = r["trade_date"][:4]
        q = (int(r["trade_date"][5:7]) - 1) // 3 + 1
        qk = f"{y}-Q{q}"
        quarter_nav_sum.setdefault(qk, []).append(r["total_nav_vnd"])
        quarter_friction.setdefault(qk, 0.0)

    total_fee = 0.0
    total_tax = 0.0
    total_slip = 0.0
    for f in fills:
        y = f["exec_date"][:4]
        q = (int(f["exec_date"][5:7]) - 1) // 3 + 1
        qk = f"{y}-Q{q}"
        fric = f["fee_vnd"] + f["tax_vnd"] + f["slippage_est_vnd"]
        quarter_friction[qk] = quarter_friction.get(qk, 0.0) + fric
        total_fee += f["fee_vnd"]
        total_tax += f["tax_vnd"]
        total_slip += f["slippage_est_vnd"]

    total_friction = total_fee + total_tax + total_slip
    quarterly_friction_pcts = [
        quarter_friction[qk] / (sum(navs) / len(navs))
        for qk, navs in sorted(quarter_nav_sum.items())
        if navs
    ]
    avg_q_friction_pct = sum(quarterly_friction_pcts) / len(quarterly_friction_pcts)
    max_q_friction_pct = max(quarterly_friction_pcts) if quarterly_friction_pcts else 0.0
    gross_profit_total = (nav_series[-1] - initial_cash_vnd) + total_friction
    friction_pct_of_gross = (
        total_friction / gross_profit_total if gross_profit_total > 0 else float("inf")
    )

    # Phân rã theo từng năm 2022..2026
    yearly: dict[str, dict[str, Any]] = {}
    years = sorted({r["trade_date"][:4] for r in daily_nav})
    prev_yr_end_nav = initial_cash_vnd
    prev_yr_e1v_m = 1.0
    prev_yr_e1v_100 = 1.0
    for yr in years:
        yrows = [r for r in daily_nav if r["trade_date"].startswith(yr)]
        y_navs = [prev_yr_end_nav] + [r["total_nav_vnd"] for r in yrows]
        y_e1v_m = [prev_yr_e1v_m] + [1.0 + r["e1vfvn30_matched_weight_cum_pct"] for r in yrows]
        y_e1v_100 = [prev_yr_e1v_100] + [1.0 + r["e1vfvn30_100_cum_pct"] for r in yrows]
        y_trades = [t for t in closed_trades if t.exit_date.startswith(yr)]
        yearly[yr] = {
            "strat_ret_pct": round((y_navs[-1] / prev_yr_end_nav - 1.0) * 100, 2),
            "e1v_matched_ret_pct": round((y_e1v_m[-1] / prev_yr_e1v_m - 1.0) * 100, 2),
            "e1v_100_ret_pct": round((y_e1v_100[-1] / prev_yr_e1v_100 - 1.0) * 100, 2),
            "max_dd_pct": round(_max_dd_series(y_navs) * 100, 2),
            "avg_eq_weight_pct": round(
                (sum(r["equity_weight_pct"] for r in yrows) / len(yrows)) * 100, 1
            ),
            "trades_closed": len(y_trades),
            "profit_factor": round(_profit_factor(y_trades), 2) if math.isfinite(_profit_factor(y_trades)) else None,
        }
        prev_yr_end_nav = y_navs[-1]
        prev_yr_e1v_m = y_e1v_m[-1]
        prev_yr_e1v_100 = y_e1v_100[-1]

    # 5 Ngưỡng Đạt / Trượt Mục 5.4
    excess_cagr_pp = (full_cagr - e1v_matched_cagr) * 100.0
    calmar_diff = full_calmar - e1v_matched_calmar
    oos_excess_cagr_pp = (oos_cagr - oos_e1v_m_cagr) * 100.0

    gate1_pass = (excess_cagr_pp >= 2.0) or (calmar_diff >= 0.20)
    gate2_pass = full_mdd >= -0.18
    gate3_pass = full_pf >= 1.25
    gate4_pass = (oos_excess_cagr_pp >= -2.0) and (oos_mdd >= -0.18) and (oos_pf >= 1.10)
    gate5_pass = (avg_q_friction_pct <= 0.03) or (friction_pct_of_gross <= 0.35)
    overall_go = gate1_pass and gate2_pass and gate3_pass and gate4_pass and gate5_pass

    wins = [t for t in closed_trades if t.net_pnl_vnd > 0]
    losses = [t for t in closed_trades if t.net_pnl_vnd <= 0]
    win_rate = len(wins) / len(closed_trades) if closed_trades else 0.0
    avg_win_pct = (
        sum(t.net_pnl_vnd / t.buy_cost_vnd for t in wins) / len(wins) * 100.0 if wins else 0.0
    )
    avg_loss_pct = (
        sum(t.net_pnl_vnd / t.buy_cost_vnd for t in losses) / len(losses) * 100.0 if losses else 0.0
    )
    exit_breakdown: dict[str, int] = {}
    for t in closed_trades:
        exit_breakdown[t.exit_reason] = exit_breakdown.get(t.exit_reason, 0) + 1

    cb_counts: dict[str, int] = {}
    for r in daily_nav:
        cb_counts[r["circuit_breaker_state"]] = cb_counts.get(r["circuit_breaker_state"], 0) + 1

    return {
        "strategy_name": strategy_name,
        "period": f"{start_dt}..{end_dt}",
        "sessions": len(daily_nav),
        "initial_cash_vnd": initial_cash_vnd,
        "final_nav_vnd": nav_series[-1],
        "full_total_ret_pct": round((nav_series[-1] / initial_cash_vnd - 1.0) * 100, 2),
        "full_cagr_pct": round(full_cagr * 100, 2),
        "e1v_matched_total_ret_pct": round((e1v_matched_series[-1] - 1.0) * 100, 2),
        "e1v_matched_cagr_pct": round(e1v_matched_cagr * 100, 2),
        "e1v_100_total_ret_pct": round((e1v_100_series[-1] - 1.0) * 100, 2),
        "e1v_100_cagr_pct": round(e1v_100_cagr * 100, 2),
        "excess_cagr_vs_matched_pp": round(excess_cagr_pp, 2),
        "full_max_dd_pct": round(full_mdd * 100, 2),
        "e1v_matched_max_dd_pct": round(e1v_matched_mdd * 100, 2),
        "e1v_100_max_dd_pct": round(e1v_100_mdd * 100, 2),
        "full_calmar": round(full_calmar, 3),
        "e1v_matched_calmar": round(e1v_matched_calmar, 3),
        "calmar_diff_vs_matched": round(calmar_diff, 3),
        "full_profit_factor": round(full_pf, 3) if math.isfinite(full_pf) else None,
        "trades_closed": len(closed_trades),
        "win_rate_pct": round(win_rate * 100, 2),
        "avg_win_pct": round(avg_win_pct, 2),
        "avg_loss_pct": round(avg_loss_pct, 2),
        "avg_equity_weight_pct": round(
            (sum(r["equity_weight_pct"] for r in daily_nav) / len(daily_nav)) * 100, 2
        ),
        "oos_25_26": {
            "cagr_pct": round(oos_cagr * 100, 2),
            "e1v_matched_cagr_pct": round(oos_e1v_m_cagr * 100, 2),
            "e1v_100_cagr_pct": round(oos_e1v_100_cagr * 100, 2),
            "excess_cagr_vs_matched_pp": round(oos_excess_cagr_pp, 2),
            "max_dd_pct": round(oos_mdd * 100, 2),
            "profit_factor": round(oos_pf, 3) if math.isfinite(oos_pf) else None,
            "trades_closed": len(oos_trades),
        },
        "friction": {
            "total_fee_vnd": _round2(total_fee),
            "total_tax_vnd": _round2(total_tax),
            "total_slippage_vnd": _round2(total_slip),
            "total_friction_vnd": _round2(total_friction),
            "avg_quarterly_friction_pct_nav": round(avg_q_friction_pct * 100, 3),
            "max_quarterly_friction_pct_nav": round(max_q_friction_pct * 100, 3),
            "friction_pct_of_gross_profit": (
                round(friction_pct_of_gross * 100, 2) if math.isfinite(friction_pct_of_gross) else None
            ),
        },
        "gates_5_4": {
            "gate1_excess_or_calmar": gate1_pass,
            "gate2_full_maxdd_ge_neg18": gate2_pass,
            "gate3_full_pf_ge_1_25": gate3_pass,
            "gate4_oos_25_26": gate4_pass,
            "gate5_friction_le_3pct_q": gate5_pass,
            "overall_verdict": "ĐẠT (GO)" if overall_go else "TRƯỢT (NO-GO)",
        },
        "cb_sessions_breakdown": cb_counts,
        "exit_breakdown": exit_breakdown,
        "delisted_forced_exits": delisted_forced_exits,
        "yearly": yearly,
    }
