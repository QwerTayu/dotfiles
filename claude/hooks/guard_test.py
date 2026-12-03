"""guard.py のテスト。`python3 -I claude/hooks/guard_test.py` で走らせる。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard  # noqa: E402

# 偽のトークンは、このフック自身に止められないよう、つないで作る
FAKE_ANT = "sk-" + "ant-" + "a" * 30
FAKE_GH = "gh" + "p_" + "A" * 36
FAKE_URL = "https://me:" + "hunter2pass" + "@example.com/r.git"


class Heredoc(unittest.TestCase):
    def test_ok(self):
        self.assertIsNone(guard.check_heredoc("cat <<'EOF'\nhello\nEOF\necho done"))
        self.assertIsNone(guard.check_heredoc("git commit -m \"$(cat <<'EOF'\nmsg\nEOF\n)\""))

    def test_nested_same_delim(self):
        # 2026-10-17 の事故の形：本文に readme の << 'EOF' の例が入っている
        cmd = "python3 - <<'EOF'\ns = '''\ncat << 'EOF'\nx\nEOF\n'''\nEOF"
        self.assertIsNotNone(guard.check_heredoc(cmd))

    def test_extra_close_line(self):
        cmd = "cat <<EOF > f\na\nEOF\nb\nEOF"
        self.assertIsNotNone(guard.check_heredoc(cmd))

    def test_unique_delim_ok(self):
        cmd = "python3 - <<'PYEOF_7f3a'\ns = '''\ncat << 'EOF'\nx\nEOF\n'''\nPYEOF_7f3a"
        self.assertIsNone(guard.check_heredoc(cmd))

    def test_mention_in_commit_ok(self):
        # R2: 本文に区切りが書いてあるだけで、途中で閉じていないものは止めない
        self.assertIsNone(guard.check_heredoc("git commit -F - <<'EOF'\nheredoc は <<'EOF' で重ねない\nEOF"))
        self.assertIsNone(guard.check_heredoc("git commit -m \"$(cat <<'EOF'\n<<'EOF' の話\nEOF\n)\""))

    def test_bitshift_ok(self):
        self.assertIsNone(guard.check_heredoc("python3 -c 'print(1 << shift)'"))


class Secrets(unittest.TestCase):
    def test_hits(self):
        self.assertIsNotNone(guard.check_secrets(f"curl -H 'x-api-key: {FAKE_ANT}' https://x"))
        self.assertIsNotNone(guard.check_secrets(f"echo GH={FAKE_GH} >> .env"))
        self.assertIsNotNone(guard.check_secrets(f"git clone {FAKE_URL}"))

    def test_ok(self):
        self.assertIsNone(guard.check_secrets("grep -r 'sk-ant-' ."))
        self.assertIsNone(guard.check_secrets("psql postgres://me:$PASS@localhost/db"))
        # 2026-12-04 に過去のコマンドで当たった、Supabase の手元の既定値
        self.assertIsNone(guard.check_secrets("psql postgresql://postgres:postgres@127.0.0.1:54322/postgres"))
        self.assertIsNone(guard.check_secrets("git clone git@github.com:QwerTayu/dotfiles.git"))

    def test_placeholder_ok(self):
        # R3: ダッシュボードや README の例の値は止めない
        self.assertIsNone(guard.check_secrets("postgresql://postgres.abc:[YOUR-PASSWORD]@aws-0.pooler.supabase.com:6543/postgres"))
        self.assertIsNone(guard.check_secrets("mongodb+srv://<user>:<password>@cluster0.example.net/"))
        self.assertIsNone(guard.check_secrets("https://user:your_password@example.com/"))

    def test_private_key(self):
        # R7: 見出しの行だけ（説明）は止めず、中身が続くときだけ止める
        self.assertIsNone(guard.check_secrets("鍵は -----BEGIN OPENSSH PRIVATE KEY----- で始まる"))
        self.assertIsNotNone(guard.check_secrets("-----BEGIN OPENSSH PRIVATE KEY-----\n" + "b3BlbnNzaC1rZXktdjEAAAAA" * 3))


class Herdr(unittest.TestCase):
    def test_core_start(self):
        self.assertIsNotNone(guard.check_herdr("herdr-core hold &", running=lambda: True))

    def test_hc_without_core(self):
        self.assertIsNotNone(guard.check_herdr("hc ls", running=lambda: False))
        self.assertIsNotNone(guard.check_herdr("cd x && hc read t1", running=lambda: False))

    def test_hc_with_core(self):
        self.assertIsNone(guard.check_herdr("hc ls", running=lambda: True))

    def test_not_hc(self):
        self.assertIsNone(guard.check_herdr("echo hcl; grep hc file", running=lambda: False))

    def test_hc_in_heredoc_body(self):
        # R8: heredoc の本文の「hc ls」はコマンドではない
        d = {"tool_name": "Bash", "tool_input": {"command": "cat > x.md <<'MD'\nhc ls で一覧\nMD"}, "cwd": "/"}
        guard.core_running, saved = (lambda: False), guard.core_running
        try:
            self.assertIsNone(guard.decide(d))
        finally:
            guard.core_running = saved


class Gws(unittest.TestCase):
    def test_tmp(self):
        self.assertIsNotNone(guard.check_gws("gws drive files list", "/private/tmp/x"))
        self.assertIsNotNone(guard.check_gws("cd /tmp && gws gmail +triage", "/Users/me/repo"))
        self.assertIsNotNone(guard.check_gws("gws x", "/private/tmp/claude-501/p/s/scratchpad"))

    def test_repo(self):
        self.assertIsNone(guard.check_gws("gws drive files list --output /tmp/x", "/Users/me/repo"))
        self.assertIsNone(guard.check_gws("cat gws/readme.md", "/tmp"))
        # R4: パスの途中の tmp では止めない
        self.assertIsNone(guard.check_gws("gws drive files list", "/Users/me/src/tmp-notes"))
        self.assertIsNone(guard.check_gws("gws drive files list", "/Users/me/tmp"))

    def test_config_dir(self):
        # 2026-12-04 に過去のコマンドで当たった形：設定ディレクトリを渡していれば、場所に関係なく止めない
        self.assertIsNone(guard.check_gws(
            "cd /tmp/x/scratchpad && GOOGLE_WORKSPACE_CLI_CONFIG_DIR=$HOME/.config/gws-nutfes gws drive files list", "/"))
        self.assertIsNone(guard.check_gws(
            "export GOOGLE_WORKSPACE_CLI_CONFIG_DIR=~/.config/gws-work; cd /tmp && gws drive files list", "/"))

    def test_second(self):
        # R5: 2 つ目の gws も見る
        self.assertIsNotNone(guard.check_gws("gws a; cd /tmp && gws b", "/Users/me/repo"))


class Branch(unittest.TestCase):
    def test_main_checkout(self):
        self.assertIsNotNone(guard.check_branch("git switch -c feat", "/r", main_checkout=lambda p: True))
        self.assertIsNotNone(guard.check_branch("git checkout -b feat", "/r", main_checkout=lambda p: True))

    def test_worktree(self):
        self.assertIsNone(guard.check_branch("git switch -c feat", "/w", main_checkout=lambda p: False))

    def test_path(self):
        seen = []
        guard.check_branch("git -C /other switch -c x", "/r", main_checkout=lambda p: seen.append(p) or False)
        self.assertEqual(seen, ["/other"])

    def test_second(self):
        # R5: 2 つ目の switch -c も見る
        seen = []
        guard.check_branch("git -C /w switch -c a; git -C /m switch -c b", "/r",
                           main_checkout=lambda p: seen.append(p) or p == "/m")
        self.assertEqual(seen, ["/w", "/m"])

    def test_not_branch(self):
        self.assertIsNone(guard.check_branch("git switch main", "/r", main_checkout=lambda p: True))


class Brew(unittest.TestCase):
    def deps(self, name):
        return {"marp-cli": ["node", "ca-certificates"], "yt-dlp": ["python@3.13", "certifi"],
                "jq": ["oniguruma"], "maven": ["openjdk"]}.get(name, [])

    def resolve(self, name):
        return {"python": "python@3.15", "java": "openjdk", "nodejs": "node"}.get(name, name)

    def brew(self, cmd):
        return guard.check_brew(cmd, deps=self.deps, resolve=self.resolve)

    def test_alias(self):
        # R1: 別名で入れても見る
        for n in ("python", "java", "nodejs"):
            self.assertIsNotNone(self.brew(f"brew install {n}"), n)

    def test_second_and_env(self):
        # R5: 2 つ目の brew install も見る。R9: VAR=1 brew install も見る
        self.assertIsNotNone(self.brew("echo\nbrew install yt-dlp && brew install node"))
        self.assertIsNotNone(self.brew("brew install jq && brew install node"))
        self.assertIsNotNone(self.brew("HOMEBREW_NO_AUTO_UPDATE=1 brew install node"))

    def test_hits(self):
        self.assertIn("node", guard.check_brew("brew install marp-cli", deps=self.deps, resolve=self.resolve))
        self.assertIn("python@3.13", guard.check_brew("brew install yt-dlp", deps=self.deps, resolve=self.resolve))
        self.assertIn("openjdk", guard.check_brew("brew install maven", deps=self.deps, resolve=self.resolve))
        self.assertIsNotNone(guard.check_brew("brew install node@22", deps=self.deps, resolve=self.resolve))

    def test_ok(self):
        self.assertIsNone(guard.check_brew("brew install jq", deps=self.deps, resolve=self.resolve))
        self.assertIsNone(guard.check_brew("brew install --cask google-chrome", deps=self.deps, resolve=self.resolve))
        self.assertIsNone(guard.check_brew("brew deps marp-cli", deps=self.deps, resolve=self.resolve))


class Rm(unittest.TestCase):
    # 2026-12-04 に確認の画面が出た、レビュー役のコマンドの形
    SCREEN = ("S=/private/tmp/claude-501/x/scratchpad; rm -rf $S/r && mkdir $S/r && git -C $S/r init -q && "
              "git -C $S/r commit -q --allow-empty -m i && cd /Users/me/dotfiles && python3 -I -B $S/probe.py; "
              "brew info --json java 2>/dev/null | python3 -c 'import json'")

    def bash(self, cmd, desc="説明"):
        return guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": desc}, "cwd": "/Users/me"})

    def test_scratchpad_not_asked(self):
        self.assertIsNone(self.bash(self.SCREEN))

    def test_no_description_without_prompt_ok(self):
        # 確認の画面が出ないコマンドは、説明がなくても止めない
        self.assertIsNone(self.bash(self.SCREEN, desc=""))

    def test_no_description_with_prompt(self):
        for cmd in ("rm -rf ~/x", "git push origin main", "cd r && git -C . push", "gh pr create --fill"):
            r = self.bash(cmd, desc="")
            self.assertEqual(r[0], "deny", cmd)
            self.assertIn("description", r[1])

    def test_outside_asked_with_summary(self):
        r = self.bash("cd ~/Documents && rm -rf foo && ls")
        self.assertEqual(r[0], "ask")
        self.assertIn("Documents/foo", r[1])
        self.assertIn("rm（消す） 1 つ", r[1])

    def test_unknown_var_asked(self):
        r = self.bash("rm -rf $UNSET_DIR_X/y")
        self.assertEqual(r[0], "ask")
        self.assertIn("変数の中身が読めない", r[1])

    def test_git_rm_not_rm(self):
        self.assertIsNone(self.bash("git rm -q old.txt"))

    def test_ask_needs_description(self):
        self.assertEqual(self.bash("rm ~/x", desc="")[0], "deny")


class Summary(unittest.TestCase):
    def test_summarize(self):
        s = guard.summarize(Rm.SCREEN)
        self.assertIn("git init 1 つ", s)
        self.assertIn("brew info 1 つ", s)
        self.assertIn("rm（消す） 1 つ", s)

    def test_fragments(self):
        s = guard.summarize("sed -n '1,+2p' f; for x in a; do echo $x; done")
        self.assertNotIn("+2p", s)
        self.assertNotIn("for", s)
        self.assertIn("読み取れない", s)


class Explain(unittest.TestCase):
    """settings の ask に当たる操作の、確認の画面の説明（2026-12-04）"""

    def setUp(self):
        import subprocess, tempfile
        self.tmp = tempfile.mkdtemp()
        sh = lambda *a, cwd=self.tmp: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)
        sh("git", "init", "-q", "--bare", "-b", "main", "origin.git")
        sh("git", "clone", "-q", "origin.git", "repo")
        self.repo = self.tmp + "/repo"
        r = lambda *a: sh(*a, cwd=self.repo)
        r("git", "commit", "-q", "--allow-empty", "-m", "init")
        r("git", "push", "-q", "-u", "origin", "main")
        r("git", "commit", "-q", "--allow-empty", "-m", "一つ目\n\nCo-Authored-By: Claude <x@example.com>")
        r("git", "commit", "-q", "--allow-empty", "-m", "二つ目")

    def test_push_lists_commits(self):
        s = guard.explain_push("git push", self.repo)
        self.assertIn("repo の main を push する（origin/main へ）", s)
        self.assertIn("コミット 2 件、うち Co-Authored-By 付き 1 件", s)
        self.assertIn("一つ目", s)

    def test_push_new_branch_and_force(self):
        s = guard.explain_push("git push --force -u origin feat", self.repo)
        self.assertIn("origin/feat（新しいブランチ）へ", s)
        self.assertIn("強制 push", s)

    def test_push_delete(self):
        self.assertIn("リモートのブランチ feat を消す", guard.explain_push("git push origin --delete feat", self.repo))

    def test_gh(self):
        self.assertIn("PR を作る：「題」（main へ）", guard.explain_gh('gh pr create --title "題" --base main'))
        self.assertIn("PR 11 をマージする --merge", guard.explain_gh("gh pr merge 11 --merge"))
        self.assertIn("通知が飛ぶ", guard.explain_gh('gh issue comment 3 --body "見ました"'))
        self.assertIn("gh pr merge 1 つ", guard.summarize("gh pr merge 11 --merge"))

    def test_mcp(self):
        r = guard.decide({"tool_name": "mcp__slack-tmllab__slack_send_message",
                          "tool_input": {"channel_id": "C1", "text": "明日の資料です"}})
        self.assertEqual(r[0], "ask")
        self.assertIn("text: 明日の資料です", r[1])
        self.assertIsNone(guard.decide({"tool_name": "mcp__slack-tmllab__slack_read_channel", "tool_input": {}}))


class Decide(unittest.TestCase):
    def test_write_secret(self):
        d = {"tool_name": "Write", "tool_input": {"file_path": ".env", "content": f"KEY={FAKE_ANT}"}}
        self.assertEqual(guard.decide(d)[0], "deny")

    def test_plain(self):
        self.assertIsNone(guard.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/"}))


if __name__ == "__main__":
    unittest.main()
