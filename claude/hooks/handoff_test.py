"""handoff.py のテスト。`python3 -I claude/hooks/handoff_test.py` で走らせる。"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "handoff.py"


def assistant(tokens, sidechain=False):
    return {"type": "assistant", "isSidechain": sidechain,
            "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 1000,
                                  "cache_read_input_tokens": tokens - 1002, "output_tokens": 50}}}


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="handoff-test-"))
        self.state = self.tmp / "state"
        self.cwd = "/Users/x/proj"
        self.env = {**os.environ, "CLAUDE_HANDOFF_DIR": str(self.state)}
        self.env.pop("CLAUDE_HANDOFF_PCT", None)
        self.env.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)

    def transcript(self, *entries):
        p = self.tmp / "t.jsonl"
        p.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return str(p)

    def size(self, sid, n):
        (self.state / "size").mkdir(parents=True, exist_ok=True)
        (self.state / "size" / sid).write_text(str(n))

    def run_hook(self, mode, payload):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), mode], input=json.dumps(payload),
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.stderr, "")
        return json.loads(r.stdout) if r.stdout.strip() else None

    def stop(self, sid, path):
        return self.run_hook("stop", {"session_id": sid, "transcript_path": path, "cwd": self.cwd})

    def test_below_threshold_does_nothing(self):
        self.size("s1", 200_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(150_000))))

    def test_over_threshold_blocks_once(self):
        self.size("s1", 200_000)
        path = self.transcript(assistant(100_000), assistant(167_000))
        out = self.stop("s1", path)
        self.assertEqual(out["decision"], "block")
        self.assertIn("84%", out["reason"])
        self.assertIn("/clear は自分で打たない", out["reason"])
        self.assertIsNone(self.stop("s1", path))  # 2 回目は差し戻さない

    def test_exactly_threshold_does_nothing(self):
        # 「80% を超えたら」なので、ちょうど 80% では差し戻さない
        self.size("s1", 200_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(160_000))))
        self.size("s2", 200_000)
        self.assertEqual(self.stop("s2", self.transcript(assistant(160_001)))["decision"], "block")

    def test_uses_window_size(self):
        # 100 万の窓なら、16.5 万トークンでは差し戻さない
        self.size("s1", 1_000_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(165_000))))

    def test_uses_compact_window(self):
        # compact の点が 40 万なら、100 万の窓でも 32 万を超えたところで差し戻す
        self.env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = "400000"
        self.size("s1", 1_000_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(320_000))))
        self.size("s2", 1_000_000)
        out = self.stop("s2", self.transcript(assistant(340_000)))
        self.assertIn("85%（340,000 / 400,000 トークン）", out["reason"])

    def test_compact_window_forms(self):
        # "400k" も読む。"auto"・10 万未満・窓より大きい値は窓のまま
        for v, size, tokens, blocks in (("400k", 1_000_000, 330_000, True), ("auto", 1_000_000, 330_000, False),
                                        ("50000", 1_000_000, 330_000, False), ("400000", 200_000, 170_000, True)):
            with self.subTest(v=v):
                self.env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = v
                sid = f"s-{v}"
                self.size(sid, size)
                out = self.stop(sid, self.transcript(assistant(tokens)))
                self.assertEqual(bool(out), blocks)

    def test_ignores_sidechain_usage(self):
        self.size("s1", 200_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(100_000), assistant(190_000, sidechain=True))))

    def test_compact_resets_usage(self):
        # compact のあとの最初の Stop では、そのターンの応答がまだ記録にない。compact の前の値で差し戻さない
        self.size("s1", 200_000)
        path = self.transcript(assistant(170_000), {"type": "system", "subtype": "compact_boundary"},
                               {"type": "user", "message": {"content": "要約"}})
        self.assertIsNone(self.stop("s1", path))
        self.assertFalse((self.state / "asked" / "s1").exists())  # 1 回きりの印も使わない

    def test_ignores_synthetic_usage(self):
        # API エラーや中断のときの行（model が <synthetic>、使用量は 0）で、直前の値を消さない
        self.size("s1", 200_000)
        synthetic = {"type": "assistant", "isApiErrorMessage": True,
                     "message": {"model": "<synthetic>", "usage": {"input_tokens": 0, "output_tokens": 0}}}
        self.assertEqual(self.stop("s1", self.transcript(assistant(170_000), synthetic))["decision"], "block")

    def age(self, sub, sid, days):
        t = time.time() - days * 24 * 3600
        os.utime(self.state / sub / sid, (t, t))

    def test_prune_keeps_own_size(self):
        # 8 日前から開いている会話。statusline は中身が同じなら書き直さないので、印の時刻は古いまま
        self.size("s1", 200_000)
        self.age("size", "s1", 8)
        self.assertEqual(self.stop("s1", self.transcript(assistant(170_000)))["decision"], "block")
        self.assertTrue((self.state / "size" / "s1").exists())

    def test_asked_survives_long_session(self):
        # 差し戻してから 8 日たっても、同じ会話では 2 回目を出さない
        self.size("s1", 200_000)
        path = self.transcript(assistant(170_000))
        self.assertEqual(self.stop("s1", path)["decision"], "block")
        self.age("size", "s1", 8)
        self.age("asked", "s1", 8)
        self.assertIsNone(self.stop("s1", path))
        self.size("s1", 200_000)  # 消えていれば statusline が書き直す
        self.assertIsNone(self.stop("s1", path))

    def test_prune_removes_other_old_marks(self):
        self.size("old", 200_000)
        self.age("size", "old", 8)
        self.size("s1", 200_000)
        self.stop("s1", self.transcript(assistant(10_000)))
        self.assertFalse((self.state / "size" / "old").exists())

    def test_no_size_does_nothing(self):
        self.assertIsNone(self.stop("s1", self.transcript(assistant(190_000))))

    def test_threshold_env(self):
        self.env["CLAUDE_HANDOFF_PCT"] = "50"
        self.size("s1", 200_000)
        self.assertEqual(self.stop("s1", self.transcript(assistant(110_000)))["decision"], "block")

    def test_start_loads_doc_after_clear(self):
        self.size("s1", 200_000)
        reason = self.stop("s1", self.transcript(assistant(170_000)))["reason"]
        doc = Path(reason.split("引き継ぎ資料を ")[1].split(" に Write")[0])
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text("# 目的\nテストの続き\n")

        out = self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": self.cwd})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("テストの続き", ctx)
        self.assertFalse(doc.exists())
        self.assertTrue((doc.parent / "done" / doc.name).exists())
        # 1 度読み込ませたら、次の /clear では読み込ませない
        self.assertIsNone(self.run_hook("start", {"session_id": "s3", "source": "clear", "cwd": self.cwd}))

    def test_start_needs_clear_source(self):
        folder = self.state / "-Users-x-proj"
        folder.mkdir(parents=True)
        doc = folder / "a.md"
        doc.write_text("資料")
        for payload in ({"session_id": "s2", "cwd": self.cwd},
                        {"session_id": "s2", "source": "startup", "cwd": self.cwd},
                        {"session_id": "s2", "source": "compact", "cwd": self.cwd}):
            self.assertIsNone(self.run_hook("start", payload))
        self.assertTrue(doc.exists())

    def test_start_ignores_other_folder_and_old_docs(self):
        folder = self.state / "-Users-x-proj"
        folder.mkdir(parents=True)
        old = folder / "old.md"
        old.write_text("古い")
        t = time.time() - 2 * 24 * 3600
        os.utime(old, (t, t))
        self.assertIsNone(self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": self.cwd}))
        (folder / "new.md").write_text("新しい")
        self.assertIsNone(self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": "/Users/x/other"}))


if __name__ == "__main__":
    unittest.main()
