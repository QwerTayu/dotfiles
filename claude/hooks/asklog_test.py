"""asklog.py と、guard.py からの記録のテスト。`python3 -I claude/hooks/asklog_test.py` で走らせる。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import asklog  # noqa: E402

# 偽の秘密の値は、guard.py 自身に止められないよう、つないで作る
FAKE_URL = "https://me:" + "hunter2pass" + "@example.com/r.git"
FAKE_GH = "gh" + "p_" + "A" * 36


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = Path(self.dir.name) / "state" / "asks.jsonl"
        self.env = {**os.environ, "CLAUDE_ASKLOG": str(self.log)}

    def tearDown(self):
        self.dir.cleanup()

    def hook(self, script: str, d: dict) -> subprocess.CompletedProcess:
        """settings.json と同じく python3 -I で動かす。"""
        return subprocess.run([sys.executable, "-I", str(HERE / script)], input=json.dumps(d),
                              capture_output=True, text=True, env=self.env)

    def lines(self) -> list[dict]:
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []


class Guard(Base):
    def test_ask_is_recorded_with_kind_and_rm_dirs(self):
        r = self.hook("guard.py", {"tool_name": "Bash", "session_id": "s1", "cwd": "/Users/me",
                                   "tool_input": {"command": "rm -rf /Users/me/proj/old", "description": "x"}})
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")
        [e] = self.lines()
        self.assertEqual((e["source"], e["decision"], e["kind"], e["session"]), ("guard", "ask", "rm", "s1"))
        self.assertEqual(e["rm"], ["/Users/me/proj/old"])
        self.assertEqual(e["rm_dirs"], ["/Users/me/proj"])

    def test_deny_secret_is_masked(self):
        r = self.hook("guard.py", {"tool_name": "Bash", "cwd": "/", "tool_input": {"command": f"git clone {FAKE_URL}"}})
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        [e] = self.lines()
        self.assertEqual((e["decision"], e["kind"]), ("deny", "secret"))
        self.assertNotIn("hunter2pass", self.log.read_text())
        self.assertIn("<伏せた: パスワード入りの URL>", e["command"])

    def test_nothing_recorded_when_guard_has_no_opinion(self):
        r = self.hook("guard.py", {"tool_name": "Bash", "cwd": "/", "tool_input": {"command": "ls"}})
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.lines(), [])

    def test_guard_still_answers_when_log_cannot_be_written(self):
        self.env["CLAUDE_ASKLOG"] = "/dev/null/cannot/asks.jsonl"
        r = self.hook("guard.py", {"tool_name": "Bash", "cwd": "/Users/me",
                                   "tool_input": {"command": "rm -rf /Users/me/proj/old", "description": "x"}})
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")


class Hooks(Base):
    def test_permission_request_records_and_prints_nothing(self):
        r = self.hook("asklog.py", {"hook_event_name": "PermissionRequest", "tool_name": "Write", "session_id": "s2",
                                    "cwd": "/Users/me", "permission_mode": "default",
                                    "tool_input": {"file_path": "/Users/me/notes/a.md", "content": "hi"}})
        self.assertEqual((r.returncode, r.stdout), (0, ""))  # 判定を返すと、確認の画面の動きが変わる
        [e] = self.lines()
        self.assertEqual((e["source"], e["decision"], e["kind"]), ("prompt", "ask", "write"))
        self.assertEqual((e["path"], e["dir"]), ("/Users/me/notes/a.md", "/Users/me/notes"))
        self.assertNotIn("content", e)

    def test_permission_denied_records_reason_and_masks(self):
        r = self.hook("asklog.py", {"hook_event_name": "PermissionDenied", "tool_name": "Bash", "tool_use_id": "tu1",
                                    "reason": "risky", "cwd": "/", "tool_input": {"command": f"echo {FAKE_GH}"}})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        [e] = self.lines()
        self.assertEqual((e["source"], e["decision"], e["reason"], e["tool_use_id"]), ("auto", "deny", "risky", "tu1"))
        self.assertNotIn(FAKE_GH, self.log.read_text())

    def test_mcp_keeps_short_values_only(self):
        self.hook("asklog.py", {"hook_event_name": "PermissionRequest", "tool_name": "mcp__slack-tmllab__slack_send_message",
                                "tool_input": {"channel_id": "C1", "message": "x" * 500}})
        [e] = self.lines()
        self.assertEqual(e["kind"], "mcp:slack-tmllab")
        self.assertEqual(e["input"], {"channel_id": "C1"})

    def test_broken_input_prints_nothing(self):
        r = subprocess.run([sys.executable, "-I", str(HERE / "asklog.py")], input="not json",
                           capture_output=True, text=True, env=self.env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_no_bytecode_cache_in_dotfiles(self):
        cache = HERE / "__pycache__"
        if cache.exists():
            self.skipTest("__pycache__ が前からある")
        self.hook("guard.py", {"tool_name": "Bash", "cwd": "/Users/me",
                               "tool_input": {"command": "rm -rf /Users/me/x", "description": "x"}})
        self.hook("asklog.py", {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                "tool_input": {"command": "ls"}})
        self.assertFalse(cache.exists())

    def test_unwritable_log_does_not_fail(self):
        self.env["CLAUDE_ASKLOG"] = "/dev/null/cannot/asks.jsonl"
        r = self.hook("asklog.py", {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                    "tool_input": {"command": "ls"}})
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class Judge(unittest.TestCase):
    def test_decide_matches_judge(self):
        import guard
        d = {"tool_name": "Bash", "cwd": "/Users/me", "tool_input": {"command": "rm -rf /Users/me/x", "description": "x"}}
        self.assertEqual(guard.decide(d), guard.judge(d)[:2])
        self.assertIsNone(guard.decide({"tool_name": "Bash", "cwd": "/", "tool_input": {"command": "ls"}}))

    def test_missing_description_keeps_what_it_would_ask(self):
        import guard
        d = {"tool_name": "Bash", "cwd": "/Users/me", "tool_input": {"command": "rm -rf /Users/me/x"}}
        self.assertEqual(guard.judge(d)[::2], ("deny", "description:rm"))


if __name__ == "__main__":
    unittest.main()
