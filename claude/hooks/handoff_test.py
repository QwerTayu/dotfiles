"""handoff.py のテスト。`python3 -I claude/hooks/handoff_test.py` で走らせる。"""

import json
import os
import shutil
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
        self.env["CLAUDE_HANDOFF_OWNER"] = "p1"  # フックを動かしている claude のプロセス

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
        self.assertIsNone(self.stop("s1", self.transcript(assistant(130_000))))

    def test_over_threshold_blocks_once(self):
        self.size("s1", 200_000)
        path = self.transcript(assistant(100_000), assistant(167_000))
        out = self.stop("s1", path)
        self.assertEqual(out["decision"], "block")
        self.assertIn("84%", out["reason"])
        self.assertIn("/clear は自分で打たない", out["reason"])
        self.assertIsNone(self.stop("s1", path))  # 2 回目は差し戻さない

    def test_exactly_threshold_does_nothing(self):
        # 「70% を超えたら」なので、ちょうど 70% では差し戻さない
        self.size("s1", 200_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(140_000))))
        self.size("s2", 200_000)
        self.assertEqual(self.stop("s2", self.transcript(assistant(140_001)))["decision"], "block")

    def test_uses_window_size(self):
        # 100 万の窓なら、16.5 万トークンでは差し戻さない
        self.size("s1", 1_000_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(165_000))))

    def test_uses_compact_window(self):
        # compact の点が 40 万なら、100 万の窓でも 28 万を超えたところで差し戻す
        self.env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = "400000"
        self.size("s1", 1_000_000)
        self.assertIsNone(self.stop("s1", self.transcript(assistant(280_000))))
        self.size("s2", 1_000_000)
        out = self.stop("s2", self.transcript(assistant(340_000)))
        self.assertIn("85%（340,000 / 400,000 トークン）", out["reason"])

    def test_settings_compact_after_handoff(self):
        # settings.json の compact の点が、差し戻す点より上にあるか。放置したときの compact（既定 20 万）が
        # 差し戻しより先に来ると、資料を書かせる前に要約されてしまう
        env = json.loads((HERE.parent / "settings.json").read_text())["env"]
        window = int(env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"])
        handoff_at = window * float(env.get("CLAUDE_HANDOFF_PCT", "70")) / 100
        self.assertGreater(int(env.get("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", "200000")), handoff_at)
        self.assertGreater(window - 33_000, handoff_at)  # 自動 compact は窓の約 3.3 万手前で起きる

    def test_settings_allows_only_docs(self):
        # Claude が触るのは資料（docs/ と docs/done/）だけ。size/・asked/・pending/ はフックの印なので、聞かずに書き換えさせない
        allow = json.loads((HERE.parent / "settings.json").read_text())["permissions"]["allow"]
        rules = [r for r in allow if "claude-handoff" in r]
        self.assertEqual(sorted(rules), ["Edit(~/.local/state/claude-handoff/docs/**)",
                                         "Read(~/.local/state/claude-handoff/docs/**)"])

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

    def test_ignores_zero_usage(self):
        # <synthetic> でなくても、使用量が 0 の行で直前の値を消さない
        self.size("s1", 200_000)
        zero = {"type": "assistant", "message": {"model": "claude-opus-5-5",
                                                 "usage": {"input_tokens": 0, "output_tokens": 0}}}
        self.assertEqual(self.stop("s1", self.transcript(assistant(170_000), zero))["decision"], "block")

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

    def test_asked_survives_other_sessions_prune(self):
        # A を差し戻して 8 日たち、そのあいだに B の Stop が掃除しても、再開した A は差し戻さない
        self.size("a", 200_000)
        path = self.transcript(assistant(170_000))
        self.assertEqual(self.stop("a", path)["decision"], "block")
        self.age("asked", "a", 8)
        self.age("size", "a", 8)
        self.size("b", 200_000)
        self.stop("b", self.transcript(assistant(10_000)))
        self.assertTrue((self.state / "asked" / "a").exists())
        self.size("a", 200_000)  # 再開すると statusline が書き直す
        self.assertIsNone(self.stop("a", path))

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

    def handoff(self, sid, text="# 目的\nテストの続き\n", cwd=None):
        """差し戻させ、Claude の代わりに引き継ぎ資料を書く。資料のパスを返す。"""
        self.size(sid, 200_000)
        out = self.run_hook("stop", {"session_id": sid, "transcript_path": self.transcript(assistant(170_000)),
                                     "cwd": cwd or self.cwd})
        doc = Path(out["reason"].split("引き継ぎ資料を ")[1].split(" に Write")[0])
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text(text)
        return doc

    def start(self, cwd=None):
        """/clear のあとの SessionStart。渡されたパスの資料の中身を返す（Claude が Read する代わり）。"""
        out = self.run_hook("start", {"session_id": "new", "source": "clear", "cwd": cwd or self.cwd})
        if not out:
            return None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        return Path(ctx.split("引き継ぎ資料を ")[1].split(" に残した")[0]).read_text()

    def test_start_loads_doc_after_clear(self):
        doc = self.handoff("s1")
        out = self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": self.cwd})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        moved = doc.parent / "done" / doc.name
        self.assertIn(f"引き継ぎ資料を {moved} に残した", ctx)
        self.assertIn("Read", ctx)
        self.assertFalse(doc.exists())
        self.assertTrue(moved.exists())
        # 1 度読み込ませたら、次の /clear では読み込ませない
        self.assertIsNone(self.run_hook("start", {"session_id": "s3", "source": "clear", "cwd": self.cwd}))

    def test_start_passes_path_not_body(self):
        # 1 万字を超える資料でも、渡す文は短いまま（additionalContext は 1 万字を超えると 2,000 字に切られる）
        self.handoff("s1", text="# 目的\n" + "長い資料。" * 3000 + "\n末尾の大事なこと\n")
        out = self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": self.cwd})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertLess(len(ctx), 2000)
        self.assertNotIn("長い資料", ctx)

    def test_start_answers_the_current_input(self):
        # 渡す文は /clear のあとの最初の入力と一緒に届く。その入力を後回しにさせず、残りの作業だけを止める
        self.handoff("s1")
        ctx = self.run_hook("start", {"session_id": "s2", "source": "clear", "cwd": self.cwd})["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("次の入力を待って", ctx)
        self.assertIn("ユーザーの入力に答える", ctx)
        self.assertIn("頼まれるまで始めない", ctx)

    def test_start_needs_clear_source(self):
        doc = self.handoff("s1")
        for payload in ({"session_id": "s2", "cwd": self.cwd},
                        {"session_id": "s2", "source": "startup", "cwd": self.cwd}):
            self.assertIsNone(self.run_hook("start", payload))
        self.assertTrue(doc.exists())
        self.assertIn("テストの続き", self.start())  # 読み込ませないだけで、次の /clear では読み込ませる

    def skip_clear(self, sid):
        """差し戻しのあと、ユーザーが /clear せずに次の入力をして、そのターンが終わった。"""
        self.run_hook("stop", {"session_id": sid, "transcript_path": self.transcript(assistant(170_000)),
                               "cwd": self.cwd, "stop_hook_active": False})

    def test_compact_after_skipping_clear_drops_pending(self):
        # /clear を見送ったまま compact されたら、あとの別件の /clear で古い資料を読み込ませない。資料のファイルは残す
        doc = self.handoff("s1")
        self.skip_clear("s1")
        self.assertIsNone(self.run_hook("start", {"session_id": "s1", "source": "compact", "cwd": self.cwd}))
        self.assertIsNone(self.start())
        self.assertTrue(doc.exists())

    def test_resume_drops_pending(self):
        # 同じプロセスで別の会話に切り替えたら、あとの /clear で前の会話の資料を読み込ませない
        doc = self.handoff("s1")
        self.assertIsNone(self.run_hook("start", {"session_id": "other", "source": "resume", "cwd": self.cwd}))
        self.assertIsNone(self.start())
        self.assertTrue(doc.exists())

    def test_compact_then_skip_drops_pending(self):
        # 資料を書くターンの中で compact され、そのあとユーザーが /clear せずに続けた。別件の /clear では読み込ませない
        self.handoff("s1")
        self.run_hook("start", {"session_id": "s1", "source": "compact", "cwd": self.cwd})
        self.skip_clear("s1")
        self.assertIsNone(self.start())

    def test_subagent_compact_is_ignored(self):
        # /clear を見送ったあと、サブエージェントが compact された。本体の会話は compact されていないので、資料の印は残す
        self.handoff("s1")
        self.skip_clear("s1")
        self.run_hook("start", {"session_id": "s1", "source": "compact", "cwd": self.cwd,
                                "agent_id": "abf86a6f1a6139ce5", "agent_type": "general-purpose"})
        self.assertIn("テストの続き", self.start())

    def test_compact_before_clear_keeps_pending(self):
        # 差し戻したあと、ユーザーが /clear する前に compact された（資料を書くターンの中、放置など）。
        # 勧めたとおり /clear すれば、資料を読み込ませる
        self.handoff("s1")
        self.run_hook("stop", {"session_id": "s1", "transcript_path": self.transcript(assistant(170_000)),
                               "cwd": self.cwd, "stop_hook_active": True})  # 資料を書いたターンの Stop
        self.assertIsNone(self.run_hook("start", {"session_id": "s1", "source": "compact", "cwd": self.cwd}))
        self.assertIn("テストの続き", self.start())

    def test_skip_mark_needs_own_session(self):
        # 別の会話の Stop は、このプロセスの pending/ に見送りの印を付けない
        self.handoff("s1")
        self.size("s2", 200_000)
        self.handoff("s2")  # 同じプロセスで、あとの会話が差し戻された（pending/ は s2 の資料を指す）
        self.skip_clear("s1")
        self.run_hook("start", {"session_id": "s2", "source": "compact", "cwd": self.cwd})
        self.assertIn("テストの続き", self.start())

    def test_compact_of_other_process_keeps_pending(self):
        self.handoff("s1")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p2"
        self.run_hook("start", {"session_id": "x", "source": "compact", "cwd": self.cwd})
        self.env["CLAUDE_HANDOFF_OWNER"] = "p1"
        self.assertIn("テストの続き", self.start())

    def test_start_after_cd(self):
        # Stop のときは cd した先、/clear のあとは起動したフォルダ。同じプロセスなら読み込ませる
        self.handoff("s1", cwd="/Users/x/proj/sub")
        self.assertIn("テストの続き", self.start(cwd="/Users/x/proj"))

    def test_start_ignores_other_process(self):
        # 同じフォルダで並べて動かしている別のペインの /clear には、読み込ませない
        self.handoff("s1")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p2"
        self.assertIsNone(self.start())
        self.env["CLAUDE_HANDOFF_OWNER"] = "p1"
        self.assertIn("テストの続き", self.start())

    def test_start_separates_similar_folders(self):
        # api/client と api-client は、フォルダの名前を - にそろえると同じになるが、取り違えない
        self.handoff("s1", text="client の資料", cwd="/Users/x/api/client")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p2"
        self.handoff("s2", text="api-client の資料", cwd="/Users/x/api-client")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p1"
        ctx = self.start(cwd="/Users/x/api/client")
        self.assertIn("client の資料", ctx)
        self.assertNotIn("api-client の資料", ctx)
        self.env["CLAUDE_HANDOFF_OWNER"] = "p2"
        self.assertIn("api-client の資料", self.start(cwd="/Users/x/api-client"))

    def test_start_ignores_old_or_missing_doc(self):
        doc = self.handoff("s1")
        t = time.time() - 2 * 24 * 3600
        os.utime(doc, (t, t))
        self.assertIsNone(self.start())
        # 差し戻したが資料が書かれなかったときも、何もしない
        self.size("s2", 200_000)
        self.stop("s2", self.transcript(assistant(170_000)))
        self.assertIsNone(self.start())

    def test_owner_from_parent_process_in_any_locale(self):
        # bash を claude という名前で写して親にし、本物の ps で claude のプロセスを探させる。日本語のロケールでも見つける
        fake = self.tmp / "bin" / "claude"
        fake.parent.mkdir()
        # /bin/bash を写したものは、macOS の署名の確かめで止められる（Killed: 9）。Homebrew の bash を使う
        shutil.copy(shutil.which("bash", path="/opt/homebrew/bin:/usr/local/bin") or "/opt/homebrew/bin/bash", fake)
        self.size("s1", 200_000)
        (self.tmp / "stop.json").write_text(json.dumps(
            {"session_id": "s1", "transcript_path": self.transcript(assistant(170_000)), "cwd": self.cwd}))
        (self.tmp / "start.json").write_text(json.dumps({"session_id": "s2", "source": "clear", "cwd": self.cwd}))
        env = {k: v for k, v in self.env.items() if k != "CLAUDE_HANDOFF_OWNER"}
        for locale in ("ja_JP.UTF-8", "en_US.UTF-8"):
            with self.subTest(locale=locale):
                shutil.rmtree(self.state / "asked", ignore_errors=True)  # どのロケールでも差し戻させる
                # stop・資料を書く（Claude の代わり）・start を、同じ偽の claude の子として順に動かす。
                # ; でつなぐので、bash は python に置き換わらず、親として残る
                write = ("import json,pathlib; r=json.load(open('stop.out'))['reason']; "
                         "p=pathlib.Path(r.split('引き継ぎ資料を ')[1].split(' に Write')[0]); "
                         "p.parent.mkdir(parents=True, exist_ok=True); p.write_text('資料'); print(p)")
                cmd = (f'{sys.executable} -I {SCRIPT} stop < stop.json > stop.out; '
                       f'{sys.executable} -I -c "{write}" > doc.out; '
                       f'{sys.executable} -I {SCRIPT} start < start.json > start.out')
                r = subprocess.run([str(fake), "-c", cmd], cwd=self.tmp, env={**env, "LC_ALL": locale},
                                   capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                doc = Path((self.tmp / "doc.out").read_text().strip())
                start_out = (self.tmp / "start.out").read_text()
                self.assertTrue(start_out.strip(), "start が資料を渡さなかった")
                self.assertIn(str(doc.parent / "done" / doc.name),
                              json.loads(start_out)["hookSpecificOutput"]["additionalContext"])

    def test_same_minute_same_id_prefix(self):
        # 別のペインの 2 つの会話が、同じ分に差し戻された。セッション ID の頭 8 文字が同じでも、資料を取り違えない
        a, b = "abcdef12-0000-4000-8000-000000000001", "abcdef12-0000-4000-8000-000000000002"
        doc_a = self.handoff(a, text="A の資料")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p2"
        doc_b = self.handoff(b, text="B の資料")
        self.assertNotEqual(doc_a, doc_b)
        self.assertEqual(self.start(), "B の資料")
        self.env["CLAUDE_HANDOFF_OWNER"] = "p1"
        self.assertEqual(self.start(), "A の資料")

    def test_start_ignores_bad_pending(self):
        # pending/ が空、または docs/ の外を指すときは、何もしない（今のフォルダに done/ を作らない）
        work = self.tmp / "work"
        work.mkdir()
        other = self.tmp / "other.md"
        other.write_text("ほかのファイル")
        for content in ("", "  \n", str(other), str(self.state / "docs")):
            with self.subTest(content=content):
                (self.state / "pending").mkdir(parents=True, exist_ok=True)
                (self.state / "pending" / "p1").write_text(content)
                r = subprocess.run([sys.executable, "-I", str(SCRIPT), "start"], cwd=work, env=self.env,
                                   input=json.dumps({"session_id": "s2", "source": "clear", "cwd": str(work)}),
                                   capture_output=True, text=True)
                self.assertEqual((r.stdout, r.stderr), ("", ""))
                self.assertFalse((work / "done").exists())
                self.assertTrue(other.exists())

    def test_owner_dash_means_none_even_under_claude(self):
        # テストの python が claude のすぐ下で動いても、「-」なら外側の claude を拾わない
        fake = self.tmp / "bin" / "claude"
        fake.parent.mkdir()
        shutil.copy(shutil.which("bash", path="/opt/homebrew/bin:/usr/local/bin") or "/opt/homebrew/bin/bash", fake)
        self.size("s1", 200_000)
        (self.tmp / "stop.json").write_text(json.dumps(
            {"session_id": "s1", "transcript_path": self.transcript(assistant(170_000)), "cwd": self.cwd}))
        cmd = f"{sys.executable} -I {SCRIPT} stop < stop.json > stop.out; true"
        r = subprocess.run([str(fake), "-c", cmd], cwd=self.tmp, capture_output=True, text=True,
                           env={**self.env, "CLAUDE_HANDOFF_OWNER": "-"})
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("block", (self.tmp / "stop.out").read_text())
        self.assertFalse((self.state / "pending").exists())

    def test_start_without_owner_does_nothing(self):
        # claude のプロセスが見つからないときは、差し戻しても読み込ませない
        self.env["CLAUDE_HANDOFF_OWNER"] = "-"  # 見つからなかったことにする
        self.handoff("s1")
        self.assertIsNone(self.start())

    def test_reason_without_owner_does_not_promise_auto_load(self):
        # 資料を渡せないときは「/clear で読み込む」と言わせず、パスを伝えてもらう案内にする
        self.size("s1", 200_000)
        with_owner = self.stop("s1", self.transcript(assistant(170_000)))["reason"]
        self.assertIn("この資料を読み込んだ新しい会話で続けられます", with_owner)
        self.env["CLAUDE_HANDOFF_OWNER"] = "-"  # 見つからなかったことにする
        self.size("s2", 200_000)
        reason = self.stop("s2", self.transcript(assistant(170_000)))["reason"]
        self.assertNotIn("この資料を読み込んだ新しい会話で続けられます", reason)
        self.assertIn("このパスを伝えて読ませてください", reason)
        self.assertIn("/clear は自分で打たない", reason)


if __name__ == "__main__":
    unittest.main()
