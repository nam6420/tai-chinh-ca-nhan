"""Tải dữ liệu lịch sử rổ động HOSE (2021-07-01 -> hiện tại) từ VNDirect Finfo API.

Thiết kế giảm thiên lệch sống sót (survivorship bias):
  1) Tải lịch phiên HOSE từ VNINDEX (`vnmarket_prices`).
  2) Quét cắt ngang `floor:HOSE` theo từng tháng suốt giai đoạn 2021-07..2026-12
     để thu thập mọi mã từng niêm yết trên HOSE (bao gồm mã đã hủy niêm yết / chuyển sàn
     như FLC, ROS, IBC, POM, AMD, HAI, HNG, TGG...).
  3) Tải chuỗi giá ngày cho từng mã (chỉ giữ phiên có `floor == 'HOSE'`).
  4) Lọc rổ động: giữ mọi cổ phiếu HOSE đạt `ADTV20(t) >= 50 tỷ VND` ở ít nhất 1 phiên
     từ `2022-01-01` trở đi, cộng `VNINDEX` và `E1VFVN30`.
  5) Lưu cache cục bộ (bị .gitignore chặn) tại `data/raw/payloads/`.
"""

from __future__ import annotations

import concurrent.futures
import gzip
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

VNDIRECT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

DEFAULT_START_DATE = "2021-07-01"
DEFAULT_BACKTEST_START = "2022-01-01"
ADTV20_THRESHOLD_VND = 50_000_000_000.0  # 50 tỷ VND/phiên
DEFAULT_CACHE_PATH = Path("data/raw/payloads/step2_hose_2021_2026.json.gz")


def _http_get_json(url: str, *, retries: int = 3, timeout: int = 25) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=VNDIRECT_HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.5 * attempt)
    raise RuntimeError(f"Lỗi tải URL {url}: {last_err}")


def map_icb_l2_to_template(icb_en: str | None, icb_vi: str | None) -> str:
    """Ánh xạ ngành ICB cấp 2 sang 5 mẫu ngành của kế hoạch v2.4."""
    text = f"{icb_en or ''} {icb_vi or ''}".lower()
    if "bank" in text or "ngân hàng" in text:
        return "BANK"
    if "insurance" in text or "bảo hiểm" in text:
        return "INSURER"
    if "real estate" in text or "bất động sản" in text:
        return "PROPERTY"
    if "financial services" in text or "dịch vụ tài chính" in text:
        return "BROKER"
    return "NON_FIN"


def fetch_industry_l2_map() -> dict[str, dict[str, str]]:
    """Lấy bảng phân ngành ICB cấp 2 từ VNDirect cho toàn thị trường."""
    url = "https://api-finfo.vndirect.com.vn/v4/industry_classification?q=industryLevel:2&size=100"
    payload = _http_get_json(url)
    mapping: dict[str, dict[str, str]] = {}
    for row in payload.get("data") or []:
        vi_name = (row.get("vietnameseName") or "").strip()
        en_name = (row.get("englishName") or "").strip()
        template = map_icb_l2_to_template(en_name, vi_name)
        codes = (row.get("codeList") or "").split(",")
        for c in codes:
            sym = c.strip().upper()
            if sym:
                mapping[sym] = {
                    "icb_sector_l2": vi_name or en_name or "Khác",
                    "sector_template": template,
                }
    return mapping


def fetch_hose_stock_metadata() -> dict[str, dict[str, Any]]:
    """Lấy danh sách siêu dữ liệu mã HOSE hiện tại (cả listed & delisted)."""
    url = "https://api-finfo.vndirect.com.vn/v4/stocks?q=floor:HOSE~type:STOCK&size=2000"
    payload = _http_get_json(url)
    meta: dict[str, dict[str, Any]] = {}
    for row in payload.get("data") or []:
        code = (row.get("code") or "").strip().upper()
        if code:
            meta[code] = {
                "status": row.get("status"),
                "listed_date": row.get("listedDate"),
                "delisted_date": row.get("delistedDate"),
                "company_name": row.get("companyName"),
            }
    return meta


def fetch_vnindex_and_calendar(start_date: str = DEFAULT_START_DATE) -> list[dict[str, Any]]:
    url = (
        "https://api-finfo.vndirect.com.vn/v4/vnmarket_prices"
        f"?sort=date:asc&size=2500&q=code:VNINDEX~date:gte:{start_date}"
    )
    payload = _http_get_json(url)
    rows = payload.get("data") or []
    rows.sort(key=lambda r: r["date"])
    return rows


def discover_historical_hose_stocks(calendar_dates: list[str]) -> tuple[set[str], list[str]]:
    """Quét cắt ngang 1 phiên/tháng trên `floor:HOSE` để tìm mọi mã từng giao dịch trên HOSE."""
    # Chọn ngày giao dịch đầu tiên của mỗi tháng YYYY-MM + ngày cuối cùng
    monthly_dates: list[str] = []
    seen_ym: set[str] = set()
    for d in calendar_dates:
        ym = d[:7]
        if ym not in seen_ym:
            seen_ym.add(ym)
            monthly_dates.append(d)
    if calendar_dates and calendar_dates[-1] not in monthly_dates:
        monthly_dates.append(calendar_dates[-1])

    discovered: set[str] = set()

    def _probe_date(d: str) -> set[str]:
        url = f"https://api-finfo.vndirect.com.vn/v4/stock_prices?q=floor:HOSE~date:{d}&size=1000"
        payload = _http_get_json(url)
        syms = set()
        for r in payload.get("data") or []:
            if r.get("type") == "STOCK" and r.get("code"):
                syms.add(r["code"].strip().upper())
        return syms

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for syms in ex.map(_probe_date, monthly_dates):
            discovered.update(syms)

    return discovered, monthly_dates


def _slim_price_row(r: dict[str, Any]) -> dict[str, Any]:
    """Chỉ giữ các trường cần thiết để nén gọn cache cục bộ."""
    return {
        "d": r.get("date"),
        "o": r.get("open"),
        "h": r.get("high"),
        "l": r.get("low"),
        "c": r.get("close"),
        "ao": r.get("adOpen"),
        "ah": r.get("adHigh"),
        "al": r.get("adLow"),
        "ac": r.get("adClose"),
        "bp": r.get("basicPrice"),
        "ceil": r.get("ceilingPrice"),
        "flr": r.get("floorPrice"),
        "vol": r.get("nmVolume"),
        "val": r.get("nmValue"),
        "floor": r.get("floor"),
    }


def _fetch_symbol_history(symbol: str, start_date: str) -> tuple[str, list[dict[str, Any]], str | None]:
    url = (
        "https://api-finfo.vndirect.com.vn/v4/stock_prices"
        f"?sort=date:asc&size=2500&q=code:{symbol}~date:gte:{start_date}"
    )
    try:
        payload = _http_get_json(url)
        raw_rows = payload.get("data") or []
        hose_rows = [_slim_price_row(r) for r in raw_rows if r.get("floor") == "HOSE" and r.get("date")]
        hose_rows.sort(key=lambda r: r["d"])
        return symbol, hose_rows, None
    except Exception as exc:
        return symbol, [], str(exc)


def _max_adtv20_since(rows: list[dict[str, Any]], backtest_start: str) -> float:
    """Tính ADTV20 (trượt 20 phiên theo nmValue) lớn nhất kể từ `backtest_start`."""
    if len(rows) < 20:
        return 0.0
    vals = [float(r["val"] or 0.0) for r in rows]
    dates = [r["d"] for r in rows]
    running = sum(vals[:20])
    max_adtv = running / 20.0 if dates[19] >= backtest_start else 0.0
    for i in range(20, len(vals)):
        running += vals[i] - vals[i - 20]
        if dates[i] >= backtest_start:
            adtv = running / 20.0
            if adtv > max_adtv:
                max_adtv = adtv
    return max_adtv


def build_or_load_dataset(
    *,
    cache_path: Path = DEFAULT_CACHE_PATH,
    start_date: str = DEFAULT_START_DATE,
    backtest_start: str = DEFAULT_BACKTEST_START,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Tải và cache bộ dữ liệu rổ động HOSE 2021-07..hiện tại."""
    if cache_path.is_file() and not force_refresh:
        with gzip.open(cache_path, "rt", encoding="utf-8") as f:
            return json.load(f)

    t0 = time.perf_counter()
    print("[1/5] Tải lịch giao dịch & VNINDEX từ VNDirect...", flush=True)
    vnindex_raw = fetch_vnindex_and_calendar(start_date=start_date)
    vnindex_rows = [_slim_price_row(r) for r in vnindex_raw]
    calendar_dates = [r["d"] for r in vnindex_rows]
    last_market_date = calendar_dates[-1]

    print(f"[2/5] Quét cắt ngang HOSE ({len(calendar_dates)} phiên, {calendar_dates[0]}..{last_market_date}) & phân ngành ICB cấp 2...", flush=True)
    icb_map = fetch_industry_l2_map()
    hose_meta = fetch_hose_stock_metadata()
    hist_syms, probed_dates = discover_historical_hose_stocks(calendar_dates)
    all_candidates = sorted(hist_syms | set(hose_meta.keys()))
    print(f"      Tìm thấy {len(all_candidates)} mã cổ phiếu HOSE ứng viên ({len(hist_syms)} từ quét lịch sử {len(probed_dates)} tháng).", flush=True)

    print("[3/5] Tải E1VFVN30 và chuỗi giá lịch sử từng mã HOSE...", flush=True)
    _, e1v_rows, e1v_err = _fetch_symbol_history("E1VFVN30", start_date)
    if e1v_err or not e1v_rows:
        raise RuntimeError(f"Không tải được E1VFVN30: {e1v_err}")

    qualified_stocks: dict[str, list[dict[str, Any]]] = {}
    instruments_meta: dict[str, dict[str, Any]] = {}
    failed_symbols: dict[str, str] = {}
    empty_hose_symbols: list[str] = []
    delisted_or_left_hose_all = 0
    delisted_or_left_hose_qualified: list[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(_fetch_symbol_history, sym, start_date): sym for sym in all_candidates}
        done_cnt = 0
        for fut in concurrent.futures.as_completed(futures):
            done_cnt += 1
            sym, rows, err = fut.result()
            if err:
                failed_symbols[sym] = err
                continue
            if not rows:
                empty_hose_symbols.append(sym)
                continue

            last_sym_date = rows[-1]["d"]
            is_active = last_sym_date >= calendar_dates[-5]
            if not is_active:
                delisted_or_left_hose_all += 1

            max_adtv20 = _max_adtv20_since(rows, backtest_start)
            if max_adtv20 >= ADTV20_THRESHOLD_VND:
                qualified_stocks[sym] = rows
                icb_info = icb_map.get(sym, {"icb_sector_l2": "Khác", "sector_template": "NON_FIN"})
                meta_info = hose_meta.get(sym, {})
                instruments_meta[sym] = {
                    "symbol": sym,
                    "instrument_type": "STOCK",
                    "floor": "HOSE",
                    "icb_sector_l2": icb_info["icb_sector_l2"],
                    "sector_template": icb_info["sector_template"],
                    "listed_date": meta_info.get("listed_date"),
                    "delisted_date": None if is_active else last_sym_date,
                    "is_active": is_active,
                    "max_adtv20_vnd": round(max_adtv20, 2),
                    "first_hose_date": rows[0]["d"],
                    "last_hose_date": last_sym_date,
                }
                if not is_active:
                    delisted_or_left_hose_qualified.append(sym)

            if done_cnt % 150 == 0 or done_cnt == len(all_candidates):
                print(
                    f"      Tiến độ: {done_cnt}/{len(all_candidates)} mã | "
                    f"Đạt ADTV20>=50 tỷ: {len(qualified_stocks)} mã | Lỗi: {len(failed_symbols)}",
                    flush=True,
                )

    dataset = {
        "meta": {
            "fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "start_date": start_date,
            "backtest_start": backtest_start,
            "end_date": last_market_date,
            "calendar_sessions": len(calendar_dates),
            "monthly_probes": len(probed_dates),
            "candidates_total": len(all_candidates),
            "candidates_failed": len(failed_symbols),
            "failed_symbols": failed_symbols,
            "candidates_empty_hose": len(empty_hose_symbols),
            "delisted_or_left_hose_total": delisted_or_left_hose_all,
            "qualified_stocks_count": len(qualified_stocks),
            "qualified_delisted_or_left_hose": sorted(delisted_or_left_hose_qualified),
            "elapsed_sec": round(time.perf_counter() - t0, 1),
        },
        "calendar_dates": calendar_dates,
        "vnindex": vnindex_rows,
        "e1vfvn30": e1v_rows,
        "instruments": instruments_meta,
        "stocks": qualified_stocks,
    }

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(cache_path, "wt", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False)
    size_mb = cache_path.stat().st_size / (1024 * 1024)
    print(f"[4/5] Đã lưu cache cục bộ: {cache_path} ({size_mb:.2f} MB) trong {dataset['meta']['elapsed_sec']}s.", flush=True)
    return dataset


if __name__ == "__main__":
    ds = build_or_load_dataset()
    print(json.dumps(ds["meta"], ensure_ascii=False, indent=2))
