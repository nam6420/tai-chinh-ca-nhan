# Báo cáo Bước 2 — Backtest 5 năm Ví 2 (2022–2026) & Đánh giá Go/No-Go (v2.4)

- **Chốt dữ liệu lúc:** `2026-12-28 10:26 +07`
- **Khoảng dữ liệu:** Nạp warm-up từ `2021-07-01`, chạy Backtest `2022-01-01 .. 2026-12-28` (`1371` phiên lịch sử HOSE).
- **Nguồn dữ liệu (`SỰ_THẬT`):** VNDirect Finfo API (`v4/vnmarket_prices`, `v4/stock_prices`, `v4/stocks`, `v4/industry_classification`).
- **Rổ động HOSE (`ADTV20 >= 50 tỷ VND`):** Đã quét `785` mã ứng viên HOSE qua `67` lát cắt tháng (`0` lỗi API), lọc được **`174` cổ phiếu HOSE** từng đạt `ADTV20 >= 50 tỷ VND` trong `2022–2026` (cộng `VNINDEX` và `E1VFVN30`).
- **Độ phủ mã hủy niêm yết / rời sàn HOSE (`SỰ_THẬT` / `CHƯA_BIẾT`):** Đã thu thập được **`11` mã thanh khoản cao rời HOSE/hủy niêm yết** (`AMD, BCG, FLC, HAI, HBC, HNG, ITA, PSH, ROS, SJF, TCD`) trên tổng `50` mã rời HOSE trong mẫu. Tỷ lệ mã niêm yết và hủy niêm yết hoàn toàn nằm gọn giữa 2 lát cắt tháng (nếu có) hoặc thiếu lịch sử trên VNDirect: **`CHƯA_BIẾT`** (cần đối chiếu danh sách công bố hủy niêm yết gốc của HOSE nếu muốn đo tuyệt đối).
- **Vốn mô phỏng & ma sát:** `50.000.000 VND`; phí `0,15%/chiều`, thuế bán `0,10%`, trượt giá `0,20%/chiều`, thuế cổ tức tiền mặt `5%`; chặn mở cửa trần (BUY) và mở cửa sàn (SELL); T+2,5; lô 100 khi BUY, cho phép bán lô lẻ; 3 mốc đỉnh Ngắt mạch; `stop_dist_pct = clamp(2×ATR14/ad_close, 4%, 7%)` đóng băng từ `signal_date`.

## 1. Bảng tổng hợp hiệu suất & Chấm 5 ngưỡng Go/No-Go (Mục 5.4)

| Chỉ tiêu | `v1.0-breakout` | `v1.0-pullback` | Ngưỡng ĐẠT (Mục 5.4) |
|---|---:|---:|---|
| **NAV cuối kỳ (`2026-12-28`)** | `29,020,711` VND | `36,443,783` VND | Vốn gốc `50.000.000` VND |
| **Tổng lợi nhuận 2022–2026** | `-41.96%` | `-27.11%` | — |
| **CAGR Chiến lược (2022–2026)** | `-10.35%/năm` | `-6.15%/năm` | — |
| **CAGR `E1VFVN30` cùng tỷ trọng** | `+1.81%/năm` | `+1.13%/năm` | — |
| **CAGR `E1VFVN30` 100% cổ phiếu** | `+2.83%/năm` | `+2.83%/năm` | Tham chiếu Buy & Hold |
| **Chênh lệch CAGR vs `E1VFVN30` cùng tỷ trọng** | `-12.16 đ%/năm` | `-7.29 đ%/năm` | `>= +2,0 đ%/năm` (hoặc Calmar `>= +0,20`) |
| **Calmar (Chiến lược / E1V cùng tỷ trọng / Chênh)** | `-0.241` / `0.156` / `-0.397` | `-0.192` / `0.117` / `-0.310` | Chênh `>= +0,20` |
| **Cổng 1 (Vượt trội 2022–2026)** | **TRƯỢT** | **TRƯỢT** | CAGR `>= +2,0 đ%` hoặc Calmar `>= +0,20` |
| **Max Drawdown 2022–2026 (Cổng 2)** | `-43.01%` (**TRƯỢT**) | `-32.00%` (**TRƯỢT**) | `>= -18,0%` (E1V 100%: `-42.21%`) |
| **Profit Factor 2022–2026 (Cổng 3)** | `0.497` (**TRƯỢT**) | `0.694` (**TRƯỢT**) | `>= 1,25` |
| **Pseudo-OOS `2025–2026`: CAGR / E1V cùng tỷ trọng / Chênh** | `-9.75%` / `+1.38%` / `-11.13 đ%` | `-1.91%` / `+2.20%` / `-4.11 đ%` | Chênh `>= -2,0 đ%/năm` |
| **Pseudo-OOS `2025–2026`: MaxDD / PF (Cổng 4)** | `-21.27%` / `0.523` (**TRƯỢT**) | `-13.50%` / `0.913` (**TRƯỢT**) | `MaxDD >= -18%` & `PF >= 1,10` |
| **Ma sát TB/quý (Max/quý) & % LN gộp (Cổng 5)** | `0.96%` (max `2.44%`) / `None%` (**ĐẠT**) | `0.95%` (max `2.67%`) / `None%` (**ĐẠT**) | `<= 3,0% NAV/quý` (hoặc `<= 35%` LN gộp) |
| **Số vòng lệnh / Win rate / Tỷ trọng CP TB** | `186` / `30.1%` / `22.9%` | `212` / `30.2%` / `25.9%` | — |
| **KẾT LUẬN GO / NO-GO** | **`TRƯỢT (NO-GO)`** | **`TRƯỢT (NO-GO)`** | Đạt cả 5/5 cổng |

## 2. Phân rã hiệu suất theo từng năm (2022–2026)

### `v1.0-breakout`
| Năm | LN Chiến lược | LN `E1VFVN30` cùng tỷ trọng | LN `E1VFVN30` 100% | MaxDD năm | Tỷ trọng CP TB | Số lệnh đóng | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2022 | `-16.83%` | `-6.19%` | `-33.86%` | `-16.83%` | `15.0%` | `29` | `0.27` |
| 2023 | `-3.42%` | `+7.16%` | `+12.12%` | `-7.71%` | `31.7%` | `40` | `0.84` |
| 2024 | `-11.43%` | `+5.87%` | `+20.84%` | `-13.72%` | `26.9%` | `44` | `0.42` |
| 2025 | `-18.42%` | `+6.79%` | `+53.71%` | `-20.20%` | `30.3%` | `47` | `0.44` |
| 2026 | `-0.00%` | `-3.77%` | `-16.57%` | `-3.95%` | `10.3%` | `26` | `0.99` |
- Trạng thái Ngắt mạch (số phiên): `{"FULL_SIZE": 530, "PAUSED": 135, "HALF_SIZE": 576}`
- Lý do thoát lệnh: `{"STOP_LOSS": 81, "TAKE_PROFIT_12": 24, "TRAILING_MA10": 37, "TIME_STOP_15D": 44}` | Tất toán mã rời sàn: `0`

### `v1.0-pullback`
| Năm | LN Chiến lược | LN `E1VFVN30` cùng tỷ trọng | LN `E1VFVN30` 100% | MaxDD năm | Tỷ trọng CP TB | Số lệnh đóng | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2022 | `-22.39%` | `-7.14%` | `-33.86%` | `-22.83%` | `14.2%` | `36` | `0.17` |
| 2023 | `+2.73%` | `+4.43%` | `+12.12%` | `-10.15%` | `35.8%` | `39` | `1.04` |
| 2024 | `-5.00%` | `+4.45%` | `+20.84%` | `-9.82%` | `22.9%` | `44` | `0.77` |
| 2025 | `-2.15%` | `+11.65%` | `+53.71%` | `-13.50%` | `35.4%` | `57` | `0.84` |
| 2026 | `-1.65%` | `-6.48%` | `-16.57%` | `-12.44%` | `20.9%` | `36` | `1.05` |
- Trạng thái Ngắt mạch (số phiên): `{"FULL_SIZE": 503, "PAUSED": 136, "HALF_SIZE": 602}`
- Lý do thoát lệnh: `{"STOP_LOSS": 90, "TAKE_PROFIT_9": 62, "TIME_STOP_15D": 60}` | Tất toán mã rời sàn: `0`

## 3. Đồng bộ Supabase (`SỰ_THẬT`)
- Thị trường: `220,656` dòng giá, `991` khoảng `adj_factor`, `815` sự kiện quyền.
- Dung lượng DB sau nạp: tổng `51 MB` (schema `trading`: `40 MB` / giới hạn `500 MB` Free Tier).
- Bản ghi chiến lược đã đẩy: `{"v1.0-breakout": {"portfolio_id": "bt_2022_2026_v1_0_breakout_book_a", "signals": 323, "orders": 373, "order_events": 753, "fills": 372, "position_events": 26, "paper_daily_nav": 1241}, "v1.0-pullback": {"portfolio_id": "bt_2022_2026_v1_0_pullback_book_a", "signals": 409, "orders": 424, "order_events": 855, "fills": 424, "position_events": 18, "paper_daily_nav": 1241}}`.
