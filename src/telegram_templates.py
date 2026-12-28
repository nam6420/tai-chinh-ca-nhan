"""Mẫu báo cáo Telegram HTML gọn, dễ đọc trên điện thoại (Kế hoạch v2.4).

Quy chuẩn thiết kế:
  - Dùng `parse_mode="HTML"` (an toàn hơn MarkdownV2, chỉ cần `html.escape`).
  - Mỗi dòng 1 ý chính, số liệu in đậm, phân cấp bằng biểu tượng ✅ / ❌ / ⚠️.
  - Bảng `<pre>` rộng tối đa ~34 ký tự để không bị vỡ dòng trên màn hình điện thoại.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

SEP = "━━━━━━━━━━━━━━━━━━"


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=False)


def _fmt_vnd_trieu(vnd: float) -> str:
    return f"{vnd / 1_000_000:.2f} tr".replace(".", ",")


def _fmt_pct(val: float | None, *, signed: bool = True) -> str:
    if val is None:
        return "N/A"
    s = f"{val:+.2f}%" if signed else f"{val:.2f}%"
    return s.replace(".", ",")


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "N/A"
    return f"{val:.{decimals}f}".replace(".", ",")


def _badge(ok: bool) -> str:
    return "✅" if ok else "❌"


def render_step2_backtest_html(
    dataset_meta: dict[str, Any],
    results: dict[str, dict[str, Any]],
    supabase_stats: dict[str, Any] | None = None,
) -> str:
    """Mẫu báo cáo Bước 2 — Backtest 5 năm & Quyết định Go/No-Go."""
    now_str = datetime.now(timezone.utc).astimezone().strftime("%d/%m/%Y %H:%M %Z")
    b_m = results["v1.0-breakout"]["metrics"]
    p_m = results["v1.0-pullback"]["metrics"]

    b_go = b_m["gates_5_4"]["overall_verdict"] == "ĐẠT (GO)"
    p_go = p_m["gates_5_4"]["overall_verdict"] == "ĐẠT (GO)"
    overall_header = (
        "🟢 <b>CÓ CHIẾN LƯỢC ĐẠT GO</b>"
        if (b_go or p_go)
        else "🔴 <b>CẢ 2 CHIẾN LƯỢC TRƯỢT (NO-GO)</b>"
    )

    # Bảng so sánh siêu gọn (<= 34 ký tự/dòng cho điện thoại)
    table_lines = [
        "Chỉ tiêu     | Brkout | Pullbk",
        "-------------+--------+-------",
        f"NAV cuối(tr) | {b_m['final_nav_vnd']/1e6:6.2f} | {p_m['final_nav_vnd']/1e6:6.2f}",
        f"CAGR 22-26   | {b_m['full_cagr_pct']:+5.1f}% | {p_m['full_cagr_pct']:+5.1f}%",
        f"E1V cùng TT  | {b_m['e1v_matched_cagr_pct']:+5.1f}% | {p_m['e1v_matched_cagr_pct']:+5.1f}%",
        f"MaxDD 22-26  | {b_m['full_max_dd_pct']:5.1f}% | {p_m['full_max_dd_pct']:5.1f}%",
        f"Profit Fac.  | {b_m['full_profit_factor'] or 0:6.2f} | {p_m['full_profit_factor'] or 0:6.2f}",
        f"OOS 25-26 DD | {b_m['oos_25_26']['max_dd_pct']:5.1f}% | {p_m['oos_25_26']['max_dd_pct']:5.1f}%",
        f"OOS 25-26 PF | {b_m['oos_25_26']['profit_factor'] or 0:6.2f} | {p_m['oos_25_26']['profit_factor'] or 0:6.2f}",
        f"Ma sát/quý   | {b_m['friction']['avg_quarterly_friction_pct_nav']:5.2f}% | {p_m['friction']['avg_quarterly_friction_pct_nav']:5.2f}%",
        f"Số lệnh đóng | {b_m['trades_closed']:6d} | {p_m['trades_closed']:6d}",
        f"Tỷ lệ thắng  | {b_m['win_rate_pct']:5.1f}% | {p_m['win_rate_pct']:5.1f}%",
    ]
    compact_table = "\n".join(table_lines)

    # Bảng chấm 5 cổng Mục 5.4
    bg = b_m["gates_5_4"]
    pg = p_m["gates_5_4"]
    gates_block = "\n".join(
        [
            f"• C1 Vượt E1V (≥+2đ%/Calmar): {_badge(bg['gate1_excess_or_calmar'])} Brk | {_badge(pg['gate1_excess_or_calmar'])} Plb",
            f"• C2 MaxDD 22-26 (≥-18%):     {_badge(bg['gate2_full_maxdd_ge_neg18'])} Brk | {_badge(pg['gate2_full_maxdd_ge_neg18'])} Plb",
            f"• C3 Profit Factor (≥1,25):   {_badge(bg['gate3_full_pf_ge_1_25'])} Brk | {_badge(pg['gate3_full_pf_ge_1_25'])} Plb",
            f"• C4 Pseudo-OOS 25-26:        {_badge(bg['gate4_oos_25_26'])} Brk | {_badge(pg['gate4_oos_25_26'])} Plb",
            f"• C5 Ma sát (≤3% NAV/quý):    {_badge(bg['gate5_friction_le_3pct_q'])} Brk | {_badge(pg['gate5_friction_le_3pct_q'])} Plb",
        ]
    )

    # Phân rã theo năm siêu gọn
    yr_lines = ["Năm  | Brkout | Pullbk | E1V100", "-----+--------+--------+-------"]
    for yr in sorted(b_m["yearly"].keys()):
        by = b_m["yearly"][yr]["strat_ret_pct"]
        py = p_m["yearly"][yr]["strat_ret_pct"]
        ey = b_m["yearly"][yr]["e1v_100_ret_pct"]
        yr_lines.append(f"{yr} | {by:+5.1f}% | {py:+5.1f}% | {ey:+5.1f}%")
    yr_table = "\n".join(yr_lines)

    parts = [
        "📊 <b>BƯỚC 2 — BACKTEST 5 NĂM (2022–2026)</b>",
        f"<i>Chốt dữ liệu: {_esc(now_str)}</i>",
        SEP,
        overall_header,
        f"• <code>v1.0-breakout</code>: <b>{_esc(bg['overall_verdict'])}</b> ({_fmt_vnd_trieu(b_m['final_nav_vnd'])}, {_fmt_pct(b_m['full_total_ret_pct'])})",
        f"• <code>v1.0-pullback</code>: <b>{_esc(pg['overall_verdict'])}</b> ({_fmt_vnd_trieu(p_m['final_nav_vnd'])}, {_fmt_pct(p_m['full_total_ret_pct'])})",
        f"• Mốc <code>E1VFVN30</code> 100% CP: CAGR <b>{_fmt_pct(b_m['e1v_100_cagr_pct'])}</b> | MaxDD <b>{_fmt_pct(b_m['e1v_100_max_dd_pct'], signed=False)}</b>",
        "",
        "<b>1. Bảng so sánh (vốn gốc 50,0 tr)</b>",
        f"<pre>{_esc(compact_table)}</pre>",
        "",
        "<b>2. Chấm 5 ngưỡng Go/No-Go (Mục 5.4)</b>",
        gates_block,
        "",
        "<b>3. Lợi nhuận theo từng năm (%)</b>",
        f"<pre>{_esc(yr_table)}</pre>",
        "",
        "<b>4. Dữ liệu &amp; Độ phủ</b>",
        f"• Rổ động HOSE (ADTV20 ≥ 50 tỷ): <b>{dataset_meta['qualified_stocks_count']}</b> mã",
        f"• Mã rời sàn/hủy NY có trong mẫu: <b>{len(dataset_meta['qualified_delisted_or_left_hose'])}</b> mã (FLC, ROS, ITA, HBC, BCG...)",
    ]

    if supabase_stats:
        parts.extend(
            [
                f"• Supabase: đã nạp <b>{supabase_stats['market']['price_rows_upserted']:,}</b> dòng giá + 2 sổ backtest".replace(",", "."),
                f"• Dung lượng DB: <b>{_esc(supabase_stats['db_size'])}</b> (schema trading: <b>{_esc(supabase_stats['trading_schema_size'])}</b> / 500 MB)",
            ]
        )

    parts.extend(
        [
            SEP,
            "⏸ <b>Dừng chờ duyệt Go/No-Go</b> trước Bước 3 (Google Sheets &amp; Notion).",
        ]
    )
    return "\n".join(parts)


def render_daily_brief_html(
    *,
    trade_date: str,
    regime: str,
    cb_state: str,
    nav_a_vnd: float,
    nav_b_vnd: float,
    book_a_orders: list[str],
    book_b_orders: list[str],
    highlights: list[str] | None = None,
) -> str:
    """Mẫu DAILY BRIEF (< 15 dòng) chuẩn bị sẵn cho Bước 4."""
    lines = [
        f"📌 <b>DAILY BRIEF — {_esc(trade_date)}</b>",
        SEP,
        f"• Thị trường: <b>{_esc(regime)}</b> | Ngắt mạch: <b>{_esc(cb_state)}</b>",
        f"• NAV Sổ A: <b>{_fmt_vnd_trieu(nav_a_vnd)}</b> | Sổ B: <b>{_fmt_vnd_trieu(nav_b_vnd)}</b>",
        f"• Lệnh Sổ A (09:00 mai): {_esc(', '.join(book_a_orders) if book_a_orders else 'Không có')}",
        f"• Lệnh Sổ B (09:00 mai): {_esc(', '.join(book_b_orders) if book_b_orders else 'Không có')}",
    ]
    if highlights:
        lines.append("")
        lines.append("<b>Điểm cần chú ý:</b>")
        for h in highlights[:3]:
            lines.append(f"• {_esc(h)}")
    return "\n".join(lines)
