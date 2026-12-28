# Hướng dẫn thiết lập trên máy mới với Antigravity (Kế hoạch v2.4 Cloud-First)

- **Ngày lập:** `2026-12-28 UTC+7 (Asia/Ho_Chi_Minh)`
- **Kế hoạch gốc:** [two-wallet-automation-plan-v2-2026-12-28.md](two-wallet-automation-plan-v2-2026-12-28.md) (`v2.4`)
- **Mẫu biến môi trường:** [`.env.example`](../../.env.example)

> **Lưu ý bảo mật:** Tuyệt đối **không** commit `.env`, `.env.ai`, mật khẩu Supabase, `TELEGRAM_BOT_TOKEN` hay `TIINGO_API_TOKEN` vào Git. Mọi bí mật chỉ dán vào GitHub Actions Secrets hoặc tệp `.env` cục bộ đã bị `.gitignore` chặn.

---

## 1. Chuẩn bị môi trường trên máy mới

1. **Kéo code mới nhất từ GitHub:**
   ```bash
   git clone https://github.com/nam6420/tai-chinh-ca-nhan.git
   cd tai-chinh-ca-nhan
   # hoặc nếu đã clone trước đó:
   git pull origin main
   ```
2. **Kiểm tra Python & cài thư viện nhẹ (không cần Podman cục bộ ở bản v2.4 Cloud-First):**
   ```bash
   python3 --version   # khuyến nghị >= 3.11
   pip3 install "psycopg[binary]" openpyxl
   ```
   - Khi cần chạy `pg_dump` cục bộ để sao lưu Supabase, cài `postgresql-client` **cùng hoặc mới hơn** phiên bản PostgreSQL của Supabase (kiểm tra bằng `SELECT version();` trong SQL Console Supabase).
3. **Tạo 2 tệp bí mật cục bộ tách rời** (không đưa lên Git):
   - Copy `.env.example` → `.env` *(dành cho Python Writer — Bước 1 & Job 1/3)*. Điền trước: `SUPABASE_WRITER_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. *(Google Sheets và Notion chỉ cần điền sau khi Backtest Bước 2 ĐẠT.)*
   - Tạo riêng tệp `.env.ai` chỉ chứa 1 dòng `SUPABASE_AI_RO_URL=...` *(chỉ cấp cho tầng AI — tuyệt đối không cho AI đọc `.env`)*.

---

## 2. Thiết lập tài khoản Cloud (làm gọn theo đúng thứ tự Bước 0 → Bước 3)

### Cần làm ngay trước Bước 1
1. **Supabase:** Tạo 1 project mới (Free Tier `500 MB`).
   - Vào **SQL Editor** kiểm tra `SELECT version();`.
   - Chạy Phụ lục A trong [two-wallet-automation-plan-v2-2026-12-28.md](two-wallet-automation-plan-v2-2026-12-28.md).
   - Đặt mật khẩu mạnh cho `role_ai_ro` và `role_app_writer` bằng lệnh `ALTER ROLE ... WITH PASSWORD '...'`.
   - Lấy chuỗi kết nối **Supavisor Pooler (IPv4)** cho cả 2 role này để điền `SUPABASE_WRITER_URL` và `SUPABASE_AI_RO_URL`.
2. **Telegram Bot:** Nhắn `@BotFather` tạo bot mới (`/newbot`) → lấy `TELEGRAM_BOT_TOKEN`; nhắn 1 tin cho bot rồi đọc `getUpdates` để lấy `TELEGRAM_CHAT_ID` cá nhân.
3. **GitHub Actions Secrets** (*Settings → Secrets and variables → Actions* trên repo `nam6420/tai-chinh-ca-nhan`):
   - `SUPABASE_WRITER_URL`
   - `SUPABASE_AI_RO_URL`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`

### Chỉ làm SAU KHI Backtest Bước 2 ĐẠT (Bước 3)
- Tạo Google Sheet 5 tab + Service Account (chia sẻ Editor cho đúng 1 file) → nạp `GOOGLE_SHEETS_ID` và JSON key.
- Tạo 3 Notion Databases (`Long-Term Research Hub`, `Macro & Policy Tracker`, `Weekly Post-Mortem & Decision Journal`) → nạp `NOTION_TOKEN` và 3 Database ID.

---

## 3. Thiết lập trong Antigravity trên máy mới

1. **Mở đúng thư mục repo làm Workspace:** Mở `tai-chinh-ca-nhan` trong Antigravity để nó tự nạp `AGENTS.md` và 6 project skills trong `.agents/skills/`.
2. **Kiểm tra Plugins trong Antigravity (`Plugins Manager`):**
   - Cài/bật và đăng nhập sẵn plugin **Supabase** (và sau Bước 3 thêm **Google Sheets** `gsheets` + **Notion**).
3. **Khi đến Bước 4 — thiết lập Scheduled Automations:**
   - Gõ `/automation` (hoặc yêu cầu agent tạo automation).
   - **Nguyên tắc an toàn:** Mọi automation mới luôn tạo ở trạng thái **`DISABLED`**. Hãy chạy **Test Run** 1 lần để khóa đúng quyền tối thiểu (`agent_permissions`), kiểm tra kết quả trên Telegram/Supabase rồi mới bấm **Enable** trên thẻ automation.
   - Không cấp `SUPABASE_WRITER_URL` hoặc GitHub PAT cho automation AI; để 3 job cách ly chạy trong cùng 1 GitHub Actions workflow (`18:17 UTC+7` & fallback `07:55 UTC+7`).

---

## 4. Bộ Prompt Copy-Paste sẵn để dán vào Antigravity máy mới

### Prompt 1 — Khởi động Bước 0 + Bước 1 (Smoke Test IP Cloud & Chạy thử Khối A)

```text
Hãy đọc kỹ file research/briefs/two-wallet-automation-plan-v2-2026-12-28.md (bản v2.4 Cloud-First) và AGENTS.md trước khi làm.

Thực hiện đúng theo thứ tự sau và dừng lại báo cáo sau mỗi bước:
1. Bước 0 (Smoke test IP GitHub Actions):
   - Tạo workflow .github/workflows/smoke-test-sources.yml (cho phép chạy tay workflow_dispatch) để thử gọi VNDirect Finfo API (stock_prices mã FPT, vnmarket_prices VNINDEX) và CafeF Events từ IP của GitHub Actions runner.
   - Báo rõ HTTP status, độ trễ và có bị chặn/403 hay không.

2. Bước 1 (Khối A Supabase + Telegram notifier.py):
   - Dùng SUPABASE_WRITER_URL trong .env cục bộ (KHÔNG in giá trị secret ra log/màn hình).
   - Kiểm tra phiên bản Postgres trên Supabase bằng SELECT version();.
   - Chạy DDL Phụ lục A của kế hoạch v2.4 trên Supabase (chú ý role_ai_ro và role_app_writer, RLS chặn anon/authenticated).
   - Viết module src/notifier.py gửi Telegram sendMessage (cắt đoạn an toàn dưới 4.096 ký tự, đọc TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID từ .env).
   - Nạp dữ liệu thử gồm VNINDEX (INDEX, KHÔNG nhân 1.000), E1VFVN30 (ETF, nhân 1.000) và 5 mã HOSE từng có sự kiện quyền (VD: FPT, HPG, VCB, MBB, SSI).
   - Viết script test trọn 1 vòng khép kín: mua lô 100 -> chốt sự kiện cổ tức cổ phiếu 20% vào position_events (kiểm tra NAV không sụt ảo) -> bán 120 CP lô lẻ -> chạy lặp lại 2 lần để chứng minh idempotency (UNIQUE + ON CONFLICT DO NOTHING không nhân đôi dòng) -> gửi báo cáo kết quả test lên Telegram.
   - Đồng thời kiểm tra nhanh văn bản gốc quy chế HOSE/VSDC hiện hành về lô 100 và chu kỳ T+2,5.
```

### Prompt 2 — Bước 2 (Chạy Backtest 5 năm & Go/No-Go)

```text
Bước 0 và Bước 1 đã qua. Tiếp tục đọc Mục 5 của research/briefs/two-wallet-automation-plan-v2-2026-12-28.md (v2.4) để chạy Bước 2:

1. Nạp đầy đủ lịch sử giá thô VND (2021-07-01 đến hiện tại) và price_adjustment_factors dạng khoảng ngày (chỉ lưu khi hệ số đổi để giữ dung lượng nhỏ gọn dưới 500 MB Supabase Free) cho rổ động toàn bộ mã HOSE đạt ADTV20 >= 50 tỷ VND + VNINDEX + E1VFVN30. Ghi rõ tỷ lệ mã hủy niêm yết bị thiếu (nếu có) là CHƯA_BIẾT.
2. Chạy Backtest 5 năm (2022–2026) trên máy cục bộ cho 2 phiên bản: v1.0-breakout và v1.0-pullback, tuân thủ đúng:
   - Bước -1 đầu phiên, Bước 0 (stop_dist_pct đóng băng từ signal_date, entry_ad_price = exec_price_raw * adj_factor_current(exec_date), bán lô lẻ), S1 (3 mốc đỉnh ngắt mạch), S2–S4 (nm_value, lô 100 sau S4, buying_power_next_open).
   - Phí 0,15%/chiều + thuế bán 0,10% + trượt giá 0,20%/chiều; chặn mở cửa trần/sàn.
   - So sánh với cả 2 mốc E1VFVN30 (100% cổ phiếu và cùng tỷ trọng cổ phiếu theo ngày).
   - Đánh giá độc lập theo đúng 5 ngưỡng Đạt/Trượt Mục 5.4 (MaxDD >= -18% cả toàn kỳ lẫn 2025–2026; Profit Factor >= 1,25 toàn kỳ và >= 1,10 giai đoạn 2025–2026; chi phí <= 3% NAV/quý).
3. Đẩy bảng tổng hợp kết quả lên Supabase (portfolios, signals, orders, order_events, fills, paper_daily_nav) và gửi tóm tắt lên Telegram. DỪNG tại đây chờ tôi duyệt Go/No-Go trước khi làm Bước 3 (Google Sheets & Notion).
```
