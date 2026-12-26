"""guard.py のテスト。`python3 -I claude/hooks/guard_test.py` で走らせる。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard  # noqa: E402

# main() は判定を記録する（asklog.py）。テストの判定で、本物の記録（~/.local/state/claude-asks）を増やさない
import os, tempfile  # noqa: E401,E402
os.environ["CLAUDE_ASKLOG"] = os.path.join(tempfile.mkdtemp(prefix="guard-test-"), "asks.jsonl")
guard.WORKTREES_ROOT = str(Path(os.environ["CLAUDE_ASKLOG"]).with_name("worktrees"))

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


class SkillInstall(unittest.TestCase):
    def judge(self, cmd):
        return guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": "/Users/me/dotfiles"})

    def test_plugin(self):
        # 2026-12-11：lemo-opuscar を README のとおり plugin で入れた形。skills.txt を通らない
        for c in ("claude plugin marketplace add lemomo-ai/lemo-opuscar", "claude plugin install lemo-opuscar@lemolab",
                  "claude plugins i foo@bar", "cd ~/dotfiles && claude plugin install --scope user foo@bar",
                  # claude のグローバルのフラグ（値を取るものも）が前にあっても見る
                  "claude --settings x.json plugin install foo@bar", "claude --debug plugin install foo@bar",
                  # 更新するのも、調べていない中身が入る
                  "claude plugin update foo@bar"):
            r = self.judge(c)
            self.assertEqual(r[0], "ask", c)
            self.assertIn("skills.txt", r[1], c)
            self.assertRegex(r[1], r"（plugins? (install|i|update|marketplace add)", c)

    def test_plugin_ok(self):
        for c in ("claude plugin enable foo@bar", "claude plugin update --help", "claude plugin install -h",
                  "claude plugin uninstall lemo-opuscar@lemolab", "claude plugin marketplace remove lemolab",
                  "claude plugin list", "echo claude plugin install x"):
            self.assertIsNone(self.judge(c), c)

    def test_gh_skill(self):
        for c in ("gh skill install lemomo-ai/lemo-opuscar plugin/skills/lemo-opuscar --agent claude-code --scope user",
                  "gh skills install o/r s --dir ~/.claude/skills", "gh -R o/r skill install s",
                  # add は install の別名（gh 2.106 の help の ALIASES）
                  "gh skill add lemomo-ai/lemo-opuscar plugin/skills/lemo-opuscar --agent claude-code --scope user",
                  "gh skills add o/r s --agent claude-code --scope user"):
            r = self.judge(c)
            self.assertEqual(r[0], "deny", c)
            self.assertIn("setup-agent-skills.sh", r[1], c)

    def test_npx_skills(self):
        # README によく書かれている vercel の skills CLI も、skills.txt を通らない
        for c in ("npx skills add o/r", "npx -y skills add o/r --skill s -g", "npx skills@latest add o/r",
                  "bunx skills add o/r", "pnpm dlx skills add o/r"):
            r = self.judge(c)
            self.assertEqual(r[0], "deny", c)
            self.assertIn("setup-agent-skills.sh", r[1], c)
        for c in ("npx skills find terraform", "npx skills list", "npx prettier --write skills"):
            self.assertIsNone(self.judge(c), c)

    def test_gh_skill_update(self):
        # 更新した中身は、SkillSpector で調べ直されない
        for c in ("gh skill update --all", "gh skill update foo --force", "gh skills update --unpin --all", "gh skill update"):
            r = self.judge(c)
            self.assertEqual(r[0], "ask", c)
            self.assertIn("skillspector scan", r[1], c)
        for c in ("gh skill update --all --dry-run", "gh skill update --dry-run=true", "gh skill update foo --dir /tmp/s",
                  "gh skill update --help", "gh skill update -h"):
            self.assertIsNone(self.judge(c), c)

    def test_copy_into_skills(self):
        # skills.txt を通らずに、~/.claude/skills へ直接置く形
        for c in ("git clone https://github.com/o/r ~/.claude/skills/r", "cd ~/.claude/skills && git clone https://github.com/o/r",
                  "git -C ~/.claude/skills clone https://github.com/o/r.git",
                  "git clone --shallow-exclude v1 https://github.com/o/r ~/.claude/skills/r",
                  "gh repo clone o/r ~/.claude/skills/r", "cd ~/.claude/skills && gh repo clone o/r -- --depth 1", "cp -r /tmp/r/skills/foo ~/.claude/skills/",
                  "mv /tmp/foo $HOME/.claude/skills/foo", "rsync -a /tmp/foo/ ~/.claude/skills/foo/",
                  "cp -t ~/.claude/skills -r /tmp/foo", "ln -s ~/src/r/skills/foo ~/.claude/skills/foo",
                  "cd ~/.claude/skills && ln -s /tmp/evil",
                  # 置き先が ~/.claude で、元の名前が skills（README によくある形）
                  "cp -r .claude/skills ~/.claude/", "cp -r /tmp/r/skills ~/.claude", "rsync -a /tmp/r/.claude/ ~/.claude/",
                  # ln -s の相対パスは、リンクを置くフォルダから解決する（ここでは ~/.claude/skills/foo を指す壊れたリンク）
                  "cd ~/Documents/personal/personal-agent-skills/skills && ln -sfn foo ~/.claude/skills/foo"):  # 置き先を書かなければ、今のフォルダに置く
            r = self.judge(c)
            self.assertEqual(r[0], "ask", c)
            self.assertIn("setup-agent-skills.sh", r[1], c)
        for c in ("git clone https://github.com/o/r /tmp/r", "gh repo clone o/r /tmp/r", "gh repo view o/r", "cp ~/.claude/skills/foo/SKILL.md /tmp/x",
                  "ln -sfn ~/Documents/personal/personal-agent-skills/skills/foo ~/.claude/skills/foo",
                  "ln -sfn ../../Documents/personal/personal-agent-skills/skills/foo ~/.claude/skills/zz-test-foo",
                  # 非公開の自作 skill（そのリポジトリの CLAUDE.md の手順で、手でリンクする）
                  "ln -sfn ~/Documents/personal/personal-agent-skills-private/skills/dream ~/.claude/skills/dream",
                  'cd ~/Documents/personal/personal-agent-skills-private && ln -s "$PWD/skills/dream" ~/.claude/skills/dream',
                  "cp /tmp/settings.json ~/.claude/", "rsync -a /tmp/r/hooks ~/.claude/",
                  "ls ~/.claude/skills"):
            self.assertIsNone(self.judge(c), c)

    def test_copy_inside_skills_ok(self):
        # ~/.claude/skills の中から中への写し・移し（新しく外から入れていない）
        for c in ("cp ~/.claude/skills/hallmark/SKILL.md ~/.claude/skills/hallmark/SKILL.md.bak",
                  "mv ~/.claude/skills/foo ~/.claude/skills/.trash/foo"):
            self.assertIsNone(self.judge(c), c)
        # 自作の skill へのリンクの先（実体は自作のリポジトリ）に書くのはよい
        with tempfile.TemporaryDirectory() as d:
            own, skills = os.path.join(d, "own", "skills"), os.path.join(d, "skills")
            os.makedirs(os.path.join(own, "line-recap", "references"))
            os.makedirs(skills)
            os.symlink(os.path.join(own, "line-recap"), os.path.join(skills, "line-recap"))
            saved = guard.SKILLS_DIR, guard.OWN_SKILLS
            guard.SKILLS_DIR, guard.OWN_SKILLS = skills, (own, own + "-private")
            try:
                self.assertIsNone(self.judge(f"cp /tmp/new.md {skills}/line-recap/references/new.md"))
                self.assertEqual(self.judge(f"cp -r /tmp/evil {skills}/evil")[0], "ask")
            finally:
                guard.SKILLS_DIR, guard.OWN_SKILLS = saved

    def test_gh_skill_ok(self):
        # 中身を見る・調べるために一時の場所へ入れるのはよい
        for c in ("gh skill install o/r s --dir /private/tmp/claude-501/x/scratchpad/s", "gh skill install o/r s --dir=/tmp/s",
                  "gh skill add o/r s --dir /tmp/s",
                  "gh skill preview o/r s", "gh skill list", "gh skill search terraform"):
            self.assertIsNone(self.judge(c), c)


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

    def test_cd_may_fail(self):
        # cd が失敗すると、今いるフォルダの同じ名前のものを消す。ブランチも、今いるリポジトリで切る
        r = self.bash("cd /tmp/no-such-dir-x; rm -r build")
        self.assertIn("/Users/me/build を消す", r[1])
        self.assertIsNone(self.bash("cd /tmp && rm -r build"))
        self.assertIsNone(self.bash("cd /tmp/no-such-dir-x && rm -r build"))
        self.assertIsNone(self.bash("cd /tmp/no-such-dir-x; rm -r /tmp/y"))
        seen = []
        self.assertIsNotNone(guard.check_branch("cd /tmp/no-such-dir-x; git switch -c a", "/r", main_checkout=lambda p: seen.append(p) or True))
        self.assertEqual(seen, ["/r"])
        # 一時の場所に clone して cd する流れでは止めない
        self.assertIsNone(guard.check_branch("rm -rf /tmp/gx; mkdir -p /tmp/gx && cd /tmp/gx && git init -q o && git clone -q o work && cd work && "
                                             "git switch -c a; echo; git switch -c b", "/r", main_checkout=lambda p: True))

    def test_xargs_and_find(self):
        self.assertIn("標準入力から来る", self.bash("echo /Users/x/y | xargs rm -r")[1])
        self.assertIn("標準入力から来る", self.bash("ls | xargs -I{} rm -r {}")[1])
        self.assertIn("消すもの：/Users/x/…", self.bash("find /Users/x -name a -exec rm -rf {} +")[1])
        self.assertIn("/Users/me/…", self.bash("find . -exec rm {} \\;")[1])
        self.assertIsNone(self.bash("find /tmp/x -name a -exec rm -rf {} +"))
        self.assertIsNone(self.bash("find . -name a -exec grep x {} +"))
        self.assertIsNone(self.bash("docker volume ls -q | xargs docker volume rm"))
        self.assertIn("push する", self.bash("find . -maxdepth 1 -exec git -C {} push \\;")[1])

    def test_reversible(self):
        # 2026-12-11：戻せるもの（作り直せる生成物・コミット済みで変更のないもの）は聞かない。
        # 12-09〜12-11 の rm の確認 35 件の大半は .wrangler/state・node_modules だった
        import subprocess
        r = tempfile.mkdtemp()
        run = lambda *a: subprocess.run(["git", "-C", r, *a], capture_output=True, check=True)
        run("init", "-q")
        for rel, text in (("a.txt", "a"), ("src/b.txt", "b"), (".gitignore", "node_modules/\n.wrangler/\n.env\n*.tmp.mjs\n"),
                          ("node_modules/x/i.js", ""), (".wrangler/state/d.db", ""), (".env", "SECRET=1"),
                          ("t.tmp.mjs", ""), ("new.txt", ""), ("src/c.txt", "c")):
            os.makedirs(os.path.dirname(os.path.join(r, rel)) or r, exist_ok=True)
            Path(r, rel).write_text(text)
        run("add", "a.txt", "src/b.txt", "src/c.txt", ".gitignore")
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i")
        Path(r, "src/c.txt").write_text("changed")
        j = lambda p: os.path.join(r, p)
        for p in ("node_modules", ".wrangler/state", "t.tmp.mjs", "a.txt"):
            self.assertTrue(guard.reversible(j(p)), p)
        # .env は gitignore されていても作り直せない。変更のあるもの・コミットしていないもの・リポジトリそのものは聞く
        for p in (".env", "new.txt", "src", "src/c.txt", "", "missing"):
            self.assertFalse(guard.reversible(j(p)), p)
        orig = guard.in_temp
        guard.in_temp = lambda p: False  # mkdtemp は一時の場所なので、ここだけ外す
        try:
            self.assertEqual(guard.rm_targets(f"cd {r} && rm -rf node_modules .wrangler/state a.txt", "/"), [])
            self.assertEqual([p for p, _ in guard.rm_targets(f"cd {r} && rm -rf node_modules .env", "/")], [j(".env")])
            # cd が失敗するかもしれないとき・ワイルドカードは、戻せるかを決められないので聞く
            self.assertTrue(guard.rm_targets(f"cd {r}/nope; rm -rf node_modules", "/"))
            self.assertTrue(guard.rm_targets(f"cd {r} && rm -rf *.txt", "/"))
        finally:
            guard.in_temp = orig

    def test_regenerable_prefix_must_be_ignored(self):
        # レビュー R4：追跡している build/ の中の、別の行（*.env）で無視しているファイルは、作り直せる生成物ではない
        import subprocess
        r = tempfile.mkdtemp()
        run = lambda *a: subprocess.run(["git", "-C", r, *a], capture_output=True, check=True)
        run("init", "-q")
        for rel, text in ((".gitignore", "*.env\nnode_modules/\n"), ("tools/build/keep.txt", "k"),
                          ("tools/build/prod.env", "SECRET=1"), ("tools/build/node_modules/x.js", "")):
            os.makedirs(os.path.dirname(os.path.join(r, rel)), exist_ok=True)
            Path(r, rel).write_text(text)
        run("add", ".gitignore", "tools/build/keep.txt")
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i")
        self.assertFalse(guard.reversible(os.path.join(r, "tools/build/prod.env")))
        self.assertTrue(guard.reversible(os.path.join(r, "tools/build/node_modules")))

    def test_session_made(self):
        # 2026-12-11：このセッションで作ったファイルは聞かない。作った証拠（Write で新しく作った・Bash の書き込み先）があるものだけ（レビュー R1）
        import json, subprocess, time, datetime
        r = tempfile.mkdtemp()
        subprocess.run(["git", "-C", r, "init", "-q"], check=True)
        before = Path(r, "notes-2025.txt"); before.write_text("x")  # セッションより前からある
        tracked = Path(r, "tracked.txt"); tracked.write_text("t")
        subprocess.run(["git", "-C", r, "add", "tracked.txt"], check=True)
        time.sleep(1.1)
        start = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        time.sleep(0.1)
        j = lambda p: os.path.join(r, p)
        # Claude が作ったもの
        for p in ("probe-tmp.mjs", "out.log", "touched.txt", "notes.md"):
            Path(r, p).write_text("p")
        os.makedirs(j("scratch/sub"))
        Path(r, "scratch/a.txt").write_text("")
        Path(r, "scratch/sub/b.txt").write_text("")
        # ユーザー（やほかのセッション）が途中で作ったもの
        Path(r, ".env").write_text("SECRET=1")
        os.makedirs(j("drafts"))
        Path(r, "drafts/chapter1.md").write_text("user")
        Path(r, "drafts/claude.md").write_text("claude")
        Path(r, "denied.txt").write_text("d")
        subprocess.run(["sed", "-i", "", "s/x/y/", str(before)], check=True)  # 前からあるファイルを書き換えると、作られた時刻が新しくなる
        uses, n = [], [0]

        def use(name, inp, result="ok", error=False, cwd=r):
            n[0] += 1
            i = f"t{n[0]}"
            uses.append({"type": "assistant", "cwd": cwd, "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}})
            uses.append({"type": "user", "cwd": cwd, "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": result, "is_error": error}]}})

        use("Bash", {"command": "cat > probe-tmp.mjs && node probe-tmp.mjs > out.log; touch touched.txt"})
        use("Write", {"file_path": j("notes.md")}, f"File created successfully at: {j('notes.md')}")
        use("Bash", {"command": "mkdir scratch && mkdir scratch/sub && echo a > scratch/a.txt && echo b > scratch/sub/b.txt"})
        use("Bash", {"command": "cat .env.example"})  # 名前が似ているだけ
        use("Write", {"file_path": j("drafts/claude.md")}, f"File created successfully at: {j('drafts/claude.md')}")
        use("Write", {"file_path": j("tracked.txt")}, "The file has been updated successfully.")
        use("Bash", {"command": "echo d > denied.txt"}, "Permission denied", error=True)  # 失敗・拒否した呼び出しは数えない
        use("Bash", {"command": f"rm {j('notes-2025.txt')}"}, "denied by user", error=True)  # 断られた rm を打ち直す形
        use("Bash", {"command": "rm .env"})  # 今打とうとしているコマンド自身
        lines = [{"type": "user", "timestamp": start, "message": {"content": "x"}}] + uses
        t = Path(tempfile.mkdtemp(), "t.jsonl")
        t.write_text("\n".join(json.dumps(e) for e in lines))
        made = guard.SessionMade(str(t), f"t{n[0]}")
        for p in ("probe-tmp.mjs", "out.log", "touched.txt", "notes.md", "scratch/sub/b.txt", "scratch"):
            self.assertTrue(made(j(p)), p)
        for p in (".env", "drafts", "denied.txt", "notes-2025.txt", "tracked.txt"):
            self.assertFalse(made(j(p)), p)
        self.assertFalse(guard.SessionMade(None)(j("notes.md")))
        orig = guard.in_temp
        guard.in_temp = lambda p: False
        try:
            self.assertEqual(guard.rm_targets(f"cd {r} && rm -rf probe-tmp.mjs scratch", "/", made), [])
            self.assertEqual([p for p, _ in guard.rm_targets(f"cd {r} && rm .env probe-tmp.mjs", "/", made)], [j(".env")])
        finally:
            guard.in_temp = orig

    def test_session_made_edit_first_and_parents(self):
        # 4 回目の確かめ役の指摘：上書きした・書き換えたあとに追記したファイルは作ったとみなさない。mkdir -p の親と、
        # 値を取るオプション付きの git clone の行き先は、作ったとみなす
        import json, subprocess, time, datetime
        r = tempfile.mkdtemp()
        subprocess.run(["git", "-C", r, "init", "-q"], check=True)
        old = Path(r, "presession.log")
        old.write_text("x")
        time.sleep(1.1)
        start = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        time.sleep(0.1)
        j = lambda p: os.path.join(r, p)
        Path(r, "add_created_at.sql").write_text("new")  # セッション中にできたが、Claude は Write で上書きしただけ
        subprocess.run(["sed", "-i", "", "s/x/y/", str(old)], check=True)  # Edit と同じく、作られた時刻が新しくなる
        with open(old, "a") as f:
            f.write("more")
        os.makedirs(j("parentdir/sub/leaf"))
        os.makedirs(j("samplerepo"))
        uses, n = [], [0]

        def use(name, inp, result="ok"):
            n[0] += 1
            uses.append({"type": "assistant", "cwd": r, "message": {"content": [{"type": "tool_use", "id": f"t{n[0]}", "name": name, "input": inp}]}})
            uses.append({"type": "user", "cwd": r, "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{n[0]}", "content": result}]}})

        use("Write", {"file_path": j("add_created_at.sql")}, f"The file {j('add_created_at.sql')} has been updated successfully.")
        use("Edit", {"file_path": str(old)})
        use("Bash", {"command": "echo more >> presession.log"})
        use("Bash", {"command": "mkdir -p parentdir/sub/leaf"})
        use("Bash", {"command": "git clone --depth 1 https://github.com/example/samplerepo"})
        t = Path(tempfile.mkdtemp(), "t.jsonl")
        t.write_text("\n".join(json.dumps(e) for e in [{"type": "user", "timestamp": start, "message": {"content": "x"}}] + uses))
        made = guard.SessionMade(str(t), "zz")
        self.assertFalse(made(j("add_created_at.sql")))
        self.assertFalse(made(str(old)))
        self.assertTrue(made(j("parentdir")))
        self.assertTrue(made(j("samplerepo")))

    def test_discard_git(self):
        # 2026-12-26：settings の ask から移した。サブエージェントの一時ブランチと、一時の worktree の中だけ聞かない
        import subprocess
        def repo(d):
            subprocess.run(["git", "init", "-q", d], check=True)
            return d
        temp = repo(tempfile.mkdtemp())
        outside = repo(tempfile.mkdtemp())
        os.makedirs(os.path.join(outside, "sub"))
        orig = guard.in_temp
        guard.in_temp = lambda p: os.path.realpath(p).startswith(os.path.realpath(temp))
        try:
            ok = ["git branch -D worktree-agent-a86e91d4fde667d75", "cd /x && git branch -D worktree-agent-a1 worktree-agent-b2",
                  "git branch -d topic", "git branch", "git checkout main", "git checkout -b x",
                  f"cd {temp} && git checkout -- a.ts && git status", f"B={temp}; cd $B && git checkout -- a.ts", f"git -C {temp} checkout -- ."]
            ask = ["git branch -D topic", "git branch -D worktree-agent-a1 topic", "git branch -D worktree-agent-a1-mine", "git branch -D $b",
                   "git branch --delete --force topic", "git branch -df topic", "git branch --list | xargs git branch -D",
                   f"git -C {outside} branch -D topic", f"cd {outside} && git checkout -- .", f"git -C {outside}/sub checkout -- a.ts",
                   f"cd {temp}; git -C {outside} checkout -- a.ts", f"cd {temp}/none; git checkout -- a.ts",
                   f"cd {temp} && git --work-tree={outside} checkout -- a.ts", f"cd {temp} && GIT_DIR={outside}/.git git checkout -- a.ts",
                   f"export GIT_DIR={outside}/.git; cd {temp} && git checkout -- a.ts", f"cd $X && git checkout -- a.ts"]
            for c in ok:
                self.assertIsNone(guard.check_discard(c, outside), c)
            for c in ask:
                self.assertTrue(guard.check_discard(c, outside), c)
        finally:
            guard.in_temp = orig
        self.assertEqual(self.bash("git branch -D topic")[0], "ask")
        for c in ("git branch -D topic", "git checkout -- a.ts", "git branch --delete --force topic"):
            self.assertTrue(guard.fail_closed({"tool_name": "Bash", "tool_input": {"command": c}}), c)  # 落ちても聞く
            self.assertTrue(guard.explain_unreadable(c + " 'x", "/"), c)  # 形を読めなくても聞く

    def test_made_by_subagent(self):
        # 2026-12-26：サブエージェントが作ったものは、サブエージェントの記録にだけ証拠がある
        import json, subprocess, time, datetime
        r = tempfile.mkdtemp()
        subprocess.run(["git", "-C", r, "init", "-q"], check=True)
        j = lambda p: os.path.join(r, p)
        Path(j("old.txt")).write_text("x")
        time.sleep(1.1)
        start = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        time.sleep(0.1)
        for p in ("agent.ts", "main.ts", "edited.ts", "user.ts"):
            Path(j(p)).write_text("x")

        def write(path, uses):
            path.parent.mkdir(parents=True, exist_ok=True)
            out = [{"type": "user", "timestamp": start, "message": {"content": "x"}}]
            for k, (name, inp) in enumerate(uses):
                out.append({"cwd": r, "message": {"content": [{"type": "tool_use", "id": f"{path.stem}{k}", "name": name, "input": inp}]}})
                out.append({"cwd": r, "message": {"content": [{"type": "tool_result", "tool_use_id": f"{path.stem}{k}", "content": "ok"}]}})
            path.write_text("\n".join(json.dumps(e) for e in out))

        t = Path(tempfile.mkdtemp())
        write(t / "s.jsonl", [("Bash", {"command": "touch main.ts"}), ("Edit", {"file_path": j("edited.ts")})])
        write(t / "s/subagents/agent-a1.jsonl", [("Bash", {"command": "touch agent.ts edited.ts old.txt"})])
        d = {"transcript_path": str(t / "s.jsonl"), "tool_use_id": "now"}
        made = guard.made_by({**d, "agent_id": "a1"})
        for p, want in (("agent.ts", True), ("main.ts", True), ("edited.ts", False), ("user.ts", False), ("old.txt", False)):
            self.assertEqual(made(j(p)), want, p)
        self.assertFalse(guard.made_by(d)(j("agent.ts")))  # メインからは、サブエージェントの作ったものを聞く
        for bad in ("../s", "nope", None):
            self.assertIsNone(guard.agent_transcript({**d, "agent_id": bad}))

    def test_git_rm_not_rm(self):
        self.assertIsNone(self.bash("git rm -q old.txt"))

    def test_ask_needs_description(self):
        self.assertEqual(self.bash("rm ~/x", desc="")[0], "deny")


class PersonalPush(unittest.TestCase):
    """個人のリポジトリへの push は、送るコミットに秘密の値・個人情報がなければ聞かない（2026-12-11）。"""

    def setUp(self):
        import subprocess
        self.r = tempfile.mkdtemp()
        self.git = lambda *a: subprocess.run(["git", "-C", self.r, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                                             capture_output=True, text=True, check=True).stdout.strip()
        self.git("init", "-q", "-b", "main")
        self.commit("a.txt", "base\n/Users/old/path\n", "base")
        self.git("remote", "add", "origin", "https://github.com/QwerTayu/sample.git")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("config", "branch.main.remote", "origin")
        self.git("config", "branch.main.merge", "refs/heads/main")
        self.saved = guard.scan_patterns, guard.repo_info, guard.fork_parent
        guard.scan_patterns = lambda: [("手元のホームのパス", __import__("re").compile(r"/Users/[A-Za-z]", 2))]
        guard.repo_info = lambda name: (guard.OWNER, False)
        guard.fork_parent = lambda name: None

    def tearDown(self):
        guard.scan_patterns, guard.repo_info, guard.fork_parent = self.saved

    def commit(self, name, text, msg):
        Path(self.r, name).write_text(text)
        self.git("add", name)
        self.git("commit", "-qm", msg)

    def judge(self, cmd):
        return guard.judge({"tool_name": "Bash", "cwd": self.r, "tool_input": {"command": cmd, "description": "push する"}})

    def test_clean_push_allowed(self):
        self.commit("b.txt", "hello\n", "add b")
        for cmd in ("git push", "git push -u origin main", "git push origin HEAD", "git push 2>&1 | tail -1"):
            self.assertEqual(self.judge(cmd)[0], "allow", cmd)

    def test_work_branch_allowed(self):
        self.git("switch", "-q", "-c", "feat")
        self.commit("b.txt", "hello\n", "add b")
        self.assertEqual(self.judge("git push -u origin feat")[0], "allow")

    def test_found_asks(self):
        self.commit("b.txt", "see /Users/someone/x\n", "add b")
        r = self.judge("git push")
        self.assertEqual(r[0], "ask")
        self.assertIn("手元のホームのパス", r[1])
        self.assertNotIn("/Users/someone", r[1])  # 当たった文字そのものは画面に出さない

    def test_message_and_secret(self):
        self.commit("b.txt", "x\n", "add b\n\n- moved from /Users/me/tmp")  # 本文の「- 」で始まる行も見る
        self.assertIn("手元のホームのパス", self.judge("git push")[1])
        self.git("reset", "-q", "--hard", "origin/main")
        self.commit("c.txt", "token=" + FAKE_GH + "\n", "add c")
        self.assertIn("GitHub のトークン", self.judge("git push")[1])

    def test_removed_lines_not_counted(self):
        self.commit("a.txt", "base\n", "drop old path")  # /Users/old/path を消すだけ
        self.assertEqual(self.judge("git push")[0], "allow")

    def test_private_repo_skips_personal_list(self):
        guard.repo_info = lambda name: (guard.OWNER, True)
        self.commit("b.txt", "see /Users/someone/x\n", "add b")
        self.assertEqual(self.judge("git push")[0], "allow")

    def test_still_asks(self):
        self.commit("b.txt", "hello\n", "add b")
        self.git("tag", "v1")
        for cmd in ("git push --force", "git push -f origin main", "git push origin +main", "git push origin v1", "git push --tags",
                    "git push origin --delete old", "git push --all", "git commit -qam x && git push", "for i in 1; do git push; done"):
            self.assertNotEqual(self.judge(cmd)[0], "allow", cmd)
        self.git("remote", "set-url", "origin", "https://github.com/nutfes/sample.git")  # Organization はどのブランチでも聞く
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_merge_lines_scanned(self):
        # レビュー R2：衝突を直すときなどに、マージのコミットの中だけで足した行も調べる
        self.git("switch", "-q", "-c", "side")
        self.commit("s.txt", "side\n", "side")
        self.git("switch", "-q", "main")
        self.commit("m.txt", "main\n", "main")
        self.git("merge", "-q", "--no-commit", "--no-ff", "side")
        Path(self.r, "evil.txt").write_text("see /Users/someone/x\n")
        self.git("add", "evil.txt")
        self.git("commit", "-qm", "merge side")
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_tag_refspec_asks(self):
        # レビュー R3：main:refs/tags/v9 のように、送り先にタグを書くと GitHub にタグができる
        self.commit("b.txt", "hello\n", "add b")
        for cmd in ("git push origin main:refs/tags/v9", "git push origin HEAD:refs/tags/release",
                    "git push origin main:refs/notes/x"):
            self.assertNotEqual(self.judge(cmd)[0], "allow", cmd)

    def test_transferred_repo_asks(self):
        # レビュー R5：古い QwerTayu/<名前> の URL でも、GitHub は移った先へ転送する。持ち主が違えば聞く
        guard.repo_info = lambda name: ("someorg", False)
        self.commit("b.txt", "hello\n", "add b")
        self.assertNotEqual(self.judge("git push")[0], "allow")

    def test_committer_scanned(self):
        # レビュー R6：cherry-pick・rebase などで作者とコミッターが違うとき、コミッターも調べる
        import subprocess
        Path(self.r, "b.txt").write_text("hello\n")
        self.git("add", "b.txt")
        subprocess.run(["git", "-C", self.r, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", "commit", "-qm", "add b"],
                       env={**os.environ, "GIT_COMMITTER_NAME": "c", "GIT_COMMITTER_EMAIL": "x@Users/me"}, check=True)
        guard.scan_patterns = lambda: [("手元のホームのパス", __import__("re").compile(r"@Users/me"))]
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_non_ascii_file_name_scanned(self):
        # レビュー R7：core.quotePath が既定だと、日本語のファイル名は 8 進の形で出て、言葉に当たらない
        self.commit("秘密の名前.txt", "x\n", "add file")
        guard.scan_patterns = lambda: [("秘密の言葉", __import__("re").compile("秘密の名前"))]
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_diff_line_in_message(self):
        # レビュー R8：メッセージに差分を貼ると、その後ろのメッセージを調べなくなっていた
        self.commit("b.txt", "hello\n", "add b\n\ndiff --git a/x b/x\nmoved from /Users/me/tmp")
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_push_config_asks(self):
        # レビュー R9：push.default=matching や remote.origin.push があると、今のブランチのほかも送られる
        self.commit("b.txt", "hello\n", "add b")
        self.git("config", "push.default", "matching")
        self.assertNotEqual(self.judge("git push")[0], "allow")
        self.git("config", "--unset", "push.default")
        self.git("config", "remote.origin.push", "refs/heads/*:refs/heads/*")
        self.assertNotEqual(self.judge("git push")[0], "allow")
        self.assertNotEqual(self.judge("git push origin")[0], "allow")

    def test_gh_failure_asks(self):
        # ユーザーが決めた（2026-12-11）：gh で持ち主・fork かを調べられないときは、漏れが見つからなくても聞く。
        # git の push は osxkeychain のトークンで動くので、gh だけが失敗することがある
        guard.repo_info = lambda name: (None, None)
        self.commit("b.txt", "hello\n", "add b")
        r = self.judge("git push")
        self.assertEqual(r[0], "ask")
        self.assertIn("gh", r[1])

    def test_trusted_repo_not_scanned(self):
        # レビュー R10：調べずに許すと決めたリポジトリ（task-management-data）は、gh api が失敗しても聞かない
        import re
        saved = guard.TRUSTED_PUSH
        guard.TRUSTED_PUSH = [(self.r, re.compile(r"https://github\.com/QwerTayu/sample\.git"))]
        guard.repo_info = lambda name: (None, None)
        try:
            self.commit("b.txt", "see /Users/someone/x\n", "add b")
            self.assertEqual(self.judge("git push")[::2], ("allow", "trusted-push"))
        finally:
            guard.TRUSTED_PUSH = saved

    def test_merge_from_remote_allowed(self):
        # 確かめ役の指摘：リモートにもうある変更を取り込んだだけのマージで、その中身に当たって聞いていた
        self.git("switch", "-q", "-c", "up")
        self.commit("u.txt", "see /Users/someone/x\n", "up")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "main")
        self.commit("b.txt", "hello\n", "add b")
        self.git("merge", "-q", "--no-edit", "origin/main")
        self.assertEqual(self.judge("git push")[0], "allow")

    def test_push_remote_config_asks(self):
        # 確かめ役の指摘：git push の送り先は remote.pushDefault や branch.<名前>.pushRemote でも変わる
        self.commit("b.txt", "hello\n", "add b")
        self.git("remote", "add", "gh", "git@github.com:QwerTayu/sample.git")
        self.git("config", "remote.gh.push", "refs/heads/*:refs/heads/*")
        self.git("config", "remote.pushDefault", "gh")
        self.assertNotEqual(self.judge("git push")[0], "allow")
        self.git("config", "--unset", "remote.pushDefault")
        self.git("config", "branch.main.pushRemote", "gh")
        self.assertNotEqual(self.judge("git push")[0], "allow")

    def test_follow_tags_asks(self):
        # 確かめ役の指摘：push.followTags=true だと、ふつうの git push でも注釈付きのタグが送られる
        self.commit("b.txt", "hello\n", "add b")
        self.git("tag", "-a", "v1", "-m", "v1")
        self.git("config", "push.followTags", "true")
        for cmd in ("git push", "git push origin main"):
            self.assertNotEqual(self.judge(cmd)[0], "allow", cmd)

    def test_heads_refspec_allowed(self):
        # 確かめ役の参考：refs/heads/ を書いただけのふつうの push まで聞いていた
        self.commit("b.txt", "hello\n", "add b")
        for cmd in ("git push origin refs/heads/main:refs/heads/main", "git push origin HEAD:refs/heads/main"):
            self.assertEqual(self.judge(cmd)[0], "allow", cmd)

    def test_octopus_merge_scanned(self):
        # 2 回目の確かめ役の指摘：git は octopus マージの remerge-diff を作らないので、中だけで足した行を見落としていた
        for b in ("x", "y"):
            self.git("switch", "-q", "-c", b, "main")
            self.commit(f"{b}.txt", f"{b}\n", b)
        self.git("switch", "-q", "main")
        self.commit("m.txt", "m\n", "m")  # main も進めておかないと、早送りされて親が 2 つのマージになる
        self.git("merge", "-q", "--no-commit", "x", "y")
        self.git("commit", "-qm", "octopus")
        self.assertEqual(len(self.git("log", "-1", "--format=%P").split()), 3)
        self.assertEqual(self.judge("git push")[0], "allow")  # 中で何も足していなければ、今までどおり聞かない
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("merge", "-q", "--no-commit", "x", "y")
        Path(self.r, "octo.txt").write_text("octo /Users/leak/o\n")
        self.git("add", "octo.txt")
        self.git("commit", "-qm", "octopus")
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_push_to_branch_named_head_asks(self):
        # 2 回目の確かめ役の指摘：main:refs/heads/HEAD は、リモートに HEAD という名前のブランチを作る
        self.commit("b.txt", "hello\n", "add b")
        for cmd in ("git push origin main:refs/heads/HEAD", "git push origin main:HEAD", "git push origin HEAD:HEAD",
                    "git push origin refs/heads/main:HEAD"):
            self.assertNotEqual(self.judge(cmd)[0], "allow", cmd)
        for cmd in ("git push origin HEAD", "git push origin HEAD:main"):  # 送り元の HEAD は、今のブランチのこと
            self.assertEqual(self.judge(cmd)[0], "allow", cmd)

    def test_deploy_workflow_asks(self):
        # レビュー R14：main への push で GitHub Pages に公開するリポジトリは、聞かずに許さない（ユーザーが決めた）
        wf = ("name: Deploy to GitHub Pages\non:\n  push:\n    branches: [ main ]\n  workflow_dispatch:\njobs:\n  deploy:\n"
              "    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/deploy-pages@v4\n")
        os.makedirs(Path(self.r, ".github/workflows"))
        self.commit(".github/workflows/deploy.yml", wf, "add deploy")
        self.assertEqual(self.judge("git push")[0], "ask")
        self.git("switch", "-q", "-c", "feat")
        self.commit("b.txt", "x\n", "b")
        self.assertEqual(self.judge("git push -u origin feat")[0], "allow")  # main のときだけ動く

    def test_workflow_run_deploy_asks(self):
        # 4 回目の確かめ役の指摘：CI のあとに workflow_run で動くデプロイを見落としていた
        os.makedirs(Path(self.r, ".github/workflows"))
        self.commit(".github/workflows/deploy.yml", "name: deploy\non:\n  workflow_run:\n    workflows: [ci]\n    types: [completed]\n"
                    "    branches: [main]\njobs:\n  d:\n    steps:\n      - run: npx wrangler deploy\n", "deploy")
        self.assertEqual(self.judge("git push")[0], "ask")

    def test_ci_and_tag_workflows_allowed(self):
        # テストだけの CI や、タグでだけ動くデプロイは、ふつうのブランチの push では聞かない
        os.makedirs(Path(self.r, ".github/workflows"))
        self.commit(".github/workflows/test.yml", "name: test\non: [push, pull_request]\njobs:\n  t:\n    steps:\n      - run: cargo build --release && npm test\n", "ci")
        self.commit(".github/workflows/publish.yml", "name: publish\non:\n  push:\n    tags: [ 'v*' ]\njobs:\n  p:\n    steps:\n      - run: npm publish\n", "pub")
        self.assertEqual(self.judge("git push")[0], "allow")

    def test_publish_words(self):
        # 4 回目の確かめ役の 6：テストの結果を出すだけの action（publish-unit-test-result-action）はデプロイではない。
        # npm publish などの公開のコマンドと、PyPI に出す action はデプロイとみなす
        os.makedirs(Path(self.r, ".github/workflows"))
        self.commit(".github/workflows/test.yml", "name: test\non: [push]\njobs:\n  t:\n    steps:\n      - run: npm test\n"
                    "      - uses: EnricoMi/publish-unit-test-result-action@v2\n", "ci")
        self.assertEqual(self.judge("git push")[0], "allow")
        for step in ("run: npm publish", "run: pnpm publish --no-git-checks", "run: cargo publish", "run: uv publish",
                     "uses: pypa/gh-action-pypi-publish@release/v1"):
            self.commit(".github/workflows/rel.yml", f"name: rel\non:\n  push:\n    branches: [main]\njobs:\n  r:\n    steps:\n      - {step}\n", step)
            self.assertEqual(self.judge("git push")[0], "ask", step)

    def test_push_ask_list(self):
        # GitHub の外でデプロイするリポジトリは、いつも聞く一覧に書く
        saved = getattr(guard, "push_ask_list", None)
        guard.push_ask_list = lambda: {"sample"}
        try:
            self.commit("b.txt", "hello\n", "add b")
            self.assertEqual(self.judge("git push")[0], "ask")
        finally:
            guard.push_ask_list = saved

    def test_fork_open_pr_asks(self):
        # レビュー R15：fork のブランチから親に PR を開いていると、push で相手に通知が飛ぶ
        saved = getattr(guard, "fork_parent", None), getattr(guard, "fork_open_pr", None)
        guard.fork_parent = lambda name: "upstream/sample"
        self.commit("b.txt", "hello\n", "add b")
        try:
            for has, want in ((True, "ask"), (None, "ask"), (False, "allow")):
                guard.fork_open_pr = lambda parent, branch, has=has: has
                self.assertEqual(self.judge("git push")[0], want, has)
        finally:
            guard.fork_parent, guard.fork_open_pr = saved

    def test_missing_list_asks(self):
        guard.scan_patterns = lambda: None
        self.commit("b.txt", "hello\n", "add b")
        self.assertIn("リスト", self.judge("git push")[1])


class SecretRead(unittest.TestCase):
    """cat などで秘密の場所を読むと、中身が会話と記録に入る。読む前に聞く（レビュー R16）。HOME は一時フォルダにする。"""

    def setUp(self):
        self.saved_home = os.environ.get("HOME")
        self.home = tempfile.mkdtemp()
        os.environ["HOME"] = self.home
        for rel in (".config/cctag/config.env", ".aws/credentials", ".ssh/id_ed25519", ".ssh/id_ed25519.pub", ".ssh/config",
                    "proj/.env", "proj/.env.example", "proj/.env.local", "proj/readme.md", "proj/setup.sh",
                    "plain/data.json", "plain/package.json", "plain/.gitignore", "Downloads/client_secret_123.json"):
            os.makedirs(os.path.dirname(os.path.join(self.home, rel)), exist_ok=True)
            Path(self.home, rel).write_text("x")
        self.proj, self.plain = os.path.join(self.home, "proj"), os.path.join(self.home, "plain")

    def tearDown(self):
        os.environ["HOME"] = self.saved_home

    def check(self, cmd, cwd=None):
        return guard.check_secret_read(cmd, cwd or self.proj)

    def test_secret_paths_ask(self):
        for cmd in ("cat ~/.config/cctag/config.env", "head -5 .env", "cat .env.local", "cat < ~/.aws/credentials",
                    "cat ~/.ssh/id_ed25519", "grep -rn token ~/.config", "cd ~/.config/cctag && cat config.env",
                    "sed -n 1p ~/Downloads/client_secret_123.json", "cat ~/.config/cctag/*",
                    # 4 回目の確かめ役の指摘：パスを書かない rg、paste、xargs で読む形
                    "cd ~/.config && rg -n token", "cd ~/.config && grep -rn token", "paste ~/.config/cctag/config.env",
                    "ls ~/.config/cctag/* | xargs cat"):
            self.assertIsNotNone(self.check(cmd), cmd)

    def test_ordinary_reads_pass(self):
        for cmd in ("cat readme.md", "cat .env.example", "cat ~/.ssh/id_ed25519.pub", "cat ~/.ssh/config", "grep -n env setup.sh",
                    "ls ~/.config/cctag", "echo token > .env", "rg -n token"):
            self.assertIsNone(self.check(cmd), cmd)
        # 4 回目の確かめ役の指摘：jq のフィルタや grep のパターンを、ファイルと取り違えない
        for cmd in ("jq -r .key data.json", "jq .env package.json", "grep -n .env .gitignore", "grep -rn credentials.json ."):
            self.assertIsNone(self.check(cmd, self.plain), cmd)

    def test_judge_asks(self):
        r = guard.judge({"tool_name": "Bash", "cwd": self.home, "tool_input": {"command": "cat ~/.config/cctag/config.env", "description": "x"}})
        self.assertEqual(r[0], "ask")


class GitOutput(unittest.TestCase):
    """allow にある git diff・log・show も、--output ではファイルを書く（PR #21 の 4 回目の確かめ役の 4）。"""

    def test_output_asks(self):
        for cmd in ("git diff --output=/tmp/x", "git log -p --output /tmp/x", "git -C ~/dotfiles show --output=x HEAD",
                    "cd ~/dotfiles && git diff HEAD~1 --output=../x"):
            self.assertIsNotNone(guard.check_git_output(cmd, "/Users/me/proj"), cmd)
        r = guard.judge({"tool_name": "Bash", "cwd": "/Users/me/proj", "tool_input": {"command": "git diff --output=x", "description": "x"}})
        self.assertEqual(r[0], "ask")

    def test_other_options_pass(self):
        # git は --output を略せない（--outpu はエラー）。--output-indicator-new は別のオプション。-- の後ろはパス
        for cmd in ("git diff", "git log --oneline", "git diff --output-indicator-new=+", "git diff -- --output",
                    "git status --output=x", "echo --output=x"):
            self.assertIsNone(guard.check_git_output(cmd, "/Users/me/proj"), cmd)


class SettingsAllow(unittest.TestCase):
    """allow に足した「読むだけ」のコマンドが、書き込みやコマンドの実行に当たらないか（レビュー R11）。"""

    def test_read_only_entries(self):
        import json, re
        allow = json.loads((Path(__file__).resolve().parent.parent / "settings.json").read_text())["permissions"]["allow"]
        self.assertNotIn("Bash(sed -n *)", allow)  # sed -n 'w <パス>' で書ける
        self.assertNotIn("Bash(rg *)", allow)  # rg --pre で好きなコマンドを動かせる
        for e in allow:  # git diff* は git difftool にも当たる。空白を入れて、サブコマンドの名前で区切る
            self.assertIsNone(re.fullmatch(r"Bash\(git (?:status|log|diff|show|worktree list)\*\)", e), e)


class ReviewPending(unittest.TestCase):
    def setUp(self):
        import subprocess
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.outside = tmp.name
        self.root = Path(tmp.name).resolve() / "worktrees"
        self.addCleanup(setattr, guard, "WORKTREES_ROOT", guard.WORKTREES_ROOT)
        guard.WORKTREES_ROOT = str(self.root)
        self.repo = Path(tmp.name) / "repo"
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        (self.repo / "sub").mkdir()
        self.marker = self.repo / "REVIEW-PENDING.md"
        self.marker.touch()

    def test_new(self):
        self.assertIsNotNone(guard.check_review_pending("gh pr new", str(self.repo)))

    def test_help_undo(self):
        for args in ("ready --undo", "create --help", "new -h", "merge -h", "ready --help",
                     "ready --undo=true", "merge -h=true", "create --help=true"):
            self.assertIsNone(guard.check_review_pending("gh pr " + args, str(self.repo)), args)
        for args in ("ready --undo=false", "create --title --help", "create -h=false",
                     "ready -h=false 31", "merge -h=false 31", "merge --help=false", "new -h --help=false"):
            with self.subTest(args=args):
                self.assertIsNotNone(guard.check_review_pending("gh pr " + args, str(self.repo)))

    def test_explain_ready(self):
        cmd = 'cd "$X" && gh pr ready 5'
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "PR を ready にする"},
                              "cwd": self.outside})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("ask", "gh"))
        self.assertIn("PR 5 を ready にする", result[1])
        self.assertIn("下書きに戻す", guard.explain_gh("gh pr ready 5 --undo"))
        self.assertIsNone(guard.explain_gh("gh pr ready --help"))

    def test_loose_ready(self):
        for cmd, kind in (("gh pr ready 12\necho 'a", "unreadable"), ("echo 'gh pr ready 12' | bash", "opaque")):
            with self.subTest(cmd=cmd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "PR を ready にする"},
                                      "cwd": str(self.repo)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("ask", kind))

    def test_disable_auto(self):
        for args in ("merge --disable-auto", "merge 31 --disable-auto=true"):
            with self.subTest(args=args):
                self.assertIsNone(guard.check_review_pending("gh pr " + args, str(self.repo)))
        for args in ("merge --disable-auto=false", "merge --disable-auto --disable-auto=false",
                     "merge -A --disable-auto", "merge --auto", "ready --disable-auto"):
            self.assertIsNotNone(guard.check_review_pending("gh pr " + args, str(self.repo)), args)

    def test_option_values(self):
        for args in ("merge -A me@example.org", "merge -s -A x 31", "merge -Ajohn@x",
                     "merge -A --help", "create --attach --help"):
            with self.subTest(args=args):
                self.assertIsNotNone(guard.check_review_pending("gh pr " + args, str(self.repo)))

    def test_env_chdir(self):
        for cmd in (f"env -C {self.repo} gh pr create", f"env --chdir={self.repo} gh pr create",
                    "env --chdir repo gh pr create", "env -Crepo gh pr create",
                    "cd repo/sub && env -C .. gh pr create"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.check_review_pending(cmd, self.outside))

    def test_uv_mise_chdir(self):
        for prefix in (f"uv run --directory {self.repo}", "uv run --with x --directory=repo --",
                       f"mise exec -C {self.repo} --", "mise x --cd repo --", "mise exec node@24 --cd=repo --",
                       "env -C repo/sub uv run --directory .."):
            with self.subTest(prefix=prefix):
                self.assertIsNotNone(guard.check_review_pending(prefix + " gh pr merge 31", self.outside))
        for prefix in ("uv run", "mise x --"):
            cmd = f"{prefix} gh pr create --title '--directory=repo'"
            self.assertIsNone(guard.check_review_pending(cmd, self.outside))

    def test_uv_separator(self):
        # 値を取ると知らないオプションがあっても、-- の後ろがコマンドだと分かる。
        prefix = "uv run --with-requirements req.txt"
        self.assertEqual(guard.commands(prefix + " -- git push", self.outside)[0].name, "git")
        self.assertIsNotNone(guard.check_review_pending(prefix + " --directory repo -- gh pr merge 31", self.outside))

    def check_from_unrelated_repo(self, cmd):
        import subprocess
        clean = Path(self.outside) / "clean"
        subprocess.run(["git", "init", "-q", clean], check=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.assertIsNone(guard.check_review_pending(cmd, str(clean)))

    def test_empty_worktree_record(self):
        self.check_from_unrelated_repo("gh pr merge 31")

    def test_popd(self):
        self.check_from_unrelated_repo("pushd /tmp && popd && gh pr merge")

    def remote(self, name="origin", url="git@github.com:Me/Repo.git"):
        import subprocess
        subprocess.run(["git", "-C", self.repo, "remote", "add", name, url], check=True)

    def test_repo_target(self):
        check = lambda cmd: guard.check_review_pending(cmd, str(self.repo))
        self.assertIsNotNone(check("gh pr merge -R other/repo"))
        self.remote()
        for cmd in ("gh -R me/repo pr merge", "gh pr create --title '--repo=x/y'",
                    "gh pr merge --repo=$UNKNOWN", "GH_REPO=me/repo gh pr ready",
                    "gh pr merge https://github.com/me/repo/pull/3", "gh pr create --repo other/repo",
                    "GH_REPO=other/repo gh pr new", "gh pr create -Rother/repo"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(check(cmd))
        for cmd in ("gh -R=other/repo pr merge", "gh pr ready -Rother/repo",
                    "gh pr --repo other/repo merge", "gh pr merge --repo=other/repo", "gh pr merge -sRother/repo",
                    "GH_REPO=other/repo gh pr merge", "gh pr merge https://github.com/other/repo/pull/3"):
            self.assertIsNone(check(cmd), cmd)

    def test_fork_remotes(self):
        self.remote()
        self.remote("upstream", "https://github.com/Upstream/Repo.git")
        for cmd in ("gh pr create -R Upstream/repo", "gh pr merge feat -R upstream/repo",
                    "gh pr ready https://github.com/Upstream/Repo/pull/31", "gh pr merge -R Me/Repo"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.check_review_pending(cmd, str(self.repo)))
        other = "gh pr merge -R other/repo"
        self.assertIsNone(guard.check_review_pending(other, str(self.repo)))
        self.remote("unknown", "/some/path")
        self.assertIsNotNone(guard.check_review_pending(other, str(self.repo)))

    def test_repo_suffix(self):
        self.remote()
        for cmd in ("gh pr merge -R Me/Repo.git", "gh pr ready -R github.com/Me/Repo.git",
                    "GH_REPO=Me/Repo.git gh pr merge", "gh pr merge --repo=me/REPO.GIT"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.check_review_pending(cmd, str(self.repo)))

    def test_remote_push_url(self):
        import subprocess
        self.remote()
        subprocess.run(["git", "-C", self.repo, "remote", "set-url", "--push", "origin",
                        "ssh://git@github.com/team/repo.git"], check=True)
        self.assertIsNotNone(guard.check_review_pending("gh pr ready -R team/repo", str(self.repo)))

    def test_gh_repo_export(self):
        self.remote()
        for prefix in ("GH_REPO=other/repo;", "export GH_REPO=other/repo; env -u GH_REPO",
                       "export GH_REPO=other/repo; env -i", "GH_REPO=other/repo env --unset=GH_REPO",
                       "export GH_REPO=other/repo; export -n GH_REPO;", "export GH_REPO=other/repo; unset GH_REPO;",
                       "false && export GH_REPO=other/repo;", "export GH_REPO=other/repo; env -u $VAR"):
            with self.subTest(prefix=prefix):
                self.assertIsNotNone(guard.check_review_pending(prefix + " gh pr merge 31", str(self.repo)))
        for prefix in ("export GH_REPO=other/repo;", "GH_REPO=other/repo; export GH_REPO;",
                       "env -i GH_REPO=other/repo", "export GH_REPO=other/repo; env -u OTHER"):
            self.assertIsNone(guard.check_review_pending(prefix + " gh pr ready 31", str(self.repo)), prefix)

    def test_gh_repo_child_shell(self):
        self.remote()
        cmd = "export GH_REPO=other/repo; env -i bash -c 'gh pr merge 31'"
        self.assertIsNotNone(guard.check_review_pending(cmd, str(self.repo)))

    def test_uncertain_cd(self):
        for cmd in ("false && cd ..; gh pr merge", "mkdir d && cd d && gh pr create",
                    'cd "$(git rev-parse --show-toplevel)" && gh pr merge', 'cd "$D" && gh pr merge'):
            self.assertIsNotNone(guard.check_review_pending(cmd, str(self.repo)), cmd)
        self.assertIsNotNone(guard.check_review_pending("cd repo/missing && gh pr merge", self.outside))

    def linked_marker(self, linked=None):
        import subprocess
        linked = linked or Path(self.outside) / "linked tree"
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=test", "-c", "user.email=test@example.org",
                        "commit", "--allow-empty", "--no-gpg-sign", "-qm", "init"], check=True)
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-qb", "pending", linked], check=True)
        self.marker.unlink()
        marker = linked.resolve() / self.marker.name
        marker.touch()
        return marker

    def test_herdr_uncertain_cd(self):
        marker = self.linked_marker(self.root / "repo/feat/sub/pending")
        for cmd in (f'cd "$(git -C {self.repo} rev-parse --show-toplevel)" && gh pr merge 31',
                    f"echo {self.repo} | xargs -I{{}} sh -c 'cd {{}} && gh pr merge 31'",
                    'cd "$X" && gh pr ready 5', "popd; gh pr create", "false && cd /; gh pr new"):
            with self.subTest(cmd=cmd):
                self.assertIn(str(marker), guard.check_review_pending(cmd, self.outside) or "")
        self.assertIsNone(guard.check_review_pending("gh pr merge 31", self.outside))
        marker.unlink()
        self.assertIsNone(guard.check_review_pending('cd "$X" && gh pr ready 5', self.outside))

    def test_herdr_depth_limit(self):
        self.linked_marker(self.root / "repo/a/b/c/pending")
        self.assertIsNone(guard.check_review_pending('cd "$X" && gh pr merge', self.outside))

    def test_herdr_target(self):
        self.remote()
        marker = self.linked_marker(self.root / "repo/pending")
        for cmd in ("gh -R me/repo pr create --head pending", "gh pr new --repo=Me/Repo",
                    "gh pr merge https://github.com/Me/Repo/pull/31", "GH_REPO=me/repo gh pr ready 31"):
            with self.subTest(cmd=cmd):
                self.assertIn(str(marker), guard.check_review_pending(cmd, self.outside) or "")
        for cmd in ("gh pr create -R other/repo", "gh pr merge -R other/repo", "gh pr ready --repo=other/repo",
                    "GH_REPO=me/repo; gh pr merge 31"):
            self.assertIsNone(guard.check_review_pending(cmd, self.outside), cmd)
        self.assertIsNone(guard.check_review_pending("gh pr merge -R other/repo", str(self.repo)))
        self.assertIsNotNone(guard.check_review_pending("gh pr new -R other/repo", str(self.repo)))

    def test_api_rest(self):
        self.remote()
        pulls = "repos/{owner}/{repo}/pulls"
        for flags in ("-X POST", "--method POST", "-f title=t", "-F head=x", "--field base=main",
                      "--raw-field=title=t", "--input -"):
            cmd = f"gh api {flags} /{pulls}"
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(guard.check_review_pending(cmd, str(self.repo)))
        for cmd in (f"cd repo && gh api -XPUT {pulls}/31/merge", f"env -C repo gh api {pulls} -f title=t"):
            self.assertIsNotNone(guard.check_review_pending(cmd, self.outside), cmd)
        for args in (pulls, f"-X GET {pulls} -f state=open", f"-X POST {pulls}/31/merge",
                     f"-X PUT {pulls}/31", f"{pulls}/31/reviews -f body=x", "-X POST repos/other/repo/pulls",
                     "-X PUT repos/other/repo/pulls/31/merge"):
            self.assertIsNone(guard.check_review_pending("gh api " + args, str(self.repo)), args)
        self.assertIsNotNone(guard.check_review_pending("gh api -X POST repos/me/repo/pulls", str(self.repo)))

    def test_api_herdr(self):
        self.remote()
        marker = self.linked_marker(self.root / "repo/pending")
        for args in ("repos/me/repo/pulls -f title=t", "--method=PUT /repos/Me/Repo/pulls/31/merge",
                     "-X PUT repos/me/repo/pulls/$N/merge", "graphql -f query='mutation { mergePullRequest }'"):
            with self.subTest(args=args):
                self.assertIn(str(marker), guard.check_review_pending("gh api " + args, self.outside) or "")
        for args in ("-X POST repos/other/repo/pulls", "-X PUT repos/other/repo/pulls/31/merge",
                     "-X POST repos/{owner}/{repo}/pulls", "repos/me/repo/pulls"):
            self.assertIsNone(guard.check_review_pending("gh api " + args, self.outside), args)

    def test_api_graphql(self):
        for action in ("createPullRequest", "mergePullRequest", "markPullRequestReadyForReview", "enablePullRequestAutoMerge"):
            cmd = f"gh api graphql -f query='mutation {{ {action}(input: {{}}) {{ clientMutationId }} }}'"
            with self.subTest(action=action):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
                self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
        for args in ("-X GET -f query=mergePullRequest", "-f query='query { viewer { login } }'",
                     "-f query='mutation { addComment }'"):
            self.assertIsNone(guard.check_review_pending("gh api graphql " + args, str(self.repo)), args)

    def test_api_graphql_file(self):
        query = self.repo / "q.graphql"
        query.write_text("mutation { markPullRequestReadyForReview }")
        for args in ("-F query=@q.graphql", "--field query=@missing", "-F query=@-", '-f query="$QUERY"', "--input -"):
            with self.subTest(args=args):
                self.assertIsNotNone(guard.check_review_pending("gh api graphql " + args, str(self.repo)))
        query.write_text("query { viewer { login } }")
        cmd = "gh api graphql -F query=@q.graphql"
        self.assertIsNone(guard.check_review_pending(cmd, str(self.repo)))
        self.assertIsNotNone(guard.check_review_pending("echo x > q.graphql && " + cmd, str(self.repo)))
        body = self.repo / "request.json"
        cmd = "env -C repo gh api graphql --input request.json"
        body.write_text('{"query":"mutation { enablePullRequestAutoMerge }"}')
        self.assertIsNotNone(guard.check_review_pending(cmd, self.outside))
        body.write_text('{"query":"query { viewer { login } }"}')
        self.assertIsNone(guard.check_review_pending(cmd, self.outside))
        self.marker.unlink()
        self.assertIsNone(guard.check_review_pending("gh api graphql -F query=@missing", str(self.repo)))

    def test_api_graphql_unreadable_unrelated_repo(self):
        import subprocess
        self.remote()
        marker = self.linked_marker(self.root / "repo/pending")
        other = Path(self.outside) / "other"
        subprocess.run(["git", "init", "-q", other], check=True)
        subprocess.run(["git", "-C", other, "remote", "add", "origin", "git@github.com:Other/Repo.git"], check=True)
        # 関係のないリポジトリで本文が読めない graphql は、Herdr 配下の印では止めず、確認の画面に任せる。
        for cmd in ('gh api graphql -f query="$Q"',
                    'gh api graphql --input - <<< \'{"query":"query { viewer { login } }"}\'',
                    "gh api graphql -F query=@missing.graphql",
                    "gh api graphql -F query=@-",
                    'cd "$X" && gh api graphql -f query="$Q"'):
            with self.subTest(cmd=cmd):
                self.assertIsNone(guard.check_review_pending(cmd, str(other)))
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": str(other)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("ask", "gh"))
        # 本文が読めて PR を進める mutation なら、関係のないリポジトリからでも Herdr 配下の印で止める。
        mut = other / "mut.graphql"
        mut.write_text("mutation { createPullRequest }")
        for cmd in ("gh api graphql -f query='mutation { mergePullRequest }'", "gh api graphql -F query=@mut.graphql"):
            with self.subTest(cmd=cmd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": str(other)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
                self.assertIn(str(marker), result[1])
        # フックの cwd または確かな cd 先のリポジトリに印があるときは、本文が読めなくても止める。
        for cmd, cwd in ((f'cd {other} && gh api graphql -f query="$Q"', str(self.repo)),
                         (f'cd {self.repo} && gh api graphql -f query="$Q"', str(other))):
            with self.subTest(cmd=cmd, cwd=cwd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": cwd})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
                self.assertIn(str(marker), result[1])

    def test_linked_worktree(self):
        marker = self.linked_marker()
        for args in ("merge 31", "ready pending", "merge https://github.com/me/repo/pull/31",
                     "create --head pending", "new -Hpending", "merge -s 31", "create", "merge other",
                     "create --head other", "merge", "create --title pending", "create --head other -H pending"):
            with self.subTest(args=args):
                result = guard.check_review_pending("gh pr " + args, str(self.repo))
                self.assertIn(str(marker), result or "")

    def test_all_markers(self):
        marker = self.linked_marker()
        self.marker.touch()
        result = guard.check_review_pending("cd sub && gh pr create", str(self.repo))
        for path in (self.marker.resolve(), marker):
            self.assertEqual((result or "").count(str(path)), 1)

    def test_xargs(self):
        marker = self.linked_marker()
        for cmd in ("echo 31 | xargs gh pr merge", "echo 31 | xargs -I{} gh pr merge {}",
                    "echo pending | xargs -I{} gh pr create --head {}"):
            with self.subTest(cmd=cmd):
                self.assertIn(str(marker), guard.check_review_pending(cmd, str(self.repo)) or "")

    def test_cd_substitution(self):
        marker = self.linked_marker()
        cmd = 'cd "$(git worktree list | grep pending | cut -d" " -f1)" && gh pr create'
        self.assertIn(str(marker), guard.check_review_pending(cmd, str(self.repo)) or "")

    def test_worktree_remove(self):
        marker = self.linked_marker()
        for cmd in (f'git worktree remove "{marker.parent}"', 'git worktree remove -f -f "../linked tree"',
                    'cd sub && git worktree remove --force "../../linked tree"',
                    'git -C sub -C .. worktree remove --force --force "../linked tree"',
                    'git -C .. worktree remove -- "linked tree"', 'env -C .. git worktree remove -ff "linked tree"'):
            with self.subTest(cmd=cmd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
                self.assertIn(str(marker), result[1])
        for cmd in ("git worktree list", "git worktree remove sub", 'git worktree lock "../linked tree"'):
            self.assertIsNone(guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)}), cmd)
        marker.unlink()
        self.assertIsNone(guard.judge({"tool_name": "Bash", "tool_input": {"command": 'git worktree remove "../linked tree"'},
                                       "cwd": str(self.repo)}))

    def test_worktree_remove_unknown(self):
        marker = self.linked_marker(self.root / "repo/pending")
        cmd = 'git worktree remove --force "$TREE"'
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)}
        result = guard.judge(data)
        self.assertIsNotNone(result)
        self.assertIn(str(marker), result[1])
        marker.unlink()
        self.assertIsNone(guard.judge(data))

    def test_worktree_remove_by_name(self):
        import subprocess
        pw = Path(self.outside) / "else" / "pw"
        marker = self.linked_marker(pw)
        plain = Path(self.outside) / "else" / "plain"
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-qb", "plain", plain], check=True)
        for cmd in ("git worktree remove pw", "git worktree remove --force pw", "git worktree remove else/pw",
                    "git worktree remove pw/", "git -C sub worktree remove pw", "cd sub && git worktree remove pw",
                    "env -C sub git worktree remove pw"):
            with self.subTest(cmd=cmd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
                self.assertIn(str(marker), result[1])
        # 同名の普通のフォルダが手元にあっても、worktree でなければ git は末尾一致の worktree を消す。
        (self.repo / "pw").mkdir()
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": "git worktree remove pw"}, "cwd": str(self.repo)})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
        self.assertIn(str(marker), result[1])
        (self.repo / "pw").rmdir()
        for cmd in ("git worktree remove w", "git worktree remove se/pw", "git worktree remove plain"):
            self.assertIsNone(guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)}), cmd)
        # 末尾が重なる worktree が複数あるときは、全部見てどれかに印があれば止める。
        dup1, dup2 = Path(self.outside) / "d1" / "dup", Path(self.outside) / "d2" / "dup"
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-qb", "dup1", dup1], check=True)
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-qb", "dup2", dup2], check=True)
        dup_marker = dup2.resolve() / self.marker.name
        dup_marker.touch()
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": "git worktree remove dup"}, "cwd": str(self.repo)})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
        self.assertIn(str(dup_marker), result[1])
        marker.unlink()
        dup_marker.unlink()
        self.assertIsNone(guard.judge({"tool_name": "Bash", "tool_input": {"command": "git worktree remove pw"}, "cwd": str(self.repo)}))
        # 一覧が読めないときは、WORKTREES_ROOT の下に印があれば止める。
        herdr_wt = self.root / "repo" / "pending"
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-qb", "herdr-p", herdr_wt], check=True)
        herdr_marker = herdr_wt.resolve() / self.marker.name
        herdr_marker.touch()
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": "git worktree remove pw"}, "cwd": str(self.outside)})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
        self.assertIn(str(herdr_marker), result[1])
        herdr_marker.unlink()
        self.assertIsNone(guard.judge({"tool_name": "Bash", "tool_input": {"command": "git worktree remove pw"}, "cwd": str(self.outside)}))

    def test_worktree_remove_by_name_ignorecase(self):
        import subprocess
        marker = self.linked_marker(Path(self.outside) / "else" / "pw")
        data = {"tool_name": "Bash", "tool_input": {"command": "git worktree remove PW"}, "cwd": str(self.repo)}
        subprocess.run(["git", "-C", self.repo, "config", "core.ignorecase", "true"], check=True)
        result = guard.judge(data)
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "worktree-remove"))
        self.assertIn(str(marker), result[1])
        subprocess.run(["git", "-C", self.repo, "config", "core.ignorecase", "false"], check=True)
        self.assertIsNone(guard.judge(data))

    def test_global_ignore(self):
        import subprocess
        root = Path(__file__).resolve().parents[2]
        for path in ("REVIEW-PENDING.md", ".claude/settings.local.json"):
            result = subprocess.run(["git", "-C", self.repo, "-c", f"core.excludesFile={root / 'git/ignore'}",
                                     "check-ignore", "-q", path])
            self.assertEqual(result.returncode, 0, path)

    def test_pending(self):
        for cmd in ("gh pr create", "gh pr ready 12", "gh pr merge 12"):
            result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.repo)})
            self.assertEqual(result[0], "deny", cmd)
            self.assertIn("REVIEW-PENDING.md", result[1])

    def test_cd(self):
        self.assertIsNotNone(guard.check_review_pending("cd repo/sub && gh pr create", self.outside))
        self.assertIsNone(guard.check_review_pending("cd .. && gh pr create", str(self.repo)))

    def test_cd_to_clean_repo(self):
        import subprocess
        clean = Path(self.outside) / "clean"
        subprocess.run(["git", "init", "-q", clean], check=True)
        for action in ("create", "new", "ready 31", "merge 31"):
            cmd = f"cd {clean} && gh pr {action}"
            self.assertIsNone(guard.check_review_pending(cmd, str(self.repo)), cmd)

    def test_cd_with_target_checks_hook_cwd(self):
        import subprocess
        other = Path(self.outside) / "other"
        subprocess.run(["git", "init", "-q", other], check=True)
        subprocess.run(["git", "-C", other, "remote", "add", "origin", "git@github.com:Other/Repo.git"], check=True)
        # remote がない（宛先と違うと言い切れない）ときも、フックの cwd の印で止める。
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": f"cd {other} && gh pr merge 5 -R Me/Repo", "description": "x"},
                              "cwd": str(self.repo)})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
        self.assertIn(str(self.marker.resolve()), result[1])
        self.remote()
        for cmd in (f"cd {other} && gh pr merge 5 -R Me/Repo",
                    f"cd {other} && gh pr ready https://github.com/Me/Repo/pull/5",
                    f"cd {other} && gh pr create -R Me/Repo --head feat",
                    "cd / && gh pr merge 5 -R Me/Repo",
                    f"cd {other} && GH_REPO=Me/Repo gh pr merge 5",
                    f"export GH_REPO=Me/Repo; cd {other} && gh pr ready 5",
                    f"cd {other} && gh api -X PUT repos/Me/Repo/pulls/5/merge",
                    f"cd {other} && gh api -X POST repos/Me/Repo/pulls",
                    f"cd {other} && gh api graphql -f query='mutation {{ mergePullRequest }}'"):
            with self.subTest(cmd=cmd):
                result = guard.judge({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": str(self.repo)})
                self.assertIsNotNone(result)
                self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
                self.assertIn(str(self.marker.resolve()), result[1])
        for cmd in (f"cd {other} && gh pr merge 5 -R Other/Repo",
                    f"cd {other} && gh pr ready https://github.com/Other/Repo/pull/5",
                    f"cd {other} && gh pr create -R Other/Repo",
                    f"cd {other} && gh api -X PUT repos/Other/Repo/pulls/5/merge",
                    f"cd {other} && gh pr merge 5",
                    f"cd {other} && gh pr create",
                    f"cd {other} && gh api -X POST repos/{{owner}}/{{repo}}/pulls",
                    f"GH_REPO=Me/Repo; cd {other} && gh pr merge 5"):
            self.assertIsNone(guard.check_review_pending(cmd, str(self.repo)), cmd)
        # 印が Herdr 外の linked worktree にある場合も、フックの cwd（メイン）から見つけて止める。
        linked = self.linked_marker()
        result = guard.judge({"tool_name": "Bash", "tool_input": {"command": f"cd {other} && gh pr merge 5 -R Me/Repo", "description": "x"},
                              "cwd": str(self.repo)})
        self.assertIsNotNone(result)
        self.assertEqual((result[0], result[2]), ("deny", "review-pending"))
        self.assertIn(str(linked), result[1])

    def test_clear(self):
        self.marker.unlink()
        self.assertIsNone(guard.check_review_pending("gh pr create", str(self.repo)))

    def test_outside(self):
        (Path(self.outside) / "REVIEW-PENDING.md").touch()
        self.assertIsNone(guard.check_review_pending("gh pr merge 12", self.outside))

    def test_unrelated(self):
        for cmd in ("gh pr view", "gh pr list", "gh pr comment 12"):
            self.assertIsNone(guard.check_review_pending(cmd, str(self.repo)), cmd)


class RuleTable(unittest.TestCase):
    """mistakes.md の「強制」の行に書いた関数が、本当にあるか（pstack の /correct の rule table。2026-12-11）。"""
    MISTAKES = Path.home() / ".claude/rules/mistakes.md"
    FILES = {"guard.py": Path(__file__).resolve().parent / "guard.py",
             "verify.py": Path(__file__).resolve().parent / "verify.py",
             "worklog.py": Path.home() / "Documents/task-management-data/scripts/worklog.py"}

    def test_enforcers_exist(self):
        import re
        if not self.MISTAKES.exists():
            self.skipTest("mistakes.md がない")
        lines = [l for l in self.MISTAKES.read_text().splitlines() if l.startswith("- **強制**")]
        self.assertTrue(lines)
        lines = [l for l in lines if not l.startswith("- **強制**：なし")]  # 「なし」の行は、候補を書いてよい
        self.assertTrue(lines)
        for line in lines:
            current = None
            for name in re.findall(r"`([^`]+)`", line):
                if name.endswith(".py"):
                    self.assertIn(name, self.FILES, line)
                    current = self.FILES[name]
                elif current and current.exists():
                    self.assertTrue(re.search(rf"(?m)^def {re.escape(name)}\(", current.read_text()), f"{current.name} に {name} がない：{line}")


class Summary(unittest.TestCase):
    def test_summarize(self):
        s = guard.summarize(Rm.SCREEN)
        self.assertIn("git init 1 つ", s)
        self.assertIn("brew info 1 つ", s)
        self.assertIn("rm（消す） 1 つ", s)

    def test_fragments(self):
        s = guard.summarize("sed -n '1,+2p' f; for x in a; do echo $x; done")
        self.assertEqual(s, "sed（置き換える・読む） 1 つ、echo（出す） 1 つ")
        self.assertEqual(guard.summarize("echo 'a"), "読み取れない")


class Explain(unittest.TestCase):
    """settings の ask に当たる操作の、確認の画面の説明（2026-12-04。R の番号は PR #12 のレビューの指摘）"""

    def setUp(self):
        import subprocess, tempfile
        self.tmp = tempfile.mkdtemp()
        sh = lambda *a, cwd=self.tmp: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)
        sh("git", "init", "-q", "--bare", "-b", "main", "origin.git")
        sh("git", "clone", "-q", "origin.git", "repo")
        self.repo = self.tmp + "/repo"
        r = self.r = lambda *a: sh(*a, cwd=self.repo)
        r("git", "commit", "-q", "--allow-empty", "-m", "init")
        r("git", "push", "-q", "-u", "origin", "main")
        r("git", "remote", "set-head", "origin", "main")
        r("git", "commit", "-q", "--allow-empty", "-m", "一つ目\n\nCo-Authored-By: Claude <x@example.com>")
        r("git", "commit", "-q", "--allow-empty", "-m", "二つ目")

    def push(self, cmd, cwd=None):
        return guard.explain_push(cmd, cwd or self.repo)

    def test_push_lists_commits(self):
        s = self.push("git push")
        self.assertIn("repo の main を push する（origin/main へ）", s)
        self.assertIn("コミット 2 件、うち Co-Authored-By 付き 1 件", s)
        self.assertIn("一つ目", s)

    def test_push_head(self):
        # R1：HEAD は今のブランチ。origin/HEAD（既定のブランチ）と取り違えない
        self.r("git", "switch", "-q", "-c", "feat")
        self.r("git", "commit", "-q", "--allow-empty", "-m", "feat1")
        s = self.push("git push -u origin HEAD")
        self.assertIn("feat を push する（origin/feat へ。新しいブランチ）", s)
        self.r("git", "push", "-q", "-u", "origin", "feat")
        self.r("git", "commit", "-q", "--allow-empty", "-m", "feat2")
        s = self.push("git push origin HEAD")
        self.assertIn("origin/feat へ）。コミット 1 件", s)

    def test_push_to_branch_named_head(self):
        # PR #21 の review-fix の追加 2：送り先の HEAD は、HEAD という名前のブランチを作る。今のブランチ（main）と書かない
        for cmd in ("git push origin main:HEAD", "git push origin main:refs/heads/HEAD", "git push origin HEAD:HEAD"):
            s = self.push(cmd)
            self.assertIn("HEAD という名前のブランチ", s, cmd)
            self.assertNotIn("origin/main へ", s, cmd)
        self.assertIn("origin/main へ", self.push("git push origin HEAD:main"))  # 送り元の HEAD は今のブランチ

    def test_push_delete_and_force_refspec(self):
        # R2：:feat は削除、+feat は強制
        self.assertIn("ブランチ feat を消す", self.push("git push origin :feat"))
        self.assertIn("ブランチ feat を消す", self.push("git push origin --delete feat"))
        s = self.push("git push origin +main")
        self.assertIn("origin/main へ", s)
        self.assertIn("強制 push", s)
        self.assertIn("強制 push", self.push("git push --force -u origin main"))

    def test_push_named_branch(self):
        # R3：名指しした別のブランチのコミットを並べる
        self.r("git", "branch", "other", "main~1")
        self.r("git", "switch", "-q", "-c", "feat")
        self.r("git", "commit", "-q", "--allow-empty", "-m", "feat だけ")
        s = self.push("git push origin other")
        self.assertIn("repo の other を push する（origin/other へ。新しいブランチ）。コミット 1 件", s)
        self.assertIn("一つ目", s)
        self.assertNotIn("feat だけ", s)

    def test_push_cd_quoted_and_var(self):
        # R4：cd の引用符・変数を読む。読めなければ件数を出さない
        self.assertIn("コミット 2 件", self.push(f'cd "{self.repo}" && git push', "/"))
        self.assertIn("読み取れない", self.push("cd $NO_SUCH_VAR_X && git push", "/"))

    def test_push_redirect(self):
        # 2026-12-04 に過去のコマンドで崩れた形：リダイレクトを push の引数として読まない
        self.assertIn("repo の main を push する（origin/main へ）", self.push("git push 2>&1 | tail -1"))
        self.assertIn("repo の main を push する（origin/main へ）", self.push("git push origin main > /tmp/out.txt"))

    def test_push_force_forms(self):
        # R3：折り返した行の強制 push と送り先、まとめた短いフラグ
        s = self.push("git push --force \\\n origin main:prod")
        self.assertIn("origin/prod へ", s)
        self.assertIn("強制 push", s)
        self.assertIn("強制 push", self.push("git push -uf origin main"))
        self.assertNotIn("強制 push", self.push("git push -o f origin main"))

    def test_push_counts(self):
        # 同じコマンドで先に commit するなら、その分が数に入っていないと書く。読めないブランチの数を 0 件と言わない
        self.assertIn("先に打つ git commit の分は入っていない", self.push("git commit --allow-empty -m x && git push"))
        self.assertIn("コミットの数は読み取れない", self.push("git push origin nothing"))
        self.assertIn("どのブランチか読み取れない", self.push("git push origin $NO_SUCH_VAR_X"))
        self.assertIn("main を push する（origin/main へ）", self.push('git push origin "$(git branch --show-current)"'))
        self.assertIn("何回も動く", self.push("for i in 1 2; do git push; done"))

    def test_push_no_upstream(self):
        # R5：upstream がないときの文
        self.r("git", "switch", "-q", "-c", "fresh")
        s = self.push("git push")
        self.assertIn("送り先が決まっていない", s)
        self.assertNotIn("新しいブランチ（新しいブランチ）", s)

    def test_push_local_upstream(self):
        # upstream が手元のブランチのときに、落ちずに説明する
        self.r("git", "switch", "-q", "-c", "loc", "--track", "main")
        self.assertIn("loc を、手元の main へ push する", self.push("git push"))
        self.r("git", "remote", "rename", "origin", "my/hub")
        self.r("git", "switch", "-q", "main")
        self.assertIn("my/hub/main へ）。コミット 2 件", self.push("git push"))

    def test_push_upstream_name_differs(self):
        # git worktree add -b feat origin/main で切ったブランチの git push は、main へは送らず失敗する
        self.r("git", "switch", "-q", "-c", "feat", "--track", "origin/main")
        s = self.push("git push")
        self.assertIn("失敗して何も送らない", s)
        self.assertIn("origin/feat へ。新しいブランチ", self.push("git push origin HEAD"))
        self.r("git", "config", "push.default", "upstream")
        self.assertIn("feat を push する（origin/main へ）", self.push("git push"))
        self.r("git", "config", "push.default", "current")
        self.assertIn("origin/feat へ。新しいブランチ", self.push("git push"))

    def test_push_tags(self):
        # R9：タグの push はタグと出す
        self.assertIn("タグを全部", self.push("git push --tags"))
        self.r("git", "tag", "v1.0")
        self.assertIn("タグ v1.0", self.push("git push origin v1.0"))

    def test_gh_heredoc_and_quotes(self):
        # R6：heredoc の本文は読み取らず、題は引用符の中を 1 つとして読む。& で切らない
        s = guard.explain_gh('gh pr create --title "guard の説明を足す" --base main --body "$(cat <<\'EOF\'\n本文\nEOF\n)"')
        self.assertIn("PR を作る：「guard の説明を足す」（main へ）。本文は heredoc（読み取らない）", s)
        self.assertIn("本文：「A & B」", guard.explain_gh('gh issue comment 3 --body "A & B"'))

    def test_gh_options(self):
        # R7：承認・修正の依頼、--fill、--body-file、merge の --delete-branch・--admin
        self.assertIn("承認する", guard.explain_gh("gh pr review 12 --approve"))
        self.assertIn("修正を求める", guard.explain_gh("gh pr review 12 --request-changes -b 直して"))
        self.assertIn("題と本文はコミットから", guard.explain_gh("gh pr create --fill"))
        self.assertIn("本文はファイル x.md", guard.explain_gh("gh pr comment 12 --body-file x.md"))
        s = guard.explain_gh("gh pr merge 11 --merge --delete-branch --admin")
        self.assertIn("マージコミット・ブランチを消す・保護を無視する", s)
        self.assertIn("（題の指定なし）", guard.explain_gh("gh pr create --base main"))
        self.assertIn("gh pr merge 1 つ", guard.summarize("gh pr merge 11 --merge"))

    def test_gh_help(self):
        # --help・-h は使い方を出すだけで、PR を作らず、コメントもしない（2026-12-14）
        cmd = ("gh --version | head -1; echo \"--- pr create flags\"; gh pr create --help | grep -E '^\\s+-' ; "
               "echo \"--- pr edit flags\"; gh pr edit --help | grep -E '^\\s+-'; echo \"--- any attach/upload/image word\"; "
               "(gh pr create --help; gh pr edit --help; gh pr comment --help) | grep -ciE 'attach|upload|image|screenshot'")
        self.assertIsNone(guard.explain_gh(cmd))
        self.assertIsNone(guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": "/"}))
        for c in ("gh pr merge -h", "gh issue create --help", "gh pr review 3 --help", "gh pr close --help"):
            self.assertIsNone(guard.explain_gh(c), c)
        self.assertIn("PR 3 にコメントする", guard.explain_gh("gh pr comment 3 --body 'see --help'"))

    def test_more_forms(self):
        # 確認の画面の説明が足りない・ずれていた書き方
        self.r("git", "push", "-q", "origin", "main:feat2")
        self.assertIn("origin/feat2 へ）", self.push("git push origin HEAD:refs/heads/feat2"))
        self.assertIn("ブランチ feat2 を消す", self.push("git push origin :refs/heads/feat2"))
        self.assertIn("--prune", self.push("git push --prune origin main"))
        self.assertIn("送らない", self.push("git push -n"))
        gh = guard.explain_gh
        self.assertIn("PR 1 をマージする（squash・ブランチを消す）", gh("gh pr merge 1 -s -d"))
        self.assertIn("PR 1 をマージする（squash・ブランチを消す）", gh("gh pr merge -sd 1"))
        self.assertIn("PR feat をマージする（マージコミット）", gh("gh pr merge feat --merge"))
        self.assertIn("PR 3 を閉じる（ブランチを消す）", gh("gh pr close 3 -d"))
        self.assertIn("issue を作る：「x」。本文：「y」", gh("gh issue create -t x -m 3 -b y"))
        self.assertIn("issue 5 にコメントする", gh("gh issue comment -b 3 5"))
        self.assertIn("本文は標準入力", gh("gh pr comment 3 --body-file - <<'EOF'\nx\nEOF"))

    def test_gh_api(self):
        # gh api での PR・issue への書き込み（2026-12-04、PR #14 のレビューの指摘）。形は過去に打ったものから
        import json
        gh = lambda c: guard.explain_gh(c, self.tmp)  # noqa: E731
        s = gh("gh api repos/a/b/pulls/39/comments/467/replies -f body='直しました。'")
        self.assertIn("PR 39（a/b） に返信する", s)
        self.assertIn("本文：「直しました。」", s)
        Path(self.tmp, "r.json").write_text(json.dumps({"event": "APPROVE", "body": "よいです", "comments": [{}, {}]}))
        s = gh("gh api -X POST repos/a/b/pulls/73/reviews --input r.json --jq .id")
        self.assertIn("PR 73（a/b） にレビューを投稿する", s)
        self.assertIn("承認。行へのコメント 2 件。本文：「よいです」", s)
        self.assertIn("まだ読めない", gh("gh api -X POST repos/a/b/pulls/73/reviews --input none.json"))
        self.assertIn("標準入力", gh("gh api repos/a/b/pulls/73/reviews --input - <<'EOF'\n{}\nEOF"))
        self.assertIn("issue 52（a/b） にコメントする", gh("gh api --method=POST /repos/a/b/issues/52/comments -f body=x"))
        self.assertIn("PR（a/b） のコメントを書き換える", gh("gh api -XPATCH repos/a/b/pulls/comments/46 -f body=x"))
        self.assertIn("のコメントを消す", gh("gh api -X DELETE repos/a/b/pulls/comments/46"))
        self.assertIn("PR 5（a/b） をマージする", gh("gh api -X PUT repos/a/b/pulls/5/merge"))
        self.assertIn("PR $n（a/b） に返信する", gh("for n in 1 2; do gh api repos/a/b/pulls/$n/comments/3/replies -F body=@x.md; done"))
        self.assertIn("何回も動く", gh("for n in 1 2; do gh api repos/a/b/pulls/$n/comments/3/replies -F body=@x.md; done"))
        self.assertIn("返信する", gh('reply() { gh api "repos/a/b/pulls/9/comments/$1/replies" -f body="$2"; }; reply 46 直した'))
        self.assertIn("書き込む", gh("gh api graphql -f query='mutation { x }'"))
        self.assertIn("書き込みかもしれない", gh("gh api graphql -F query=@q.graphql"))
        self.assertIn("宛先を読み取れない", gh("gh api -X POST $URL -f body=x"))

    def test_gh_api_substituted_var(self):
        # 引用符のない $R に $( ) の結果が入っていても、宛先を途中で切らない
        gh = lambda c: guard.explain_gh(c, "/")  # noqa: E731
        r = "R=$(gh repo view --json nameWithOwner -q .nameWithOwner)"
        self.assertIn("issue 3", gh(f"{r}; gh api repos/$R/issues/3/comments -f body=x"))
        self.assertIn("マージする", gh(f"{r}\ngh api -X PUT repos/$R/pulls/3/merge"))
        self.assertIn("返信する", gh("N=$(gh pr view --json number -q .number); gh api repos/a/b/pulls/$N/comments/5/replies -f body=x"))
        self.assertIsNone(gh("N=$(echo 1:7 | cut -d: -f 2); gh api repos/a/b/pulls/$N/comments"))

    def test_gh_api_joined_flags(self):
        gh = lambda c: guard.explain_gh(c, "/")  # noqa: E731
        self.assertIn("本文：「x」", gh("gh api -if body=x repos/a/b/issues/3/comments"))
        self.assertIn("のコメントを消す", gh("gh api -iX DELETE repos/a/b/issues/comments/3"))
        self.assertIsNone(gh("gh api -i repos/a/b/issues/3/comments"))
        self.assertIsNone(gh("gh api -iq .id repos/a/b/issues/3/comments"))

    def test_gh_api_unclear_endpoint(self):
        gh = lambda c: guard.explain_gh(c, "/")  # noqa: E731
        for c in ("for p in issues/3 pulls/4; do gh api repos/a/b/$p/comments -f body=x; done", 'gh api "repos/a/b/$kind/3/comments" -f body=x',
                  "echo x | xargs -I{} gh api -X DELETE {}", "echo x | xargs gh api -X DELETE", "gh api -X POST repos/$R/$kind/3/comments"):
            self.assertIn("宛先を読み取れない", gh(c) or "", c)
        for c in ("gh api -X PUT repos/a/b/branches/main/protection --input x", "gh api -X PUT repos/a/b/collaborators/$u -f permission=push",
                  "gh api -X PATCH repos/$R -f x=y", "gh api -X PUT repos/$O/$N/branches/main/protection", "gh api -X POST user/repos -f name=x"):
            self.assertIsNone(gh(c), c)

    def test_gh_api_file_rewritten(self):
        # 同じコマンドで書き直すファイルの、古い中身を出さない
        import json
        Path(self.tmp, "r.json").write_text(json.dumps({"event": "COMMENT", "body": "古い本文"}))
        for c in ("echo '{}' > r.json && gh api repos/a/b/pulls/3/reviews --input r.json", "cat > r.json <<'EOF'\n{}\nEOF\ngh api repos/a/b/pulls/3/reviews --input r.json",
                  "F=r.json; echo x > $F; gh api repos/a/b/pulls/3/reviews --input $F", "python3 -c 'open(\"r.json\",\"w\")'; gh api repos/a/b/pulls/3/reviews --input r.json"):
            s = guard.explain_gh(c, self.tmp)
            self.assertNotIn("古い本文", s, c)
            self.assertIn("読んでいない", s, c)
        self.assertIn("古い本文", guard.explain_gh(f'S={self.tmp}; gh api repos/a/b/pulls/3/reviews --input "$S/r.json"', "/"))

    def test_gh_api_number_substituted(self):
        gh = lambda c: guard.explain_gh(c, "/")  # noqa: E731
        self.assertIn("マージする", gh("gh api -X PUT repos/a/b/pulls/$(gh pr view --json number -q .number)/merge"))
        self.assertIn("マージする", gh('N=$(gh pr view --json number -q .number); gh api -X PUT "repos/a/b/pulls/$N/merge"'))
        self.assertIn("マージする", gh("gh api -X PUT repos/a/b/pulls/${a[0]}/merge"))
        self.assertNotIn("作る", gh("gh api repos/a/b/issues/$(cat n)/labels -f 'labels[]=bug'"))

    def test_gh_api_acts(self):
        # ラベルを外すだけの操作を「issue を消す」と言わない。知らない宛先は、そのまま出す
        for c, w in (("-X DELETE repos/a/b/issues/3/labels/bug", "issue 3（a/b） のラベルを外す"), ("-X DELETE repos/a/b/pulls/3/requested_reviewers", "のレビューの依頼を取り消す"),
                     ("-X DELETE repos/a/b/issues/comments/5/reactions/9", "のリアクションを外す"), ("-X POST repos/a/b/pulls/3/requested_reviewers", "のレビューを頼む"),
                     ("-X PUT repos/a/b/pulls/3/update-branch", "に base を取り込む"), ("-X PUT repos/a/b/issues/3/lock", "をロックする"),
                     ("-X PUT repos/a/b/pulls/3/reviews/5/dismissals", "のレビューを取り消す"), ("-X POST repos/a/b/pulls/3/reviews/5/events", "のレビューを確定して送る"),
                     ("-X POST repos/a/b/issues/3/sub_issues", "の sub_issues に POST を送る"), ("-X POST repos/a/b/issues", "issue（a/b） を作る"),
                     ("-X PATCH repos/a/b/pulls/3", "PR 3（a/b） を書き換える")):
            self.assertIn(w, guard.explain_gh("gh api " + c, "/"), c)

    def test_gh_api_mention(self):
        # @ で始まる値をファイルとして読むのは -F だけ
        gh = lambda c: guard.explain_gh(c, "/")  # noqa: E731
        self.assertIn("本文：「@alice ありがとう」", gh("gh api repos/a/b/issues/3/comments -f body='@alice ありがとう'"))
        self.assertIn("本文はファイル x.md", gh("gh api repos/a/b/issues/3/comments -F body=@x.md"))
        self.assertIn("本文は標準入力", gh("gh api repos/a/b/issues/3/comments --field body=@- < x.md"))

    def test_gh_api_loose(self):
        # 読み取れない・中身の分からないコマンドの中の gh api
        ask = lambda c: guard.decide({"tool_name": "Bash", "tool_input": {"command": c, "description": "x"}, "cwd": "/"})  # noqa: E731
        for c in ("gh api -XPOST repos/a/b/pulls/3/reviews 'a", "echo 'gh api -XDELETE repos/a/b/pulls/comments/3' | bash",
                  "echo 'gh api \\\n repos/a/b/issues/3/comments \\\n -fbody=x' | bash", "echo 'gh api graphql -f query=\"mutation{x}\"' | bash"):
            self.assertEqual((ask(c) or ("-",))[0], "ask", c)
        for c in ("cat f | bash; gh api repos/a/b/pulls/3/comments | grep -F x", "cat f | bash; gh api repos/a/b/pulls/3 && rm -f /tmp/x"):
            self.assertIsNone(ask(c), c)

    def test_gh_api_graphql_fields(self):
        s = guard.explain_gh("gh api graphql -f query='mutation($t:ID!,$body:String!){ add(id:$t) }' -f t=PRRT_1 -f body='大事な本文'", "/")
        self.assertIn("t: PRRT_1", s)
        self.assertIn("body: 大事な本文", s)

    def test_gh_api_state(self):
        self.assertIn("。閉じる", guard.explain_gh("gh api -X PATCH repos/a/b/issues/3 -f state=closed", "/"))
        self.assertIn("。開き直す", guard.explain_gh("gh api -X PATCH repos/a/b/issues/3 -f state=open", "/"))
        self.assertIn("方法は squash", guard.explain_gh("gh api -X PUT repos/a/b/pulls/3/merge -f merge_method=squash", "/"))

    def test_gh_api_title_and_body(self):
        self.assertIn("。題：「T」。本文：「B」", guard.explain_gh("gh api repos/a/b/issues -f title=T -f body=B", "/"))

    def test_gh_api_file_shapes(self):
        # 読めたファイルを「まだ読めない」と言わない
        for name, text in (("arr.json", '["bug"]'), ("empty.json", "{}"), ("bad.json", "{")):
            Path(self.tmp, name).write_text(text)
        gh = lambda f: guard.explain_gh(f"gh api repos/a/b/issues/3/labels --input {f}", self.tmp)  # noqa: E731
        self.assertIn('中身：["bug"]', gh("arr.json"))
        self.assertIn("中身：{}", gh("empty.json"))
        self.assertIn("まだ読めない", gh("bad.json"))

    def test_gh_api_graphql_url(self):
        self.assertIn("書き込む", guard.explain_gh("gh api https://api.github.com/graphql -f query='mutation{x}'", "/"))
        self.assertIsNone(guard.explain_gh("gh api https://api.github.com/graphql -f query='query{x}'", "/"))

    def test_gh_api_read_ok(self):
        for c in ("gh api repos/a/b/pulls/3/comments", "gh api --paginate repos/a/b/pulls/3/reviews --jq '.[].body'", "gh api -X GET search/issues -f q=x",
                  "gh api graphql -f query='query { viewer { login } }'", "gh api user", "gh api $URL", "gh api repos/a/b/contents/issues.md",
                  "echo 'gh api -X POST repos/a/b/pulls/3/reviews'"):
            self.assertIsNone(guard.decide({"tool_name": "Bash", "tool_input": {"command": c}, "cwd": "/"}), c)
        self.assertTrue(guard.looks_outward("gh api -X POST repos/a/b/pulls/3/reviews 'a"))
        self.assertFalse(guard.looks_outward("gh api repos/a/b/pulls/3/reviews 'a"))

    def test_mcp(self):
        # R8：引数名をツールごとに当てにせず、渡されたものを全部出す（宛先などを先に）
        r = guard.decide({"tool_name": "mcp__slack-tmllab__slack_send_message",
                          "tool_input": {"message": "明日の資料です", "channel_id": "C1", "reply_broadcast": True}})
        self.assertEqual(r[0], "ask")
        self.assertLess(r[1].index("channel_id: C1"), r[1].index("message: 明日の資料です"))
        self.assertIn("reply_broadcast: true", r[1])
        r = guard.decide({"tool_name": "mcp__claude_ai_Gmail__reply",
                          "tool_input": {"messageId": "m1", "replyAll": True, "body": "了解です"}})
        self.assertIn("replyAll: true", r[1])
        r = guard.decide({"tool_name": "mcp__claude_ai_Google_Calendar__create_event",
                          "tool_input": {"summary": "ゼミ", "startTime": "2026-12-05T10:00", "attendees": ["a@example.com"]}})
        self.assertIn("startTime: 2026-12-05T10:00", r[1])
        self.assertIsNone(guard.decide({"tool_name": "mcp__slack-tmllab__slack_read_channel", "tool_input": {}}))


class Reading(unittest.TestCase):
    """シェルのコマンドの読み取り（2026-12-04。R の番号は PR #14 のレビューの指摘）"""

    def ask(self, cmd, cwd="/"):
        r = guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": cwd})
        return r[1] if r and r[0] == "ask" else None

    PUSH = [
        # R1：for・if の中、前置き、引用符の付いた値やパス
        "for i in 1 2; do git push -q; done", "if true; then git push; fi", "if a; then b; else git push; fi",
        "{ git push; }", "! git push", "while ! git push; do sleep 1; done", "(cd x && git push)", "case $x in a) git push;; esac",
        "f() { git push; }; f", "timeout 60 git push", "timeout -k 5 60 git push", "time git push", "nohup git push &", "command git push",
        "nice -n 10 git push", "env A=1 git push", "sudo -u me git push", "echo a | xargs -n 1 git push origin",
        "GIT_SSH_COMMAND='ssh -i k' git push", 'A="a b" git push', 'git -C "/path/a b" push', "git -C . --no-pager push",
        # R2：heredoc でないもの、閉じていない heredoc
        'cat <<< "hello"\ngit push', 'grep a <<<"hello"\ngit push', "echo $((1<<N))\ngit push", 'echo "a <<EOF" ; ls\ngit push',
        "cat <<EOF\nabc\ngit push", "# see <<EOF\ngit push", "cat <<'E-1'\nabc\nE-1\ngit push", "cat <<EOF | tee x\na\nEOF\ngit push",
        "python3 - <<'EOF' && git push\nx\nEOF",
        # R3：行の折り返し
        "git \\\n push", "git status && \\\n  git push", "a &&\n git push",
        # R8：git・gh 自体のオプション、フルパス、文字列で渡したコマンド
        "git -c a.b=c push", "/usr/bin/git push", "bash -c 'git push'", 'bash -lc "cd x && git push"', "eval 'git push'",
        "bash <<'EOF'\ngit push\nEOF", 'echo "$(git push)"', "x=`git push`", "cat <<EOF\n$(git push)\nEOF", 'G="git -C /r"; $G push',
        "diff <(git push) x",
    ]
    GH = [
        "for n in 5 6; do gh issue comment $n -b x; done", "timeout 60 gh pr merge 1", "gh -R a/b pr merge 1", "gh pr -R a/b merge 1",
        "gh issue --repo a/b comment 1 -b x", "gh pr new --fill", 'GH_TOKEN="a b" gh pr create', "gh pr create --title a \\\n --body b",
        'gh pr comment 3 --body "a\nb"',
    ]
    NOT = [
        # R9 と、確認の画面で見つかった形：引用符の中の文字はコマンドではない
        "git commit -m 'x; git push を直す'", "git commit -m 'a\ngit push の確認'", "grep -n 'a|git push' f", 'rg "(git push)" .',
        "python3 x.py | grep -E \"^'(git push|grep|git commit)\"", "echo git push", "git stash push -m x", "# git push",
        "cat > x.md <<'MD'\ngit push\ngh pr merge 1\nMD", "python3 - <<'PY'\nrun(['x'])\n# (git push)\nPY", "command -v git push",
        "gh pr view 1 --json comments", "gh pr list --search 'merge'", "[[ $x =~ ^(git push)$ ]]", "a=(git push)",
    ]

    def test_push_found(self):
        for c in self.PUSH:
            self.assertIn("push する", self.ask(c) or "", c)

    def test_gh_found(self):
        for c in self.GH:
            self.assertRegex(self.ask(c) or "", "作る|マージする|コメントする", c)

    def test_not_commands(self):
        for c in self.NOT:  # / から丸ごと探すと秘密の場所を読むことになり聞くので（R16）、作業フォルダは / の外にする
            self.assertIsNone(self.ask(c, cwd="/Users/me/proj"), c)

    def test_unreadable_asks(self):
        self.assertIn("読み取れない", self.ask("git push 'a"))
        self.assertIsNone(self.ask("echo 'a"))
        for c, w in (("rm -r /Users/x/y\necho 'a", "rm"), ("git switch -q -c a\necho 'a", "ブランチを切る"),
                     ("brew install node\necho 'a", "brew install"), ("gws drive files\necho 'a", "gws"), ("hc ls\necho 'a", "hc")):
            self.assertIn(w + ("が" if w != "ブランチを切る" else ""), self.ask(c) or "", c)

    def test_functions_and_arrays(self):
        # 関数は、呼んだときに引数を当てはめて読む。配列の中身も読む
        for c in ('g() { git -C /repo "$@"; }; g push origin main', 'run() { echo "+ $*"; "$@"; }; run git push', "function f { git push; }; f",
                  "function f() { git push; }\nf", "f() { git push; }", 'p() { shift; git "$@"; }; p x push', 'p() { git $1; }; p push',
                  'c=(git push origin main); "${c[@]}"', 'c=(git); c+=(push); "${c[@]}"', "x=${x:-$(git push)}", "echo $(( $(git push | wc -l) + 1 ))",
                  "r() { r; git push; }; r"):
            self.assertIn("push する", self.ask(c) or "", c)
        s = self.ask('g() { gh "$@" -R a/b; }; g pr merge 1')
        self.assertIn("PR 1（a/b） をマージする", s)
        self.assertEqual(self.ask("f() { git push; }; f").count("push する"), 1)
        self.assertIn("「a b」", self.ask('a=(--title "a b" --base main); gh pr create "${a[@]}"'))
        self.assertIsNone(self.ask('g() { git -C /repo "$@"; }; g status; echo push'))

    def test_shell_strings(self):
        # bash に文字列や標準入力で渡すもの、find などの前置き
        for c in ("bash -euo pipefail -c 'git push'", "bash <<< 'git push'", "bash -s x <<'EOF'\ngit push\nEOF", "trap 'git push' EXIT",
                  "env -S 'git push'", "coproc N { git push; }", "mise exec -- git push", "mise x node@24 -- git push", "uv run git push",
                  "uv run --with x git push", "script -q /dev/null git push", "arch -arm64 git push", "bash -c 'git $1' _ push"):
            self.assertIn("push する", self.ask(c) or "", c)
        for c in ("cat <<'EOF' | bash\ngit push\nEOF", "echo 'git push' | bash", "source <(echo 'git push')", "bash -c \"$(cat <<'EOF'\ngit push\nEOF\n)\"",
                  "eval \"$(cat <<'EOF'\ngit push\nEOF\n)\"", "for s in pull push; do git $s; done", "$X push git", "for v in view merge; do gh pr $v 1; done"):
            self.assertIn("読み取れないコマンド", self.ask(c) or "", c)
        for c in ("curl -s x | bash", "for s in pull fetch; do git $s; done", "echo 'a' | bash; git stash push", "$EDITOR x"):
            self.assertIsNone(self.ask(c), c)

    def test_case(self):
        # case は、$( ) の中でも、(a) の形でも、a|b でも読む
        self.assertIn("消すもの：/Users/x/y", self.ask("x=$(case a in a) echo 1;; esac); rm -r /Users/x/y"))
        for c in ("case $x in (a) git push;; esac", "case $x in\n a|b) echo 1;;\n (c) git push;;\nesac", "case $x in a) echo 1;; esac; git push",
                  'x="$(for i in a; do case $i in a) git push;; esac; done)"', "case $x in a) (git push);; esac", "case a in a) case b in b) :;; esac; git push;; esac"):
            self.assertIn("push する", self.ask(c) or "", c)
        self.assertIsNone(self.ask("case $x in push) echo git;; git) echo push;; esac"))

    def test_other_rules_use_it(self):
        self.assertIn("消すもの：/Users/me/x", self.ask("if true; then rm -rf /Users/me/x; fi"))
        self.assertIn("消すもの：/Users/me/a b", self.ask('rm "/Users/me/a b"'))
        self.assertIsNone(self.ask("echo 'a; rm -rf /Users/me/x'"))
        self.assertIsNone(guard.check_branch("git commit -m 'x; git switch -c a'", "/r", main_checkout=lambda p: True))
        self.assertIsNotNone(guard.check_branch("if a; then git switch -c b; fi", "/r", main_checkout=lambda p: True))


class TempPush(unittest.TestCase):
    """送り先が一時の場所の中のリポジトリなら聞かない。打つ場所ではなく送り先で見る（2026-12-04）"""

    def setUp(self):
        import subprocess, tempfile
        self.tmp = tempfile.mkdtemp()
        self.sh = lambda *a, cwd=self.tmp: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)
        self.sh("git", "init", "-q", "--bare", "r.git")
        self.sh("git", "init", "-q", "-b", "main", "w")
        self.sh("git", "remote", "add", "origin", "../r.git", cwd=self.tmp + "/w")
        self.sh("git", "init", "-q", "-b", "main", "hub")
        self.sh("git", "remote", "add", "origin", "https://github.com/a/b.git", cwd=self.tmp + "/hub")

    def asks(self, cmd, cwd=None):
        r = guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": cwd or self.tmp})
        return bool(r and r[0] == "ask" and "push" in r[1])

    def test_existing(self):
        self.assertFalse(self.asks("git push -u origin main", self.tmp + "/w"))
        self.assertFalse(self.asks("git push", self.tmp + "/w"))
        self.assertFalse(self.asks(f"git -C {self.tmp}/w push origin main", "/"))
        self.assertFalse(self.asks(f"git push {self.tmp}/r.git main", self.tmp + "/w"))

    def test_made_in_same_command(self):
        # 確認の画面が出た、レビュー役のコマンドの形
        d = self.tmp + "/new"
        self.assertFalse(self.asks(
            f'D={d}; mkdir -p $D/t; cd $D/t\ngit init -q --bare r.git; git init -q -b main "w"; cd w; git config user.name t; '
            "git remote add origin ../r.git; git commit -q --allow-empty -m first; git push -q -u origin main", "/"))
        self.assertFalse(self.asks(f"mkdir -p {d} && cd {d} && git init -q --bare r.git && git clone -q r.git c && cd c && git push origin main", "/"))

    def test_github_from_temp(self):
        # 打つ場所が一時の場所でも、送り先が GitHub なら聞く
        self.assertTrue(self.asks("git push", self.tmp + "/hub"))
        self.assertTrue(self.asks("git push https://github.com/a/b.git main", self.tmp + "/w"))
        self.assertTrue(self.asks("git push git@github.com:a/b.git main", self.tmp + "/w"))
        self.assertTrue(self.asks(f"cd {self.tmp}; git clone https://github.com/a/b.git q; cd q; git push"))

    def test_destination_changed(self):
        # 同じコマンドの中で送り先を変えうるときは聞く
        w = self.tmp + "/w"
        self.assertTrue(self.asks("git remote set-url origin https://github.com/a/b.git; git push origin main", w))
        # サブフォルダで送り先を変えても、リポジトリ全体に効く
        import os
        os.makedirs(w + "/sub", exist_ok=True)
        self.assertTrue(self.asks("cd sub && git remote set-url origin https://github.com/a/b.git && cd .. && git push origin main", w))
        self.assertTrue(self.asks(f"git -C {w}/sub remote set-url origin https://github.com/a/b.git; git push origin main", w))
        self.assertTrue(self.asks("git config remote.origin.pushurl https://github.com/a/b.git; git push origin main", w))
        self.assertTrue(self.asks("git -c remote.origin.url=https://github.com/a/b.git push origin main", w))
        self.assertTrue(self.asks(f"GIT_DIR={self.tmp}/hub/.git git push origin main", w))

    def test_cd_may_fail(self):
        # cd が失敗・省略されると、元のフォルダ（GitHub につながるリポジトリ）から送ってしまう
        hub = self.tmp + "/hub"
        self.assertTrue(self.asks(f"cd {self.tmp}/nothing; git push", hub))
        self.assertTrue(self.asks(f"false && cd {self.tmp}/w; git push", hub))
        self.assertTrue(self.asks(f"if a; then cd {self.tmp}/w; fi; git push", hub))
        self.assertTrue(self.asks(f"rm -rf {self.tmp}/w; cd {self.tmp}/w; git push", hub))
        self.assertTrue(self.asks(f"(cd {self.tmp}/w); git push", hub))
        self.assertFalse(self.asks(f"cd {self.tmp}/w && git push", hub))
        # mkdir（-p なし）は、フォルダがもうあると失敗して cd が飛ばされる
        self.assertTrue(self.asks(f"mkdir {self.tmp}/t && cd {self.tmp}/t; git init -q; git remote add origin {self.tmp}/r.git; git push origin main", hub))
        self.assertFalse(self.asks(f"mkdir -p {self.tmp}/t && cd {self.tmp}/t; git init -q; git remote add origin {self.tmp}/r.git; git push origin main", hub))
        # パイプと & の cd は子シェルで動き、eval の cd は今のシェルで動く
        self.assertTrue(self.asks(f"cd {self.tmp}/w | cat; git push origin main", hub))
        self.assertTrue(self.asks(f"cd {self.tmp}/w & wait; git push origin main", hub))
        self.assertTrue(self.asks(f"cd {self.tmp}/w && true & wait; git push origin main", hub))
        self.assertTrue(self.asks(f"cd {self.tmp}/w; eval 'cd {hub}'; git push", hub))

    def test_pwd(self):
        # $PWD は、フックを起動した場所ではなく、cd したあとのフォルダ
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"PWD": self.tmp + "/w"}):
            self.assertTrue(self.asks(f'cd {self.tmp}/hub && git -C "$PWD" push origin main', "/"))
            r = guard.decide({"tool_name": "Bash", "cwd": "/", "tool_input": {"command": 'cd /Users/me/r && rm -r "$PWD/build"', "description": "x"}})
            self.assertEqual(r[0], "ask")
        self.assertFalse(self.asks(f'cd {self.tmp}/w && git -C "$PWD" push origin main', "/"))

    def test_conditional_assign(self):
        # if の中や && の後ろの代入は、飛ばされることがある
        hub, w = self.tmp + "/hub", self.tmp + "/w"
        self.assertTrue(self.asks(f"if true; then D={hub}; else D={w}; fi; cd $D && git push origin main", "/"))
        self.assertTrue(self.asks(f'D={hub}; [ -n "$X" ] && D={w}; git -C $D push', "/"))
        self.assertFalse(self.asks(f"D={w}; git -C $D push", "/"))
        self.assertEqual(guard.rm_targets("if a; then D=/Users/x/y; else D=/tmp/x; fi; rm -r $D", "/"), [("$D", "変数の中身が読めない")])

    def test_branch_in_temp(self):
        # 一時の場所の試しのリポジトリでは、worktree にせずブランチを切ってよい
        self.assertIsNone(guard.check_branch("git switch -c feat", self.tmp + "/w"))
        self.assertIsNone(guard.check_branch("git switch -c feat", "/r/.claude/worktrees/agent-a1/t", main_checkout=lambda p: True))


class TrustedPush(unittest.TestCase):
    """task-management-data への push は、確認なしで許可する（2026-12-07）"""
    URL = "https://github.com/QwerTayu/task-management-data.git"

    def setUp(self):
        import subprocess, tempfile, re
        self.tmp = tempfile.mkdtemp()
        sh = lambda *a, cwd=self.tmp: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)  # noqa: E731
        sh("git", "init", "-q", "-b", "main", "tmd")
        sh("git", "init", "-q", "-b", "main", "other")
        self.tmd = self.tmp + "/tmd"
        for d, u in ((self.tmd, self.URL), (self.tmp + "/other", "https://github.com/QwerTayu/dotfiles.git")):
            sh("git", "remote", "add", "origin", u, cwd=d)
            sh("git", "commit", "-q", "--allow-empty", "-m", "x", cwd=d)
        self.saved = guard.TRUSTED_PUSH
        guard.TRUSTED_PUSH = [(self.tmd, self.saved[0][1])]
        guard.parse.cache_clear()

    def tearDown(self):
        guard.TRUSTED_PUSH = self.saved
        guard.parse.cache_clear()

    def decide(self, cmd, cwd=None):
        r = guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": cwd or self.tmd})
        return r[0] if r else None

    def test_allowed(self):
        for c in ("git push", "git push origin main", "git push -q 2>&1 | tail -1", f"git -C {self.tmd} push", f"cd {self.tmd} && git pull -q --rebase --autostash && git push",
                  "git add logs && git commit -qm x && git push", "git commit -qam x && git push", "for i in 1 2 3; do git push -q && break; git pull -q --rebase; sleep 2; done",
                  "git commit -q -m \"$(cat <<'EOF'\n工数: x\nEOF\n)\" && git push", "git log --oneline origin/main..HEAD && git push 2>&1 | tail -1",
                  "git status -sb | head -1 && git push > /dev/null 2>&1"):
            self.assertEqual(self.decide(c), "allow", c)
        self.assertEqual(self.decide(f"git -C {self.tmd} push", "/"), "allow")

    def test_still_asked(self):
        o = self.tmp + "/other"
        for c, cwd in (("git push", o), ("git push --force", None), ("git push -f origin main", None), ("git push origin +main", None),
                       ("git push origin :main", None), ("git push --delete origin x", None), ("git push --tags", None),
                       ("git push https://github.com/QwerTayu/dotfiles.git main", None), (f"git -C {o} push; git -C {self.tmd} push", "/"),
                       ("git remote set-url origin https://github.com/a/b.git; git push", None), ("git -c remote.origin.url=x push", None),
                       (f"cd /tmp/no-such-x; git push", o), ("rm -rf /Users/x/y; git push", None)):
            self.assertEqual(self.decide(c, cwd), "ask", c)

    def test_not_allowed_with_others(self):
        # ほかのコマンドが入っていれば、許可はせず、ふつうの判断（auto モード）に任せる
        # PR #17 のレビューで、許可されてしまった形（R1〜R4・R6・R7）
        for c in ("echo hacked > ~/.bashrc; git push", "printf 'x' >> /Users/icoca/.zshrc && git push", "sed -i '' 's/a/b/' /Users/icoca/.bashrc && git push",
                  "sed -n 'w /Users/icoca/pwned' /etc/hosts; git push", "sort -o /Users/icoca/.bashrc /etc/hosts; git push", "uniq /etc/hosts /Users/icoca/.bashrc; git push",
                  "echo -f | xargs git push", "echo --delete main | xargs git push origin", "GIT_EXTERNAL_DIFF='touch /tmp/p' git diff HEAD~0; git push",
                  "git -c core.fsmonitor='touch /tmp/p' status && git push", "git -c diff.external='rm -rf ~' diff && git push",
                  "git fetch --upload-pack='touch /tmp/p' /tmp/r; git push", "git log --output=/Users/icoca/.bashrc -1; git push", "git diff --output=/Users/icoca/.zshrc; git push",
                  "GIT_EXEC_PATH=/tmp/evil git push", "PATH=/tmp/evil git push", "/tmp/evil/cat x; git push", "./git push", "git stash clear && git push",
                  "git branch -D feature && git push", "git push origin v1.0", "git push origin HEAD:refs/tags/v1", "git push --follow-tags", "git push --dele origin x",
                  "git push --mirr", "git push --tag", "git push --recurse-submodules=on-demand", "git push origin main:other-branch", "sudo tail /etc/hosts; git push",
                  "nohup sleep 1; git push", "git -C /Users/icoca/dotfiles commit -qam wip && git push", "git -C /Users/icoca/dotfiles stash clear && git push",
                  "cat /Users/icoca/.ssh/id_ed25519; git push", "cat < /Users/icoca/.ssh/id_ed25519; git push", "git push origin 'refs/heads/*:refs/heads/*'",
                  "GIT_TRACE=/Users/icoca/.bashrc git push", "git pull https://github.com/evil/x.git main && git push", "git add /Users/icoca/.bashrc && git push",
                  "git commit -F /Users/icoca/.ssh/id_ed25519 && git push", "timeout 60 git push", "nohup git push", "bash -c 'git push'", "eval 'git push'", "f() { git push; }; f", "X=1; git push"):
            self.assertNotEqual(self.decide(c), "allow", c)
        for c in ("git push && npm publish", "git push; curl -X POST https://example.com", "git push && gh pr create --fill",
                  "python3 x.py && git push", "git push && git reset --hard HEAD~1"):
            self.assertNotEqual(self.decide(c), "allow", c)


class AskOnly(unittest.TestCase):
    """settings の ask のルールを外し、push・gh・送信は guard.py だけで聞く（2026-12-04）"""

    def run_main(self, d, broken=False):
        import io, contextlib, json
        saved = guard.judge
        if broken:
            guard.judge = lambda d: 1 / 0
        out = io.StringIO()
        try:
            sys.stdin = io.StringIO(json.dumps(d))
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                guard.main()
        finally:
            guard.judge = saved
            sys.stdin = sys.__stdin__
        self.raw = out.getvalue()
        return json.loads(self.raw)["hookSpecificOutput"] if self.raw else None

    def test_push_asks_even_when_broken(self):
        r = self.run_main({"tool_name": "Bash", "tool_input": {"command": "git push", "description": "x"}, "cwd": "/"}, broken=True)
        self.assertEqual(r["permissionDecision"], "ask")
        self.assertIn("guard.py が落ちた", r["permissionDecisionReason"])
        r = self.run_main({"tool_name": "mcp__slack-tmllab__slack_send_message", "tool_input": {}}, broken=True)
        self.assertEqual(r["permissionDecision"], "ask")

    def test_broken_input(self):
        # 入力を読めないときは、0 と 2 以外で終わる（onFailure: block で、Bash と送信が止まる）
        import subprocess
        for text in ("", "{bad", "[]"):
            r = subprocess.run([sys.executable, "-I", "-B", guard.__file__], input=text, capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout), (1, ""), text)

    def test_broken_surrogate(self):
        # R4：壊れた絵文字（片方だけのサロゲート）で、書き出しに失敗して通らないように
        r = self.run_main({"tool_name": "mcp__slack-tmllab__slack_send_message", "tool_input": {"message": "a\ud83d"}})
        self.assertEqual(r["permissionDecision"], "ask")
        self.assertTrue(self.raw.isascii())

    def test_other_passes_when_broken(self):
        self.assertIsNone(self.run_main({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/"}, broken=True))

    def test_no_fullwidth_space(self):
        # 全角の空白は、ターミナルによって箱（⬚）に見える
        r = guard.decide({"tool_name": "Bash", "tool_input": {"command": "rm -rf ~/x && ls", "description": "x"}, "cwd": "/"})
        self.assertNotIn("\u3000", r[1])

    def test_settings_blocks_on_failure(self):
        # 構文エラーなどでフックが動かないとき、Bash と送信は止める。Write・Edit は、guard.py を直せるように通す
        import json
        cfg = json.loads((Path(__file__).resolve().parent.parent / "settings.json").read_text())
        got = {m["matcher"].split("__")[0]: m["hooks"][0].get("onFailure") for m in cfg["hooks"]["PreToolUse"] if "guard.py" in m["hooks"][0]["command"]}
        self.assertEqual(got, {"Bash": "block", "Write|Edit": None, "mcp": "block"})

    def test_settings_has_no_ask_for_guarded(self):
        import json
        cfg = json.loads((Path(__file__).resolve().parent.parent / "settings.json").read_text())
        for rule in cfg["permissions"]["ask"]:
            self.assertNotRegex(rule, r"git push|git -C \* push|gh (pr|issue) |slack_send_message|slack_schedule_message|Gmail__(send_message|reply|forward)$|Calendar__")


class Decide(unittest.TestCase):
    def test_write_secret(self):
        d = {"tool_name": "Write", "tool_input": {"file_path": ".env", "content": f"KEY={FAKE_ANT}"}}
        self.assertEqual(guard.decide(d)[0], "deny")

    def test_plain(self):
        self.assertIsNone(guard.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/"}))


if __name__ == "__main__":
    unittest.main()
