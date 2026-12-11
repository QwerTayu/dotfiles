"""verify.py のテスト。`python3 -I claude/hooks/verify_test.py` で走らせる。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True  # dotfiles の中に __pycache__ を作らない
import verify  # noqa: E402

os.environ["CLAUDE_ASKLOG"] = os.path.join(tempfile.mkdtemp(prefix="verify-test-"), "asks.jsonl")


def user(text):
    return {"type": "user", "message": {"content": text}}


def result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}


def tool(name):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": {}}]}}


def say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def turn(*entries):
    return verify.last_turn([user("前の依頼"), tool("Edit"), result(), say("前の返事"), user("直して"), *entries])


class Judge(unittest.TestCase):
    def test_claim_after_edit_without_check(self):
        # 2026-10-17〜11-26 の形：書き換えただけで「直りました」と言う
        self.assertIn("直りました", verify.judge(turn(tool("Edit"), result(), say("直りました。"))))

    def test_checked_after_edit(self):
        self.assertIsNone(verify.judge(turn(tool("Edit"), result(), tool("Bash"), result(), say("テストが通りました。"))))

    def test_check_before_edit_only(self):
        # 確かめたのが書き換えの前だけなら、差し戻す
        self.assertIsNotNone(verify.judge(turn(tool("Bash"), result(), tool("Write"), result(), say("反映されました。"))))

    def test_bookkeeping_is_not_a_check(self):
        # レビュー R12：直したあとに打つコミット・工数の記録・TodoWrite は、確かめたことにならない
        def bash(cmd):
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}
        for step in (bash("git add -A && git commit -qm fix"), bash("python3 -I ~/Documents/task-management-data/scripts/worklog.py add --kind x"),
                     tool("TodoWrite"), bash("git push 2>&1 | tail -1")):
            self.assertIsNotNone(verify.judge(turn(tool("Edit"), result(), step, result(), say("直りました。"))), step)
        for step in (bash("python3 -m pytest -q && git commit -qm fix"), tool("Read"), bash("npm test")):
            self.assertIsNone(verify.judge(turn(tool("Edit"), result(), step, result(), say("直りました。"))), step)

    def test_first_reason_does_not_recommend_unverified(self):
        # レビュー R13：1 つ目の形の文が、2 つ目の形で差し戻される書き方（「確かめていない（推測）」）を勧めていた
        r = verify.judge(turn(tool("Edit"), result(), say("直りました。")))
        self.assertNotIn("確かめていない（推測）", r)
        self.assertIn("確かめてから言う", r)

    def test_commit_message_with_separators(self):
        # 4 回目の確かめ役の指摘：複数行のメッセージや、メッセージの中の ; | を、コマンドの区切りと取り違えていた
        def bash(cmd):
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}
        for cmd in ("git add a.py && git commit -m \"$(cat <<'EOF'\nfix: a\n\nCo-Authored-By: x\nEOF\n)\"",
                    "git commit -am 'fix: a; b'", "git commit -m 'guard | verify を直す'"):
            self.assertIsNotNone(verify.judge(turn(tool("Edit"), result(), bash(cmd), result(), say("直りました。"))), cmd)

    def test_labeled(self):
        self.assertIsNone(verify.judge(turn(tool("Edit"), result(), say("直りました（推測）。"))))

    def test_unverified_without_reason(self):
        # 2026-12-11 にユーザーが挙げた形：「Mac に入っているかまでは確かめていません」で終える
        r = verify.judge(turn(say("設定を書きました。Mac に入っているかまでは確かめていません。")))
        self.assertIn("確かめてから報告する", r)
        self.assertIsNotNone(verify.judge(turn(tool("Edit"), result(), say("直りました（確かめていない）。"))))

    def test_unverified_with_reason(self):
        self.assertIsNone(verify.judge(turn(say("本番の DB を触ることになるので、確かめていません。触ってよいか教えてください。"))))
        self.assertIsNone(verify.judge(turn(say("iPhone の実機が要るので、確かめていません。"))))

    def test_no_claim(self):
        self.assertIsNone(verify.judge(turn(tool("Edit"), result(), say("書き換えました。"))))

    def test_no_change_in_turn(self):
        # 前のターンの書き換えは数えない
        self.assertIsNone(verify.judge(turn(say("前の修正で直りました。"))))

    def test_only_final_text(self):
        # 途中の独り言ではなく、最後の返事だけを見る
        self.assertIsNone(verify.judge(turn(say("直りましたか確かめます"), tool("Edit"), result(), say("書き換えました。"))))

    def test_last_message_field(self):
        self.assertIsNotNone(verify.judge(turn(tool("Edit"), result()), "動きました"))


class Main(unittest.TestCase):
    def run_hook(self, entries, **extra):
        p = Path(tempfile.mkdtemp(), "t.jsonl")
        p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries))
        d = {"transcript_path": str(p), "hook_event_name": "Stop", **extra}
        return subprocess.run([sys.executable, "-I", str(HERE / "verify.py")], input=json.dumps(d),
                              capture_output=True, text=True, env=os.environ)

    def test_blocks_once(self):
        entries = [user("直して"), tool("Edit"), result(), say("直りました。")]
        out = self.run_hook(entries)
        self.assertEqual(json.loads(out.stdout)["decision"], "block")
        self.assertEqual(self.run_hook(entries, stop_hook_active=True).stdout, "")

    def test_broken_input_does_not_block(self):
        out = subprocess.run([sys.executable, "-I", str(HERE / "verify.py")], input="{", capture_output=True, text=True)
        self.assertEqual(out.stdout, "")


if __name__ == "__main__":
    unittest.main()
