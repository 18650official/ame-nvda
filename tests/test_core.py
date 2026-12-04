# -*- coding: utf-8 -*-
"""不依赖 NVDA 的单元测试：python tests\\test_core.py"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

_WS_TMP = Path(r"D:\Dev\Rust\ALE\.analysis\tmp")
_WS_TMP.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(_WS_TMP)


def tmpdir() -> str:
    path = _WS_TMP / ('t' + uuid.uuid4().hex[:8])
    path.mkdir()
    return str(path)

PKG = Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"
sys.path.insert(0, str(PKG))

import context  # noqa: E402
import providers  # noqa: E402
import settings as settings_mod  # noqa: E402
import tree  # noqa: E402


# ---------------------------------------------------------------------------
# 假对象
# ---------------------------------------------------------------------------

def role(name: str):
    return SimpleNamespace(name=name)


class Loc:
    def __init__(self, left, top, width, height):
        self.left = left
        self.top = top
        self.width = width
        self.height = height
        self.right = left + width
        self.bottom = top + height


class FakeObject:
    def __init__(self, name="", role_name="BUTTON", value="", children=None, state_names=()):
        self.name = name
        self.role = role(role_name)
        self.roleText = role_name.title()
        self.value = value
        self.description = ""
        self.children = children or []
        self.states = [SimpleNamespace(name=s) for s in state_names]
        self.location = Loc(10, 20, 100, 30)

    def setFocus(self):
        self.focused = True

    def doAction(self):
        self.acted = True


# ---------------------------------------------------------------------------
# 树
# ---------------------------------------------------------------------------

class TreeTests(unittest.TestCase):
    def test_serialize_and_lines(self):
        root = FakeObject(
            "窗口",
            "WINDOW",
            children=[
                FakeObject("确定", "BUTTON"),
                FakeObject("文件名", "EDIT", value="a.txt"),
            ],
        )
        data = tree.serialize(root, max_depth=3, max_nodes=50)
        self.assertEqual(data["role"], "WINDOW")
        self.assertEqual(len(data["c"]), 2)
        lines = tree.to_lines(data)
        self.assertIn("0.1", "\n".join(lines))
        self.assertIn("a.txt", "\n".join(lines))

    def test_find_and_resolve(self):
        child = FakeObject("保存", "BUTTON")
        root = FakeObject("对话框", "DIALOG", children=[child])
        data = tree.serialize(root)
        hits = tree.find(data, "保存")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["p"], "0.0")
        resolved = tree.resolve_live(root, "0.0")
        self.assertIs(resolved, child)

    def test_password_is_not_serialized(self):
        obj = FakeObject("密码", "PASSWORDEDIT", value="secret", state_names=["PROTECTED"])
        data = tree.serialize(obj)
        self.assertNotIn("secret", json.dumps(data, ensure_ascii=False))
        self.assertIn("密码框", tree.describe(obj))

    def test_node_limit(self):
        children = [FakeObject(str(i), "TEXT") for i in range(30)]
        root = FakeObject("根", "WINDOW", children=children)
        data = tree.serialize(root, max_nodes=10)
        self.assertLessEqual(data["count"], 10)


# ---------------------------------------------------------------------------
# 上下文
# ---------------------------------------------------------------------------

class ContextTests(unittest.TestCase):
    def setUp(self):
        self.dir = tmpdir()
        self.archive = Path(self.dir) / "archive"

    def test_token_estimate(self):
        self.assertGreater(context.estimate_tokens("你好世界"), context.estimate_tokens("hello"))
        self.assertEqual(context.estimate_tokens(""), 0)

    def test_compress_and_search(self):
        cm = context.ContextManager(
            budget_tokens=300, compress_at=0.8, target=0.2, archive_dir=self.archive
        )
        for i in range(30):
            cm.add_user(f"第{i}条：我想让它帮我打开记事本并且输入一段很长的文字用于测试压缩")
            cm.add_assistant(f"好的，第{i}条已经处理。")
        self.assertTrue(cm.needs_compress())
        stats = cm.compress(lambda text: "早期用户要求打开记事本并输入文字。")
        self.assertGreater(stats["compressed"], 0)
        self.assertLess(cm.total_tokens(), 300)
        self.assertTrue(any(self.archive.glob("*.jsonl")))
        hits = cm.search_archive("记事本")
        self.assertTrue(hits)

    def test_archive_retention(self):
        cm = context.ContextManager(budget_tokens=200, archive_dir=self.archive, retention_days=30)
        for i in range(10):
            cm.add_user(f'旧内容 {i}')
            cm.add_assistant('收到')
        cm.compress(None)
        files = list(self.archive.glob("*.jsonl"))
        self.assertTrue(files)
        old = time.time() - 40 * 86400
        os.utime(files[0], (old, old))
        self.assertEqual(cm.purge_old(), 1)

    def test_clear_request_detection(self):
        self.assertTrue(context.is_clear_request("清空上下文"))
        self.assertTrue(context.is_clear_request("请帮我清除缓存。"))
        self.assertTrue(context.is_clear_request("重新开始对话"))
        self.assertTrue(context.is_clear_request("清空之前所有的历史记录"))
        self.assertTrue(context.is_clear_request("请帮我识别现在的验证码，识别之前请你清空之前所有的历史记录。"))
        self.assertFalse(context.is_clear_request("怎么清空上下文？"))
        self.assertFalse(context.is_clear_request("清空上下文吗"))
        self.assertFalse(context.is_clear_request("清空浏览器历史"))
        self.assertFalse(context.is_clear_request("今天天气怎么样"))
        self.assertFalse(context.is_clear_request(""))

    def test_prune_images_keeps_latest(self):
        messages = [
            {"role": "user", "content": "开始"},
            {"role": "user", "content": [{"type": "text", "text": "图1"}, {"type": "image_url", "image_url": {"url": "a"}}]},
            {"role": "assistant", "content": "看到图1"},
            {"role": "user", "content": [{"type": "text", "text": "图2"}, {"type": "image_url", "image_url": {"url": "b"}}]},
            {"role": "user", "content": [{"type": "text", "text": "图3"}, {"type": "image_url", "image_url": {"url": "c"}}]},
        ]
        removed = context.prune_images(messages, keep=2)
        self.assertEqual(removed, 1)
        urls = [
            part["image_url"]["url"]
            for message in messages
            if isinstance(message.get("content"), list)
            for part in message["content"]
            if part.get("type") == "image_url"
        ]
        self.assertEqual(urls, ["b", "c"])
        # 文字消息不能被误删
        self.assertEqual(messages[0]["content"], "开始")
        self.assertEqual(context.prune_images(messages, keep=2), 0)
        self.assertEqual(context.prune_images(messages, keep=0), 2)

    def test_prune_images_keeps_a_whole_captcha_round(self):
        """验证码要同时留住提示行、增强图、编号图和最新局部，4 张是底线。"""
        messages = [{"role": "user", "content": "开始"}]
        for index in range(6):
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"图{index}"},
                        {"type": "image_url", "image_url": {"url": str(index)}},
                    ],
                }
            )
        self.assertEqual(context.prune_images(messages, keep=4), 2)
        urls = [
            part["image_url"]["url"]
            for message in messages
            if isinstance(message.get("content"), list)
            for part in message["content"]
            if part.get("type") == "image_url"
        ]
        self.assertEqual(urls, ["2", "3", "4", "5"])

    def test_drop_images_clears_the_previous_turn(self):
        cm = context.ContextManager(archive_dir=self.archive)
        cm.add_user("第一轮")
        cm.add_message(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "上一轮的截图"},
                    {"type": "image_url", "image_url": {"url": "old"}},
                ],
            }
        )
        cm.add_assistant("看到旧图")
        cm.add_user("第二轮")
        self.assertEqual(cm.drop_images(), 1)
        self.assertEqual([m["role"] for m in cm.messages], ["user", "assistant", "user"])
        self.assertEqual(cm.drop_images(), 0)
        # 纯文字消息一条都不能少
        self.assertEqual(cm.messages[0]["content"], "第一轮")
        self.assertEqual(cm.messages[-1]["content"], "第二轮")

    def test_state_roundtrip_drops_tool_history(self):
        cm = context.ContextManager(archive_dir=self.archive)
        cm.add_user("你好")
        cm.add_message({"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]})
        cm.add_tool("read_tree", "{}", "1")
        cm.add_assistant("在。")
        path = Path(self.dir) / "state.json"
        cm.save_state(path)

        restored = context.ContextManager(archive_dir=self.archive)
        restored.load_state(path)
        roles = [m["role"] for m in restored.messages]
        self.assertEqual(roles, ["user", "assistant"])


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

class SettingsTests(unittest.TestCase):
    def test_defaults_and_save(self):
        tmp = tmpdir()
        s = settings_mod.Settings(Path(tmp))
        self.assertEqual(s.api["model"], "deepseek-flash")
        self.assertEqual(s.hotkeys["chat"], "kb:NVDA+alt+v")
        self.assertEqual(s.hotkeys["voice"], "kb:NVDA+alt+space")
        self.assertEqual(s.screenshot["max_depth"], 3)
        self.assertEqual(s.screenshot["max_variant_depth"], 8)
        s.set("api", "model", "deepseek-v4-pro")
        s.save()
        again = settings_mod.Settings(Path(tmp))
        self.assertEqual(again.api["model"], "deepseek-v4-pro")

    def test_key_from_env(self):
        tmp = tmpdir()
        s = settings_mod.Settings(Path(tmp))
        os.environ["DEEPSEEK_API_KEY"] = "test-key"
        try:
            self.assertEqual(s.api_key(), "test-key")
        finally:
            os.environ.pop("DEEPSEEK_API_KEY", None)


# ---------------------------------------------------------------------------
# 模型客户端（本地假服务器）
# ---------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.endswith("/models"):
            self._send({"data": [{"id": "deepseek-flash"}]})
        else:
            self._send({"error": {"message": "nope"}}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("Authorization") == "Bearer bad":
            self._send({"error": {"message": "invalid key"}}, 401)
            return
        if body.get("tools"):
            self._send(
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "read_tree", "arguments": "{}"},
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ]
                }
            )
            return
        self._send(
            {
                "choices": [{"message": {"content": "在。"}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 3},
            }
        )

    def _send(self, data, code=200):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def client(self, key="good"):
        return providers.ChatClient(self.base, key, "deepseek-flash", timeout=10)

    def test_chat(self):
        result = self.client().chat([{"role": "user", "content": "在吗"}])
        self.assertEqual(result.content, "在。")

    def test_tool_call_parsed(self):
        result = self.client().chat(
            [{"role": "user", "content": "读树"}],
            tools=[{"type": "function", "function": {"name": "read_tree", "parameters": {}}}],
        )
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(result.tool_calls[0].name, "read_tree")

    def test_auth_error(self):
        with self.assertRaises(providers.ProviderError) as ctx:
            self.client("bad").chat([{"role": "user", "content": "x"}])
        self.assertEqual(ctx.exception.kind, "auth")

    def test_models(self):
        self.assertIn("deepseek-flash", self.client().models())


if __name__ == "__main__":
    unittest.main(verbosity=2)
