"""Unit tests cho src/notifier.py và src/env_loader.py."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from src.env_loader import load_env_file
from src.notifier import (
    TELEGRAM_HARD_LIMIT,
    TelegramConfigError,
    TelegramSendError,
    send_telegram_message,
    split_telegram_message,
)
from src.telegram_templates import render_daily_brief_html


class TestNotifier(unittest.TestCase):
    def test_split_short_message_single_chunk(self) -> None:
        chunks = split_telegram_message("Báo cáo ngắn")
        self.assertEqual(chunks, ["Báo cáo ngắn"])

    def test_split_empty_message_returns_empty_list(self) -> None:
        self.assertEqual(split_telegram_message("   \n\n  "), [])

    def test_split_long_message_respects_hard_limit(self) -> None:
        lines = [f"Dòng {i:04d}: FPT đóng cửa 46.900 VND, cổ tức 20%." for i in range(250)]
        text = "\n".join(lines)
        self.assertGreater(len(text), TELEGRAM_HARD_LIMIT)

        chunks = split_telegram_message(text, max_len=4000)
        self.assertGreaterEqual(len(chunks), 3)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 4000)
            self.assertLess(len(chunk), TELEGRAM_HARD_LIMIT)

        rejoined = "\n".join(chunks)
        for line in lines:
            self.assertIn(line, rejoined)

    def test_split_unbreakable_token_hard_slices(self) -> None:
        text = "A" * 9000
        chunks = split_telegram_message(text, max_len=4000)
        self.assertEqual([len(c) for c in chunks], [4000, 4000, 1000])

    def test_invalid_max_len_raises(self) -> None:
        with self.assertRaises(ValueError):
            split_telegram_message("abc", max_len=5000)

    def test_missing_credentials_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_env = Path(tmp) / ".env"
            empty_env.write_text("TELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
            with mock.patch.dict("os.environ", {}, clear=True):
                with self.assertRaises(TelegramConfigError):
                    send_telegram_message("hello", env_path=empty_env)

    def test_token_never_leaked_in_http_error(self) -> None:
        secret_token = "123456:SUPER_SECRET_BOT_TOKEN"

        def fake_urlopen(req, timeout=15):
            body = io.BytesIO(
                f'{{"ok":false,"description":"Bad request for {secret_token}"}}'.encode("utf-8")
            )
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, body)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(TelegramSendError) as ctx:
                send_telegram_message(
                    "test",
                    bot_token=secret_token,
                    chat_id="999999",
                    max_retries=1,
                )
        self.assertNotIn(secret_token, str(ctx.exception))
        self.assertIn("***REDACTED***", str(ctx.exception))

    def test_send_chunks_success(self) -> None:
        sent_payloads: list[dict] = []

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return json.dumps({"ok": True, "result": {"message_id": len(sent_payloads)}}).encode(
                    "utf-8"
                )

        def fake_urlopen(req, timeout=15):
            sent_payloads.append(json.loads(req.data.decode("utf-8")))
            return FakeResp()

        long_text = "\n".join([f"Line {i} " + ("x" * 60) for i in range(100)])
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = send_telegram_message(
                long_text,
                bot_token="111:AAA",
                chat_id="222",
                max_len=2000,
            )

        self.assertGreaterEqual(len(res), 3)
        self.assertEqual(len(sent_payloads), len(res))
        for p in sent_payloads:
            self.assertEqual(p["chat_id"], "222")
            self.assertLessEqual(len(p["text"]), 2000)

    def test_load_env_file_strips_quotes_and_preserves_existing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                '# comment\nFOO="bar"\nBAZ=123\n',
                encoding="utf-8",
            )
            with mock.patch.dict("os.environ", {"FOO": "preset"}, clear=True):
                load_env_file(env_file)
                import os

                self.assertEqual(os.environ["FOO"], "preset")
                self.assertEqual(os.environ["BAZ"], "123")

    def test_render_daily_brief_html_escapes_special_chars(self) -> None:
        html_msg = render_daily_brief_html(
            trade_date="2026-12-28",
            regime="BULL",
            cb_state="FULL_SIZE",
            nav_a_vnd=51_250_000,
            nav_b_vnd=51_800_000,
            book_a_orders=["BUY FPT x100"],
            book_b_orders=[],
            highlights=["Lãi suất < 5% & ổn định"],
        )
        self.assertIn("&lt; 5% &amp; ổn định", html_msg)
        self.assertLess(len(html_msg), TELEGRAM_HARD_LIMIT)
        self.assertLessEqual(len(html_msg.splitlines()), 15)


if __name__ == "__main__":
    unittest.main()
