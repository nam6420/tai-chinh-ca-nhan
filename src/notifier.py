"""Module gửi thông báo Telegram an toàn (cắt đoạn < 4.096 ký tự, không rò rỉ token)."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from src.env_loader import load_env_file

TELEGRAM_HARD_LIMIT = 4096
DEFAULT_CHUNK_LIMIT = 4000


class TelegramConfigError(RuntimeError):
    """Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID."""


class TelegramSendError(RuntimeError):
    """Lỗi khi gọi Telegram Bot API sendMessage (đã che token)."""


def split_telegram_message(text: str, max_len: int = DEFAULT_CHUNK_LIMIT) -> list[str]:
    """Cắt nội dung dài thành nhiều đoạn an toàn nhỏ hơn giới hạn 4.096 ký tự của Telegram.

    Ưu tiên cắt theo đoạn trống (`\\n\\n`), tiếp đến xuống dòng (`\\n`), khoảng trắng (` `),
    và cuối cùng mới cắt cứng để không bao giờ vượt `max_len`.
    """
    if max_len <= 0 or max_len > TELEGRAM_HARD_LIMIT:
        raise ValueError(f"max_len phải nằm trong (0, {TELEGRAM_HARD_LIMIT}], nhận được {max_len}")

    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_len:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned

    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break

        window = remaining[:max_len]
        cut = -1
        for sep in ("\n\n", "\n", " "):
            pos = window.rfind(sep)
            if pos >= max_len // 3:
                cut = pos + len(sep)
                break

        if cut <= 0:
            cut = max_len

        chunk = remaining[:cut].rstrip()
        if not chunk:
            chunk = remaining[:max_len]
            cut = max_len

        chunks.append(chunk)
        remaining = remaining[cut:].lstrip("\n")

    return chunks


def _mask_token(text: str, token: str) -> str:
    if token and token in text:
        return text.replace(token, "***REDACTED***")
    return text


def send_telegram_message(
    text: str,
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
    parse_mode: str | None = None,
    disable_web_page_preview: bool = True,
    max_len: int = DEFAULT_CHUNK_LIMIT,
    max_retries: int = 3,
    timeout_sec: int = 15,
    env_path: str | Path = ".env",
) -> list[dict[str, Any]]:
    """Gửi tin nhắn văn bản tới Telegram (tự động chia nhỏ < 4.096 ký tự).

    Đọc `TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID` từ biến môi trường hoặc tệp `.env`.
    Trả về danh sách phản hồi JSON từ Telegram API theo từng đoạn đã gửi.
    """
    if not bot_token or not chat_id:
        load_env_file(env_path)

    token = (bot_token or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    target_chat = (chat_id or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()

    if not token:
        raise TelegramConfigError("Thiếu TELEGRAM_BOT_TOKEN trong môi trường hoặc .env")
    if not target_chat:
        raise TelegramConfigError("Thiếu TELEGRAM_CHAT_ID trong môi trường hoặc .env")

    chunks = split_telegram_message(text, max_len=max_len)
    if not chunks:
        return []

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    responses: list[dict[str, Any]] = []

    for idx, chunk in enumerate(chunks, start=1):
        payload: dict[str, Any] = {
            "chat_id": target_chat,
            "text": chunk,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_err: Exception | None = None

        for attempt in range(1, max_retries + 1):
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    body = json.loads(raw)
                if not body.get("ok"):
                    desc = _mask_token(str(body.get("description", "unknown error")), token)
                    raise TelegramSendError(
                        f"Telegram API trả ok=false ở đoạn {idx}/{len(chunks)}: {desc}"
                    )
                responses.append(body)
                last_err = None
                break
            except urllib.error.HTTPError as exc:
                raw_err = ""
                try:
                    raw_err = exc.read().decode("utf-8", errors="replace")
                except Exception:
                    raw_err = str(exc)
                safe_err = _mask_token(raw_err, token)

                if exc.code == 429 and attempt < max_retries:
                    retry_after = 2
                    try:
                        err_json = json.loads(raw_err)
                        retry_after = int(err_json.get("parameters", {}).get("retry_after", 2))
                    except Exception:
                        retry_after = 2
                    time.sleep(min(max(retry_after, 1), 30))
                    last_err = TelegramSendError(f"HTTP 429 ở đoạn {idx}/{len(chunks)}: {safe_err}")
                    continue

                if exc.code >= 500 and attempt < max_retries:
                    time.sleep(attempt)
                    last_err = TelegramSendError(
                        f"HTTP {exc.code} ở đoạn {idx}/{len(chunks)}: {safe_err}"
                    )
                    continue

                raise TelegramSendError(
                    f"HTTP {exc.code} khi gửi đoạn {idx}/{len(chunks)}: {safe_err}"
                ) from None
            except TelegramSendError:
                raise
            except Exception as exc:
                safe_msg = _mask_token(f"{type(exc).__name__}: {exc}", token)
                last_err = TelegramSendError(
                    f"Lỗi mạng ở đoạn {idx}/{len(chunks)}: {safe_msg}"
                )
                if attempt < max_retries:
                    time.sleep(attempt)
                    continue
                raise last_err from None

        if last_err is not None:
            raise last_err

    return responses


if __name__ == "__main__":
    import sys

    msg = " ".join(sys.argv[1:]).strip() or "Kiểm tra kết nối Telegram từ src/notifier.py"
    res = send_telegram_message(msg)
    print(f"Đã gửi thành công {len(res)} đoạn tin nhắn Telegram.")
