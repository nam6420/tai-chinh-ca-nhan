-- Phụ lục A — DDL chuẩn Supabase cho Khối A (Kế hoạch v2.4 Cloud-First)
-- Nguồn: research/briefs/two-wallet-automation-plan-v2-2026-12-28.md
-- Lưu ý bảo mật:
--   1) Chạy file này bằng role quản trị (postgres / Supabase SQL Editor / MCP).
--   2) Sau khi chạy, đặt mật khẩu mạnh cho role_ai_ro và role_app_writer (KHÔNG lưu vào repo):
--        ALTER ROLE role_ai_ro WITH PASSWORD '<mat-khau-manh-ai-ro>';
--        ALTER ROLE role_app_writer WITH PASSWORD '<mat-khau-manh-writer>';
--   3) Hai View dùng security_invoker = true (Postgres 15+) để tôn trọng RLS của người gọi.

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
    trade_date                      DATE NOT NULL REFERENCES trading.trading_calendar(trade_date),
    portfolio_id                    TEXT NOT NULL REFERENCES trading.portfolios(portfolio_id),
    cash_available_vnd              NUMERIC(20,2) NOT NULL,
    cash_pending_vnd                NUMERIC(20,2) NOT NULL,
    pending_entitlements_vnd        NUMERIC(20,2) NOT NULL,
    holdings_value_vnd              NUMERIC(20,2) NOT NULL,
    total_nav_vnd                   NUMERIC(20,2) NOT NULL,
    equity_weight_pct               NUMERIC(8,4) NOT NULL,
    daily_return_pct                NUMERIC(10,6),
    cum_return_pct                  NUMERIC(10,6),
    max_drawdown_pct                NUMERIC(10,6),
    circuit_breaker_state           TEXT NOT NULL CHECK (circuit_breaker_state IN ('FULL_SIZE','PAUSED','HALF_SIZE')),
    all_time_peak_nav               NUMERIC(20,2) NOT NULL,
    cb_anchor_peak_nav              NUMERIC(20,2) NOT NULL,
    half_size_peak_nav              NUMERIC(20,2),
    e1vfvn30_100_cum_pct            NUMERIC(10,6),
    e1vfvn30_matched_weight_cum_pct NUMERIC(10,6),
    PRIMARY KEY (trade_date, portfolio_id)
);

-- 4) Views (luôn dùng 1 ingestion_run_id nhất quán cho mỗi mã — không trộn 2 hệ số!)
CREATE OR REPLACE VIEW trading.v_market_prices_latest
WITH (security_invoker = true) AS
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

CREATE OR REPLACE VIEW trading.v_orders_current_status
WITH (security_invoker = true) AS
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
