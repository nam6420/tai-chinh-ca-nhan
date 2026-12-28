# BẢN NHÁP - CHƯA KIỂM DUYỆT: Kế hoạch tổng thể v2.4 (Cloud-First, Final Lock-Ready) — Hệ thống nghiên cứu và mô phỏng đầu tư 2 ví (Việt Nam)

- **Chốt dữ liệu quy định & giới hạn cloud lúc:** `2026-12-28 09:35 UTC+7 (Asia/Ho_Chi_Minh)`
- **Phiên bản:** `v2.4 (Cloud-First, Final Lock-Ready)` — đã vá toàn bộ lỗi phát hiện khi chạy thử PostgreSQL 16 thực tế ở vòng phản biện thứ 4: sửa chiều công thức điều chỉnh Ví 1, nén bảng hệ số điều chỉnh vừa gọn Supabase Free `500 MB` + tách tần suất `pg_dump` dưới `5 GB` egress/tháng, sửa đủ 7 lỗi DDL + thêm `pipeline_runs`, điều chỉnh luồng cloud (smoke test IP GitHub Actions ở Bước 0, né phút `:00`, fallback `07:55`, không đưa GitHub PAT cho AI), chốt ngưỡng `MaxDD >= -18%` / Kill-Switch `<= -22%`, và dời Google Sheets/Notion về sau khi backtest ĐẠT.
- **Mục đích tài liệu:** Bản đặc tả tự khép kín lưu trong repo để kéo về máy khác, chạy smoke test và triển khai ngay trên cloud.
- **Hướng dẫn thiết lập máy mới & prompt khởi động:** xem [setup-other-machine-antigravity.md](setup-other-machine-antigravity.md).
- **Trạng thái kiểm duyệt:** `BẢN NHÁP - CHƯA KIỂM DUYỆT` (chưa qua hai biên bản `source_fact_checker` và `risk_bear_reviewer` trên mã băm tệp này).
- **Ranh giới an toàn:** Chỉ phục vụ học tập, nghiên cứu có bằng chứng và sổ mô phỏng (*Paper Portfolio*). **Không** kết nối tài khoản môi giới thật, **không** đặt lệnh tự động, **không** đưa khuyến nghị mua/bán/nắm giữ cá nhân hóa, **không** khuyến khích đòn bẩy. Người dùng là người duyệt cuối cùng (`USER_VERIFIED`) và tự chịu trách nhiệm với quyết định của mình.

---

## Tóm tắt thay đổi qua các phiên bản

| Phiên bản | Trọng tâm sửa đổi |
|---|---|
| **v2.0 → v2.1** | Tách `signals`/`orders`/`fills`, nạp trước lịch nghỉ HOSE, tách `cash_pending_vnd`, Ví 1 `5–8 mã, 10%–20%/mã`, bản đồ nguồn 3 lớp, bỏ `is_latest` thay bằng View, đổi `nm_volume` → `nm_value`. |
| **v2.1 → v2.2** | Chuyển sang **Cloud-First**: **Supabase** (SSOT) + **Google Sheets** (5 tab) + **Notion** (3 DB) + **GitHub Actions**; bật **Telegram Bot sớm**. |
| **v2.2 → v2.3** | Sửa 5 lỗi chặn Bước 2 (`entry_ad_price`, `position_events`, 3 mốc đỉnh ngắt mạch, `ai_reviews` & `order_events`, `portfolios`), bổ sung Bước `-1`, bỏ lựa chọn mở "HOẶC", cách ly `role_ai_ro`. |
| **v2.3 → v2.4** | **(1) Sửa chiều công thức Ví 1:** `value_now = value_assessed × adj_factor(assessed_date) / adj_factor(t)`. **(2) Vừa gói Supabase Free `500 MB` & `5 GB` egress:** bỏ `market_price_adjustments` (83 MB/lần nạp), thay bằng **`price_adjustment_factors`** dạng khoảng ngày (`< 1 MB`); tách `pg_dump` (sổ lệnh hằng ngày, bảng giá hằng tuần). **(3) Vá 7 lỗi DDL chạy thử thật:** đưa `CREATE ROLE` lên đầu; thêm `instrument_type` (`STOCK/ETF/INDEX`, không nhân `1.000` cho `INDEX`); thêm `UNIQUE` chống nhân đôi + bảng `pipeline_runs`; cho phép **bán lô lẻ** sau cổ tức cổ phiếu (`120 CP`); cấp `UPDATE` cho bảng tham chiếu; dùng `pg_dump --enable-row-security` với `role_ai_ro`; thêm `ALTER DEFAULT PRIVILEGES`. **(4) Vá luồng cloud & quy tắc:** smoke test IP GitHub Actions ở **Bước 0**; giờ chạy `18:17` & fallback `07:55` (né phút `:00`); chạy 3 job trong 1 workflow để không cấp GitHub PAT cho AI; nới ngưỡng **Backtest `MaxDD >= -18%` / Kill-Switch `<= -22%`**; đóng băng `stop_dist_pct` từ `signal_date`; lệnh bán Sổ B tạo ngay ở Tác vụ 1; `VETO` của AI **không thay bằng mã kế tiếp**; thêm `SPLIT_ADJUSTED` & các trạng thái quyền mua vào `position_events`; dời Sheets/Notion về sau khi backtest ĐẠT. |

---

## 1. Quy định Việt Nam 2026 & Bản đồ nguồn dữ liệu 3 lớp

### 1.1. Quy định thị trường (tách bạch nhãn nguồn ngày 28/12/2026)

| Hạng mục | Dữ kiện | Nhãn | Nguồn / Ghi chú kiểm chứng |
|---|---|---|---|
| **Biên độ giao động giá HOSE** | **±7%** so với giá tham chiếu (kiểm trực tiếp dữ liệu ngày `28/12/2026` của mã `FPT`: tham chiếu `47,1`, trần `50,3`, sàn `43,85`, đơn vị API nghìn đồng) | `SỰ_THẬT` | `https://api-finfo.vndirect.com.vn/v4/stock_prices?sort=date:desc&size=3&q=code:FPT` |
| **Lô chẵn 100 cổ phiếu & Chu kỳ thanh toán T+2,5 (sau KRX `05/05/2025`)** | Lô chẵn **100 CP** (tối đa `500.000` ck/lệnh), lô lẻ **1–99 CP** (thời gian & phương thức tương tự lô chẵn sau KRX); cổ phiếu & tiền bán thanh toán ngày `T+2` (`11h00–12h00` NHTT/VSDC thanh toán, chậm nhất `12h00` gửi `MT 598`, chậm nhất `13h00` TVLK phân bổ về tài khoản nhà đầu tư → giao dịch từ đầu phiên chiều `T+2`, tức `T+2,5`) *(vẫn cấu hình bằng biến `SETTLEMENT_DAYS` trong `.env`)* | `SỰ_THẬT` | Xác minh trực tiếp ngày `28/12/2026`: [HOSE T2/2026](https://staticfile.hsx.vn/Uploads/UploadDocuments/2453338/HTGD_Quy%20dinh%20can%20biet%20khi%20GDCK%20tren%20HOSE_T2.2026.pdf) (dẫn QĐ `22/QĐ-HĐTV` ngày `18/04/2025` của VNX) & [VSDC QĐ `54/QĐ-HĐTV` ngày `16/11/2026`](https://vsdc.vn/vi/lef/3253/5967/54QD-HDTV.pdf) (Điều 2 Khoản 2 & Phụ lục 03 Mục B.III, thay thế QĐ `39/QĐ-HĐTV`) |
| **Thuế bán chứng khoán cá nhân** | **0,1%** trên giá chuyển nhượng từng lần bán (bất kể lãi/lỗ), theo **Nghị định 253/2026/NĐ-CP** (hiệu lực `01/07/2026`). Phí giao dịch mô phỏng: `0,15%/chiều` | `SỰ_THẬT` (thuế) / `Ý_KIẾN` (phí) | [Cổng Thông tin Xây dựng Chính sách — Chính phủ](https://xaydungchinhsach.chinhphu.vn/thue-thu-nhap-ca-nhan-doi-voi-thu-nhap-tu-chuyen-nhuong-chung-khoan-119260703164200344.htm) |
| **Chuẩn kế toán DN phi tài chính** | **Thông tư 99/2025/TT-BTC** thay thế `TT200/2014/TT-BTC` cho năm tài chính từ hoặc sau **`01/01/2026`** | `SỰ_THẬT` | [Tạp chí Kinh tế - Tài chính (20/11/2025)](https://tapchikinhtetaichinh.vn/quy-dinh-moi-cua-bo-tai-chinh-ve-nguyen-tac-lap-va-trinh-bay-bao-cao-tai-chinh-khi-thay-doi-ky-ke-toan-chuyen-doi-loai-hinh-doanh-nghiep-103239.html) |
| **Chuẩn kế toán Ngân hàng / Bảo hiểm / Chứng khoán** | Chế độ riêng theo từng ngành *(lưu ý bảo hiểm nhân thọ vs phi nhân thọ có thể theo quy định riêng)* | `CHƯA_XÁC_MINH_TRỰC_TIẾP_2026` | Kiểm tra văn bản gốc Bộ Tài chính / NHNN trước Bước 3 |

### 1.2. Bản đồ nguồn dữ liệu 3 lớp (đã test `200 OK` từ máy Việt Nam ngày 28/12/2026)

- **Lớp 1 — Dữ liệu số thị trường & BCTC (Python kéo tự động, không cần token CTCK):**
  - Chính: **VNDirect Finfo** (`api-finfo.vndirect.com.vn/v4/stock_prices`, `v4/vnmarket_prices`, `v4/stocks`, `v4/ratios`, `v4/financial_statements`). **Quy tắc đơn vị:** chỉ nhân `1.000` cho `instrument_type IN ('STOCK', 'ETF')`; **KHÔNG nhân `1.000` cho `INDEX` (`VNINDEX`, `VN30`)**.
  - Dự phòng & sự kiện quyền: **CafeF** (`cafef.vn/du-lieu/Ajax/...`), [Vietcap](https://trading.vietcap.com.vn/api/price/symbols/getByGroup?group=VN30), [VSDC](https://vsdc.vn/vi/).
  - Tham chiếu toàn cầu: Tiingo (token riêng, **không** hỗ trợ cổ phiếu VN/VND), CoinGecko, Coinbase.
- **Lớp 2 — Vĩ mô & Chính sách:**
  - Tự động (RSS/API/CSV): Fed (`press_monetary.xml`, `releases/h15/`), U.S. Treasury (`home.treasury.gov`), BLS CPI (`api.bls.gov`), ECB (`rss/press.html`), [ADB AsianBondsOnline](https://asianbondsonline.adb.org/vietnam/).
  - AI mở cổng chính thức: [vanban.chinhphu.vn](https://vanban.chinhphu.vn/), `xaydungchinhsach.chinhphu.vn`, [baochinhphu.vn](https://baochinhphu.vn/) *(RSS `/rss/kinh-te.rss` trả 404 ngày 28/12/2026)*, [mof.gov.vn](https://www.mof.gov.vn/), `sbv.gov.vn`, `nso.gov.vn`/`gso.gov.vn`, `ssc.gov.vn`, IMF/World Bank.
- **Lớp 3 — Tin Vi mô & CBTT:**
  - Quét 24h: VNDirect News API (`v4/news`) & CafeF Events (`Events_RelatedNews_New.aspx`).
  - Xác minh gốc Ví 1: [HOSE (`hsx.vn`)](https://www.hsx.vn/), `hnx.vn`, [VSDC (`vsdc.vn`)](https://vsdc.vn/vi/), `rdp.ssc.gov.vn`, trang IR doanh nghiệp (PDF có Thuyết minh).

> **Cảnh báo IP nước ngoài (phải test ở Bước 0):** Các kết quả `200 OK` trên được kiểm tra từ mạng Việt Nam. GitHub Actions runner dùng IP nước ngoài nên **bắt buộc chạy smoke test gọi VNDirect & CafeF từ GitHub Actions trước khi xây dựng**. Nếu bị chặn, chuyển runner Tác vụ 1 & 3 về máy/VPS Việt Nam (vẫn giữ Supabase, Sheets, Notion, Telegram trên Cloud). Ngoài ra `sbv.gov.vn` chặn bot, `hnx.vn` lỗi chuỗi SSL với Python mặc định, `ssc.gov.vn` chạy web động → nên xác minh qua AI/trình duyệt hoặc báo Chính phủ dẫn lại.

---

## 2. Kiến trúc Cloud-First, Luồng 3 job cách ly & Bảo mật

### 2.1. Điều phối 1 Workflow — 3 Job cách ly (không cấp GitHub PAT cho AI)

```text
GitHub Actions Workflow hằng ngày (cron: '17 11 * * 1-5' ≈ 18:17 UTC+7, né phút :00)
+ Workflow Fallback dự phòng sáng hôm sau (cron: '55 0 * * 1-5' ≈ 07:55 UTC+7, cách giờ mở cửa 65 phút)

[Job 1: task1_market_booka]
   Secrets: SUPABASE_WRITER_URL (role_app_writer) + TELEGRAM_*
   - Ghi cờ bắt đầu vào `trading.pipeline_runs`
   - Kéo giá VNDirect/CafeF (kiểm tra `trading_calendar`) + cập nhật `price_adjustment_factors`
   - Chạy Bước -1 (khớp lệnh sáng t, thanh toán, position_events, NAV, ngắt mạch)
   - Chạy Bước 0 cho CẢ Sổ A & Sổ B (lệnh bán thoát vị thế Sổ B KHÔNG chờ AI!)
   - Chạy S1–S4 cho Sổ A; sinh `signals` cho CẢ Sổ A & Sổ B
   - Ghi cờ hoàn tất `pipeline_runs (status = 'DONE')` → xuất artifact `daily_signals.json`
        │
        ▼ (needs: task1_market_booka)
[Job 2: task2_ai_veto]  ← MÔI TRƯỜNG AI CÁCH LY
   Secrets: CHỈ CÓ SUPABASE_AI_RO_URL (role_ai_ro: SELECT only) + LLM_API_KEY
            (KHÔNG có SUPABASE_WRITER_URL, KHÔNG có GitHub PAT, KHÔNG đọc .env chính!)
   - Đọc `signals` mới nhất + quét tin chính sách VN/QT & tin 24h mã ứng viên
   - Xuất artifact `ai_output.json` (chỉ gồm `ai_reviews` + `macro_policy_events`)
   *(Nếu dùng Antigravity Automation trên máy riêng thay cho Job 2: AI gửi JSON vào
     một Supabase Edge Function chuyên biệt dùng AI_SUBMIT_TOKEN chỉ ghi 2 bảng trên;
     tuyệt đối không cấp GitHub PAT hay SUPABASE_WRITER_URL cho AI.)*
        │
        ▼ (needs: [task1_market_booka, task2_ai_veto] | if: always())
[Job 3: task3_bookb_publish]
   Secrets: SUPABASE_WRITER_URL + TELEGRAM_* (+ GOOGLE_SHEETS_* & NOTION_* sau Bước 3)
   - Kiểm tra idempotency qua `pipeline_runs` (chống chạy đúp khi fallback 07:55)
   - Nếu Job 2 có JSON hợp lệ: Python Validator nạp vào `ai_reviews` & `macro_policy_events`
   - Nếu Job 2 lỗi/timeout tới 07:55 UTC+7: ghi `TIMEOUT_FALLBACK`, Sổ B theo Sổ A
     và loại phiên đó khỏi phép so sánh đối chứng A vs B
   - Chạy Sổ B tạo lệnh mua `orders` cho mở cửa 09:00 t+1 (mã bị VETO -> giữ tiền mặt, KHÔNG thay mã!)
   - Đủ cả Sổ A & B rồi mới: đồng bộ Google Sheets (5 tab), Notion (3 DB), bắn Telegram
     và chạy `pg_dump` (sổ lệnh hằng ngày; bảng giá hằng tuần)
```

### 2.2. Phân vai 4 công cụ Cloud & Giới hạn kỹ thuật (xác minh 28/12/2026)

- **Supabase (Managed PostgreSQL 17.12 — đã kiểm `SELECT version();` ngày `28/12/2026`):** *Single Source of Truth (SSOT)*.
  - Gói Free ([supabase.com/pricing](https://supabase.com/pricing)): **`500 MB` DB**, **`5 GB` egress/tháng**, `1 GB` file storage, **auto-pause sau `7 ngày` không hoạt động**, không có PITR tự động.
  - Biện pháp: (a) **không** lưu nhân bản chuỗi giá điều chỉnh (dùng `price_adjustment_factors` `< 1 MB`); (b) cron **keep-alive `SELECT 1` mỗi 3 ngày** tránh ngủ xuyên Tết; (c) kết nối qua **Supavisor IPv4 Pooler**; (d) **tách tần suất `pg_dump`** (hằng ngày chỉ dump bảng sổ lệnh/nghiên cứu `< 2 MB/ngày`; hằng tuần mới dump `market_daily_prices_raw` để luôn dưới `5 GB` egress/tháng); (e) kiểm tra `SELECT version();` ở Bước 1 để đảm bảo `pg_dump >=` phiên bản máy chủ Supabase; (f) chạy `pg_dump --enable-row-security` bằng `role_ai_ro`.
- **Google Sheets (5 tab 1 chiều — chỉ dựng SAU khi Backtest Bước 2 ĐẠT):** `01_Tong_Quan_Daily`, `02_Vi_Dai_Han_Watchlist`, `03_Tin_Chinh_Sach_Vi_Mo`, `04_So_Lenh_Mo_Phong_50tr`, `05_Vi_The_Hien_Tai` (batch update theo tab, chỉ đồng bộ 90–180 ngày gần nhất).
- **Notion (3 Databases đọc & duyệt — chỉ dựng SAU khi Backtest Bước 2 ĐẠT):** `Long-Term Research Hub` (duyệt `USER_VERIFIED`), `Macro & Policy Tracker`, `Weekly Post-Mortem & Decision Journal`. Rate limit `~3 req/s` → có bộ đệm & retry theo `Retry-After`.
- **Telegram Bot (bật NGAY từ Bước 1):** Giới hạn `4.096 ký tự`/tin ([core.telegram.org/bots/api](https://core.telegram.org/bots/api)); gửi cảnh báo lỗi, trạng thái nạp dữ liệu, kết quả backtest, `DAILY BRIEF` (`< 15 dòng`) và `WEEKLY DIGEST`. Tùy chọn mở rộng Webhook 2 chiều qua Supabase Edge Function (`X-Telegram-Bot-Api-Secret-Token` + whitelist `chat_id`).

### 2.3. Tách bí mật & Quy tắc Git
- Hai tệp cấu hình riêng khi chạy tay: `.env` (nhóm Writer — chỉ Tác vụ 1 & 3) và `.env.ai` (chỉ chứa `SUPABASE_AI_RO_URL` — chỉ Tác vụ 2). Xem mẫu biến rỗng tại [`.env.example`](../../.env.example). **Tuyệt đối không commit token/mật khẩu thật lên Git.**

---

## 3. Schema PostgreSQL chuẩn Supabase (Khối A cố định — đã vá đủ 7 lỗi DDL)

### Ba nguyên tắc dữ liệu cứng
1. **Đơn vị giá thống nhất:** `STOCK` và `ETF` nhân `1.000` sang VND nguyên ngay khi nạp; **`INDEX` (`VNINDEX`, `VN30`) giữ nguyên điểm chỉ số, KHÔNG nhân `1.000`**.
2. **Thiếu dữ liệu luôn là `NULL` (nhãn `CHƯA_BIẾT`), tuyệt đối không ghi `0`** ([K1](../../learning/lessons/K1-screening-watchlist.md)).
3. **Phân nhóm quyền rõ ràng:**
   - **Bảng tham chiếu (cần cập nhật mã hủy niêm yết, rời VN30, hệ số mới):** `trading_calendar`, `instruments`, `index_membership`, `corporate_events`, `market_daily_prices_raw`, `price_adjustment_factors` → `role_app_writer` có `SELECT, INSERT, UPDATE`.
   - **Bảng sổ & sự kiện bất biến (Append-Only 100%):** `strategy_versions`, `strategy_version_events`, `portfolios`, `signals`, `ai_reviews`, `orders`, `order_events`, `fills`, `position_events`, `paper_daily_nav`, `pipeline_runs` → `role_app_writer` chỉ có `SELECT, INSERT` (`REVOKE UPDATE, DELETE`). Mọi bảng có **`UNIQUE`** để chạy lại an toàn (`ON CONFLICT DO NOTHING`).
   - **`role_ai_ro`:** `SELECT` only trên toàn bộ schema (đồng thời dùng để chạy `pg_dump --enable-row-security`).
   - **`PUBLIC, anon, authenticated`:** `REVOKE ALL` + zero RLS policy → chặn 100%.

### Tổng quan 17 bảng Khối A *(DDL đầy đủ chạy sạch từ đầu tới cuối tại Phụ lục A)*
`trading_calendar`, `instruments` *(có `instrument_type`)*, `index_membership`, `market_daily_prices_raw`, **`price_adjustment_factors`** *(nén dạng khoảng ngày, `< 1 MB`)*, `corporate_events`, `strategy_versions`, `strategy_version_events`, `portfolios`, `signals`, `ai_reviews`, `orders` *(chỉ bắt buộc lô 100 khi `BUY`)*, `order_events`, `fills` *(chỉ bắt buộc lô 100 khi `BUY`)*, `position_events` *(có đủ `SPLIT_ADJUSTED` & trạng thái quyền mua)*, `paper_daily_nav` *(3 mốc đỉnh + `pending_entitlements_vnd`)*, và **`pipeline_runs`** *(lưu cờ hoàn tất giữa 3 tác vụ)*.

- **Khối B (Ví 1 & Notion — chốt DDL sau Bước 3):** `macro_policy_events`, `financial_facts` (+ `v_financial_facts_latest`, không có `is_latest`), `fundamental_scores`, `research_assessments` (có `notion_page_id`, `assessed_adj_factor`), `longterm_calls_frozen`, `v_longterm_live_valuation`, `v_strategy_scoreboard`. *(Khi tạo bất kỳ bảng Khối B nào, `ALTER DEFAULT PRIVILEGES` đã cấp quyền sẵn, nhưng bắt buộc chạy thêm `ENABLE ROW LEVEL SECURITY` và tạo policy tương ứng.)*

---

## 4. Thiết kế chi tiết Ví 1 — Đầu tư dài hạn (*Công ty tốt, giá hợp lý*)

- **5 mẫu ngành tách riêng:** `NON_FIN` (`TT99/TT200`: [003](../../learning/lessons/003-business-quality-moat-and-roic.md), [004](../../learning/lessons/004-cash-flow-and-earnings-quality.md), [005](../../learning/lessons/005-debt-liquidity-survival.md), [Q1](../../learning/lessons/Q1-earnings-quality-toolkit.md)); `BANK` ([F4](../../learning/lessons/F4-vietnam-bank-analysis.md)); `PROPERTY` ([F3](../../learning/lessons/F3-vietnam-property-developers.md)); `INSURER` ([F8](../../learning/lessons/F8-vietnam-insurance-analysis.md), lưu ý tách nhân thọ vs phi nhân thọ); `BROKER`.
- **Điều kiện loại thẳng (Hard Knock-out):** ý kiến kiểm toán ngoại trừ/từ chối/trái ngược; gian lận/thao túng chưa khắc phục; mất khả năng thanh toán nợ đến hạn; thanh khoản quá thấp.
- **6 Cổng `D1–D6`** *(ngưỡng chính thức chốt sau Bước 3)*:
  - **D1:** Phạm vi & thanh khoản ([K1](../../learning/lessons/K1-screening-watchlist.md), [V2](../../learning/lessons/V2-vietnam-trading-rules.md)) — lưu cả mã bị loại + lý do; `ADTV20 >= 10 tỷ VND`.
  - **D2:** Chất lượng & lợi thế cạnh tranh ([003](../../learning/lessons/003-business-quality-moat-and-roic.md), [N6](../../learning/lessons/N6-business-model-unit-economics.md)) — `NON_FIN` tham khảo `ROIC >= 12%`; `BANK` `ROE >= 15%`.
  - **D3:** Dòng tiền, cờ đỏ kế toán & Quản trị ([004](../../learning/lessons/004-cash-flow-and-earnings-quality.md), [006](../../learning/lessons/006-capital-allocation-governance.md), [007](../../learning/lessons/007-notes-and-accounting-red-flags.md), [F6](../../learning/lessons/F6-governance-related-party-audit.md)) — `F-Score >= 6`, `M-Score < -1,78`, `CFO/LNST >= 0,8`; câu trích nguyên văn + số trang thuyết minh.
  - **D4:** Sống sót & đòn bẩy theo ngành ([005](../../learning/lessons/005-debt-liquidity-survival.md)).
  - **D5:** Thuần túy 3 kịch bản định giá ([012](../../learning/lessons/012-scenarios-margin-of-safety.md)):
    - Phương pháp: `NON_FIN` (EV/EBITDA, P/E chuẩn hóa + DCF 2 giai đoạn / Reverse DCF); `BANK` (`P/B = (ROE-g)/(Ke-g)` / Residual Income); `PROPERTY` (`RNAV`); `INSURER`/`BROKER` (P/B theo ROE chuẩn hóa).
    - **Công thức điều chỉnh ĐÚNG chiều ở `v_longterm_live_valuation` (đã sửa lỗi đảo ngược v2.3):**
      ```text
      value_now         = value_assessed × adj_factor_current(assessed_date) / adj_factor_current(t)
      price_at_call_now = price_at_call  × adj_factor_current(assessed_date) / adj_factor_current(t)
      ```
      *Kiểm chứng ví dụ:* Giá trị `120`, giá `100` (biên an toàn gốc `16,7%`), sau cổ tức cổ phiếu `20%` giá về `83,33`, `adj_factor(assessed_date) = 0,833333`, `adj_factor(t) = 1,0` → `value_now = 100`, biên an toàn giữ đúng `(100 - 83,33)/100 = 16,7%`, và `price_at_call_now = 83,33` nên không bật cờ `PRICE_DROP_REVIEW` giả. *(Vẫn theo dõi thêm `target_mcap_vnd` và bật cờ `CORP_ACTION_REVIEW` khi quyền mua/ESOP/phát hành riêng lẻ pha loãng `> 3%`.)*
    - Hạn dùng `valid_until`: khi có BCTC quý mới hoặc tối đa 90 ngày.
  - **D6:** Kiểm duyệt xuất bản ([RESEARCH_STANDARD.md](../../docs/RESEARCH_STANDARD.md), [review-record.md](../../templates/review-record.md)) — Validator xác nhận câu trích thực sự có trong nguồn (cần **OCR** cho PDF scan); khớp `report_sha256`; người dùng duyệt `USER_VERIFIED` trên Notion.
- **Quy tắc Ví 1 & *Cập nhật nhẹ* hàng quý:** **5–8 mã, `10%–20%/mã`**, tối đa `35%/ngành`; biên an toàn `>= 20%` mới vào vùng cân nhắc. Mùa BCTC rà nhanh *delta* (~15 phút/mã). SQL đối chiếu `longterm_calls_frozen` vs `E1VFVN30` tại **6, 12, 24 tháng**.

---

## 5. Thiết kế chi tiết Ví 2 — Giao dịch ngắn hạn (50 triệu VND ảo)

*(Tham chiếu [V2](../../learning/lessons/V2-vietnam-trading-rules.md), [H2](../../learning/lessons/H2-decisions-stress-position-size.md), [H3](../../learning/lessons/H3-risk-volatility-drawdown-liquidity.md), [H4](../../learning/lessons/H4-twr-mwr-benchmark.md), [H5](../../learning/lessons/H5-statistics-backtest-overfitting.md), [H6](../../learning/lessons/H6-technical-analysis-market-microstructure.md), [K2](../../learning/lessons/K2-failure-case-postmortem.md).)*

### 5.1. Rổ backtest, khớp lệnh, chi phí & sự kiện quyền
- **Rổ backtest duy nhất:** Rổ động toàn bộ cổ phiếu HOSE đạt **`ADTV20(t) >= 50 tỷ VND`** tại ngày `t` (`2022–2026`, nạp từ `2021-07-01`), gồm cả mã hủy niêm yết nếu lấy được (ghi rõ phần thiếu là `CHƯA_BIẾT`).
- **Khớp mở cửa `t+1`:** Mua `open(t+1) × 1,002` (hủy nếu mở trần `CANCELLED_CEILING`; thiếu tiền thì hạ lô 100 `QTY_REDUCED_CASH` hoặc hủy `CANCELLED_INSUFFICIENT_CASH`); Bán `open(t+1) × 0,998` (mở sàn → `PENDING_FLOOR_ROLLOVER`; **bán cho phép lô lẻ** sau cổ tức cổ phiếu, VD `120 CP`).
- **Ma sát:** Phí mua `0,15%` + phí bán `0,15%` + thuế bán `0,10%` + trượt giá 2 chiều `~0,40%` ≈ **`~0,80%/vòng`**.
- **Chu kỳ `T+2,5`:** Cổ phiếu mua `t_exec (= t+1)` → phát lệnh bán sớm nhất cuối ngày `t_exec + 2`, khớp mở cửa `t_exec + 3`. Tiền bán vào `cash_pending_vnd`, về `cash_available_vnd` trước mở cửa `t_exec + 3`. Lúc `18:17` ngày `t`: `buying_power_next_open = cash_available_vnd(t) + cash_settling_before_open(t+1)`.
- **Quyền mua (*Rights Issue*):** Ở Ví 2 ngắn hạn, **không nộp thêm tiền mới** vào vị thế lướt sóng; ghi nhận quyền vào `position_events` (`RIGHTS_PENDING`), rồi thanh lý theo giá trị quyền (`RIGHTS_SOLD`) hoặc hết hạn (`RIGHTS_EXPIRED`).
- **Công thức cắt lỗ (`stop_dist_pct` ĐÓNG BĂNG từ `signal_date`):**
  ```text
  entry_ad_price = exec_price_raw_vnd × adj_factor_current(exec_date)
  adj_ret(t)     = ad_close_current(t) / entry_ad_price - 1
  ```
  Cắt lỗ khi **`adj_ret(t) <= -fills.stop_dist_pct`** (đóng băng `stop_dist_pct` từ ngày tín hiệu và chép vào `fills`, **không** tính lại `ATR14` mỗi ngày).

### 5.2. Sơ đồ trạng thái Ngắt mạch (3 mốc đỉnh độc lập)

```text
   FULL_SIZE  ──(NAV / cb_anchor_peak_nav - 1 <= -8%)──▶  PAUSED (pause_until = session_idx + 10)
       ▲                                                         │
       │                                      (session_idx >= pause_until AND Regime != BEAR)
       │                                                         ▼
       │                                                    HALF_SIZE
       │                                        (đặt half_size_peak_nav = NAV hiện tại)
       │                                                         │
       ├─(NAV >= cb_anchor_peak_nav                              │
       │  HOẶC đủ 20 phiên HALF_SIZE                             ├─(NAV / half_size_peak_nav - 1 <= -5%)
       │  với dd_half > -3% và LN kỳ HALF_SIZE > 0)              │   ──▶ PAUSED (10 phiên mới)
       │  ──▶ LÊN FULL_SIZE & ĐẶT LẠI cb_anchor_peak_nav = NAV ──┘

   * all_time_peak_nav: KHÔNG BAO GIỜ RESET — dành riêng cho MaxDD thực và Kill-Switch (<= -22%).
```

### 5.3. Thứ tự chạy từng phiên lúc `18:17 UTC+7` ngày `t`

0. **Bước `-1` (Chốt phiên `t`):** Khớp `orders` từ `t-1` ở `open(t)` → thanh toán `cash_pending_vnd` & cổ phiếu về → ghi `position_events` (gồm `SPLIT_ADJUSTED`, cổ tức, quyền mua) & cập nhật `pending_entitlements_vnd` → chốt `paper_daily_nav(t)` và 3 mốc đỉnh + Ngắt mạch.
1. **Bước `0` (Quản trị & Thoát vị thế mở — chạy cho CẢ Sổ A và Sổ B ngay ở Job 1, KHÔNG chờ AI, KHÔNG bị S1 chặn):** Với vị thế đã về (`session_idx(t) >= earliest_exit_signal_session_idx`), cắt lỗ theo `fills.stop_dist_pct` đã đóng băng; chốt lời `v1.0-breakout` (`+12%` hoặc `< MA10` sau khi từng đạt `+5%`) / `v1.0-pullback` (`+9%`, tỷ lệ thắng hòa vốn **`37%–49%`**); time-stop `15 phiên` nếu `adj_ret(t) <= 0%`.
2. **Cổng S1 (Regime & Ngắt mạch):** `BULL` (`1,0`), `NEUTRAL` (`0,5`, tối đa 2 mã), `BEAR` (`0,0`); `effective_mult = min(regime_mult, cb_mult)`.
3. **Cổng S2 (Thanh khoản & Ngành):** `ADTV20 >= 50 tỷ VND/phiên`; không đóng cửa trần/sàn; tối đa **4 mã cùng lúc, 2 mã / 1 ngành ICB cấp 2**.
4. **Cổng S3 (Đối đầu `nm_value`):**
   - `v1.0-breakout`: `ad_close > MA50` & `MA20 > MA50` & vượt đỉnh 20 phiên & `nm_value >= 1,5 × AVG(nm_value20)` & `ad_close/MA20 - 1 <= +8%` & `RSI14 <= 75`. Xếp hạng `ret_20d`.
   - `v1.0-pullback`: `ad_close > MA50` & `MA50 > MA50(t-10)` & trong 3 phiên `t-2..t` có `ad_low <= MA20 × 1,015` & `ad_close(t) >= MA20 × 0,97` & bật xanh & `RSI14 ∈ [40, 62]` & `nm_value >= 0,9 × AVG(nm_value20)`. Xếp hạng `ret_60d`.
5. **Cổng S4 (Định cỡ & Lô 100 sau S4):** Rủi ro mục tiêu **`1,2% NAV/lệnh`**, `raw_pos = min(25% × NAV × effective_mult, (1,2% × NAV × effective_mult) / stop_dist_pct, buying_power_next_open)`, làm tròn xuống lô 100. Nếu `qty == 0` → ghi `REJECT_LOT_SIZE_AFTER_S4` (`<= 85.700đ` ở `FULL_SIZE`, `<= 42.850đ` ở `HALF_SIZE` khi stop `7%`).
6. **Quy tắc `VETO` của AI (Sổ B):** Khi AI phủ quyết (`VETO`) một tín hiệu mua của Sổ B, **KHÔNG thay thế bằng mã xếp hạng kế tiếp** (giữ tiền mặt để phép so sánh A vs B cô lập đúng hiệu quả phủ quyết).

### 5.4. Năm ngưỡng ĐẠT / TRƯỢT Backtest (chốt `MaxDD >= -18%` để khớp Kill-Switch `<= -22%`)
1. **Toàn giai đoạn `2022–2026`:** Lợi nhuận sau phí+thuế+trượt giá vượt `E1VFVN30` cùng tỷ trọng **`>= +2,0 điểm %/năm`** (hoặc `Calmar` cao hơn `>= +0,20`).
2. **Toàn giai đoạn `2022–2026`:** **`Max Drawdown >= -18%`** *(đệm `4%` so với Kill-Switch chạy thật **`<= -22%`**, tránh loại nhầm chiến lược có lợi thế thật)*.
3. **Toàn giai đoạn `2022–2026`:** **`Profit Factor >= 1,25`**.
4. **Riêng `2025–2026` *(pseudo-OOS)*:** Không thua `E1VFVN30` cùng tỷ trọng quá **`-2,0 điểm %/năm`**, **`MaxDD >= -18%`**, và **`Profit Factor >= 1,10`**. *(Kiểm chứng OOS thực sự chỉ bắt đầu từ **2027**.)*
5. **Chi phí:** Tổng phí + thuế + trượt giá **`<= 3,0% NAV/quý`** (hoặc `<= 35%` lợi nhuận gộp).

---

## 6. Cơ chế Champion / Challenger & Kiểm định thống kê

- Tối đa **3–4 phiên bản** song song (`1 CHAMPION` + `1–2 CHALLENGER`, mỗi bản đổi **đúng 1 giả thuyết**). Không xóa `RETIRED` ([H5](../../learning/lessons/H5-statistics-backtest-overfitting.md)).
- **Đo trên toàn bộ `signals` gom theo ngày (*daily-clustered*):** tính lợi suất trung bình theo từng ngày `signal_date` rồi mới kiểm định (so A vs B và Challenger vs Champion).
- **Kill-Switch (đồng bộ ngưỡng):** Lỗi logic khớp lệnh, **`Max Drawdown <= -22%` tính từ `all_time_peak_nav`**, hoặc đốt chi phí **`> 3% NAV/quý`**.

---

## 7. Lộ trình triển khai 5 bước (dừng phản biện giấy — bắt tay chạy thử thật)

1. **Bước 0 — Smoke test nguồn từ GitHub Actions (làm ĐẦU TIÊN):** Tạo 1 workflow thử gọi VNDirect & CafeF từ runner GitHub Actions (IP nước ngoài). Nếu bị chặn → chuyển runner Job 1 & 3 sang máy/VPS Việt Nam.
2. **Bước 1 — Dựng Khối A (Phụ lục A) trên Supabase + Bật Telegram `notifier.py`:** Chạy `SELECT version();` xác minh bản Postgres Supabase, chạy trọn file DDL Phụ lục A, nạp 5 mã có sự kiện quyền + `VNINDEX` + `E1VFVN30` → test **1 vòng khép kín**: mua → chốt cổ tức cổ phiếu 20% → bán 120 CP lẻ → chạy lặp lại 2 lần kiểm tra idempotency (`ON CONFLICT DO NOTHING`) → bắn thông báo Telegram. *(Đồng thời mở văn bản gốc quy chế HOSE/VSDC để xác minh lô 100 & T+2,5.)*
3. **Bước 2 — Chạy Backtest 5 năm trên máy cục bộ & đẩy kết quả lên Supabase + Telegram:** Chạy đối đầu `v1.0-breakout` vs `v1.0-pullback` vs 2 mốc `E1VFVN30` theo đúng 5 ngưỡng Mục 5.4 (`MaxDD >= -18%`) → quyết định **Go/No-Go**.
4. **Bước 3 — Chỉ dựng Google Sheets & Notion khi Backtest ĐẠT:** Tạo Google Sheet 5 tab, 3 Notion Databases; làm tay Ví 1 trên 2 doanh nghiệp (`1 NON_FIN` + `1 BANK`), kiểm chứng chuẩn kế toán 2026 & OCR thuyết minh → chốt DDL Khối B.
5. **Bước 4 — Bật tự động hóa hoàn chỉnh 3 job cách ly:** Workflow `18:17 UTC+7` + Fallback `07:55 UTC+7` + keep-alive Supabase 3 ngày/lần + `pg_dump` tách tần suất (sổ lệnh hằng ngày, bảng giá hằng tuần) + Antigravity Scheduled Automations (nếu dùng cho AI) với quy tắc `SKIPPED_CATCHUP` sau `09:00 UTC+7`.

---

## Phụ lục A — DDL chuẩn Supabase cho Khối A (đã sửa đủ 7 lỗi chạy thử)

```sql
-- 1) Tạo schema riêng (không expose qua PostgREST) & tạo 2 role TRƯỚC khi tạo policy
CREATE SCHEMA IF NOT EXISTS trading;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_ai_ro') THEN
    CREATE ROLE role_ai_ro LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_app_writer') THEN
    CREATE ROLE role_app_writer LOGIN;
  END IF;
END $$;
-- Sau khi chạy DDL, đặt mật khẩu mạnh trong SQL Console Supabase (KHÔNG lưu vào repo):
-- ALTER ROLE role_ai_ro WITH PASSWORD '<mat-khau-manh-ai-ro>';
-- ALTER ROLE role_app_writer WITH PASSWORD '<mat-khau-manh-writer>';

-- Mặc định cho các bảng Khối B tạo sau này
-- (vẫn bắt buộc chạy ENABLE ROW LEVEL SECURITY + CREATE POLICY cho từng bảng mới!)
ALTER DEFAULT PRIVILEGES IN SCHEMA trading GRANT SELECT ON TABLES TO role_ai_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA trading GRANT SELECT, INSERT ON TABLES TO role_app_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA trading GRANT USAGE, SELECT ON SEQUENCES TO role_app_writer;

-- 2) Bảng tham chiếu (role_app_writer được SELECT, INSERT, UPDATE)
CREATE TABLE IF NOT EXISTS trading.trading_calendar (
    trade_date      DATE PRIMARY KEY,
    is_trading_day  BOOLEAN NOT NULL,
    session_idx     INT UNIQUE,
    holiday_note    TEXT
);

CREATE TABLE IF NOT EXISTS trading.instruments (
    symbol          TEXT PRIMARY KEY,
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('STOCK','ETF','INDEX')),
    floor           TEXT NOT NULL CHECK (floor IN ('HOSE','HNX','UPCOM')),
    icb_sector_l2   TEXT,
    sector_template TEXT CHECK (sector_template IN ('NON_FIN','BANK','PROPERTY','INSURER','BROKER')),
    listed_date     DATE,
    delisted_date   DATE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    CHECK (
      (instrument_type = 'STOCK' AND sector_template IS NOT NULL)
      OR (instrument_type IN ('ETF','INDEX') AND sector_template IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS trading.index_membership (
    index_code      TEXT NOT NULL,
    symbol          TEXT NOT NULL REFERENCES trading.instruments(symbol),
    effective_from  DATE NOT NULL,
    effective_to    DATE,
    source_url      TEXT,
    PRIMARY KEY (index_code, symbol, effective_from)
);

-- Giá thô: STOCK/ETF nhân 1.000 sang VND nguyên; INDEX (VNINDEX, VN30) GIỮ NGUYÊN điểm
CREATE TABLE IF NOT EXISTS trading.market_daily_prices_raw (
    trade_date      DATE NOT NULL REFERENCES trading.trading_calendar(trade_date),
    symbol          TEXT NOT NULL REFERENCES trading.instruments(symbol),
    open_vnd        NUMERIC(18,2),
    high_vnd        NUMERIC(18,2),
    low_vnd         NUMERIC(18,2),
    close_vnd       NUMERIC(18,2),
    basic_price_vnd NUMERIC(18,2),
    ceiling_vnd     NUMERIC(18,2),
    floor_vnd       NUMERIC(18,2),
    nm_volume       BIGINT,
    nm_value_vnd    NUMERIC(20,2),
    pe              NUMERIC(12,4),
    pb              NUMERIC(12,4),
    source          TEXT NOT NULL,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (trade_date, symbol)
);

-- Chỉ lưu hệ số điều chỉnh khi THAY ĐỔI (khoảng ngày) để vừa gói Supabase Free 500 MB
CREATE TABLE IF NOT EXISTS trading.price_adjustment_factors (
    factor_id        BIGSERIAL PRIMARY KEY,
    symbol           TEXT NOT NULL REFERENCES trading.instruments(symbol),
    effective_from   DATE NOT NULL,
    effective_to     DATE, -- NULL = còn hiệu lực tới hiện tại
    adj_factor       NUMERIC(18,10) NOT NULL CHECK (adj_factor > 0),
    ingestion_run_id UUID NOT NULL,
    ingested_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (symbol, effective_from, adj_factor)
);

CREATE TABLE IF NOT EXISTS trading.corporate_events (
    event_id          BIGSERIAL PRIMARY KEY,
    symbol            TEXT NOT NULL REFERENCES trading.instruments(symbol),
    ex_date           DATE NOT NULL,
    event_type        TEXT NOT NULL CHECK (event_type IN ('CASH_DIV','STOCK_DIV','SPLIT','RIGHTS','ESOP','PRIVATE_PLACEMENT')),
    adj_ratio         NUMERIC(18,10),
    cash_dividend_vnd NUMERIC(18,2),
    dilution_pct      NUMERIC(10,4),
    source_url        TEXT,
    detected_from     TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (symbol, ex_date, event_type)
);

-- 3) Bảng sổ & sự kiện bất biến (role_app_writer CHỈ SELECT, INSERT; REVOKE UPDATE, DELETE)
CREATE TABLE IF NOT EXISTS trading.strategy_versions (
    version_id        TEXT PRIMARY KEY,
    parent_version_id TEXT REFERENCES trading.strategy_versions(version_id),
    wallet_type       TEXT NOT NULL CHECK (wallet_type IN ('LONG','SHORT')),
    change_hypothesis TEXT NOT NULL,
    params_jsonb      JSONB NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trading.strategy_version_events (
    event_id    BIGSERIAL PRIMARY KEY,
    version_id  TEXT NOT NULL REFERENCES trading.strategy_versions(version_id),
    status      TEXT NOT NULL CHECK (status IN ('BACKTEST','SHADOW','CHAMPION','RETIRED')),
    reason      TEXT,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trading.portfolios (
    portfolio_id     TEXT PRIMARY KEY,
    version_id       TEXT NOT NULL REFERENCES trading.strategy_versions(version_id),
    book_type        TEXT NOT NULL CHECK (book_type IN ('BOOK_A_RULES','BOOK_B_AI_VETO')),
    run_mode         TEXT NOT NULL CHECK (run_mode IN ('BACKTEST','LIVE_PAPER')),
    run_id           UUID NOT NULL,
    initial_cash_vnd NUMERIC(20,2) NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (version_id, book_type, run_mode, run_id)
);

CREATE TABLE IF NOT EXISTS trading.pipeline_runs (
    run_id         BIGSERIAL PRIMARY KEY,
    run_date       DATE NOT NULL,
    job_name       TEXT NOT NULL CHECK (job_name IN ('TASK1_MARKET_BOOKA','TASK2_AI_VETO','TASK3_BOOKB_PUBLISH','KEEPALIVE','PG_DUMP')),
    status         TEXT NOT NULL CHECK (status IN ('STARTED','DONE','FAILED','TIMEOUT_FALLBACK','SKIPPED_HOLIDAY','SKIPPED_CATCHUP')),
    metadata_jsonb JSONB,
    recorded_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_date, job_name, status)
);

CREATE TABLE IF NOT EXISTS trading.signals (
    signal_id      BIGSERIAL PRIMARY KEY,
    portfolio_id   TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    signal_date    DATE NOT NULL,
    symbol         TEXT NOT NULL REFERENCES trading.instruments(symbol),
    setup_tag      TEXT NOT NULL,
    regime         TEXT NOT NULL CHECK (regime IN ('BULL','NEUTRAL','BEAR')),
    cb_state       TEXT NOT NULL CHECK (cb_state IN ('FULL_SIZE','PAUSED','HALF_SIZE')),
    gate_result    TEXT NOT NULL,
    stop_dist_pct  NUMERIC(8,4),
    target_pct     NUMERIC(8,4),
    raw_rank_score NUMERIC(14,6),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (portfolio_id, signal_date, symbol, setup_tag)
);

CREATE TABLE IF NOT EXISTS trading.ai_reviews (
    review_id    BIGSERIAL PRIMARY KEY,
    signal_id    BIGINT NOT NULL REFERENCES trading.signals(signal_id),
    portfolio_id TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    decision     TEXT NOT NULL CHECK (decision IN ('APPROVE','VETO','SKIPPED_CATCHUP','TIMEOUT_FALLBACK')),
    reason       TEXT,
    source_url   TEXT,
    reviewed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (signal_id, portfolio_id)
);

-- Lô 100 chỉ bắt buộc khi BUY; SELL cho phép lô lẻ (VD: 120 CP sau cổ tức cổ phiếu 20%)
CREATE TABLE IF NOT EXISTS trading.orders (
    order_id         BIGSERIAL PRIMARY KEY,
    signal_id        BIGINT REFERENCES trading.signals(signal_id),
    portfolio_id     TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    symbol           TEXT NOT NULL REFERENCES trading.instruments(symbol),
    side             TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    order_date       DATE NOT NULL,
    exec_target_date DATE NOT NULL,
    target_qty       INT NOT NULL CHECK (target_qty > 0 AND (side = 'SELL' OR target_qty % 100 = 0)),
    est_price_vnd    NUMERIC(18,2),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (portfolio_id, order_date, symbol, side)
);

CREATE TABLE IF NOT EXISTS trading.order_events (
    event_id     BIGSERIAL PRIMARY KEY,
    order_id     BIGINT NOT NULL REFERENCES trading.orders(order_id),
    event_date   DATE NOT NULL,
    event_type   TEXT NOT NULL CHECK (event_type IN (
        'SUBMITTED','CANCELLED_CEILING','CANCELLED_INSUFFICIENT_CASH',
        'QTY_REDUCED_CASH','PENDING_FLOOR_ROLLOVER','FILLED','EXPIRED'
    )),
    adjusted_qty INT,
    reason       TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (order_id, event_date, event_type)
);

CREATE TABLE IF NOT EXISTS trading.fills (
    fill_id                   BIGSERIAL PRIMARY KEY,
    order_id                  BIGINT NOT NULL REFERENCES trading.orders(order_id),
    portfolio_id              TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    symbol                    TEXT NOT NULL REFERENCES trading.instruments(symbol),
    side                      TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    exec_date                 DATE NOT NULL,
    exec_price_raw_vnd        NUMERIC(18,2) NOT NULL,
    qty                       INT NOT NULL CHECK (qty > 0 AND (side = 'SELL' OR qty % 100 = 0)),
    gross_value_vnd           NUMERIC(20,2) NOT NULL,
    fee_vnd                   NUMERIC(18,2) NOT NULL,
    tax_vnd                   NUMERIC(18,2) NOT NULL,
    slippage_est_vnd          NUMERIC(18,2) NOT NULL,
    net_cash_impact_vnd       NUMERIC(20,2) NOT NULL,
    stop_dist_pct             NUMERIC(8,4),
    target_pct                NUMERIC(8,4),
    earliest_exit_signal_date DATE,
    cash_settle_date          DATE,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (order_id, exec_date)
);

CREATE TABLE IF NOT EXISTS trading.position_events (
    pos_event_id        BIGSERIAL PRIMARY KEY,
    portfolio_id        TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    symbol              TEXT NOT NULL REFERENCES trading.instruments(symbol),
    ex_date             DATE NOT NULL,
    settle_date         DATE,
    event_type          TEXT NOT NULL CHECK (event_type IN (
        'CASH_DIV_PENDING','CASH_DIV_SETTLED',
        'STOCK_DIV_PENDING','STOCK_DIV_SETTLED',
        'SPLIT_ADJUSTED',
        'RIGHTS_PENDING','RIGHTS_EXERCISED','RIGHTS_SOLD','RIGHTS_EXPIRED'
    )),
    delta_shares        INT NOT NULL DEFAULT 0,
    entitlement_val_vnd NUMERIC(20,2) NOT NULL DEFAULT 0,
    source_event_id     BIGINT REFERENCES trading.corporate_events(event_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (portfolio_id, symbol, ex_date, event_type)
);

CREATE TABLE IF NOT EXISTS trading.paper_daily_nav (
    trade_date                     DATE NOT NULL REFERENCES trading.trading_calendar(trade_date),
    portfolio_id                   TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    cash_available_vnd             NUMERIC(20,2) NOT NULL,
    cash_pending_vnd               NUMERIC(20,2) NOT NULL,
    pending_entitlements_vnd       NUMERIC(20,2) NOT NULL,
    holdings_value_vnd             NUMERIC(20,2) NOT NULL,
    total_nav_vnd                  NUMERIC(20,2) NOT NULL,
    equity_weight_pct              NUMERIC(8,4) NOT NULL,
    daily_return_pct               NUMERIC(10,6),
    cum_return_pct                 NUMERIC(10,6),
    max_drawdown_pct               NUMERIC(10,6),
    circuit_breaker_state          TEXT NOT NULL CHECK (circuit_breaker_state IN ('FULL_SIZE','PAUSED','HALF_SIZE')),
    all_time_peak_nav              NUMERIC(20,2) NOT NULL,
    cb_anchor_peak_nav             NUMERIC(20,2) NOT NULL,
    half_size_peak_nav             NUMERIC(20,2),
    e1vfvn30_100_cum_pct           NUMERIC(10,6),
    e1vfvn30_matched_weight_cum_pct NUMERIC(10,6),
    PRIMARY KEY (trade_date, portfolio_id)
);

-- 4) Views (luôn dùng 1 ingestion_run_id nhất quán cho mỗi mã — không trộn 2 hệ số!)
CREATE OR REPLACE VIEW trading.v_market_prices_latest AS
WITH latest_run AS (
    SELECT symbol, ingestion_run_id
    FROM (
        SELECT symbol, ingestion_run_id,
               ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY ingested_at DESC, factor_id DESC) AS rn
        FROM trading.price_adjustment_factors
    ) t
    WHERE rn = 1
)
SELECT r.*,
       f.ingestion_run_id,
       COALESCE(f.adj_factor, 1.0) AS adj_factor,
       r.open_vnd  * COALESCE(f.adj_factor, 1.0) AS ad_open_vnd,
       r.high_vnd  * COALESCE(f.adj_factor, 1.0) AS ad_high_vnd,
       r.low_vnd   * COALESCE(f.adj_factor, 1.0) AS ad_low_vnd,
       r.close_vnd * COALESCE(f.adj_factor, 1.0) AS ad_close_vnd
FROM trading.market_daily_prices_raw r
LEFT JOIN latest_run lr ON lr.symbol = r.symbol
LEFT JOIN trading.price_adjustment_factors f
  ON f.symbol = r.symbol
 AND f.ingestion_run_id = lr.ingestion_run_id
 AND r.trade_date >= f.effective_from
 AND (f.effective_to IS NULL OR r.trade_date <= f.effective_to);

CREATE OR REPLACE VIEW trading.v_orders_current_status AS
SELECT DISTINCT ON (o.order_id)
       o.*, e.event_type AS latest_status, e.adjusted_qty, e.event_date AS status_date, e.reason
FROM trading.orders o
LEFT JOIN trading.order_events e ON e.order_id = o.order_id
ORDER BY o.order_id, e.event_id DESC;

-- 5) Khóa RLS & cấp quyền tối thiểu (idempotent)
REVOKE ALL ON SCHEMA trading FROM PUBLIC, anon, authenticated;
REVOKE ALL ON ALL TABLES IN SCHEMA trading FROM PUBLIC, anon, authenticated;

GRANT USAGE ON SCHEMA trading TO role_ai_ro, role_app_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA trading TO role_ai_ro;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA trading TO role_app_writer;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA trading TO role_app_writer;
REVOKE UPDATE, DELETE ON ALL TABLES IN SCHEMA trading FROM role_app_writer;

-- Cấp UPDATE riêng cho bảng tham chiếu
GRANT UPDATE ON
    trading.trading_calendar,
    trading.instruments,
    trading.index_membership,
    trading.corporate_events,
    trading.market_daily_prices_raw,
    trading.price_adjustment_factors
TO role_app_writer;

DO $$
DECLARE
  tbl TEXT;
  ref_tables TEXT[] := ARRAY[
    'trading_calendar','instruments','index_membership',
    'corporate_events','market_daily_prices_raw','price_adjustment_factors'
  ];
BEGIN
  FOR tbl IN SELECT tablename FROM pg_tables WHERE schemaname = 'trading' LOOP
    EXECUTE format('ALTER TABLE trading.%I ENABLE ROW LEVEL SECURITY;', tbl);
    EXECUTE format('DROP POLICY IF EXISTS p_ai_ro_select ON trading.%I;', tbl);
    EXECUTE format('CREATE POLICY p_ai_ro_select ON trading.%I FOR SELECT TO role_ai_ro USING (true);', tbl);
    EXECUTE format('DROP POLICY IF EXISTS p_writer_select ON trading.%I;', tbl);
    EXECUTE format('CREATE POLICY p_writer_select ON trading.%I FOR SELECT TO role_app_writer USING (true);', tbl);
    EXECUTE format('DROP POLICY IF EXISTS p_writer_insert ON trading.%I;', tbl);
    EXECUTE format('CREATE POLICY p_writer_insert ON trading.%I FOR INSERT TO role_app_writer WITH CHECK (true);', tbl);
    IF tbl = ANY(ref_tables) THEN
      EXECUTE format('DROP POLICY IF EXISTS p_writer_update ON trading.%I;', tbl);
      EXECUTE format('CREATE POLICY p_writer_update ON trading.%I FOR UPDATE TO role_app_writer USING (true) WITH CHECK (true);', tbl);
    END IF;
  END LOOP;
END $$;

-- Sao lưu bằng pg_dump (cùng hoặc mới hơn phiên bản server Supabase):
-- pg_dump --enable-row-security "$SUPABASE_AI_RO_URL" -n trading ...
```
