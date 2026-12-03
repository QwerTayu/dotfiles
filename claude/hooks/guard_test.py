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


class Gws(unittest.TestCase):
    def test_tmp(self):
        self.assertIsNotNone(guard.check_gws("gws drive files list", "/private/tmp/x"))
        self.assertIsNotNone(guard.check_gws("cd /tmp && gws gmail +triage", "/Users/me/repo"))
        self.assertIsNotNone(guard.check_gws("gws x", "/private/tmp/claude-501/p/s/scratchpad"))

    def test_repo(self):
        self.assertIsNone(guard.check_gws("gws drive files list --output /tmp/x", "/Users/me/repo"))
        self.assertIsNone(guard.check_gws("cat gws/readme.md", "/tmp"))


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

    def test_not_branch(self):
        self.assertIsNone(guard.check_branch("git switch main", "/r", main_checkout=lambda p: True))


class Brew(unittest.TestCase):
    def deps(self, name):
        return {"marp-cli": ["node", "ca-certificates"], "yt-dlp": ["python@3.13", "certifi"],
                "jq": ["oniguruma"], "maven": ["openjdk"]}.get(name, [])

    def test_hits(self):
        self.assertIn("node", guard.check_brew("brew install marp-cli", deps=self.deps))
        self.assertIn("python@3.13", guard.check_brew("brew install yt-dlp", deps=self.deps))
        self.assertIn("openjdk", guard.check_brew("brew install maven", deps=self.deps))
        self.assertIsNotNone(guard.check_brew("brew install node@22", deps=self.deps))

    def test_ok(self):
        self.assertIsNone(guard.check_brew("brew install jq", deps=self.deps))
        self.assertIsNone(guard.check_brew("brew install --cask google-chrome", deps=self.deps))
        self.assertIsNone(guard.check_brew("brew deps marp-cli", deps=self.deps))


class Decide(unittest.TestCase):
    def test_write_secret(self):
        d = {"tool_name": "Write", "tool_input": {"file_path": ".env", "content": f"KEY={FAKE_ANT}"}}
        self.assertEqual(guard.decide(d)[0], "deny")

    def test_plain(self):
        self.assertIsNone(guard.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/"}))


if __name__ == "__main__":
    unittest.main()
