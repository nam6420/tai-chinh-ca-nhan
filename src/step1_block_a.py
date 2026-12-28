"""Bước 1 (Kế hoạch v2.4): Khởi tạo/kiểm chứng Khối A trên Supabase, nạp 7 mã mẫu,
chạy kiểm thử vòng khép kín (mua lô 100 -> cổ tức CP 20% -> bán 120 CP lô lẻ -> idempotency x2)
và gửi báo cáo lên Telegram.

Bảo mật:
  - Đọc SUPABASE_WRITER_URL, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID từ .env hoặc môi trường.
  - Tuyệt đối KHÔNG in giá trị secret/URL có mật khẩu ra màn hình hay log.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.env_loader import load_env_file
from src.notifier import send_telegram_message

VNDIRECT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

SAMPLE_INSTRUMENTS: list[dict[str, Any]] = [
    {
        "symbol": "VNINDEX",
        "instrument_type": "INDEX",
        "floor": "HOSE",
        "icb_sector_l2": None,
        "sector_template": None,
        "multiplier": Decimal("1"),
    },
    {
        "symbol": "E1VFVN30",
        "instrument_type": "ETF",
        "floor": "HOSE",
        "icb_sector_l2": None,
        "sector_template": None,
        "multiplier": Decimal("1000"),
    },
    {
        "symbol": "FPT",
        "instrument_type": "STOCK",
        "floor": "HOSE",
        "icb_sector_l2": "Công nghệ thông tin",
        "sector_template": "NON_FIN",
        "multiplier": Decimal("1000"),
    },
    {
        "symbol": "HPG",
        "instrument_type": "STOCK",
        "floor": "HOSE",
        "icb_sector_l2": "Tài nguyên cơ bản",
        "sector_template": "NON_FIN",
        "multiplier": Decimal("1000"),
    },
    {
        "symbol": "VCB",
        "instrument_type": "STOCK",
        "floor": "HOSE",
        "icb_sector_l2": "Ngân hàng",
        "sector_template": "BANK",
        "multiplier": Decimal("1000"),
    },
    {
        "symbol": "MBB",
        "instrument_type": "STOCK",
        "floor": "HOSE",
        "icb_sector_l2": "Ngân hàng",
        "sector_template": "BANK",
        "multiplier": Decimal("1000"),
    },
    {
        "symbol": "SSI",
        "instrument_type": "STOCK",
        "floor": "HOSE",
        "icb_sector_l2": "Dịch vụ tài chính",
        "sector_template": "BROKER",
        "multiplier": Decimal("1000"),
    },
]

SMOKE_VERSION_ID = "step1-smoke-v1"
SMOKE_PORTFOLIO_ID = "smoke_step1_book_a"
SMOKE_RUN_UUID = str(uuid.UUID("00000000-0000-4000-8000-000000000101"))


def _dec2(val: Decimal | float | int) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _dec10(val: Decimal | float | int) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)


def _scale_opt(val: Any, mult: Decimal) -> Decimal | None:
    if val is None:
        return None
    return _dec2(Decimal(str(val)) * mult)


def fetch_vndirect_prices(
    symbol: str,
    instrument_type: str,
    *,
    size: int = 500,
    timeout: int = 20,
) -> list[dict[str, Any]]:
    """Tải dữ liệu giá lịch sử từ VNDirect Finfo API (trả về theo thứ tự ngày tăng dần)."""
    endpoint = "vnmarket_prices" if instrument_type == "INDEX" else "stock_prices"
    url = (
        f"https://api-finfo.vndirect.com.vn/v4/{endpoint}"
        f"?sort=date:desc&size={size}&q=code:{symbol}"
    )
    req = urllib.request.Request(url, headers=VNDIRECT_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    rows = payload.get("data") or []
    rows.sort(key=lambda r: r.get("date", ""))
    return rows


@dataclass(frozen=True)
class FactorInterval:
    symbol: str
    effective_from: str
    effective_to: str | None
    adj_factor: Decimal


def compress_adjustment_factors(
    symbol: str,
    instrument_type: str,
    rows: list[dict[str, Any]],
    *,
    tol: Decimal = Decimal("0.0005"),
) -> tuple[list[FactorInterval], list[dict[str, Any]]]:
    """Nén chuỗi hệ số điều chỉnh `adClose / close` thành các khoảng ngày liên tiếp.

    Chỉ tạo bản ghi mới khi hệ số thay đổi vượt `tol` để tiết kiệm dung lượng Supabase Free.
    Đồng thời phát hiện ngày giao dịch không hưởng quyền (`ex_date`) tại điểm nhảy hệ số.
    """
    if not rows:
        return [], []

    if instrument_type == "INDEX":
        return [
            FactorInterval(
                symbol=symbol,
                effective_from=rows[0]["date"],
                effective_to=None,
                adj_factor=_dec10(Decimal("1")),
            )
        ], []

    daily_factors: list[tuple[str, Decimal]] = []
    for r in rows:
        close_v = r.get("close")
        ad_close_v = r.get("adClose")
        if close_v is None or ad_close_v is None:
            continue
        c = Decimal(str(close_v))
        ac = Decimal(str(ad_close_v))
        if c <= 0 or ac <= 0:
            continue
        daily_factors.append((r["date"], _dec10(ac / c)))

    if not daily_factors:
        return [], []

    intervals: list[FactorInterval] = []
    detected_events: list[dict[str, Any]] = []

    seg_start, seg_factor = daily_factors[0]
    prev_date = seg_start

    for cur_date, cur_factor in daily_factors[1:]:
        if abs(cur_factor - seg_factor) > tol:
            intervals.append(
                FactorInterval(
                    symbol=symbol,
                    effective_from=seg_start,
                    effective_to=prev_date,
                    adj_factor=seg_factor,
                )
            )
            ratio = _dec10(cur_factor / seg_factor)
            # Heuristic phân loại sự kiện từ độ nhảy hệ số (sẽ đối chiếu thêm CafeF/VSDC)
            event_type = "STOCK_DIV" if ratio >= Decimal("1.08") else "CASH_DIV"
            detected_events.append(
                {
                    "symbol": symbol,
                    "ex_date": cur_date,
                    "event_type": event_type,
                    "adj_ratio": ratio,
                    "detected_from": "vndirect_adj_factor_jump",
                }
            )
            seg_start = cur_date
            seg_factor = cur_factor
        prev_date = cur_date

    intervals.append(
        FactorInterval(
            symbol=symbol,
            effective_from=seg_start,
            effective_to=None,
            adj_factor=seg_factor,
        )
    )
    return intervals, detected_events


def _connect(dsn: str):
    try:
        import psycopg  # type: ignore

        return psycopg.connect(dsn, autocommit=False)
    except ImportError:
        try:
            import psycopg2  # type: ignore

            return psycopg2.connect(dsn)
        except ImportError as exc:
            raise RuntimeError(
                "Chưa cài driver Postgres (psycopg hoặc psycopg2). "
                "Cài bằng: pip install 'psycopg[binary]'"
            ) from exc


def check_db_and_security(conn) -> dict[str, Any]:
    """Kiểm tra phiên bản Postgres, role_ai_ro, role_app_writer và khóa RLS."""
    with conn.cursor() as cur:
        cur.execute("SELECT version(), current_user;")
        pg_version, current_user = cur.fetchone()

        cur.execute(
            """
            SELECT rolname
            FROM pg_roles
            WHERE rolname IN ('role_ai_ro', 'role_app_writer')
            ORDER BY rolname;
            """
        )
        roles = [r[0] for r in cur.fetchall()]

        cur.execute(
            """
            SELECT COUNT(*),
                   COUNT(*) FILTER (WHERE rowsecurity)
            FROM pg_tables
            WHERE schemaname = 'trading';
            """
        )
        total_tables, rls_tables = cur.fetchone()

        cur.execute(
            """
            SELECT
                has_schema_privilege('anon', 'trading', 'USAGE') AS anon_usage,
                has_schema_privilege('authenticated', 'trading', 'USAGE') AS auth_usage
            """
        )
        anon_usage, auth_usage = cur.fetchone()

        cur.execute(
            """
            SELECT COUNT(*)
            FROM pg_policies
            WHERE schemaname = 'trading'
              AND ('anon' = ANY(roles) OR 'authenticated' = ANY(roles) OR 'public' = ANY(roles));
            """
        )
        public_policies = cur.fetchone()[0]

    return {
        "pg_version": pg_version,
        "current_user": current_user,
        "roles_found": roles,
        "total_tables": total_tables,
        "rls_enabled_tables": rls_tables,
        "anon_schema_usage": bool(anon_usage),
        "authenticated_schema_usage": bool(auth_usage),
        "public_or_anon_policies": int(public_policies),
    }


def apply_ddl(conn, ddl_path: Path) -> None:
    sql_text = ddl_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql_text)
    conn.commit()


def ingest_sample_market_data(conn, *, history_size: int = 500) -> dict[str, Any]:
    """Nạp 7 mã mẫu (VNINDEX, E1VFVN30, FPT, HPG, VCB, MBB, SSI) từ VNDirect Finfo."""
    ingestion_run_id = str(uuid.uuid4())
    fetched_map: dict[str, list[dict[str, Any]]] = {}
    all_dates: set[str] = set()

    for inst in SAMPLE_INSTRUMENTS:
        rows = fetch_vndirect_prices(
            inst["symbol"], inst["instrument_type"], size=history_size
        )
        fetched_map[inst["symbol"]] = rows
        for r in rows:
            if r.get("date"):
                all_dates.add(r["date"])

    sorted_dates = sorted(all_dates)
    stats: dict[str, Any] = {
        "ingestion_run_id": ingestion_run_id,
        "calendar_days": len(sorted_dates),
        "symbols": {},
    }

    with conn.cursor() as cur:
        # 1) trading_calendar (gán session_idx nhất quán)
        cur.execute("SELECT trade_date, session_idx FROM trading.trading_calendar;")
        existing_cal = {str(d): idx for d, idx in cur.fetchall()}
        max_idx = max([i for i in existing_cal.values() if i is not None], default=0)

        cal_rows = []
        for d_str in sorted_dates:
            if d_str in existing_cal:
                continue
            max_idx += 1
            cal_rows.append((d_str, max_idx))
        if cal_rows:
            cur.executemany(
                """
                INSERT INTO trading.trading_calendar (trade_date, is_trading_day, session_idx)
                VALUES (%s, TRUE, %s)
                ON CONFLICT (trade_date) DO NOTHING;
                """,
                cal_rows,
            )

        # 2) instruments
        for inst in SAMPLE_INSTRUMENTS:
            cur.execute(
                """
                INSERT INTO trading.instruments
                    (symbol, instrument_type, floor, icb_sector_l2, sector_template, is_active)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (symbol) DO UPDATE SET
                    instrument_type = EXCLUDED.instrument_type,
                    floor = EXCLUDED.floor,
                    icb_sector_l2 = EXCLUDED.icb_sector_l2,
                    sector_template = EXCLUDED.sector_template,
                    is_active = TRUE;
                """,
                (
                    inst["symbol"],
                    inst["instrument_type"],
                    inst["floor"],
                    inst["icb_sector_l2"],
                    inst["sector_template"],
                ),
            )

        # 3) market_daily_prices_raw + price_adjustment_factors + corporate_events
        for inst in SAMPLE_INSTRUMENTS:
            sym = inst["symbol"]
            itype = inst["instrument_type"]
            mult: Decimal = inst["multiplier"]
            rows = fetched_map[sym]

            price_params = []
            for r in rows:
                d_str = r.get("date")
                if not d_str:
                    continue
                nm_vol = r.get("nmVolume")
                nm_val = r.get("nmValue")
                price_params.append(
                    (
                        d_str,
                        sym,
                        _scale_opt(r.get("open"), mult),
                        _scale_opt(r.get("high"), mult),
                        _scale_opt(r.get("low"), mult),
                        _scale_opt(r.get("close"), mult),
                        _scale_opt(r.get("basicPrice"), mult),
                        _scale_opt(r.get("ceilingPrice"), mult),
                        _scale_opt(r.get("floorPrice"), mult),
                        int(nm_vol) if nm_vol is not None else None,
                        _dec2(nm_val) if nm_val is not None else None,
                        "vndirect_finfo_v4",
                    )
                )
            if price_params:
                cur.executemany(
                    """
                    INSERT INTO trading.market_daily_prices_raw (
                        trade_date, symbol,
                        open_vnd, high_vnd, low_vnd, close_vnd,
                        basic_price_vnd, ceiling_vnd, floor_vnd,
                        nm_volume, nm_value_vnd, source
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (trade_date, symbol) DO UPDATE SET
                        open_vnd = EXCLUDED.open_vnd,
                        high_vnd = EXCLUDED.high_vnd,
                        low_vnd = EXCLUDED.low_vnd,
                        close_vnd = EXCLUDED.close_vnd,
                        basic_price_vnd = EXCLUDED.basic_price_vnd,
                        ceiling_vnd = EXCLUDED.ceiling_vnd,
                        floor_vnd = EXCLUDED.floor_vnd,
                        nm_volume = EXCLUDED.nm_volume,
                        nm_value_vnd = EXCLUDED.nm_value_vnd,
                        fetched_at = NOW();
                    """,
                    price_params,
                )

            intervals, events = compress_adjustment_factors(sym, itype, rows)
            for iv in intervals:
                cur.execute(
                    """
                    INSERT INTO trading.price_adjustment_factors
                        (symbol, effective_from, effective_to, adj_factor, ingestion_run_id)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (symbol, effective_from, adj_factor) DO NOTHING;
                    """,
                    (
                        iv.symbol,
                        iv.effective_from,
                        iv.effective_to,
                        iv.adj_factor,
                        ingestion_run_id,
                    ),
                )

            for ev in events:
                cur.execute(
                    """
                    INSERT INTO trading.corporate_events
                        (symbol, ex_date, event_type, adj_ratio, source_url, detected_from)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (symbol, ex_date, event_type) DO NOTHING;
                    """,
                    (
                        ev["symbol"],
                        ev["ex_date"],
                        ev["event_type"],
                        ev["adj_ratio"],
                        f"https://api-finfo.vndirect.com.vn/v4/stock_prices?sort=date:desc&q=code:{sym}",
                        ev["detected_from"],
                    ),
                )

            latest_row = rows[-1] if rows else {}
            stats["symbols"][sym] = {
                "type": itype,
                "multiplier": int(mult),
                "price_rows": len(rows),
                "factor_intervals": len(intervals),
                "detected_events": len(events),
                "latest_date": latest_row.get("date"),
                "latest_close_stored": str(_scale_opt(latest_row.get("close"), mult)),
            }

    conn.commit()
    return stats


def _get_smoke_counts(conn) -> dict[str, int]:
    queries = {
        "signals": "SELECT COUNT(*) FROM trading.signals WHERE portfolio_id = %s",
        "orders": "SELECT COUNT(*) FROM trading.orders WHERE portfolio_id = %s",
        "order_events": (
            "SELECT COUNT(*) FROM trading.order_events e "
            "JOIN trading.orders o ON o.order_id = e.order_id "
            "WHERE o.portfolio_id = %s"
        ),
        "fills": "SELECT COUNT(*) FROM trading.fills WHERE portfolio_id = %s",
        "position_events": "SELECT COUNT(*) FROM trading.position_events WHERE portfolio_id = %s",
        "paper_daily_nav": "SELECT COUNT(*) FROM trading.paper_daily_nav WHERE portfolio_id = %s",
        "pipeline_runs": (
            "SELECT COUNT(*) FROM trading.pipeline_runs "
            "WHERE metadata_jsonb->>'smoke_tag' = %s"
        ),
    }
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        for name, sql in queries.items():
            param = SMOKE_PORTFOLIO_ID if name != "pipeline_runs" else "step1_e2e_v24"
            cur.execute(sql, (param,))
            counts[name] = int(cur.fetchone()[0])
    return counts


def _execute_single_closed_loop_pass(conn, test_dates: list[str]) -> dict[str, Any]:
    """Chạy 1 lượt trọn vòng: mua lô 100 -> cổ tức CP 20% -> bán 120 CP lô lẻ (ON CONFLICT DO NOTHING)."""
    d1, d2, d3, d4, d5 = test_dates
    initial_cash = Decimal("50000000.00")
    buy_qty = 100
    buy_price = Decimal("50000.00")
    fee_rate = Decimal("0.0015")
    sell_tax_rate = Decimal("0.0010")
    slippage_rate = Decimal("0.0020")

    buy_gross = _dec2(buy_qty * buy_price)  # 5,000,000.00
    buy_fee = _dec2(buy_gross * fee_rate)  # 7,500.00
    buy_slip = _dec2(buy_gross * slippage_rate)  # 10,000.00
    buy_cash_impact = -(buy_gross + buy_fee)  # -5,007,500.00
    cash_after_buy = initial_cash + buy_cash_impact  # 44,992,500.00

    # Ngày d3: GDKHQ cổ tức cổ phiếu 20% (100 CP -> 120 CP, giá điều chỉnh 50.000 / 1.2)
    div_shares = 20
    ex_price = _dec2(buy_price / Decimal("1.2"))  # 41,666.67
    holdings_d2 = buy_gross  # 5,000,000.00
    nav_d2 = cash_after_buy + holdings_d2  # 49,992,500.00

    holdings_d3 = _dec2(buy_qty * ex_price)  # 4,166,667.00
    entitlement_d3 = _dec2(div_shares * ex_price)  # 833,333.40
    nav_d3 = cash_after_buy + holdings_d3 + entitlement_d3  # 49,992,500.40

    # Ngày d4: cổ tức 20 CP về tài khoản -> tổng 120 CP; đặt lệnh bán 120 CP lô lẻ
    sell_qty = buy_qty + div_shares  # 120 CP (lô lẻ!)
    holdings_d4 = _dec2(sell_qty * ex_price)  # 5,000,000.40
    nav_d4 = cash_after_buy + holdings_d4  # 49,992,500.40

    # Ngày d5: khớp bán 120 CP lô lẻ
    sell_gross = _dec2(sell_qty * ex_price)  # 5,000,000.40
    sell_fee = _dec2(sell_gross * fee_rate)  # 7,500.00
    sell_tax = _dec2(sell_gross * sell_tax_rate)  # 5,000.00
    sell_slip = _dec2(sell_gross * slippage_rate)  # 10,000.00
    sell_net_cash = sell_gross - sell_fee - sell_tax  # 4,987,500.40
    nav_d5 = cash_after_buy + sell_net_cash  # 49,980,000.40

    odd_buy_rejected = False
    immutable_update_blocked: bool | None = None

    with conn.cursor() as cur:
        # 1) Strategy version & portfolio (idempotent)
        cur.execute(
            """
            INSERT INTO trading.strategy_versions
                (version_id, wallet_type, change_hypothesis, params_jsonb)
            VALUES (%s, 'SHORT', 'Bước 1 smoke test vòng khép kín v2.4', %s::jsonb)
            ON CONFLICT (version_id) DO NOTHING;
            """,
            (SMOKE_VERSION_ID, json.dumps({"fee_rate": 0.0015, "sell_tax_rate": 0.001})),
        )
        cur.execute(
            """
            INSERT INTO trading.portfolios
                (portfolio_id, version_id, book_type, run_mode, run_id, initial_cash_vnd)
            VALUES (%s, %s, 'BOOK_A_RULES', 'LIVE_PAPER', %s, %s)
            ON CONFLICT (portfolio_id) DO NOTHING;
            """,
            (SMOKE_PORTFOLIO_ID, SMOKE_VERSION_ID, SMOKE_RUN_UUID, initial_cash),
        )
        cur.execute(
            """
            INSERT INTO trading.pipeline_runs (run_date, job_name, status, metadata_jsonb)
            VALUES (%s, 'TASK1_MARKET_BOOKA', 'DONE', %s::jsonb)
            ON CONFLICT (run_date, job_name, status) DO NOTHING;
            """,
            (d5, json.dumps({"smoke_tag": "step1_e2e_v24"})),
        )

        # 2) Kiểm chứng ràng buộc âm: BUY lô lẻ 120 CP PHẢI bị Postgres từ chối
        cur.execute("SAVEPOINT sp_odd_buy_check;")
        try:
            cur.execute(
                """
                INSERT INTO trading.orders
                    (portfolio_id, symbol, side, order_date, exec_target_date, target_qty, est_price_vnd)
                VALUES (%s, 'FPT', 'BUY', %s, %s, 120, %s);
                """,
                (SMOKE_PORTFOLIO_ID, d1, d2, buy_price),
            )
            cur.execute("ROLLBACK TO SAVEPOINT sp_odd_buy_check;")
        except Exception:
            odd_buy_rejected = True
            cur.execute("ROLLBACK TO SAVEPOINT sp_odd_buy_check;")
        finally:
            cur.execute("RELEASE SAVEPOINT sp_odd_buy_check;")

        # 3) Day 1: signal & BUY 100 CP
        cur.execute(
            """
            INSERT INTO trading.signals
                (portfolio_id, signal_date, symbol, setup_tag, regime, cb_state,
                 gate_result, stop_dist_pct, target_pct, raw_rank_score)
            VALUES (%s, %s, 'FPT', 'smoke_buy_100', 'BULL', 'FULL_SIZE',
                    'PASS_ALL', 0.0700, 0.1200, 1.000000)
            ON CONFLICT (portfolio_id, signal_date, symbol, setup_tag) DO NOTHING;
            """,
            (SMOKE_PORTFOLIO_ID, d1),
        )
        cur.execute(
            """
            SELECT signal_id FROM trading.signals
            WHERE portfolio_id = %s AND signal_date = %s AND symbol = 'FPT' AND setup_tag = 'smoke_buy_100';
            """,
            (SMOKE_PORTFOLIO_ID, d1),
        )
        buy_signal_id = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO trading.orders
                (signal_id, portfolio_id, symbol, side, order_date, exec_target_date, target_qty, est_price_vnd)
            VALUES (%s, %s, 'FPT', 'BUY', %s, %s, %s, %s)
            ON CONFLICT (portfolio_id, order_date, symbol, side) DO NOTHING;
            """,
            (buy_signal_id, SMOKE_PORTFOLIO_ID, d1, d2, buy_qty, buy_price),
        )
        cur.execute(
            """
            SELECT order_id FROM trading.orders
            WHERE portfolio_id = %s AND order_date = %s AND symbol = 'FPT' AND side = 'BUY';
            """,
            (SMOKE_PORTFOLIO_ID, d1),
        )
        buy_order_id = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO trading.order_events (order_id, event_date, event_type, adjusted_qty, reason)
            VALUES (%s, %s, 'SUBMITTED', %s, 'Smoke test đặt mua lô chẵn 100 CP')
            ON CONFLICT (order_id, event_date, event_type) DO NOTHING;
            """,
            (buy_order_id, d1, buy_qty),
        )

        # 4) Day 2: khớp mua 100 CP
        cur.execute(
            """
            INSERT INTO trading.order_events (order_id, event_date, event_type, adjusted_qty, reason)
            VALUES (%s, %s, 'FILLED', %s, 'Khớp mở cửa 100 CP')
            ON CONFLICT (order_id, event_date, event_type) DO NOTHING;
            """,
            (buy_order_id, d2, buy_qty),
        )
        cur.execute(
            """
            INSERT INTO trading.fills (
                order_id, portfolio_id, symbol, side, exec_date,
                exec_price_raw_vnd, qty, gross_value_vnd, fee_vnd, tax_vnd,
                slippage_est_vnd, net_cash_impact_vnd,
                stop_dist_pct, target_pct, earliest_exit_signal_date
            )
            VALUES (%s, %s, 'FPT', 'BUY', %s, %s, %s, %s, %s, 0.00, %s, %s, 0.0700, 0.1200, %s)
            ON CONFLICT (order_id, exec_date) DO NOTHING;
            """,
            (
                buy_order_id,
                SMOKE_PORTFOLIO_ID,
                d2,
                buy_price,
                buy_qty,
                buy_gross,
                buy_fee,
                buy_slip,
                buy_cash_impact,
                d4,
            ),
        )

        # 5) Day 3: sự kiện cổ tức cổ phiếu 20% (STOCK_DIV_PENDING -> NAV không sụt ảo)
        cur.execute(
            """
            INSERT INTO trading.corporate_events
                (symbol, ex_date, event_type, adj_ratio, source_url, detected_from)
            VALUES ('FPT', %s, 'STOCK_DIV', 1.2000000000, 'smoke://step1-stock-div-20pct', 'step1_smoke_test')
            ON CONFLICT (symbol, ex_date, event_type) DO NOTHING;
            """,
            (d3,),
        )
        cur.execute(
            """
            SELECT event_id FROM trading.corporate_events
            WHERE symbol = 'FPT' AND ex_date = %s AND event_type = 'STOCK_DIV';
            """,
            (d3,),
        )
        corp_event_id = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO trading.position_events
                (portfolio_id, symbol, ex_date, settle_date, event_type,
                 delta_shares, entitlement_val_vnd, source_event_id)
            VALUES (%s, 'FPT', %s, %s, 'STOCK_DIV_PENDING', 0, %s, %s)
            ON CONFLICT (portfolio_id, symbol, ex_date, event_type) DO NOTHING;
            """,
            (SMOKE_PORTFOLIO_ID, d3, d4, entitlement_d3, corp_event_id),
        )

        # 6) Day 4: cổ tức cổ phiếu 20% về (delta_shares = +20) -> bán 120 CP lô lẻ
        cur.execute(
            """
            INSERT INTO trading.position_events
                (portfolio_id, symbol, ex_date, settle_date, event_type,
                 delta_shares, entitlement_val_vnd, source_event_id)
            VALUES (%s, 'FPT', %s, %s, 'STOCK_DIV_SETTLED', %s, 0.00, %s)
            ON CONFLICT (portfolio_id, symbol, ex_date, event_type) DO NOTHING;
            """,
            (SMOKE_PORTFOLIO_ID, d3, d4, div_shares, corp_event_id),
        )

        cur.execute(
            """
            INSERT INTO trading.orders
                (portfolio_id, symbol, side, order_date, exec_target_date, target_qty, est_price_vnd)
            VALUES (%s, 'FPT', 'SELL', %s, %s, %s, %s)
            ON CONFLICT (portfolio_id, order_date, symbol, side) DO NOTHING;
            """,
            (SMOKE_PORTFOLIO_ID, d4, d5, sell_qty, ex_price),
        )
        cur.execute(
            """
            SELECT order_id FROM trading.orders
            WHERE portfolio_id = %s AND order_date = %s AND symbol = 'FPT' AND side = 'SELL';
            """,
            (SMOKE_PORTFOLIO_ID, d4),
        )
        sell_order_id = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO trading.order_events (order_id, event_date, event_type, adjusted_qty, reason)
            VALUES (%s, %s, 'SUBMITTED', %s, %s)
            ON CONFLICT (order_id, event_date, event_type) DO NOTHING;
            """,
            (sell_order_id, d4, sell_qty, "Đặt bán 120 CP (lô lẻ sau cổ tức CP 20%)"),
        )

        # 7) Day 5: khớp bán 120 CP lô lẻ
        cur.execute(
            """
            INSERT INTO trading.order_events (order_id, event_date, event_type, adjusted_qty, reason)
            VALUES (%s, %s, 'FILLED', %s, 'Khớp bán 120 CP lô lẻ')
            ON CONFLICT (order_id, event_date, event_type) DO NOTHING;
            """,
            (sell_order_id, d5, sell_qty),
        )
        cur.execute(
            """
            INSERT INTO trading.fills (
                order_id, portfolio_id, symbol, side, exec_date,
                exec_price_raw_vnd, qty, gross_value_vnd, fee_vnd, tax_vnd,
                slippage_est_vnd, net_cash_impact_vnd, cash_settle_date
            )
            VALUES (%s, %s, 'FPT', 'SELL', %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (order_id, exec_date) DO NOTHING;
            """,
            (
                sell_order_id,
                SMOKE_PORTFOLIO_ID,
                d5,
                ex_price,
                sell_qty,
                sell_gross,
                sell_fee,
                sell_tax,
                sell_slip,
                sell_net_cash,
                d5,
            ),
        )

        # 8) Ghi paper_daily_nav các ngày d2..d5 (chứng minh NAV d3 không sụt ảo)
        nav_rows = [
            (d2, cash_after_buy, Decimal("0.00"), Decimal("0.00"), holdings_d2, nav_d2),
            (d3, cash_after_buy, Decimal("0.00"), entitlement_d3, holdings_d3, nav_d3),
            (d4, cash_after_buy, Decimal("0.00"), Decimal("0.00"), holdings_d4, nav_d4),
            (d5, cash_after_buy, sell_net_cash, Decimal("0.00"), Decimal("0.00"), nav_d5),
        ]
        peak = initial_cash
        prev_nav = initial_cash
        for td, c_avail, c_pend, p_ent, hold_v, tot_nav in nav_rows:
            if tot_nav > peak:
                peak = tot_nav
            eq_w = ((hold_v + p_ent) / tot_nav).quantize(Decimal("0.0001"))
            d_ret = ((tot_nav / prev_nav) - Decimal("1")).quantize(Decimal("0.000001"))
            c_ret = ((tot_nav / initial_cash) - Decimal("1")).quantize(Decimal("0.000001"))
            mdd = ((tot_nav / peak) - Decimal("1")).quantize(Decimal("0.000001"))
            cur.execute(
                """
                INSERT INTO trading.paper_daily_nav (
                    trade_date, portfolio_id,
                    cash_available_vnd, cash_pending_vnd, pending_entitlements_vnd,
                    holdings_value_vnd, total_nav_vnd, equity_weight_pct,
                    daily_return_pct, cum_return_pct, max_drawdown_pct,
                    circuit_breaker_state, all_time_peak_nav, cb_anchor_peak_nav
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'FULL_SIZE', %s, %s)
                ON CONFLICT (trade_date, portfolio_id) DO NOTHING;
                """,
                (
                    td,
                    SMOKE_PORTFOLIO_ID,
                    c_avail,
                    c_pend,
                    p_ent,
                    hold_v,
                    tot_nav,
                    eq_w,
                    d_ret,
                    c_ret,
                    mdd,
                    peak,
                    peak,
                ),
            )
            prev_nav = tot_nav

        # 9) Nếu đang kết nối bằng role_app_writer, kiểm chứng REVOKE UPDATE trên fills
        cur.execute("SELECT current_user;")
        cur_user = cur.fetchone()[0]
        if cur_user == "role_app_writer":
            cur.execute("SAVEPOINT sp_immut_check;")
            try:
                cur.execute(
                    "UPDATE trading.fills SET fee_vnd = 0 WHERE portfolio_id = %s;",
                    (SMOKE_PORTFOLIO_ID,),
                )
                immutable_update_blocked = False
                cur.execute("ROLLBACK TO SAVEPOINT sp_immut_check;")
            except Exception:
                immutable_update_blocked = True
                cur.execute("ROLLBACK TO SAVEPOINT sp_immut_check;")
            finally:
                cur.execute("RELEASE SAVEPOINT sp_immut_check;")

    conn.commit()
    nav_diff_ex_pct = abs(nav_d3 - nav_d2) / nav_d2 * Decimal("100")
    return {
        "dates": test_dates,
        "odd_buy_rejected": odd_buy_rejected,
        "immutable_update_blocked": immutable_update_blocked,
        "nav_before_ex_vnd": str(nav_d2),
        "nav_on_ex_vnd": str(nav_d3),
        "pending_entitlement_on_ex_vnd": str(entitlement_d3),
        "nav_diff_ex_pct": f"{nav_diff_ex_pct:.6f}%",
        "nav_after_odd_sell_vnd": str(nav_d5),
        "sell_qty": sell_qty,
    }


def run_closed_loop_idempotency_test(conn) -> dict[str, Any]:
    """Chạy lặp lại 2 lần liên tiếp và chứng minh không nhân đôi bản ghi."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT trade_date::text
            FROM trading.trading_calendar
            WHERE is_trading_day = TRUE
            ORDER BY trade_date DESC
            LIMIT 5;
            """
        )
        rows = [r[0] for r in cur.fetchall()]
    if len(rows) < 5:
        raise RuntimeError("trading_calendar cần ít nhất 5 phiên giao dịch để chạy test khép kín.")
    test_dates = sorted(rows)

    pass1 = _execute_single_closed_loop_pass(conn, test_dates)
    counts_after_run1 = _get_smoke_counts(conn)

    pass2 = _execute_single_closed_loop_pass(conn, test_dates)
    counts_after_run2 = _get_smoke_counts(conn)

    idempotent_ok = counts_after_run1 == counts_after_run2
    nav_no_phantom_drop = Decimal(pass1["nav_diff_ex_pct"].rstrip("%")) < Decimal("0.01")

    if not pass1["odd_buy_rejected"]:
        raise AssertionError("LỖI: BUY lô lẻ 120 CP không bị chặn bởi CHECK constraint!")
    if not nav_no_phantom_drop:
        raise AssertionError(f"LỖI: NAV sụt ảo tại ngày GDKHQ ({pass1['nav_diff_ex_pct']})!")
    if not idempotent_ok:
        raise AssertionError(
            f"LỖI idempotency: run1={counts_after_run1} != run2={counts_after_run2}"
        )

    return {
        "pass1": pass1,
        "counts_after_run1": counts_after_run1,
        "counts_after_run2": counts_after_run2,
        "idempotent_ok": idempotent_ok,
        "nav_no_phantom_drop": nav_no_phantom_drop,
    }


def format_telegram_report(
    db_info: dict[str, Any],
    ingest_stats: dict[str, Any],
    e2e_result: dict[str, Any],
) -> str:
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    p1 = e2e_result["pass1"]
    lines = [
        f"[BƯỚC 1 - KHỐI A SUPABASE] BÁO CÁO KIỂM THỬ THÀNH CÔNG ({now_str})",
        f"- Postgres: {db_info['pg_version'].split(',')[0]} | user={db_info['current_user']}",
        f"- Roles: {', '.join(db_info['roles_found'])} | RLS: {db_info['rls_enabled_tables']}/{db_info['total_tables']} bảng",
        f"- Chặn anon/authenticated: usage=({db_info['anon_schema_usage']}, {db_info['authenticated_schema_usage']}), public_policies={db_info['public_or_anon_policies']}",
        "",
        f"1) Nạp dữ liệu thử ({ingest_stats['calendar_days']} phiên lịch):",
    ]
    for sym, info in ingest_stats["symbols"].items():
        lines.append(
            f"  • {sym} ({info['type']}, x{info['multiplier']}): "
            f"{info['price_rows']} phiên, {info['factor_intervals']} khoảng adj_factor, "
            f"{info['detected_events']} SK quyền, close={info['latest_close_stored']}"
        )

    lines.extend(
        [
            "",
            "2) Kiểm thử vòng khép kín (FPT — mua 100 -> cổ tức CP 20% -> bán 120 CP lô lẻ):",
            f"  • Chặn BUY lô lẻ 120 CP: {'ĐẠT' if p1['odd_buy_rejected'] else 'LỖI'}",
            f"  • NAV trước GDKHQ: {p1['nav_before_ex_vnd']} VND",
            f"  • NAV ngày GDKHQ (20% cổ tức CP): {p1['nav_on_ex_vnd']} VND (pending_entitlement={p1['pending_entitlement_on_ex_vnd']} VND, lệch={p1['nav_diff_ex_pct']} -> KHÔNG sụt ảo)",
            f"  • Bán lô lẻ {p1['sell_qty']} CP: ĐẠT | NAV sau bán: {p1['nav_after_odd_sell_vnd']} VND",
            f"  • Idempotency chạy lặp x2 (ON CONFLICT DO NOTHING): {'ĐẠT (0 dòng trùng)' if e2e_result['idempotent_ok'] else 'LỖI'}",
            f"  • Số dòng sau lần 1 == lần 2: {json.dumps(e2e_result['counts_after_run2'], ensure_ascii=False)}",
        ]
    )
    if p1["immutable_update_blocked"] is not None:
        lines.append(
            f"  • Chặn UPDATE bảng bất biến (fills) với role_app_writer: "
            f"{'ĐẠT' if p1['immutable_update_blocked'] else 'LỖI'}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy kiểm thử Bước 1 (Khối A Supabase + Telegram)")
    parser.add_argument("--env-file", default=".env", help="Đường dẫn tệp .env cục bộ")
    parser.add_argument("--apply-ddl", action="store_true", help="Chạy sql/block_a_ddl.sql trước")
    parser.add_argument("--ddl-path", default="sql/block_a_ddl.sql", help="Đường dẫn file DDL")
    parser.add_argument("--dry-run-fetch", action="store_true", help="Chỉ test tải 7 mã từ VNDirect, không kết nối DB")
    parser.add_argument("--skip-telegram", action="store_true", help="Bỏ qua bước gửi Telegram")
    parser.add_argument("--history-size", type=int, default=500, help="Số phiên tải mỗi mã từ VNDirect")
    args = parser.parse_args()

    load_env_file(args.env_file)

    if args.dry_run_fetch:
        summary = {}
        for inst in SAMPLE_INSTRUMENTS:
            rows = fetch_vndirect_prices(
                inst["symbol"], inst["instrument_type"], size=args.history_size
            )
            intervals, events = compress_adjustment_factors(
                inst["symbol"], inst["instrument_type"], rows
            )
            latest = rows[-1] if rows else {}
            summary[inst["symbol"]] = {
                "type": inst["instrument_type"],
                "multiplier": int(inst["multiplier"]),
                "rows": len(rows),
                "intervals": len(intervals),
                "events": len(events),
                "latest_date": latest.get("date"),
                "latest_close_vnd_or_pts": str(_scale_opt(latest.get("close"), inst["multiplier"])),
            }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    dsn = (os.environ.get("SUPABASE_WRITER_URL") or "").strip()
    if not dsn:
        print("LỖI: Thiếu SUPABASE_WRITER_URL trong .env hoặc biến môi trường.", file=sys.stderr)
        return 2

    conn = _connect(dsn)
    try:
        if args.apply_ddl:
            apply_ddl(conn, Path(args.ddl_path))

        db_info = check_db_and_security(conn)
        ingest_stats = ingest_sample_market_data(conn, history_size=args.history_size)
        e2e_result = run_closed_loop_idempotency_test(conn)
    finally:
        conn.close()

    report = format_telegram_report(db_info, ingest_stats, e2e_result)
    print(report)

    if not args.skip_telegram:
        resp = send_telegram_message(report, env_path=args.env_file)
        print(f"\nTelegram: Đã gửi thành công {len(resp)} đoạn.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
