"""Bước 2 (Kế hoạch v2.4): Chạy Backtest 5 năm (2022–2026) cho v1.0-breakout & v1.0-pullback,
chấm 5 ngưỡng Go/No-Go Mục 5.4, nạp lịch sử giá & kết quả lên Supabase và gửi tóm tắt Telegram.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.backtest_engine import (
    ADTV20_MIN_VND,
    FEE_RATE,
    INITIAL_CASH_VND,
    RISK_PER_TRADE_PCT,
    SELL_TAX_RATE,
    SLIPPAGE_RATE,
    STOP_MAX_PCT,
    STOP_MIN_PCT,
    prepare_symbol_bars,
    run_strategy_backtest,
)
from src.data_fetcher import DEFAULT_CACHE_PATH, build_or_load_dataset
from src.env_loader import load_env_file
from src.notifier import send_telegram_message
from src.step1_block_a import compress_adjustment_factors
from src.telegram_templates import render_step2_backtest_html

REPORT_PATH = Path("data/processed/step2-backtest-report-2026-12-28.md")

RUN_UUIDS = {
    "v1.0-breakout": str(uuid.UUID("00000000-0000-4000-8000-000000002026")),
    "v1.0-pullback": str(uuid.UUID("00000000-0000-4000-8000-000000002027")),
}
PORTFOLIO_IDS = {
    "v1.0-breakout": "bt_2022_2026_v1_0_breakout_book_a",
    "v1.0-pullback": "bt_2022_2026_v1_0_pullback_book_a",
}


def _d2(val: Any, mult: float = 1.0) -> Decimal | None:
    if val is None:
        return None
    return Decimal(str(float(val) * mult)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _batch_insert(cur, sql_prefix: str, rows: list[tuple[Any, ...]], sql_suffix: str, batch_size: int = 800) -> None:
    if not rows:
        return
    ncols = len(rows[0])
    row_ph = "(" + ",".join(["%s"] * ncols) + ")"
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        values_sql = ",".join([row_ph] * len(chunk))
        flat: list[Any] = []
        for r in chunk:
            flat.extend(r)
        cur.execute(f"{sql_prefix} VALUES {values_sql} {sql_suffix}", flat)


def upload_market_data_to_supabase(conn, dataset: dict[str, Any]) -> dict[str, Any]:
    """Nạp lịch sử giá 2021-07..hiện tại + price_adjustment_factors dạng khoảng ngày lên Supabase."""
    t0 = time.perf_counter()
    ingestion_run_id = str(uuid.uuid4())
    cal_dates: list[str] = dataset["calendar_dates"]

    with conn.cursor() as cur:
        # 1) trading_calendar
        cur.execute("SELECT trade_date::text, session_idx FROM trading.trading_calendar;")
        existing_cal = {d: idx for d, idx in cur.fetchall()}
        # Nếu lịch cũ từ Bước 1 mới có 500 ngày cuối -> cập nhật lại session_idx thống nhất từ 2021-07-01
        missing_dates = [d for d in cal_dates if d not in existing_cal]
        if missing_dates:
            # Tạm giải phóng session_idx cũ để gán tăng dần sạch sẽ từ 1..N
            cur.execute("UPDATE trading.trading_calendar SET session_idx = NULL;")
            cal_rows = [(d, True, idx + 1) for idx, d in enumerate(cal_dates)]
            _batch_insert(
                cur,
                "INSERT INTO trading.trading_calendar (trade_date, is_trading_day, session_idx)",
                cal_rows,
                "ON CONFLICT (trade_date) DO UPDATE SET is_trading_day = EXCLUDED.is_trading_day, session_idx = EXCLUDED.session_idx;",
                batch_size=1500,
            )

        # 2) instruments (VNINDEX, E1VFVN30 + 174 HOSE stocks)
        inst_rows: list[tuple[Any, ...]] = [
            ("VNINDEX", "INDEX", "HOSE", None, None, None, None, True),
            ("E1VFVN30", "ETF", "HOSE", None, None, None, None, True),
        ]
        for sym, m in sorted(dataset["instruments"].items()):
            inst_rows.append(
                (
                    sym,
                    "STOCK",
                    "HOSE",
                    m.get("icb_sector_l2"),
                    m.get("sector_template") or "NON_FIN",
                    m.get("listed_date"),
                    m.get("delisted_date"),
                    bool(m.get("is_active", True)),
                )
            )
        _batch_insert(
            cur,
            "INSERT INTO trading.instruments (symbol, instrument_type, floor, icb_sector_l2, sector_template, listed_date, delisted_date, is_active)",
            inst_rows,
            """ON CONFLICT (symbol) DO UPDATE SET
                instrument_type = EXCLUDED.instrument_type,
                floor = EXCLUDED.floor,
                icb_sector_l2 = EXCLUDED.icb_sector_l2,
                sector_template = EXCLUDED.sector_template,
                listed_date = COALESCE(EXCLUDED.listed_date, trading.instruments.listed_date),
                delisted_date = EXCLUDED.delisted_date,
                is_active = EXCLUDED.is_active;""",
            batch_size=500,
        )

        # 3) market_daily_prices_raw + price_adjustment_factors + corporate_events
        all_price_rows: list[tuple[Any, ...]] = []
        all_factor_rows: list[tuple[Any, ...]] = []
        all_corp_rows: list[tuple[Any, ...]] = []

        def _collect_symbol(sym: str, itype: str, mult: float, rows: list[dict[str, Any]]) -> None:
            vnd_formatted = []
            for r in rows:
                d_str = r.get("d")
                if not d_str:
                    continue
                all_price_rows.append(
                    (
                        d_str,
                        sym,
                        _d2(r.get("o"), mult),
                        _d2(r.get("h"), mult),
                        _d2(r.get("l"), mult),
                        _d2(r.get("c"), mult),
                        _d2(r.get("bp"), mult),
                        _d2(r.get("ceil"), mult),
                        _d2(r.get("flr"), mult),
                        int(r["vol"]) if r.get("vol") is not None else None,
                        _d2(r.get("val"), 1.0),
                        "vndirect_finfo_v4",
                    )
                )
                vnd_formatted.append(
                    {
                        "date": d_str,
                        "close": r.get("c"),
                        "adClose": r.get("ac"),
                    }
                )
            intervals, events = compress_adjustment_factors(sym, itype, vnd_formatted)
            for iv in intervals:
                all_factor_rows.append(
                    (iv.symbol, iv.effective_from, iv.effective_to, iv.adj_factor, ingestion_run_id)
                )
            for ev in events:
                all_corp_rows.append(
                    (
                        ev["symbol"],
                        ev["ex_date"],
                        ev["event_type"],
                        ev["adj_ratio"],
                        f"https://api-finfo.vndirect.com.vn/v4/stock_prices?sort=date:asc&q=code:{sym}",
                        ev["detected_from"],
                    )
                )

        _collect_symbol("VNINDEX", "INDEX", 1.0, dataset["vnindex"])
        _collect_symbol("E1VFVN30", "ETF", 1000.0, dataset["e1vfvn30"])
        for sym, rows in sorted(dataset["stocks"].items()):
            _collect_symbol(sym, "STOCK", 1000.0, rows)

        print(
            f"[Supabase] Nạp {len(all_price_rows):,} dòng giá, {len(all_factor_rows):,} khoảng adj_factor, "
            f"{len(all_corp_rows):,} sự kiện quyền...",
            flush=True,
        )
        _batch_insert(
            cur,
            """INSERT INTO trading.market_daily_prices_raw (
                trade_date, symbol, open_vnd, high_vnd, low_vnd, close_vnd,
                basic_price_vnd, ceiling_vnd, floor_vnd, nm_volume, nm_value_vnd, source
            )""",
            all_price_rows,
            """ON CONFLICT (trade_date, symbol) DO UPDATE SET
                open_vnd = EXCLUDED.open_vnd,
                high_vnd = EXCLUDED.high_vnd,
                low_vnd = EXCLUDED.low_vnd,
                close_vnd = EXCLUDED.close_vnd,
                basic_price_vnd = EXCLUDED.basic_price_vnd,
                ceiling_vnd = EXCLUDED.ceiling_vnd,
                floor_vnd = EXCLUDED.floor_vnd,
                nm_volume = EXCLUDED.nm_volume,
                nm_value_vnd = EXCLUDED.nm_value_vnd,
                fetched_at = NOW();""",
            batch_size=1000,
        )
        _batch_insert(
            cur,
            """INSERT INTO trading.price_adjustment_factors
                (symbol, effective_from, effective_to, adj_factor, ingestion_run_id)""",
            all_factor_rows,
            "ON CONFLICT (symbol, effective_from, adj_factor) DO NOTHING;",
            batch_size=1000,
        )
        _batch_insert(
            cur,
            """INSERT INTO trading.corporate_events
                (symbol, ex_date, event_type, adj_ratio, source_url, detected_from)""",
            all_corp_rows,
            "ON CONFLICT (symbol, ex_date, event_type) DO NOTHING;",
            batch_size=500,
        )

    conn.commit()
    return {
        "price_rows_upserted": len(all_price_rows),
        "factor_intervals_inserted": len(all_factor_rows),
        "corporate_events_inserted": len(all_corp_rows),
        "elapsed_sec": round(time.perf_counter() - t0, 1),
    }


def upload_backtest_result_to_supabase(conn, res: dict[str, Any]) -> dict[str, Any]:
    """Đẩy kết quả 1 chiến lược Backtest lên Supabase (idempotent với ON CONFLICT DO NOTHING)."""
    strat = res["strategy_name"]
    pid = PORTFOLIO_IDS[strat]
    run_uuid = RUN_UUIDS[strat]
    params = {
        "strategy_name": strat,
        "initial_cash_vnd": INITIAL_CASH_VND,
        "adtv20_min_vnd": ADTV20_MIN_VND,
        "fee_rate": FEE_RATE,
        "sell_tax_rate": SELL_TAX_RATE,
        "slippage_rate": SLIPPAGE_RATE,
        "risk_per_trade_pct": RISK_PER_TRADE_PCT,
        "stop_min_pct": STOP_MIN_PCT,
        "stop_max_pct": STOP_MAX_PCT,
        "metrics_summary": res["metrics"]["gates_5_4"],
    }

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO trading.strategy_versions
                (version_id, wallet_type, change_hypothesis, params_jsonb)
            VALUES (%s, 'SHORT', %s, %s::jsonb)
            ON CONFLICT (version_id) DO NOTHING;
            """,
            (
                strat,
                f"Backtest 5 năm 2022–2026 chuẩn v2.4 ({strat})",
                json.dumps(params, ensure_ascii=False),
            ),
        )
        cur.execute(
            """
            INSERT INTO trading.strategy_version_events (version_id, status, reason)
            SELECT %s, 'BACKTEST', %s
            WHERE NOT EXISTS (
                SELECT 1 FROM trading.strategy_version_events
                WHERE version_id = %s AND status = 'BACKTEST'
            );
            """,
            (strat, f"Bước 2 Backtest 2022–2026: {res['metrics']['gates_5_4']['overall_verdict']}", strat),
        )
        cur.execute(
            """
            INSERT INTO trading.portfolios
                (portfolio_id, version_id, book_type, run_mode, run_id, initial_cash_vnd)
            VALUES (%s, %s, 'BOOK_A_RULES', 'BACKTEST', %s, %s)
            ON CONFLICT (portfolio_id) DO NOTHING;
            """,
            (pid, strat, run_uuid, INITIAL_CASH_VND),
        )

        # 1) signals
        sig_rows = [
            (
                pid,
                s["signal_date"],
                s["symbol"],
                s["setup_tag"],
                s["regime"],
                s["cb_state"],
                s["gate_result"],
                s["stop_dist_pct"],
                s["target_pct"],
                s["raw_rank_score"],
            )
            for s in res["signals"]
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.signals (
                portfolio_id, signal_date, symbol, setup_tag, regime, cb_state,
                gate_result, stop_dist_pct, target_pct, raw_rank_score
            )""",
            sig_rows,
            "ON CONFLICT (portfolio_id, signal_date, symbol, setup_tag) DO NOTHING;",
            batch_size=1000,
        )
        cur.execute(
            """
            SELECT signal_id, signal_date::text, symbol, setup_tag
            FROM trading.signals WHERE portfolio_id = %s;
            """,
            (pid,),
        )
        sig_db_map = {(d, sym, tag): sid for sid, d, sym, tag in cur.fetchall()}
        sig_seq_to_db = {
            s["signal_seq"]: sig_db_map.get((s["signal_date"], s["symbol"], s["setup_tag"]))
            for s in res["signals"]
        }

        # 2) orders
        ord_rows = [
            (
                sig_seq_to_db.get(o["signal_seq"]) if o["signal_seq"] is not None else None,
                pid,
                o["symbol"],
                o["side"],
                o["order_date"],
                o["exec_target_date"],
                o["target_qty"],
                o["est_price_vnd"],
            )
            for o in res["orders"]
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.orders (
                signal_id, portfolio_id, symbol, side, order_date,
                exec_target_date, target_qty, est_price_vnd
            )""",
            ord_rows,
            "ON CONFLICT (portfolio_id, order_date, symbol, side) DO NOTHING;",
            batch_size=1000,
        )
        cur.execute(
            """
            SELECT order_id, order_date::text, symbol, side
            FROM trading.orders WHERE portfolio_id = %s;
            """,
            (pid,),
        )
        ord_db_map = {(d, sym, side): oid for oid, d, sym, side in cur.fetchall()}
        ord_seq_to_db = {
            o["order_seq"]: ord_db_map[(o["order_date"], o["symbol"], o["side"])]
            for o in res["orders"]
            if (o["order_date"], o["symbol"], o["side"]) in ord_db_map
        }

        # 3) order_events
        oe_rows = [
            (
                ord_seq_to_db[e["order_seq"]],
                e["event_date"],
                e["event_type"],
                e["adjusted_qty"],
                e["reason"],
            )
            for e in res["order_events"]
            if e["order_seq"] in ord_seq_to_db
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.order_events
                (order_id, event_date, event_type, adjusted_qty, reason)""",
            oe_rows,
            "ON CONFLICT (order_id, event_date, event_type) DO NOTHING;",
            batch_size=1000,
        )

        # 4) fills
        fill_rows = [
            (
                ord_seq_to_db[f["order_seq"]],
                pid,
                f["symbol"],
                f["side"],
                f["exec_date"],
                f["exec_price_raw_vnd"],
                f["qty"],
                f["gross_value_vnd"],
                f["fee_vnd"],
                f["tax_vnd"],
                f["slippage_est_vnd"],
                f["net_cash_impact_vnd"],
                f["stop_dist_pct"],
                f["target_pct"],
                f["earliest_exit_signal_date"],
                f["cash_settle_date"],
            )
            for f in res["fills"]
            if f["order_seq"] in ord_seq_to_db
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.fills (
                order_id, portfolio_id, symbol, side, exec_date,
                exec_price_raw_vnd, qty, gross_value_vnd, fee_vnd, tax_vnd,
                slippage_est_vnd, net_cash_impact_vnd,
                stop_dist_pct, target_pct, earliest_exit_signal_date, cash_settle_date
            )""",
            fill_rows,
            "ON CONFLICT (order_id, exec_date) DO NOTHING;",
            batch_size=1000,
        )

        # 5) position_events
        pe_rows = [
            (
                pid,
                pe["symbol"],
                pe["ex_date"],
                pe["settle_date"],
                pe["event_type"],
                pe["delta_shares"],
                pe["entitlement_val_vnd"],
            )
            for pe in res["position_events"]
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.position_events (
                portfolio_id, symbol, ex_date, settle_date, event_type,
                delta_shares, entitlement_val_vnd
            )""",
            pe_rows,
            "ON CONFLICT (portfolio_id, symbol, ex_date, event_type) DO NOTHING;",
            batch_size=500,
        )

        # 6) paper_daily_nav
        nav_rows = [
            (
                r["trade_date"],
                pid,
                r["cash_available_vnd"],
                r["cash_pending_vnd"],
                r["pending_entitlements_vnd"],
                r["holdings_value_vnd"],
                r["total_nav_vnd"],
                r["equity_weight_pct"],
                r["daily_return_pct"],
                r["cum_return_pct"],
                r["max_drawdown_pct"],
                r["circuit_breaker_state"],
                r["all_time_peak_nav"],
                r["cb_anchor_peak_nav"],
                r["half_size_peak_nav"],
                r["e1vfvn30_100_cum_pct"],
                r["e1vfvn30_matched_weight_cum_pct"],
            )
            for r in res["daily_nav"]
        ]
        _batch_insert(
            cur,
            """INSERT INTO trading.paper_daily_nav (
                trade_date, portfolio_id,
                cash_available_vnd, cash_pending_vnd, pending_entitlements_vnd,
                holdings_value_vnd, total_nav_vnd, equity_weight_pct,
                daily_return_pct, cum_return_pct, max_drawdown_pct,
                circuit_breaker_state, all_time_peak_nav, cb_anchor_peak_nav,
                half_size_peak_nav, e1vfvn30_100_cum_pct, e1vfvn30_matched_weight_cum_pct
            )""",
            nav_rows,
            "ON CONFLICT (trade_date, portfolio_id) DO NOTHING;",
            batch_size=1000,
        )

    conn.commit()
    return {
        "portfolio_id": pid,
        "signals": len(sig_rows),
        "orders": len(ord_rows),
        "order_events": len(oe_rows),
        "fills": len(fill_rows),
        "position_events": len(pe_rows),
        "paper_daily_nav": len(nav_rows),
    }


def write_markdown_report(
    dataset_meta: dict[str, Any],
    results: dict[str, dict[str, Any]],
    supabase_stats: dict[str, Any] | None,
) -> str:
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    b_m = results["v1.0-breakout"]["metrics"]
    p_m = results["v1.0-pullback"]["metrics"]

    def _yn(v: bool) -> str:
        return "ĐẠT" if v else "TRƯỢT"

    lines = [
        "# Báo cáo Bước 2 — Backtest 5 năm Ví 2 (2022–2026) & Đánh giá Go/No-Go (v2.4)",
        "",
        f"- **Chốt dữ liệu lúc:** `{now_str}`",
        f"- **Khoảng dữ liệu:** Nạp warm-up từ `{dataset_meta['start_date']}`, chạy Backtest `{dataset_meta['backtest_start']} .. {dataset_meta['end_date']}` (`{dataset_meta['calendar_sessions']}` phiên lịch sử HOSE).",
        f"- **Nguồn dữ liệu (`SỰ_THẬT`):** VNDirect Finfo API (`v4/vnmarket_prices`, `v4/stock_prices`, `v4/stocks`, `v4/industry_classification`).",
        f"- **Rổ động HOSE (`ADTV20 >= 50 tỷ VND`):** Đã quét `{dataset_meta['candidates_total']}` mã ứng viên HOSE qua `{dataset_meta['monthly_probes']}` lát cắt tháng (`0` lỗi API), lọc được **`{dataset_meta['qualified_stocks_count']}` cổ phiếu HOSE** từng đạt `ADTV20 >= 50 tỷ VND` trong `2022–2026` (cộng `VNINDEX` và `E1VFVN30`).",
        f"- **Độ phủ mã hủy niêm yết / rời sàn HOSE (`SỰ_THẬT` / `CHƯA_BIẾT`):** Đã thu thập được **`{len(dataset_meta['qualified_delisted_or_left_hose'])}` mã thanh khoản cao rời HOSE/hủy niêm yết** (`{', '.join(dataset_meta['qualified_delisted_or_left_hose'])}`) trên tổng `{dataset_meta['delisted_or_left_hose_total']}` mã rời HOSE trong mẫu. Tỷ lệ mã niêm yết và hủy niêm yết hoàn toàn nằm gọn giữa 2 lát cắt tháng (nếu có) hoặc thiếu lịch sử trên VNDirect: **`CHƯA_BIẾT`** (cần đối chiếu danh sách công bố hủy niêm yết gốc của HOSE nếu muốn đo tuyệt đối).",
        "- **Vốn mô phỏng & ma sát:** `50.000.000 VND`; phí `0,15%/chiều`, thuế bán `0,10%`, trượt giá `0,20%/chiều`, thuế cổ tức tiền mặt `5%`; chặn mở cửa trần (BUY) và mở cửa sàn (SELL); T+2,5; lô 100 khi BUY, cho phép bán lô lẻ; 3 mốc đỉnh Ngắt mạch; `stop_dist_pct = clamp(2×ATR14/ad_close, 4%, 7%)` đóng băng từ `signal_date`.",
        "",
        "## 1. Bảng tổng hợp hiệu suất & Chấm 5 ngưỡng Go/No-Go (Mục 5.4)",
        "",
        "| Chỉ tiêu | `v1.0-breakout` | `v1.0-pullback` | Ngưỡng ĐẠT (Mục 5.4) |",
        "|---|---:|---:|---|",
        f"| **NAV cuối kỳ (`2026-12-28`)** | `{b_m['final_nav_vnd']:,.0f}` VND | `{p_m['final_nav_vnd']:,.0f}` VND | Vốn gốc `50.000.000` VND |",
        f"| **Tổng lợi nhuận 2022–2026** | `{b_m['full_total_ret_pct']:+.2f}%` | `{p_m['full_total_ret_pct']:+.2f}%` | — |",
        f"| **CAGR Chiến lược (2022–2026)** | `{b_m['full_cagr_pct']:+.2f}%/năm` | `{p_m['full_cagr_pct']:+.2f}%/năm` | — |",
        f"| **CAGR `E1VFVN30` cùng tỷ trọng** | `{b_m['e1v_matched_cagr_pct']:+.2f}%/năm` | `{p_m['e1v_matched_cagr_pct']:+.2f}%/năm` | — |",
        f"| **CAGR `E1VFVN30` 100% cổ phiếu** | `{b_m['e1v_100_cagr_pct']:+.2f}%/năm` | `{p_m['e1v_100_cagr_pct']:+.2f}%/năm` | Tham chiếu Buy & Hold |",
        f"| **Chênh lệch CAGR vs `E1VFVN30` cùng tỷ trọng** | `{b_m['excess_cagr_vs_matched_pp']:+.2f} đ%/năm` | `{p_m['excess_cagr_vs_matched_pp']:+.2f} đ%/năm` | `>= +2,0 đ%/năm` (hoặc Calmar `>= +0,20`) |",
        f"| **Calmar (Chiến lược / E1V cùng tỷ trọng / Chênh)** | `{b_m['full_calmar']:.3f}` / `{b_m['e1v_matched_calmar']:.3f}` / `{b_m['calmar_diff_vs_matched']:+.3f}` | `{p_m['full_calmar']:.3f}` / `{p_m['e1v_matched_calmar']:.3f}` / `{p_m['calmar_diff_vs_matched']:+.3f}` | Chênh `>= +0,20` |",
        f"| **Cổng 1 (Vượt trội 2022–2026)** | **{_yn(b_m['gates_5_4']['gate1_excess_or_calmar'])}** | **{_yn(p_m['gates_5_4']['gate1_excess_or_calmar'])}** | CAGR `>= +2,0 đ%` hoặc Calmar `>= +0,20` |",
        f"| **Max Drawdown 2022–2026 (Cổng 2)** | `{b_m['full_max_dd_pct']:.2f}%` (**{_yn(b_m['gates_5_4']['gate2_full_maxdd_ge_neg18'])}**) | `{p_m['full_max_dd_pct']:.2f}%` (**{_yn(p_m['gates_5_4']['gate2_full_maxdd_ge_neg18'])}**) | `>= -18,0%` (E1V 100%: `{b_m['e1v_100_max_dd_pct']:.2f}%`) |",
        f"| **Profit Factor 2022–2026 (Cổng 3)** | `{b_m['full_profit_factor']}` (**{_yn(b_m['gates_5_4']['gate3_full_pf_ge_1_25'])}**) | `{p_m['full_profit_factor']}` (**{_yn(p_m['gates_5_4']['gate3_full_pf_ge_1_25'])}**) | `>= 1,25` |",
        f"| **Pseudo-OOS `2025–2026`: CAGR / E1V cùng tỷ trọng / Chênh** | `{b_m['oos_25_26']['cagr_pct']:+.2f}%` / `{b_m['oos_25_26']['e1v_matched_cagr_pct']:+.2f}%` / `{b_m['oos_25_26']['excess_cagr_vs_matched_pp']:+.2f} đ%` | `{p_m['oos_25_26']['cagr_pct']:+.2f}%` / `{p_m['oos_25_26']['e1v_matched_cagr_pct']:+.2f}%` / `{p_m['oos_25_26']['excess_cagr_vs_matched_pp']:+.2f} đ%` | Chênh `>= -2,0 đ%/năm` |",
        f"| **Pseudo-OOS `2025–2026`: MaxDD / PF (Cổng 4)** | `{b_m['oos_25_26']['max_dd_pct']:.2f}%` / `{b_m['oos_25_26']['profit_factor']}` (**{_yn(b_m['gates_5_4']['gate4_oos_25_26'])}**) | `{p_m['oos_25_26']['max_dd_pct']:.2f}%` / `{p_m['oos_25_26']['profit_factor']}` (**{_yn(p_m['gates_5_4']['gate4_oos_25_26'])}**) | `MaxDD >= -18%` & `PF >= 1,10` |",
        f"| **Ma sát TB/quý (Max/quý) & % LN gộp (Cổng 5)** | `{b_m['friction']['avg_quarterly_friction_pct_nav']:.2f}%` (max `{b_m['friction']['max_quarterly_friction_pct_nav']:.2f}%`) / `{b_m['friction']['friction_pct_of_gross_profit']}%` (**{_yn(b_m['gates_5_4']['gate5_friction_le_3pct_q'])}**) | `{p_m['friction']['avg_quarterly_friction_pct_nav']:.2f}%` (max `{p_m['friction']['max_quarterly_friction_pct_nav']:.2f}%`) / `{p_m['friction']['friction_pct_of_gross_profit']}%` (**{_yn(p_m['gates_5_4']['gate5_friction_le_3pct_q'])}**) | `<= 3,0% NAV/quý` (hoặc `<= 35%` LN gộp) |",
        f"| **Số vòng lệnh / Win rate / Tỷ trọng CP TB** | `{b_m['trades_closed']}` / `{b_m['win_rate_pct']:.1f}%` / `{b_m['avg_equity_weight_pct']:.1f}%` | `{p_m['trades_closed']}` / `{p_m['win_rate_pct']:.1f}%` / `{p_m['avg_equity_weight_pct']:.1f}%` | — |",
        f"| **KẾT LUẬN GO / NO-GO** | **`{b_m['gates_5_4']['overall_verdict']}`** | **`{p_m['gates_5_4']['overall_verdict']}`** | Đạt cả 5/5 cổng |",
        "",
        "## 2. Phân rã hiệu suất theo từng năm (2022–2026)",
        "",
    ]

    for strat_label, m in [("v1.0-breakout", b_m), ("v1.0-pullback", p_m)]:
        lines.extend(
            [
                f"### `{strat_label}`",
                "| Năm | LN Chiến lược | LN `E1VFVN30` cùng tỷ trọng | LN `E1VFVN30` 100% | MaxDD năm | Tỷ trọng CP TB | Số lệnh đóng | PF |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for yr, yd in m["yearly"].items():
            lines.append(
                f"| {yr} | `{yd['strat_ret_pct']:+.2f}%` | `{yd['e1v_matched_ret_pct']:+.2f}%` | "
                f"`{yd['e1v_100_ret_pct']:+.2f}%` | `{yd['max_dd_pct']:.2f}%` | "
                f"`{yd['avg_eq_weight_pct']:.1f}%` | `{yd['trades_closed']}` | `{yd['profit_factor']}` |"
            )
        lines.append(
            f"- Trạng thái Ngắt mạch (số phiên): `{json.dumps(m['cb_sessions_breakdown'], ensure_ascii=False)}`"
        )
        lines.append(
            f"- Lý do thoát lệnh: `{json.dumps(m['exit_breakdown'], ensure_ascii=False)}` | Tất toán mã rời sàn: `{m['delisted_forced_exits']}`"
        )
        lines.append("")

    if supabase_stats:
        lines.extend(
            [
                "## 3. Đồng bộ Supabase (`SỰ_THẬT`)",
                f"- Thị trường: `{supabase_stats['market']['price_rows_upserted']:,}` dòng giá, `{supabase_stats['market']['factor_intervals_inserted']:,}` khoảng `adj_factor`, `{supabase_stats['market']['corporate_events_inserted']:,}` sự kiện quyền.",
                f"- Dung lượng DB sau nạp: tổng `{supabase_stats['db_size']}` (schema `trading`: `{supabase_stats['trading_schema_size']}` / giới hạn `500 MB` Free Tier).",
                f"- Bản ghi chiến lược đã đẩy: `{json.dumps(supabase_stats['portfolios'], ensure_ascii=False)}`.",
                "",
            ]
        )

    text = "\n".join(lines)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(text, encoding="utf-8")
    return text


def format_telegram_summary(
    dataset_meta: dict[str, Any],
    results: dict[str, dict[str, Any]],
    supabase_stats: dict[str, Any] | None,
) -> str:
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    lines = [
        f"[BƯỚC 2 - BACKTEST 5 NĂM 2022-2026] KẾT QUẢ GO/NO-GO ({now_str})",
        f"- Rổ động HOSE (ADTV20>=50 tỷ): {dataset_meta['qualified_stocks_count']} mã (gồm {len(dataset_meta['qualified_delisted_or_left_hose'])} mã rời sàn/hủy NY) + VNINDEX + E1VFVN30.",
        f"- E1VFVN30 (100% CP): CAGR {results['v1.0-breakout']['metrics']['e1v_100_cagr_pct']:+.2f}%/năm | MaxDD {results['v1.0-breakout']['metrics']['e1v_100_max_dd_pct']:.2f}%.",
        "",
    ]
    for strat in ("v1.0-breakout", "v1.0-pullback"):
        m = results[strat]["metrics"]
        g = m["gates_5_4"]
        oos = m["oos_25_26"]
        fr = m["friction"]
        lines.extend(
            [
                f"▶ {strat}: {g['overall_verdict']}",
                f"  • NAV cuối: {m['final_nav_vnd']:,.0f} VND (CAGR {m['full_cagr_pct']:+.2f}% vs E1V cùng tỷ trọng {m['e1v_matched_cagr_pct']:+.2f}%, chênh {m['excess_cagr_vs_matched_pp']:+.2f} đ%, Calmar chênh {m['calmar_diff_vs_matched']:+.3f}) -> C1: {'ĐẠT' if g['gate1_excess_or_calmar'] else 'TRƯỢT'}",
                f"  • MaxDD 22-26: {m['full_max_dd_pct']:.2f}% -> C2: {'ĐẠT' if g['gate2_full_maxdd_ge_neg18'] else 'TRƯỢT'} | PF: {m['full_profit_factor']} ({m['trades_closed']} lệnh, WR {m['win_rate_pct']:.1f}%) -> C3: {'ĐẠT' if g['gate3_full_pf_ge_1_25'] else 'TRƯỢT'}",
                f"  • OOS 25-26: CAGR {oos['cagr_pct']:+.2f}% (vs E1V {oos['e1v_matched_cagr_pct']:+.2f}%, chênh {oos['excess_cagr_vs_matched_pp']:+.2f} đ%), MaxDD {oos['max_dd_pct']:.2f}%, PF {oos['profit_factor']} -> C4: {'ĐẠT' if g['gate4_oos_25_26'] else 'TRƯỢT'}",
                f"  • Ma sát: TB {fr['avg_quarterly_friction_pct_nav']:.2f}% NAV/quý (max {fr['max_quarterly_friction_pct_nav']:.2f}%) -> C5: {'ĐẠT' if g['gate5_friction_le_3pct_q'] else 'TRƯỢT'}",
                "",
            ]
        )
    if supabase_stats:
        lines.append(
            f"Supabase: Đã đẩy {supabase_stats['market']['price_rows_upserted']:,} dòng giá + 2 sổ backtest | DB: {supabase_stats['db_size']} (trading: {supabase_stats['trading_schema_size']})."
        )
    lines.append("Dừng chờ bạn duyệt Go/No-Go trước Bước 3 (Google Sheets & Notion).")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy Bước 2 Backtest 5 năm 2022–2026 (v2.4)")
    parser.add_argument("--cache-path", default=str(DEFAULT_CACHE_PATH))
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--local-only", action="store_true", help="Chỉ chạy backtest cục bộ, chưa đẩy Supabase/Telegram")
    parser.add_argument("--skip-market-upload", action="store_true", help="Bỏ qua nạp bảng giá, chỉ đẩy kết quả backtest")
    parser.add_argument("--skip-telegram", action="store_true")
    args = parser.parse_args()

    load_env_file(args.env_file)
    dataset = build_or_load_dataset(cache_path=Path(args.cache_path))

    cal_dates: list[str] = dataset["calendar_dates"]
    d2i = {d: i for i, d in enumerate(cal_dates)}
    vn_bars = prepare_symbol_bars(dataset["vnindex"], d2i, multiplier=1.0)
    e1v_bars = prepare_symbol_bars(dataset["e1vfvn30"], d2i, multiplier=1000.0)
    stock_bars = {
        sym: prepare_symbol_bars(rows, d2i, multiplier=1000.0)
        for sym, rows in dataset["stocks"].items()
    }
    sector_map = {
        sym: m.get("icb_sector_l2") or "Khác"
        for sym, m in dataset["instruments"].items()
    }

    results: dict[str, dict[str, Any]] = {}
    for strat in ("v1.0-breakout", "v1.0-pullback"):
        t0 = time.perf_counter()
        res = run_strategy_backtest(
            strategy_name=strat,
            calendar_dates=cal_dates,
            vnindex_bars=vn_bars,
            e1v_bars=e1v_bars,
            stock_bars=stock_bars,
            sector_map=sector_map,
            backtest_start="2022-01-01",
            initial_cash_vnd=INITIAL_CASH_VND,
        )
        results[strat] = res
        print(
            f"[Backtest] {strat} hoàn tất trong {time.perf_counter() - t0:.2f}s -> "
            f"{res['metrics']['gates_5_4']['overall_verdict']}",
            flush=True,
        )

    supabase_stats: dict[str, Any] | None = None
    if not args.local_only:
        import psycopg  # type: ignore

        dsn = (os.environ.get("SUPABASE_WRITER_URL") or "").strip()
        if not dsn:
            raise RuntimeError("Thiếu SUPABASE_WRITER_URL trong .env")

        with psycopg.connect(dsn, autocommit=False) as conn:
            market_stats = (
                {"price_rows_upserted": 0, "factor_intervals_inserted": 0, "corporate_events_inserted": 0}
                if args.skip_market_upload
                else upload_market_data_to_supabase(conn, dataset)
            )
            port_stats = {}
            for strat in ("v1.0-breakout", "v1.0-pullback"):
                port_stats[strat] = upload_backtest_result_to_supabase(conn, results[strat])
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                      pg_size_pretty(pg_database_size(current_database())),
                      pg_size_pretty(COALESCE(SUM(pg_total_relation_size(format('%I.%I', schemaname, tablename))), 0))
                    FROM pg_tables WHERE schemaname = 'trading';
                    """
                )
                db_size, trading_size = cur.fetchone()
            supabase_stats = {
                "market": market_stats,
                "portfolios": port_stats,
                "db_size": db_size,
                "trading_schema_size": trading_size,
            }

    report_md = write_markdown_report(dataset["meta"], results, supabase_stats)
    print("\n" + report_md)

    if not args.local_only and not args.skip_telegram:
        tg_msg = render_step2_backtest_html(dataset["meta"], results, supabase_stats)
        sent = send_telegram_message(tg_msg, parse_mode="HTML", env_path=args.env_file)
        print(f"\nTelegram: Đã gửi thành công {len(sent)} đoạn báo cáo HTML Bước 2.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
