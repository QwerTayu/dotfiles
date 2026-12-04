#!/usr/bin/env python3
"""PreToolUse フック：文章の決まり（CLAUDE.md・mistakes.md）のうち、コマンドの形で見分けられるものを、打つ前に止める。

settings.json の PreToolUse（matcher: Bash|Write|Edit）から呼ぶ。入力は標準入力の JSON。
当たったら permissionDecision を deny（止める）か ask（ユーザーに聞く）にして、理由を返す。
当たらなければ何も出さない（ふつうの権限の判断に任せる）。

決まりの文はそのまま残す。このフックは、文を読み落としたときの備え（2026-12-04）。
"""

from __future__ import annotations  # macOS の /usr/bin/python3（3.9）で動いても、型の注釈で落ちないように

import json
import os
import re
import shlex
import subprocess
import sys

# 1 つのコマンドの始まり（行頭か、; & | ( の後）。その後の VAR=値 の並びも許す
CMD = r"(?:^|[;&|(]\s*|\n\s*)(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*"

# ---------- heredoc ----------

HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def heredocs(cmd: str):
    """heredoc ごとに (区切り, 本文の行, 閉じた行の次の行番号) を返す。閉じなければ行番号は len(lines)。"""
    lines = cmd.split("\n")
    out = []
    i = 0
    while i < len(lines):
        opens = [(m.group(1), m.group(3)) for m in HEREDOC.finditer(lines[i])]
        i += 1
        for dash, delim in opens:
            body = []
            while i < len(lines):
                line = lines[i].lstrip("\t") if dash else lines[i]
                i += 1
                if line == delim:
                    break
                body.append(lines[i - 1])
            out.append((delim, body, i))
    return out, lines


def strip_heredocs(cmd: str) -> str:
    """heredoc の本文を除いたコマンド。本文の中の「hc ls」などを、コマンドとみなさないために使う。"""
    lines = cmd.split("\n")
    keep = []
    i = 0
    while i < len(lines):
        keep.append(lines[i])
        opens = [(m.group(1), m.group(3)) for m in HEREDOC.finditer(lines[i])]
        i += 1
        for dash, delim in opens:
            while i < len(lines):
                line = lines[i].lstrip("\t") if dash else lines[i]
                i += 1
                if line == delim:
                    break
    return "\n".join(keep)


# mistakes.md「編集のスクリプトを heredoc で渡さない」（2026-10-17 に ~/.gitconfig.local を上書きした）

def check_heredoc(cmd: str) -> str | None:
    docs, lines = heredocs(cmd)
    for delim, body, end in docs:
        nested = re.search(rf"<<-?\s*['\"]?{re.escape(delim)}\b", "\n".join(body))
        leftover = any(l.strip() == delim for l in lines[end:])
        # 本文に同じ区切りの heredoc があり、閉じたあとにも区切りだけの行が残る：本文の途中で閉じている
        if nested and leftover:
            return (f"heredoc（区切り {delim}）の本文に、同じ区切りの heredoc が入っていて、"
                    "本文の途中で heredoc が終わっている。残りがコマンドとして走るおそれがある。")
    # 開いた数より、区切りだけの行が多い（本文の中の区切りの行で、早く終わってしまう）
    for delim in {m.group(3) for m in HEREDOC.finditer(cmd)}:
        n_open = sum(1 for m in HEREDOC.finditer(cmd) if m.group(3) == delim)
        n_close = sum(1 for l in lines if l.strip() == delim)
        if n_close > n_open:
            return (f"heredoc の区切り {delim} だけの行が、開いた数（{n_open}）より多い（{n_close}）。"
                    "本文の途中で heredoc が終わるおそれがある。")
    return None


HEREDOC_HINT = ("スクリプトを Write でファイル（scratchpad）に書いてから実行するか、"
                "<<'PYEOF_7f3a' のように本文と重ならない区切りにする。文書の編集は Edit を使う（mistakes.md）。")

# ---------- 秘密の値 ----------
# mistakes.md「秘密の値をコマンドに通したり、写したりしない」（2026-11-08・11-09）

SECRETS = [
    ("Anthropic の API キー", r"sk-ant-[A-Za-z0-9_-]{20,}"),
    ("OpenAI の API キー", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{40,}"),
    ("GitHub のトークン", r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"),
    ("Slack のトークン", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    ("AWS のアクセスキー", r"\bAKIA[0-9A-Z]{16}\b"),
    ("Google の API キー", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("Google の OAuth トークン", r"\bya29\.[0-9A-Za-z_-]{20,}"),
    # 見出しの行だけ（説明の文）では止めない。中身の base64 が続くときだけ
    ("秘密鍵", r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{40,}"),
    ("パスワード入りの URL", r"\b[a-z][a-z0-9+.-]*://([^/\s:@'\"]+):([^/\s@'\"$]{3,})@"),
]
# 手元の開発用の既定値（postgres:postgres など）は秘密ではないので止めない
DEV_PASSWORDS = {"password", "pass", "postgres", "root", "admin", "secret", "example", "changeme", "test"}


def is_secret(name: str, m: re.Match) -> bool:
    if name != "パスワード入りの URL":
        return True
    user, pw = m.group(1), m.group(2)
    if pw == user or pw.lower() in DEV_PASSWORDS:
        return False
    # 例の値（[YOUR-PASSWORD]・<password>・{pass}・your_password など）は秘密ではない
    if re.fullmatch(r"<.*>|\[.*\]|\{.*\}", pw) or re.search(r"password|your", pw, re.I):
        return False
    return True


def check_secrets(text: str) -> str | None:
    for name, pat in SECRETS:
        if any(is_secret(name, m) for m in re.finditer(pat, text)):
            return (f"{name}らしい値が入っている。秘密の値をコマンドの引数に書いたり、.env など別の場所に写したりしない。"
                    "設定ファイルや 1Password から読ませる形にする（mistakes.md）。例の値なら、形を崩して書く。")
    return None


# ---------- herdr-core ----------
# CLAUDE.md「Herdr アプリ」：claude の中から core を起動しない（claude の環境変数を持ち、会話が保存されなくなる）

def core_running() -> bool:
    out = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
    return any("herdr-core hold" in l for l in out.splitlines())


def check_herdr(cmd: str, running=core_running) -> str | None:
    if re.search(CMD + r"(?:\S*/)?herdr-core\s+hold\b", cmd):
        return ("claude の中から herdr-core を起動しない。claude の環境変数を引き継ぎ、"
                "アプリで開く claude の会話が保存されなくなる。ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
    if re.search(CMD + r"(?:\S*/)?hc\s", cmd) and not running():
        return ("herdr-core が動いていない。hc は core がないと自分で起動してしまう。"
                "自分では起動せず、ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
    return None


def last_cd(cmd: str, pos: int, cwd: str) -> str:
    """pos より前にある最後の cd の行き先。なければ cwd。"""
    cds = re.findall(r"\bcd\s+(\S+)", cmd[:pos])
    return cds[-1] if cds else cwd


# ---------- gws を打つ場所 ----------
# CLAUDE.md「gws」：/tmp や scratchpad で打つと既定のアカウントになる

TMP = r"^(?:/private)?/tmp(?:/|$)|/scratchpad(?:/|$)"


def check_gws(cmd: str, cwd: str) -> str | None:
    for m in re.finditer(CMD + r"(?:\S*/)?gws\s", cmd):
        # 設定ディレクトリを渡していれば、場所に関係なくそのアカウントで動く（gws/readme.md）
        if "GOOGLE_WORKSPACE_CLI_CONFIG_DIR=" in cmd[: m.end()]:
            continue
        where = last_cd(cmd, m.start() + 1, cwd)
        if re.search(TMP, where or ""):
            return (f"gws を {where} で打とうとしている。gws はカレントディレクトリの mise.local.toml でアカウントを決めるので、"
                    "ここでは既定のアカウントになる。リポジトリの中で打ち、保存先は --output で scratchpad を渡す（CLAUDE.md）。")
    return None


# ---------- ブランチは worktree で切る ----------
# CLAUDE.md「Herdr アプリ」：main のチェックアウトで git switch -c しない

def is_main_checkout(path: str) -> bool:
    def rev(arg):
        r = subprocess.run(["git", "-C", path, "rev-parse", "--path-format=absolute", arg],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    git_dir, common = rev("--git-dir"), rev("--git-common-dir")
    return bool(git_dir) and git_dir == common


def check_branch(cmd: str, cwd: str, main_checkout=is_main_checkout) -> str | None:
    pat = CMD + r"git\s+(?:-C\s+(\S+)\s+)?(?:switch\s+(?:-c|-C|--create)|checkout\s+-[bB])\s"
    for m in re.finditer(pat, cmd):
        path = os.path.expanduser(m.group(1) or last_cd(cmd, m.start() + 1, cwd) or ".")
        if not os.path.isabs(path):
            path = os.path.join(cwd or ".", path)
        if main_checkout(path):
            return ("main のチェックアウトでブランチを切らない。"
                    "git worktree add ~/.herdr/worktrees/<repo>/<branch> -b <branch> origin/main で worktree を切り、"
                    "herdr-app do space.new で space にする（CLAUDE.md）。")
    return None


# ---------- brew install の依存 ----------
# CLAUDE.md「Python」：言語はほかで管理しているので、brew の依存で入れない

MANAGED = [
    (r"python@[\d.]+", "uv", "uv tool install で入れられないか"),
    (r"node(?:@\d+)?", "mise", "mise の npm:<パッケージ> で入れられないか（mise/config.toml）"),
    (r"openjdk(?:@\d+)?", "mise（java）", "mise の java を使う形で入れられないか"),
]


def brew_deps(name: str) -> list[str]:
    r = subprocess.run(["brew", "deps", name], capture_output=True, text=True, timeout=60)
    return r.stdout.split() if r.returncode == 0 else []


def brew_name(name: str) -> str:
    """別名（python・java・nodejs など）を正式な名前（python@3.15・openjdk・node）に直す。"""
    r = subprocess.run(["brew", "info", "--json=v2", name], capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout)["formulae"][0]["name"]
    except (json.JSONDecodeError, KeyError, IndexError):
        return name.split("/")[-1]


def check_brew(cmd: str, deps=brew_deps, resolve=brew_name) -> str | None:
    hits = []
    for m in re.finditer(CMD + r"brew\s+(?:install|reinstall)\s+([^;&|\n]+)", cmd):
        args = m.group(1).split()
        if "--cask" in args:
            continue
        for n in (a for a in args if not a.startswith("-")):
            for d in [resolve(n), *deps(n)]:
                for pat, owner, hint in MANAGED:
                    if re.fullmatch(pat, d):
                        hits.append(f"{n} が {d} を入れる（{owner} で管理している。{hint}）")
    if hits:
        return ("brew で入れると、ほかで管理している言語が入る：" + "、".join(dict.fromkeys(hits))
                + "。入れる前にユーザーに伝え、別の入れ方を提案する（CLAUDE.md）。")
    return None


# ---------- コマンドを分ける ----------

SEP = re.compile(r"&&|\|\||[;|&\n]")
ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*)")


def subcommands(cmd: str) -> list[list[str]]:
    """複合コマンドを、サブコマンドごとの語の並びに分ける（引用符の中の区切りまでは見ない、おおまかなもの）。"""
    out = []
    for part in SEP.split(cmd):
        words = part.strip().lstrip("(").split()
        if words:
            out.append(words)
    return out


def expand(s: str, env: dict) -> str:
    s = s.strip("'\"")
    s = re.sub(r"^~(?=/|$)", os.path.expanduser("~"), s)
    return re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?",
                  lambda m: env.get(m.group(1), os.environ.get(m.group(1), m.group(0))), s)


# ---------- rm の消し先 ----------
# settings の Bash(rm *) の代わり：消し先が一時の場所なら聞かず、それ以外なら消し先を並べて聞く（2026-12-04）

SAFE_RM = [r"^(?:/private)?/tmp(?:/|$)", r"^(?:/private)?/var/folders/", r"/scratchpad(?:/|$)",
           r"/\.claude/worktrees/agent-[^/]+(?:/|$)"]


def in_git(path: str) -> bool:
    p = path
    while p and not os.path.isdir(p):
        p = os.path.dirname(p)
    r = subprocess.run(["git", "-C", p or "/", "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    return r.returncode == 0


def rm_targets(cmd: str, cwd: str) -> list[tuple[str, str]]:
    """rm の消し先ごとに (パス, 説明) を返す。一時の場所のものは入れない。"""
    env, cur, out = {}, cwd or "/", []
    for words in subcommands(cmd):
        while words and ASSIGN.fullmatch(words[0]):
            k, v = ASSIGN.fullmatch(words[0]).groups()
            env[k] = expand(v, env)
            words = words[1:]
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cur = os.path.normpath(os.path.join(cur, expand(words[1], env)))
        if os.path.basename(words[0]) != "rm":
            continue
        for a in words[1:]:
            if a.startswith("-"):
                continue
            p = expand(a, env)
            if "$" in p:
                out.append((a, "変数の中身が読めない"))
                continue
            p = os.path.normpath(os.path.join(cur, p))
            if any(re.search(s, p) for s in SAFE_RM):
                continue
            out.append((p, "git のリポジトリの中（コミットしていない変更は戻せない）" if in_git(p) else "git の外（戻せない）"))
    return out


def check_rm(cmd: str, cwd: str) -> str | None:
    targets = rm_targets(cmd, cwd)
    if not targets:
        return None
    return "消すもの：" + "、".join(f"{p}（{why}）" for p, why in targets)


# ---------- 確認の画面に出す説明 ----------

LABELS = {"rm": "消す", "mkdir": "フォルダを作る", "cd": "移動", "cp": "写す", "mv": "動かす・名前を変える",
          "python3": "Python を動かす", "python": "Python を動かす", "cat": "読む・書き出す", "echo": "出す",
          "ls": "一覧", "grep": "探す", "sed": "置き換える・読む", "head": "読む", "tail": "読む"}


KEYWORDS = {"for", "do", "done", "if", "then", "else", "elif", "fi", "while", "until", "case", "esac", "in", "true", "false"}


def summarize(cmd: str) -> str:
    """サブコマンドを数えて、日本語で並べる（例：git commit 1 つ、rm（消す）1 つ）。"""
    counts = {}
    other = 0
    for words in subcommands(cmd):
        while words and ASSIGN.fullmatch(words[0]):
            words = words[1:]
        if not words:
            continue
        head = os.path.basename(words[0])
        # 引用符の中で分かれた切れ端や、シェルの予約語は、コマンド名として数えない
        if not re.fullmatch(r"[a-z][a-z0-9._+-]*", head) or head in KEYWORDS:
            other += 1
            continue
        if head in ("git", "brew", "gh", "npm", "uv", "mise") and len(words) > 1:
            subs = [w for w in words[1:] if re.fullmatch(r"[a-z][a-z-]*", w)]
            name = " ".join([head, *subs[: 2 if head == "gh" else 1]])
        else:
            name = head + (f"（{LABELS[head]}）" if head in LABELS else "")
        counts[name] = counts.get(name, 0) + 1
    text = "、".join(f"{k} {v} つ" for k, v in counts.items())
    return text + (f"（ほかに読み取れない部分 {other} か所）" if other else "")


# ---------- 説明（description）のないコマンド ----------

# guard.py が聞く、外へ出すコマンド（settings の ask のルールは外してある。ルールがあると確認の画面にこの説明が出ないため。2026-12-04）
ASK_RULES = re.compile(CMD + r"(?:git\s+(?:-C\s+\S+\s+)?push|gh\s+(?:pr|issue)\s+(?:create|merge|comment|review|close))\b")


def needs_description(inp: dict, cmd: str, asking: bool) -> str | None:
    """確認の画面が出るコマンドに、説明がなければ止める。画面が出ないコマンドは見ない
    （メインのセッションでも 5% ほど説明がなく、全部に求めると打ち直しが増えるため。2026-12-04）。"""
    if (inp.get("description") or "").strip():
        return None
    if asking or ASK_RULES.search(cmd):
        return ("Bash の description（何をするコマンドかの説明）がない。確認の画面には description が出るので、"
                "ユーザーが判断できるよう、日本語で description を付けて打ち直す。")
    return None


# ---------- settings の ask に当たる操作の説明 ----------
# settings の ask で出る確認の画面に、何が起きるかを足す（2026-12-04）。ask のルールは残し、ここは説明だけを出す

def git_out(path: str, *args) -> str | None:
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def tokens(line: str) -> list[str] | None:
    """1 行を、引用符を考えて語に分け、最初の ; && || | & で止める。heredoc で渡す本文は __HEREDOC__ に置き換える。"""
    line = re.sub(r"\"\$\(cat\s+<<-?\s*['\"]?\w+['\"]?\s*\)?\"?\s*$", "__HEREDOC__", line)
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        out = []
        skip = False
        for t in lex:
            if skip:  # リダイレクトの行き先（2>&1 の 1、> file の file）
                skip = False
                continue
            if t in (";", "&&", "||", "|", "&", ";;"):
                break
            if re.fullmatch(r"[<>&]*[<>][<>&]*", t):  # リダイレクト（> >> 2> >& &> <）は引数ではない
                if out and out[-1].isdigit():
                    out.pop()  # 2>&1 の 2
                skip = True
                continue
            out.append(t)
        return out
    except ValueError:
        return None


def repo_path(cmd: str, m: re.Match, cwd: str, c_path: str | None) -> str:
    path = expand(c_path or last_cd(cmd, m.start() + 1, cwd) or ".", {})
    path = os.path.expanduser(path)
    return path if os.path.isabs(path) else os.path.join(cwd or ".", path)


def explain_push(cmd: str, cwd: str) -> str | None:
    parts = []
    for m in re.finditer(CMD + r"git\s+(?:-C\s+(\S+)\s+)?push\b", cmd):
        path = repo_path(cmd, m, cwd, m.group(1))
        common = git_out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common is None:
            parts.append(f"push する（どのリポジトリか読み取れない：{path}）")
            continue
        repo = os.path.basename(os.path.dirname(common) if common.endswith("/.git") else common)  # worktree でも元の名前
        words = tokens(cmd[m.end():].split("\n", 1)[0]) or []
        flags = [w for w in words if w.startswith("-")]
        pos = [w for w in words if not w.startswith("-")]
        force = any(f in ("-f", "--force") or f.startswith("--force-with-lease") for f in flags)
        for f, what in (("--mirror", "リポジトリをまるごと（mirror）"), ("--all", "ブランチを全部"), ("--tags", "タグを全部")):
            if f in flags:
                parts.append(f"{repo} の{what} push する" + ("。強制 push" if force else ""))
                break
        else:
            current = git_out(path, "branch", "--show-current") or "HEAD"
            remote = pos[0] if pos else None
            specs = pos[1:]
            if "--delete" in flags or "-d" in flags:
                parts.append(f"{repo} のリモート {remote} のブランチ {'・'.join(specs)} を消す")
                continue
            if not specs:
                up = git_out(path, "rev-parse", "--abbrev-ref", f"{current}@{{upstream}}")
                if not up:
                    parts.append(f"{repo} の {current} を push する（送り先が決まっていない：upstream がない。"
                                 "このままだと失敗するか、push.autoSetupRemote があれば同じ名前の新しいブランチになる）")
                    continue
                remote, dst = up.split("/", 1)
                specs = [f"{current}:{dst}"]
            for spec in specs:
                f = force or spec.startswith("+")
                spec = spec.lstrip("+")
                src, _, dst = spec.partition(":")
                dst = dst or src
                src = current if src == "HEAD" else src
                dst = current if dst == "HEAD" else dst
                if not src:
                    parts.append(f"{repo} のリモート {remote} のブランチ {dst} を消す")
                    continue
                if git_out(path, "rev-parse", "--verify", "-q", f"refs/tags/{src}"):
                    parts.append(f"{repo} のタグ {src} を {remote} へ push する" + ("。強制 push" if f else ""))
                    continue
                target = f"{remote}/{dst}"
                exists = git_out(path, "rev-parse", "--verify", "-q", f"refs/remotes/{target}")
                base = target if exists else (git_out(path, "rev-parse", "--abbrev-ref", f"{remote}/HEAD") or f"{remote}/main")
                commits = [l for l in (git_out(path, "log", "--format=%h %s", f"{base}..{src}") or "").splitlines() if l]
                coauth = git_out(path, "log", "--format=%(trailers:key=Co-Authored-By,valueonly)", f"{base}..{src}") or ""
                n_co = sum(1 for l in coauth.splitlines() if l.strip())
                head = (f"{repo} の {src} を push する（{target} へ{'' if exists else '。新しいブランチ'}）。"
                        f"コミット {len(commits)} 件、うち Co-Authored-By 付き {n_co} 件"
                        + ("。強制 push（リモートの履歴を書き換える）" if f else ""))
                parts.append(head + "".join(f"\n    {c}" for c in commits[:8]) + ("\n    …" if len(commits) > 8 else ""))
    return "\n  ".join(parts) if parts else None


def flag(words: list[str], *names: str) -> str | None:
    for i, w in enumerate(words):
        for n in names:
            if w == n and i + 1 < len(words):
                return words[i + 1]
            if w.startswith(n + "="):
                return w.split("=", 1)[1]
    return None


def preview(s: str | None, n: int = 120) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[:n] + "…"


def body_of(words: list[str], body: tuple, file: tuple) -> str | None:
    """本文の説明。heredoc なら読み取らない。ファイルならファイル名。"""
    b = flag(words, *body)
    if b == "__HEREDOC__":
        return "本文は heredoc（読み取らない）"
    if b:
        return f"本文：「{preview(b)}」"
    f = flag(words, *file)
    return f"本文はファイル {f}" if f else None


def explain_gh(cmd: str) -> str | None:
    parts = []
    for m in re.finditer(CMD + r"gh\s+(pr|issue)\s+(create|merge|comment|review|close)\b", cmd):
        kind, verb = m.group(1), m.group(2)
        words = tokens(cmd[m.end():].split("\n", 1)[0])
        if words is None:
            parts.append(f"gh {kind} {verb}（引数を読み取れない）")
            continue
        num = next((w for w in words if re.fullmatch(r"#?\d+|https://\S+", w)), "")
        what = {"pr": "PR", "issue": "issue"}[kind] + (f" {num}" if num else "")
        repo = flag(words, "-R", "--repo")
        what += f"（{repo}）" if repo else ""
        body = body_of(words, ("--body", "-b"), ("--body-file", "-F"))
        if verb == "create":
            if "--fill" in words or "-f" in words:
                title = "題と本文はコミットから"
            else:
                t = flag(words, "--title", "-t")
                title = f"「{preview(t)}」" if t else "（題の指定なし）"
            base = flag(words, "--base", "-B")
            parts.append(f"{what} を作る：{title}" + (f"（{base} へ）" if base else "") + (f"。{body}" if body else ""))
        elif verb == "merge":
            labels = {"--merge": "マージコミット", "--squash": "squash", "--rebase": "rebase", "--delete-branch": "ブランチを消す",
                      "--admin": "保護を無視する（--admin）", "--auto": "条件がそろったら自動で"}
            opts = [labels[o] for o in labels if o in words or (o == "--delete-branch" and "-d" in words)]
            parts.append(f"{what} をマージする" + (f"（{'・'.join(opts)}）" if opts else ""))
        elif verb == "review":
            how = next((label for o, label in (("--approve", "承認する"), ("-a", "承認する"),
                                                ("--request-changes", "修正を求める"), ("-r", "修正を求める"),
                                                ("--comment", "コメントする"), ("-c", "コメントする")) if o in words), "レビューする")
            parts.append(f"{what} を{how}（相手に通知が飛ぶ）" + (f"。{body}" if body else ""))
        elif verb == "comment":
            parts.append(f"{what} にコメントする（相手に通知が飛ぶ）" + (f"。{body}" if body else "。本文の指定なし"))
        else:
            c = flag(words, "--comment", "-c")
            parts.append(f"{what} を閉じる" + (f"。コメント：「{preview(c)}」" if c else ""))
    return "\n  ".join(parts) if parts else None


# 先に出す引数（宛先・題・時刻）。ここにないものも、渡されたものは全部出す（引数名をツールごとに当てにしない）
FIRST_KEYS = ["channel_id", "to", "cc", "bcc", "replyAll", "reply_broadcast", "subject", "summary",
              "startTime", "endTime", "attendees", "addedAttendees", "removedAttendeeEmails",
              "eventId", "messageId", "draftId", "responseStatus", "notificationLevel", "post_at", "thread_ts"]


def explain_mcp(tool: str, inp: dict) -> str:
    """送信系の MCP ツールの確認の画面に、渡された引数を全部（宛先などを先に）出す。"""
    keys = [k for k in FIRST_KEYS if k in inp] + [k for k in inp if k not in FIRST_KEYS]
    fields = []
    for k in keys:
        v = inp[k]
        if v in (None, "", []):
            continue
        fields.append(f"{k}: {preview(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))}")
    name = tool.split("__")[-1]
    return f"{name}（外に送る・人に通知が飛ぶ）" + "".join(f"\n    {f}" for f in fields)


# settings の ask にある送信系の MCP ツール（settings.json の PreToolUse の matcher と合わせる）
SEND_TOOLS = re.compile(
    r"mcp__slack-[a-z]+__slack_(?:send_message|schedule_message)"
    r"|mcp__claude_ai_Gmail__(?:send_message|reply|forward)"
    r"|mcp__claude_ai_Google_Calendar__(?:create_event|update_event|delete_event|respond_to_event)")


# ---------- 判定 ----------

def decide(d: dict) -> tuple[str, str] | None:
    tool = d.get("tool_name")
    inp = d.get("tool_input") or {}
    cwd = d.get("cwd") or os.getcwd()
    if tool == "Bash":
        cmd = inp.get("command", "")
        r = check_heredoc(cmd)
        if r:
            return "deny", r + HEREDOC_HINT
        r = check_secrets(cmd)
        if r:
            return "deny", r
        body_free = strip_heredocs(cmd)  # heredoc の本文はコマンドとして見ない
        for check in (lambda: check_herdr(body_free), lambda: check_gws(body_free, cwd),
                      lambda: check_branch(body_free, cwd)):
            r = check()
            if r:
                return "deny", r
        asks = [r for r in (check_brew(body_free), check_rm(body_free, cwd),
                            explain_push(body_free, cwd), explain_gh(body_free)) if r]
        r = needs_description(inp, body_free, bool(asks))
        if r:
            return "deny", r
        if asks:
            return "ask", "  ".join(asks) + "\n  このコマンドの中身：" + summarize(body_free)
    elif tool in ("Write", "Edit"):
        text = inp.get("content", "") + inp.get("new_string", "")
        r = check_secrets(text)
        if r:
            return "deny", r
    elif tool and SEND_TOOLS.fullmatch(tool):
        return "ask", explain_mcp(tool, inp)
    return None


def fail_closed(d: dict) -> bool:
    """settings の ask のルールを外して guard.py だけで聞いている操作か。guard.py が落ちても、これは聞く。"""
    tool = d.get("tool_name") or ""
    cmd = (d.get("tool_input") or {}).get("command", "") if tool == "Bash" else ""
    return bool(SEND_TOOLS.fullmatch(tool) or (cmd and ASK_RULES.search(cmd)))


def main():
    d = {}
    try:
        d = json.load(sys.stdin)
        res = decide(d)
    except Exception as e:
        print(f"guard.py: {e}", file=sys.stderr)
        # ほかの操作は、フックの失敗で作業を止めない。push・gh・送信は settings のルールがないので、落ちても聞く（2026-12-04）
        try:
            res = ("ask", f"guard.py が落ちたので、中身を説明できない（{type(e).__name__}: {e}）。コマンドを見て判断する") \
                if isinstance(d, dict) and fail_closed(d) else None
        except Exception:
            res = None
        if not res:
            return
    if res:
        decision, reason = res
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": f"[guard] {reason}",
        }}, ensure_ascii=False))


if __name__ == "__main__":
    main()
