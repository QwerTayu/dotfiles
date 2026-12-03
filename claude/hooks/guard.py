#!/usr/bin/env python3
"""PreToolUse フック：文章の決まり（CLAUDE.md・mistakes.md）のうち、コマンドの形で見分けられるものを、打つ前に止める。

settings.json の PreToolUse（matcher: Bash|Write|Edit）から呼ぶ。入力は標準入力の JSON。
当たったら permissionDecision を deny（止める）か ask（ユーザーに聞く）にして、理由を返す。
当たらなければ何も出さない（ふつうの権限の判断に任せる）。

決まりの文はそのまま残す。このフックは、文を読み落としたときの備え（2026-12-04）。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

# 1 つのコマンドの始まり（行頭か、; & | ( の後）
START = r"(?:^|[;&|(]\s*|\n\s*)"

# ---------- 1. heredoc の区切りの重なり ----------
# mistakes.md「編集のスクリプトを heredoc で渡さない」（2026-10-17 に ~/.gitconfig.local を上書きした）

HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def check_heredoc(cmd: str) -> str | None:
    lines = cmd.split("\n")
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
            text = "\n".join(body)
            if re.search(rf"<<-?\s*['\"]?{re.escape(delim)}\b", text):
                return (f"heredoc（区切り {delim}）の本文に、同じ区切りの heredoc が入っている。"
                        "本文の途中で heredoc が終わり、残りがコマンドとして走るおそれがある。")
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

# ---------- 2. 秘密の値 ----------
# mistakes.md「秘密の値をコマンドに通したり、写したりしない」（2026-11-08・11-09）

SECRETS = [
    ("Anthropic の API キー", r"sk-ant-[A-Za-z0-9_-]{20,}"),
    ("OpenAI の API キー", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{40,}"),
    ("GitHub のトークン", r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"),
    ("Slack のトークン", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    ("AWS のアクセスキー", r"\bAKIA[0-9A-Z]{16}\b"),
    ("Google の API キー", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("Google の OAuth トークン", r"\bya29\.[0-9A-Za-z_-]{20,}"),
    ("秘密鍵", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("パスワード入りの URL", r"\b[a-z][a-z0-9+.-]*://([^/\s:@'\"]+):([^/\s@'\"$]{3,})@"),
]
# 手元の開発用の既定値（postgres:postgres など）は秘密ではないので止めない
DEV_PASSWORDS = {"password", "pass", "postgres", "root", "admin", "secret", "example", "changeme", "test"}


def is_secret(name: str, m: re.Match) -> bool:
    if name != "パスワード入りの URL":
        return True
    user, pw = m.group(1), m.group(2)
    return pw != user and pw.lower() not in DEV_PASSWORDS


def check_secrets(text: str) -> str | None:
    for name, pat in SECRETS:
        if any(is_secret(name, m) for m in re.finditer(pat, text)):
            return (f"{name}らしい値が入っている。秘密の値をコマンドの引数に書いたり、.env など別の場所に写したりしない。"
                    "設定ファイルや 1Password から読ませる形にする（mistakes.md）。例の値なら、形を崩して書く。")
    return None


# ---------- 3. herdr-core ----------
# CLAUDE.md「Herdr アプリ」：claude の中から core を起動しない（claude の環境変数を持ち、会話が保存されなくなる）

def core_running() -> bool:
    out = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
    return any(re.search(r"herdr-core hold", l) for l in out.splitlines())


def check_herdr(cmd: str, running=core_running) -> str | None:
    if re.search(START + r"(?:\S*/)?herdr-core\s+hold\b", cmd):
        return ("claude の中から herdr-core を起動しない。claude の環境変数を引き継ぎ、"
                "アプリで開く claude の会話が保存されなくなる。ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
    if re.search(START + r"(?:\S*/)?hc\s", cmd) and not running():
        return ("herdr-core が動いていない。hc は core がないと自分で起動してしまう。"
                "自分では起動せず、ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
    return None


# ---------- 4. gws を打つ場所 ----------
# CLAUDE.md「gws」：/tmp や scratchpad で打つと既定のアカウントになる

TMP = r"(?:/private)?/tmp\b|/scratchpad\b"


def check_gws(cmd: str, cwd: str) -> str | None:
    m = re.search(START + r"(?:\S*/)?gws\s", cmd)
    if not m:
        return None
    before = cmd[: m.start() + 1]
    cds = re.findall(r"\bcd\s+(\S+)", before)
    where = cds[-1] if cds else cwd
    if re.search(TMP, where or ""):
        return (f"gws を {where} で打とうとしている。gws はカレントディレクトリの mise.local.toml でアカウントを決めるので、"
                "ここでは既定のアカウントになる。リポジトリの中で打ち、保存先は --output で scratchpad を渡す（CLAUDE.md）。")
    return None


# ---------- 5. ブランチは worktree で切る ----------
# CLAUDE.md「Herdr アプリ」：main のチェックアウトで git switch -c しない

def is_main_checkout(path: str) -> bool:
    def rev(arg):
        r = subprocess.run(["git", "-C", path, "rev-parse", "--path-format=absolute", arg],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    git_dir, common = rev("--git-dir"), rev("--git-common-dir")
    return bool(git_dir) and git_dir == common


def check_branch(cmd: str, cwd: str, main_checkout=is_main_checkout) -> str | None:
    m = re.search(START + r"git\s+(?:-C\s+(\S+)\s+)?(?:switch\s+(?:-c|-C|--create)|checkout\s+-[bB])\s", cmd)
    if not m:
        return None
    before = cmd[: m.start() + 1]
    cds = re.findall(r"\bcd\s+(\S+)", before)
    path = os.path.expanduser(m.group(1) or (cds[-1] if cds else cwd) or ".")
    if not os.path.isabs(path):
        path = os.path.join(cwd or ".", path)
    if main_checkout(path):
        return ("main のチェックアウトでブランチを切らない。"
                "git worktree add ~/.herdr/worktrees/<repo>/<branch> -b <branch> origin/main で worktree を切り、"
                "herdr-app do space.new で space にする（CLAUDE.md）。")
    return None


# ---------- 6. brew install の依存 ----------
# CLAUDE.md「Python」：言語はほかで管理しているので、brew の依存で入れない

MANAGED = [
    (r"python@[\d.]+", "uv", "uv tool install で入れられないか"),
    (r"node(?:@\d+)?", "mise", "mise の npm:<パッケージ> で入れられないか（mise/config.toml）"),
    (r"openjdk(?:@\d+)?", "mise（java）", "mise の java を使う形で入れられないか"),
]


def brew_deps(name: str) -> list[str]:
    r = subprocess.run(["brew", "deps", name], capture_output=True, text=True, timeout=60)
    return r.stdout.split() if r.returncode == 0 else []


def check_brew(cmd: str, deps=brew_deps) -> str | None:
    m = re.search(START + r"brew\s+(?:install|reinstall)\s+([^;&|\n]+)", cmd)
    if not m:
        return None
    args = m.group(1).split()
    if "--cask" in args:
        return None
    names = [a for a in args if not a.startswith("-")]
    hits = []
    for n in names:
        for d in [n.split("/")[-1], *deps(n)]:
            for pat, owner, hint in MANAGED:
                if re.fullmatch(pat, d):
                    hits.append(f"{n} が {d} を入れる（{owner} で管理している。{hint}）")
    if hits:
        return ("brew で入れると、ほかで管理している言語が入る：" + "、".join(dict.fromkeys(hits))
                + "。入れる前にユーザーに伝え、別の入れ方を提案する（CLAUDE.md）。")
    return None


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
        for check in (lambda: check_secrets(cmd), lambda: check_herdr(cmd),
                      lambda: check_gws(cmd, cwd), lambda: check_branch(cmd, cwd)):
            r = check()
            if r:
                return "deny", r
        r = check_brew(cmd)
        if r:
            return "ask", r
    elif tool in ("Write", "Edit"):
        text = inp.get("content", "") + inp.get("new_string", "")
        r = check_secrets(text)
        if r:
            return "deny", r
    return None


def main():
    try:
        d = json.load(sys.stdin)
        res = decide(d)
    except Exception as e:  # フックの失敗で作業を止めない
        print(f"guard.py: {e}", file=sys.stderr)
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
