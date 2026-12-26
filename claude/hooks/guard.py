#!/usr/bin/env python3
"""PreToolUse フック：文章の決まり（CLAUDE.md・mistakes.md）のうち、コマンドの形で見分けられるものを、打つ前に止める。

settings.json の PreToolUse（Bash、Write|Edit、送信系の MCP）から呼ぶ。入力は標準入力の JSON。
当たったら permissionDecision を deny（止める）か ask（ユーザーに聞く）にして、理由を返す。
当たらなければ何も出さない（ふつうの権限の判断に任せる）。

決まりの文はそのまま残す。このフックは、文を読み落としたときの備え（2026-12-04）。
"""

from __future__ import annotations  # macOS の /usr/bin/python3（3.9）で動いても、型の注釈で落ちないように

import functools
import json
import os
import re
import subprocess
import sys

# ---------- シェルのコマンドを読む ----------
# 引用符・heredoc・$( )・for や if・timeout などの前置き・cd を読んで、実際に動くコマンドを順に並べる。
# 正規表現だけで見ていたときは、for の中の git push を見逃し、grep の引用符の中の git push で聞いていた（2026-12-04、PR #14 のレビュー）

ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?(\+?)=(.*)", re.S)
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
REDIRECT = re.compile(r"&>>|&>|<<<|<<-|<<|<>|<&|>>|>&|>\||<|>")
LEAD = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "time", "coproc", "for"}
# 後ろに書いたコマンドを動かすもの。値は、次の語を値に取る 1 文字のオプション
WRAPPERS = {"command": "", "builtin": "", "exec": "a", "nohup": "", "time": "of", "nice": "n", "timeout": "ks", "gtimeout": "ks",
            "env": "uCP", "sudo": "ughpCTrtUD", "doas": "uC", "xargs": "IJLnPsERSda", "stdbuf": "ioe", "caffeinate": "tw",
            "setsid": "", "ionice": "cnp", "arch": "", "script": "tF"}
WRAPPER_LONG = {"--signal", "--kill-after", "--adjustment", "--user", "--group", "--unset", "--chdir", "--max-args", "--max-procs", "--replace"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
BENIGN = {"export", "set", "echo", "true", ":"}  # 失敗して、後ろの cd が飛ばされることを考えなくてよいもの
OPENERS = {"for", "select", "case", "if", "while", "until", "{"}


class Unreadable(Exception):
    """引用符が閉じていないなど、読み取れないコマンド。"""


class Cmd:
    """動くコマンド 1 つ。words は引用符を外し、読める変数を展開した語。読めない変数や $( ) は $ のまま残る。"""

    def __init__(self, raw, env, cwd, sure, loop, repo_exported):
        self.env, self.cwd, self.sure, self.loop = env, cwd, sure, loop
        self.repo_exported = repo_exported
        self.env_dirs: list[str] = []  # env・uv・mise の移動先。シェル自体の cwd は変わらない
        self.words = unwrap(raw, self)
        self.name = os.path.basename(self.words[0])
        self.xargs = "xargs" in map(os.path.basename, raw[:len(raw) - len(self.words)])
        self.wrapped = len(self.words) != len(raw)
        self.there = False  # cwd が今あるか、同じコマンドの中で作る


def arith_end(s: str, k: int) -> int | None:
    """s[k:] が (( … )) なら、その次の位置。$( (…) ) のような入れ子なら None。"""
    depth = 0
    for e in range(k, len(s)):
        depth += {"(": 1, ")": -1}.get(s[e], 0)
        if depth == 0:
            return e + 1 if s[e - 1] == ")" else None
    return None


def unwrap(words: list[str], cmd: Cmd) -> list[str]:
    """timeout 60 git push や env A=1 git push の、前置きを外す。"""
    while words:
        name, i = os.path.basename(words[0]), 1
        if (name == "mise" and words[1:2] in (["exec"], ["x"])) or (name == "uv" and words[1:2] == ["run"]):
            i = 2
            long_dir = "--directory" if name == "uv" else "--cd"
            separated = "--" in words
            while i < len(words):
                w = words[i]
                if w == "--":
                    i += 1
                    break
                if name == "uv" and not separated and not w.startswith("-"):
                    break
                i += 1
                if (w == long_dir or name == "mise" and w == "-C") and i < len(words):
                    cmd.env_dirs.append(words[i])
                    i += 1
                elif w.startswith(long_dir + "="):
                    cmd.env_dirs.append(w.split("=", 1)[1])
                elif name == "uv" and w in ("--with", "--python", "-p", "--project", "--env-file", "--group", "--extra"):
                    i += 1
            if i >= len(words):
                return words
            words = words[i:]
            continue
        if name not in WRAPPERS:
            return words
        while i < len(words) and words[i].startswith("-") and len(words[i]) > 1:
            w = words[i]
            i += 1
            if w == "--":
                break
            if name == "command" and w in ("-v", "-V"):  # 場所を調べるだけ
                return words
            if name == "env" and w == "-S" and i < len(words):
                words = words[:i] + words[i].split() + words[i + 1:]
                break
            if name == "env":
                if w in ("-C", "--chdir") and i < len(words):
                    cmd.env_dirs.append(words[i])
                elif w.startswith(("-C", "--chdir=")):
                    cmd.env_dirs.append(w[2:] if w.startswith("-C") else w.split("=", 1)[1])
                elif w in ("-i", "--ignore-environment"):
                    cmd.repo_exported = False
                elif w == "--unset" or w.startswith(("-u", "--unset=")):
                    var = w.removeprefix("--unset=").removeprefix("-u")
                    if w in ("-u", "--unset") and i < len(words):
                        var = words[i]
                    if var == "GH_REPO" or "$" in var:
                        cmd.repo_exported = False
            if w in WRAPPER_LONG or (len(w) == 2 and w[1] in WRAPPERS[name]):
                i += 1
        if name in ("timeout", "gtimeout", "script"):
            i += 1  # 秒数、記録するファイル
        while name in ("env", "sudo") and i < len(words) and ASSIGN.fullmatch(words[i]):
            m = ASSIGN.fullmatch(words[i])
            cmd.env[m.group(1)] = m.group(3)
            if m.group(1) == "GH_REPO":
                cmd.repo_exported = not m.group(2)
            i += 1
        if i >= len(words):
            return words
        words = words[i:]
    return words


def positional(args: list[str], values: str = "", long_values: tuple = ()) -> list[str]:
    """オプションと、その値を除いた引数。"""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            return out + args[i:]
        if a.startswith("-") and len(a) > 1:
            if a in long_values or (len(a) == 2 and a[1] in values):
                i += 1
        else:
            out.append(a)
    return out


def has_flag(args: list[str], short: str, long: str) -> bool:
    return any(a == long or re.fullmatch(rf"-[A-Za-z]*{short}[A-Za-z]*", a) for a in args)


class Shell:
    """コマンドを 1 文字ずつ読む。( ) や $( ) の中は、cd と変数を引き継いだ子で読む。結果は root に集める。"""

    def __init__(self, s: str, cwd: str, parent: Shell | None = None):
        self.s, self.i, self.cwd = s, 0, cwd
        self.env, self.sure, self.loop, self.block, self.quiet = {}, True, 0, 0, False
        # env にはシェルだけの変数も入る。別のリポジトリと判断するには gh に渡る必要がある。
        self.repo_exported = parent.repo_exported if parent else "GH_REPO" in os.environ
        self.nest = 0
        if parent is None:
            self.root = self
            self.cmds: list[Cmd] = []
            self.chains = 0
            self.created: set[str] = set()   # このコマンドの中で作るフォルダ
            self.removed: list[str] = []     # 消すフォルダ
            self.remotes: list[tuple] = []   # このコマンドの中で足すリモート (フォルダ, 名前, URL)
            self.tainted = False             # git の送り先を変えうる設定を書いている
            self.funcs: dict[str, str] = {}  # 関数の中身。呼んだときに、引数を当てはめて読む
            self.called: set[str] = set()
            self.mute = 0                    # 関数の定義を読んでいる間は、動くコマンドに数えない
            self.written: set[str] = set()   # > で書き込むファイル
            self.reads: set[str] = set()     # < で読むファイル
            self.opaque = False              # 中身を読めないコマンドがある（$f や、パイプで渡した bash など）
        else:
            self.root, self.env, self.nest = parent.root, dict(parent.env), parent.nest + 1
            self.sure, self.loop, self.quiet = parent.is_sure(), parent.loop, False
            if self.nest > 20:
                raise Unreadable("入れ子が深すぎる")
        self.params = parent.params if parent else None        # $1 や $@ の中身
        self.arrays: dict[str, list] = dict(parent.arrays) if parent else {}
        self.calls: tuple = parent.calls if parent else ()     # いま中にいる関数
        self.fdef, self.fstack, self.start = None, [], 0
        self.items: list[str] = []                             # quiet のときに読んだ語（配列の中身）
        self.sure_chain, self.case, self.pat = None, 0, False  # pat：case の a) を待っている
        self.words: list[tuple] = []         # (語, 最初に引用符があった位置)
        self.buf, self.q, self.redir = None, None, None
        self.holder: dict = {}
        self.pending: list[tuple] = []       # 本文をまだ読んでいない heredoc
        self.link = ""
        self.new_chain()

    # --- 語 ---

    def put(self, text: str, quoted: bool = False):
        if self.buf is None:
            self.buf, self.q = [], None
            self.start = self.start if self.words else self.i
        if quoted and self.q is None:
            self.q = len("".join(self.buf))
        self.buf.append(text)

    def end_word(self):
        if self.buf is None:
            return
        text, q, self.buf = "".join(self.buf), self.q, None
        if self.redir:
            if self.redir in ("<<", "<<-"):
                self.pending.append((text, self.redir == "<<-", q is not None, self.holder))
            elif self.redir == "<<<":
                self.holder["here"] = text
            elif ">" in self.redir and not (self.redir.endswith("&") and re.fullmatch(r"\d+|-", text)):  # 2>&1 は書き込みではない
                self.root.written.add(os.path.normpath(os.path.join(self.cwd, text)))
            elif self.redir in ("<", "<>"):
                self.root.reads.add(os.path.normpath(os.path.join(self.cwd, text)))
            self.redir = None
        else:
            self.words.append((text, q))

    def child(self, i: int, closer: str, quiet: bool = False) -> int:
        c = Shell(self.s, self.cwd, self)
        c.i, c.quiet = i, quiet
        c.run(closer)
        self.pending += c.pending
        self.items = c.items
        return c.i

    def scan(self, i: int, end: int):
        """${ } や (( )) の中の、$( ) と ` だけを読む。"""
        while i < end:
            if self.s.startswith("$(", i) and not self.s.startswith("$((", i):
                i = self.child(i + 2, ")")
            elif self.s[i] == "`":
                c = Shell(self.s, self.cwd, self)
                c.i = i
                c.backtick()
                i = c.i
            else:
                i += 2 if self.s[i] == "\\" else 1

    def brace_end(self, i: int) -> int:
        """s[i:] が ${ … } のときの、次の位置。"""
        s, k = self.s, i + 2
        while k < len(s):
            if s[k] == "}":
                return k + 1
            if s.startswith("${", k):
                k = self.brace_end(k)
            elif s.startswith("$(", k) and not s.startswith("$((", k):
                k = self.child(k + 2, ")")
            else:
                k += 2 if s[k] == "\\" else 1
        raise Unreadable("${ が閉じていない")

    def spread(self, vals: list[str], in_quote: bool):
        """"$@" や "${a[@]}" のように、1 つずつ別の語になるもの。"""
        for k, v in enumerate(vals):
            if k:
                self.end_word()
            self.put(v, in_quote)

    def nested(self, text: str, params: list[str] | None = None, shell: Cmd | None = None) -> Shell:
        """bash -c や eval に渡した文字列、heredoc で bash に渡した本文を読む。"""
        if "__HEREDOC__" in text or text.startswith("$"):
            self.root.opaque = self.root.opaque or not self.root.mute
        c = Shell(text, self.cwd, self)
        if shell:
            c.repo_exported = shell.repo_exported
            if "GH_REPO" in shell.env or "GH_REPO" in os.environ:
                c.env["GH_REPO"] = shell.env.get("GH_REPO", os.environ.get("GH_REPO")) if c.repo_exported else "$GH_REPO"
            for directory in shell.env_dirs:
                c.cwd = os.path.join(c.cwd, directory)
            c.chain_start = c.state()
        c.params = params if params is not None else c.params
        c.run()
        return c

    def adopt(self, c: Shell):
        """eval のように、今のシェルで動いた子の cd と変数を引き継ぐ。"""
        if c.cwd != self.cwd:
            self.sure, self.sure_chain = False, None
        self.cwd, self.env, self.repo_exported = c.cwd, c.env, c.repo_exported

    def state(self) -> tuple:
        return self.cwd, dict(self.env), self.sure, self.sure_chain, self.repo_exported

    def restore(self, st: tuple):
        self.cwd, self.env, self.sure, self.sure_chain = st[0], dict(st[1]), st[2], st[3]
        self.repo_exported = st[4]

    def backtick(self):
        m = re.compile(r"`((?:[^`\\]|\\.)*)`", re.S).match(self.s, self.i)
        if not m:
            raise Unreadable("` が閉じていない")
        inner = re.sub(r"\\([`\\$])", r"\1", m.group(1))
        self.nested(inner)
        self.put(f"$({inner})", True)
        self.i = m.end()

    def dollar(self, in_quote: bool):
        s, i = self.s, self.i
        arg = re.compile(r"\$(?:([@*1-9])|\{([@*]|[1-9][0-9]*)\})").match(s, i)
        array = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\[([@*])\]\}").match(s, i)
        if (arg and self.params is not None) or (array and array.group(1) in self.arrays):
            m = arg or array
            self.i = m.end()
            key = (arg.group(1) or arg.group(2)) if arg else array.group(2)
            vals = self.params if arg else self.arrays[array.group(1)]
            if key.isdigit():
                vals = vals[int(key) - 1:int(key)]
            if key == "*" and in_quote:
                vals = [" ".join(vals)]
            self.spread(vals if in_quote else [p for v in vals for p in v.split()], in_quote)
        elif s.startswith("$((", i) and arith_end(s, i + 1):
            self.i = arith_end(s, i + 1)
            self.scan(i + 3, self.i)
            self.put("$((…))", True)
        elif s.startswith("$(", i):
            self.i = self.child(i + 2, ")")
            raw = s[i:self.i]
            self.put("__HEREDOC__" if re.match(r"\$\(\s*cat\s+<<(?!<)", raw) else raw, True)
        elif s.startswith("${", i) or NAME.match(s, i + 1):
            if s[i + 1] == "{":
                self.i = self.brace_end(i)
                name = s[i + 2:self.i - 1]
            else:
                m = NAME.match(s, i + 1)
                name, self.i = m.group(0), m.end()
            if name in ("PWD", "OLDPWD"):  # 環境変数の PWD は guard.py を起動した場所なので、読んできた cwd を使う
                val = self.cwd if name == "PWD" and self.is_sure() else None
            else:
                val = self.env.get(name, os.environ.get(name)) if NAME.fullmatch(name) else None
            if val is None:
                self.put(s[i:self.i], in_quote)
            elif in_quote or "$(" in val or not re.search(r"\s", val):  # 読めない $(…) の文字は、空白があっても分けない
                self.put(val, in_quote)
            else:  # 引用符のない変数は、空白で別の語に分かれる（G="git -C x"; $G push）
                for k, piece in enumerate(val.split()):
                    if k:
                        self.end_word()
                    self.put(piece)
        elif s.startswith("$'", i) and not in_quote:
            m = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.S).match(s, i)
            if not m:
                raise Unreadable("$' が閉じていない")
            self.put(m.group(1).replace("\\n", "\n").replace("\\'", "'"), True)
            self.i = m.end()
        else:
            self.put("$", in_quote)
            self.i += 1

    def quoted_text(self, end: str | None):
        """二重引用符の中（end が None なら、区切りに引用符のない heredoc の本文）。中の $( ) は動く。"""
        s = self.s
        self.put("", True)
        while self.i < len(s):
            c = s[self.i]
            if c == end:
                self.i += 1
                return
            if c == "\\" and s[self.i + 1:self.i + 2] in ("$", "`", '"', "\\", "\n"):
                self.put(s[self.i + 1].replace("\n", ""), True)
                self.i += 2
            elif c == "$":
                self.dollar(True)
            elif c == "`":
                self.backtick()
            else:
                self.put(c, True)
                self.i += 1
        if end:
            raise Unreadable("引用符が閉じていない")

    def read_heredocs(self):
        pending, self.pending = self.pending, []
        for delim, dash, quoted, holder in pending:
            body, k, closed = [], self.i, False
            while k < len(self.s) and not closed:
                e = self.s.find("\n", k)
                line, k = (self.s[k:], len(self.s)) if e < 0 else (self.s[k:e], e + 1)
                closed = (line.lstrip("\t") if dash else line) == delim
                if not closed:
                    body.append(line)
            if not closed:
                continue  # 閉じる行がない：残りも動くかもしれないので、コマンドとして読む
            self.i = k
            if holder.get("shell"):
                self.nested("\n".join(body), shell=holder["shell"])
            elif not quoted:
                Shell("\n".join(body), self.cwd, self).quoted_text(None)

    def paren(self):
        s, i = self.s, self.i
        lead = self.buf is None and all(q is None and w in LEAD for w, q in self.words)
        if self.buf is not None and "".join(self.buf).endswith("="):  # 配列 a=(x y)
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(\+?)=", "".join(self.buf))
            self.i = self.child(i + 1, ")", quiet=True)
            if m:
                self.arrays[m.group(1)] = (self.arrays.get(m.group(1), []) if m.group(2) else []) + self.items
            self.put("$(配列)", True)
        elif lead and s.startswith("((", i) and arith_end(s, i):
            self.i = arith_end(s, i)
            self.scan(i + 2, self.i)
        elif lead:
            self.i, self.fdef = self.child(i + 1, ")"), None
        elif re.compile(r"\(\s*\)").match(s, i):  # 関数 f() { … }
            name = "".join(self.buf) if self.buf is not None else self.words[-1][0]
            self.i = re.compile(r"\(\s*\)").match(s, i).end()
            self.buf, self.words, self.fdef = None, [], (name, s.find("{", self.i))
        else:  # [[ x =~ (a|b) ]] など：コマンドではない
            self.i = self.child(i + 1, ")", quiet=True)
            self.put("(…)", True)

    def run(self, closer: str | None = None):
        s = self.s
        while self.i < len(s):
            c, nxt = s[self.i], s[self.i + 1:self.i + 2]
            if c == "\\":
                if nxt != "\n":  # \ と改行は、行の折り返し
                    self.put(nxt, True)
                self.i += 2
            elif c == "'":
                j = s.find("'", self.i + 1)
                if j < 0:
                    raise Unreadable("引用符が閉じていない")
                self.put(s[self.i + 1:j], True)
                self.i = j + 1
            elif c == '"':
                self.i += 1
                self.quoted_text('"')
            elif c == "$":
                self.dollar(False)
            elif c == "`":
                self.backtick()
            elif c in " \t\r":
                self.end_word()
                self.i += 1
            elif c == "\n":
                self.end_cmd("\n")
                self.i += 1
                self.read_heredocs()
            elif c == "#" and self.buf is None:
                j = s.find("\n", self.i)
                self.i = len(s) if j < 0 else j
            elif c in "<>" and nxt == "(":  # <(コマンド)
                self.i = self.child(self.i + 2, ")")
                self.put("$(…)", True)
            elif c in "<>" or (c == "&" and nxt == ">"):
                op = REDIRECT.match(s, self.i).group(0)
                if self.buf is not None and self.q is None and "".join(self.buf).isdigit():
                    self.buf = None  # 2>&1 の 2
                self.end_word()
                self.redir = op
                self.i += len(op)
            elif c in ";&|":
                op = re.compile(r";;&|;;|;&|&&|\|\||\|&|.").match(s, self.i).group(0)
                self.end_cmd(op)
                self.i += len(op)
                self.pat = self.pat or (self.case > 0 and op in (";;", ";&", ";;&"))
            elif c == "(" and self.opens_case() and self.words[-1] == ("in", None):  # case $x in (a)
                self.end_cmd(";")
                self.i += 1
            elif c == "(" and self.pat and not self.words:
                self.i += 1
            elif c == "(":
                self.paren()
            elif c == ")":
                self.end_word()
                self.i += 1
                if self.opens_case():  # 1 行の case $x in a)
                    self.end_cmd(";")
                    self.pat = False
                elif self.pat and self.words[:1] != [("esac", None)]:  # case の a) の部分
                    self.words, self.pat = [], False
                else:
                    self.end_cmd(";")
                    if closer == ")":
                        return
            elif c == "~" and (self.buf is None or "".join(self.buf).endswith("=")) and (not nxt or nxt in "/ \t\n;&|)"):
                self.put(os.path.expanduser("~"))
                self.i += 1
            else:
                self.put(c)
                self.i += 1
        self.end_cmd("\n")
        if closer:
            raise Unreadable("( が閉じていない")

    def opens_case(self) -> bool:
        rest = [x for x in self.words if not (x[1] is None and x[0] in LEAD)]
        return rest[:1] == [("case", None)] and self.words.index(rest[0]) == len(self.words) - len(rest)

    # --- コマンド ---

    def new_chain(self):
        self.root.chains += 1
        self.chain, self.shaky = self.root.chains, False
        self.chain_start = self.state()

    def is_sure(self) -> bool:
        """cwd が確かか。前の cd が失敗・省略されて、元のフォルダで動くことがありうるなら False。"""
        return self.sure or (self.link == "&&" and self.sure_chain == self.chain)

    def end_cmd(self, op: str):
        self.end_word()
        self.redir = None
        words, holder, self.words, self.holder = self.words, self.holder, [], {}
        if self.pat and words[:1] != [("esac", None)]:
            words = []  # case の a|b) の a
        before = self.state()
        if self.quiet:
            self.items = self.items + [w for w, _ in words]
        if words and not self.quiet:
            self.simple(words, holder)
        elif not words and op == "\n" and self.link:
            return  # && の後ろの改行は、続きの行
        opener = bool(words) and words[0][1] is None and words[0][0] in OPENERS
        if (op in ("|", "|&") or self.link in ("|", "|&")) and not opener:
            self.restore(before)  # パイプの中の cd と代入は子シェルで動き、後ろに残らない
        elif op == "&":
            self.restore(self.chain_start)
        self.link = op if op in ("&&", "||", "|", "|&") else ""
        if op == "||":
            self.sure_chain = None
        if not self.link:
            self.new_chain()

    def simple(self, words: list[tuple], holder: dict):
        while words and words[0][1] is None:
            w = words[0][0]
            if w in ("for", "select"):
                if len(words) > 1:
                    self.env[words[1][0]] = "$" + words[1][0]  # 回ごとに変わる
                self.block += 1
                return
            if w == "case":
                self.case += 1
                self.block += 1
                self.pat = True
                return
            if w == "{" and self.fdef:
                self.fstack.append((*self.fdef, self.block))
                self.root.mute += 1
                self.fdef = None
            if w in ("if", "while", "until", "{"):
                self.block += 1
            elif w in ("fi", "}", "esac", "done"):
                self.block -= 1
                self.case -= w == "esac"
                self.pat = self.pat and w != "esac"
                if w == "}" and self.fstack and self.fstack[-1][2] == self.block:
                    name, start, _ = self.fstack.pop()
                    self.root.mute -= 1
                    self.root.funcs[name] = self.s[start + 1:self.s.rindex("}", 0, self.i)]
                self.loop -= w == "done"
            elif w == "do":
                self.loop += 1
            elif w == "function":
                self.fdef = (words[1][0] if len(words) > 1 else "", self.s.find("{", self.start))
                words = words[1:]
            elif w == "coproc" and words[2:3] == [("{", None)]:
                words = words[1:]
            elif w not in ("then", "else", "elif", "!", "coproc"):
                break
            words = words[1:]
        if self.root.mute or not words:
            return
        self.fdef = None
        env = dict(self.env)
        names = []
        while words:
            m = ASSIGN.fullmatch(words[0][0])
            if not m or (words[0][1] is not None and words[0][1] <= len(m.group(1))):
                break
            names.append(m.group(1))
            env[m.group(1)] = "$" + m.group(1) if m.group(2) else m.group(3)
            words = words[1:]
        if not words:
            for name in names:
                self.assign(name, env[name])
            return
        raw = [w for w, _ in words]
        c = Cmd(raw, env, self.cwd, self.is_sure(), self.loop > 0, self.repo_exported or "GH_REPO" in names)
        texts = c.words
        c.there = self.exists(self.cwd)
        if texts[0] in self.root.funcs and texts[0] not in self.calls:
            self.root.called.add(texts[0])
            f = Shell(self.root.funcs[texts[0]], self.cwd, self)
            f.params, f.calls, f.env = texts[1:], self.calls + (texts[0],), dict(env)
            f.run()
            self.adopt(f)
            self.shaky = True
            return
        self.root.cmds.append(c)
        self.effects(c, holder)
        ok = {"cd": self.sure, "mkdir": has_flag(texts[1:], "p", "--parents"), "rm": has_flag(texts[1:], "f", "--force")}
        self.shaky = self.shaky or not ok.get(c.name, c.name in BENIGN)

    def assign(self, name: str, val: str):
        """if の中や && の後ろの代入は、飛ばされることがある。前と値が変わるなら、読めない変数として扱う。"""
        old = self.env.get(name, os.environ.get(name))
        maybe = self.block > 0 or self.link in ("&&", "||")
        self.env[name] = "$" + name if maybe and old not in (None, val) else val

    def exists(self, p: str) -> bool:
        r = self.root
        if p in r.created:
            return True
        return not any(p == x or p.startswith(x + "/") for x in r.removed) and os.path.isdir(p)

    def effects(self, c: Cmd, holder: dict):
        """後ろのコマンドに効くこと（cd・変数・フォルダとリモートを作る）と、文字列で渡したコマンド。"""
        r, args = self.root, c.words[1:]
        at = lambda p: os.path.normpath(os.path.join(c.cwd, p))  # noqa: E731
        if c.name.startswith("$") or (c.name == "git" and git_parts(c)[1].startswith("$")) or (
                c.name == "gh" and gh_parts(c)[0][:1] != ["api"] and any(p.startswith("$") for p in gh_parts(c)[0])):
            r.opaque = True
        if c.name in SHELLS:
            i, code, stdin = 0, False, False
            while i < len(args) and args[i][:1] in ("-", "+"):
                short = args[i] if not args[i].startswith("--") else ""
                code, stdin = code or "c" in short, stdin or "s" in short
                i += 2 if short[-1:] in ("o", "O") else 1  # -euo pipefail の pipefail
            if code:
                if i < len(args):
                    self.nested(args[i], args[i + 2:], shell=c)
                return
            # スクリプトのファイルがなければ、標準入力（heredoc・<<<・パイプ）を動かす
            holder["shell"] = c if stdin or i >= len(args) else None
            if holder["shell"] and "here" in holder:
                self.nested(holder["here"], shell=c)
            elif holder["shell"] and self.link in ("|", "|&"):
                r.opaque = True
        elif c.name == "find":
            k = next((n for n, a in enumerate(args) if a[:1] in ("-", "(", "!") and a not in ("-H", "-L", "-P")), len(args))
            dirs = [a for a in args[:k] if not a.startswith("-")] or ["."]
            while k < len(args):
                if args[k] not in ("-exec", "-execdir", "-ok", "-okdir"):
                    k += 1
                    continue
                end = next((n for n in range(k + 1, len(args)) if args[n] == ";" or (args[n] == "+" and args[n - 1] == "{}")), len(args))
                for d in dirs:  # {} は、探すフォルダの中のどれか
                    inner = [(a.replace("{}", os.path.join(d, "…")), 0) for a in args[k + 1:end]]
                    if inner:
                        self.simple(inner, {})
                k = end + 1
        elif c.name == "trap":
            if args and args[0] not in ("", "-", "-p", "-l"):
                self.nested(args[0])
        elif c.name == "shift":
            n = int(args[0]) if args and args[0].isdigit() else 1
            self.params = self.params[n:] if self.params is not None else None
        elif c.name == "eval":
            self.adopt(self.nested(" ".join(args)))
        elif c.name in ("source", "."):
            self.sure, self.sure_chain = False, None  # 中で cd するかもしれない
            r.opaque = r.opaque or any(a.startswith("$") for a in args[:1])
        elif c.name in ("export", "declare", "local", "readonly", "typeset"):
            for a in args:
                m = ASSIGN.fullmatch(a)
                if m:
                    self.assign(m.group(1), m.group(3))
                if (m[1] if m else a) == "GH_REPO":
                    self.repo_exported = (c.name == "export" and "-n" not in args and not self.block
                                          and self.link not in ("&&", "||") and not (m and m[2]))
        elif c.name == "unset":
            for a in positional(args):
                self.env[a] = "$" + a
                if a == "GH_REPO":
                    self.repo_exported = False
        elif c.name == "read":
            for a in positional(args, "adnNptu"):
                self.env[a] = "$" + a
        elif c.name in ("cd", "pushd"):
            target = next((a for a in args if a == "-" or not a.startswith("-")), os.path.expanduser("~"))
            target = "$OLDPWD" if target == "-" else target
            based = os.path.isabs(target) or c.sure
            skippable = self.link in ("||", "|", "|&") or (self.link == "&&" and self.shaky) or self.block > 0
            self.cwd = at(target)
            self.sure = based and not skippable and "$" not in self.cwd and self.exists(self.cwd)
            self.sure_chain = self.chain if based else None
        elif c.name == "popd":
            self.cwd, self.sure, self.sure_chain = "$OLDPWD", False, None
        elif c.name == "mkdir":
            for p in map(at, positional(args, "m")):
                while p not in r.created and p != "/":
                    r.created.add(p)
                    p = os.path.dirname(p)
                    if self.exists(p):
                        break
        elif c.name == "rm":
            for p in map(at, positional(args)):
                r.removed.append(p)
                r.created = {x for x in r.created if x != p and not x.startswith(p + "/")}
        elif c.name == "git":
            self.git_effects(c)

    def git_effects(self, c: Cmd):
        r = self.root
        path, sub, args, opts = git_parts(c)
        at = lambda p: os.path.normpath(os.path.join(path, p))  # noqa: E731
        if sub == "init":
            pos = positional(args, "b", ("--initial-branch", "--template", "--separate-git-dir", "--object-format"))
            r.created.add(at(pos[0]) if pos else path)
        elif sub == "clone":
            pos = clone_positional(args)
            if pos:
                d = at(clone_dest(pos))
                r.created.add(d)
                r.remotes.append((d, "origin", at(pos[0]) if is_local(pos[0]) else pos[0]))
            r.tainted = r.tainted or "-o" in args or "--origin" in args or "-c" in args or "--config" in args
        elif sub == "remote" and args:
            pos = positional(args[1:], "tm")
            if args[0] in ("add", "set-url") and len(pos) >= 2:
                # サブフォルダで打っても、リポジトリ全体の設定が変わる（PR #17 のレビューの R5）
                top = git_out(path, "rev-parse", "--show-toplevel") if self.exists(path) and path not in r.created else None
                r.remotes.append((top or path, pos[0], pos[1]))
            elif args[0] in ("add", "set-url", "rename"):
                r.tainted = True
        elif sub == "config" and re.search(r"url|remote|push|include", " ".join(args), re.I):
            r.tainted = True


@functools.lru_cache(maxsize=16)
def parse(cmd: str, cwd: str) -> Shell | None:
    """読み取れなければ None。"""
    try:
        sh = Shell(cmd, cwd or "/")
        sh.run()
        if sh.mute:
            raise Unreadable("関数の { が閉じていない")
        for name, body in list(sh.funcs.items()):
            if name not in sh.called:  # 呼んだ所が読めない関数は、動くものとして読む
                f = Shell(body, cwd or "/", sh)
                f.calls = (name,)
                f.run()
        return sh
    except Unreadable:
        return None


def commands(cmd: str, cwd: str, *names: str) -> list[Cmd]:
    sh = parse(cmd, cwd)
    return [c for c in (sh.cmds if sh else []) if not names or c.name in names]


# git clone の、値を取るオプション（git_effects と check_copy_skill で使う。git 2.54 の help）
CLONE_VALUES = ("--branch", "--origin", "--depth", "--config", "--reference", "--reference-if-able", "--template",
                "--separate-git-dir", "--jobs", "--filter", "--upload-pack", "--shallow-since", "--shallow-exclude",
                "--bundle-uri", "--server-option", "--revision", "--ref-format")


def clone_positional(args: list[str]) -> list[str]:
    """git clone の位置引数（リポジトリ、置き先）。"""
    return positional(args, "bocuj", CLONE_VALUES)


def clone_dest(pos: list[str]) -> str:
    """git clone の置き先。書かなければ、リポジトリの名前から .git を外したもの。"""
    return pos[1] if len(pos) > 1 else re.sub(r"\.git$", "", os.path.basename(pos[0].rstrip("/")))


def git_parts(c: Cmd, start: str | None = None) -> tuple[str, str, list[str], list[str]]:
    """git のコマンドの (フォルダ, サブコマンド, 引数, git 自体のオプション)。"""
    path, opts, w, i = start or c.cwd, [], c.words, 1
    while i < len(w) and w[i].startswith("-"):
        opts.append(w[i])
        if w[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"):
            i += 1
            val = w[i] if i < len(w) else ""
            if w[i - 1] == "-C":
                path = os.path.normpath(os.path.join(path, val))
            opts.append(val)
        i += 1
    return path, w[i] if i < len(w) else "", w[i + 1:], opts


def git_sure(c: Cmd) -> bool:
    """git が動くフォルダが確かか。cd が確かでも、-C で絶対パスを渡しても確か。"""
    opts = git_parts(c)[3]
    return c.sure or ("-C" in opts and os.path.isabs(opts[opts.index("-C") + 1]))


# 一時の場所：消しても、送っても、外には出ない。最後はレビュー役の worktree
TEMP = [r"^(?:/private)?/tmp(?:/|$)", r"^(?:/private)?/var/folders/", r"/scratchpad(?:/|$)",
        r"/\.claude/worktrees/agent-[^/]+(?:/|$)"]


def in_temp(path: str) -> bool:
    return "$" not in path and any(re.search(t, path) for t in TEMP)


def is_local(url: str) -> bool:
    """手元のパスか（https://・ssh://・git@host: ではないか）。"""
    return "$" not in url and (url.startswith("file://") or not ("://" in url or re.match(r"[^/]*:", url)))


# ---------- heredoc の区切りの重なり ----------

HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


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
    for c in commands(cmd, "/", "herdr-core", "hc"):
        if c.name == "herdr-core" and c.words[1:2] == ["hold"]:
            return ("claude の中から herdr-core を起動しない。claude の環境変数を引き継ぎ、"
                    "アプリで開く claude の会話が保存されなくなる。ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
        if c.name == "hc" and len(c.words) > 1 and not running():
            return ("herdr-core が動いていない。hc は core がないと自分で起動してしまう。"
                    "自分では起動せず、ユーザーに Herdr アプリを開いてもらう（CLAUDE.md）。")
    return None


# ---------- gws を打つ場所 ----------
# CLAUDE.md「gws」：/tmp や scratchpad で打つと既定のアカウントになる

GWS_TMP = r"^(?:/private)?/tmp(?:/|$)|/scratchpad(?:/|$)"


def check_gws(cmd: str, cwd: str) -> str | None:
    for c in commands(cmd, cwd, "gws"):
        # 設定ディレクトリを渡していれば、場所に関係なくそのアカウントで動く（gws/readme.md）
        if len(c.words) > 1 and "GOOGLE_WORKSPACE_CLI_CONFIG_DIR" not in c.env and re.search(GWS_TMP, c.cwd):
            return (f"gws を {c.cwd} で打とうとしている。gws はカレントディレクトリの mise.local.toml でアカウントを決めるので、"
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
    for c in commands(cmd, cwd, "git"):
        path, sub, args, _ = git_parts(c)
        new = {"switch": ("-c", "-C", "--create", "--force-create"), "checkout": ("-b", "-B")}.get(sub, ())
        # 一時の場所に作った試しのリポジトリでは、ふつうに切ってよい（2026-12-04）。
        # 行き先があれば、手前の clone などが失敗することまでは考えない（聞くのではなく止めるので、誤って止めるほうが困る）
        sure = git_sure(c) or c.there
        if any(a in new for a in args) and not (in_temp(path) and sure) and main_checkout(path if sure else cwd):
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
    for c in commands(cmd, "/", "brew"):
        args = c.words[2:]
        if c.words[1:2] not in (["install"], ["reinstall"]) or "--cask" in args:
            continue
        for n in positional(args):
            for d in [resolve(n), *deps(n)]:
                for pat, owner, hint in MANAGED:
                    if re.fullmatch(pat, d):
                        hits.append(f"{n} が {d} を入れる（{owner} で管理している。{hint}）")
    if hits:
        return ("brew で入れると、ほかで管理している言語が入る：" + "、".join(dict.fromkeys(hits))
                + "。入れる前にユーザーに伝え、別の入れ方を提案する（CLAUDE.md）。")
    return None


# ---------- 後回しにしたレビュー ----------

WORKTREES_ROOT = os.path.expanduser("~/.herdr/worktrees")
REVIEW_MARKER = "REVIEW-PENDING.md"


def herdr_markers():
    """<repo>/<branch> の branch に / が入ることもあるので、根から 4 階層まで見る。"""
    root = os.path.normpath(WORKTREES_ROOT)
    for path, dirs, files in os.walk(root):
        if REVIEW_MARKER in files:
            marker = os.path.join(path, REVIEW_MARKER)
            if os.path.isfile(marker):
                yield marker
        if path.count(os.sep) - root.count(os.sep) >= 4:
            dirs.clear()


def other_pr_repo(directory: str, target: str) -> bool:
    """すべての remote の URL が読め、宛先がどれとも違うときだけ通す。"""
    name = r"[\w.-]+/[\w.-]+"
    dest = re.fullmatch(rf"(?:github\.com/)?({name})", target, re.I)
    if not dest:
        return False
    remotes = git_out(directory, "remote")
    if not remotes:
        return False
    repo = dest[1].lower().removesuffix(".git")
    for remote in remotes.splitlines():
        for flags in ((), ("--push",)):
            urls = git_out(directory, "remote", "get-url", "--all", *flags, "--", remote)
            if not urls:
                return False
            for url in urls.splitlines():
                source = re.fullmatch(rf"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)({name})/?", url, re.I)
                if not source or source[1].lower().removesuffix(".git") == repo:
                    return False
    return True


def pr_target(c: Cmd, args: list[tuple[str, str]]) -> str:
    # PR の URL、明示したリポジトリ、環境変数の順に見る。
    for key, value in args:
        if not key and "://" in value:
            url = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/\d+/?", value, re.I)
            return url[1] if url else ""
    for key, value in reversed(args):
        if key in ("-R", "--repo"):
            return value
    return c.env.get("GH_REPO", os.environ.get("GH_REPO", "")) if c.repo_exported else ""


def pr_arguments(c: Cmd, action: str):
    """値を取るオプションは次の語が - で始まっても値として消費する。"""
    values = ("--repo", "--head", "--base", "--title", "--body", "--body-file", "--template",
              "--assignee", "--label", "--milestone", "--project", "--reviewer", "--recover", "--attach",
              "--author-email", "--subject", "--match-head-commit")
    words = iter(c.words[1:])
    for word in words:
        if word == "--":
            for value in words:
                yield "", value
            break
        if not word.startswith("-"):
            yield "", word
        elif word.startswith("--"):
            key, sep, value = word.partition("=")
            yield key, value if sep else next(words, "") if key in values else "true"
        else:
            for i, letter in enumerate(word[1:], 2):
                if letter in GH_VALUES.get(action, "R"):
                    yield "-" + letter, word[i:].removeprefix("=") if word[i:] else next(words, "")
                    break
                key = "--help" if letter == "h" else "-" + letter
                if word[i:i + 1] == "=":
                    yield key, word[i + 1:]
                    break
                yield key, "true"


def review_cwd_known(c: Cmd) -> bool:
    return c.sure and os.path.isabs(c.cwd) and "$" not in c.cwd and os.path.isdir(c.cwd)


def review_roots(c: Cmd, cwd: str):
    # popd 後の $OLDPWD などは、フックのプロセスの位置を基準に解決しない。
    path = c.cwd if os.path.isabs(c.cwd) else cwd
    paths = [path] if review_cwd_known(c) else [cwd, path]
    for directory in c.env_dirs:
        path = os.path.join(path, directory)
        paths.append(path)
    for path in dict.fromkeys(paths):
        # mkdir で作る予定の場所も、フックが動く時点ではまだない。
        if not os.path.isabs(path):
            continue
        while not os.path.isdir(path) and path != os.path.dirname(path):
            path = os.path.dirname(path)
        yield path


def worktree_paths(directory: str) -> list[str] | None:
    listing = git_out(directory, "worktree", "list", "--porcelain", "-z")
    if not listing:
        return None
    paths = []
    for record in listing.split("\0\0"):
        path = record.partition("\0")[0].removeprefix("worktree ")
        if os.path.isabs(path):  # 末尾の空レコードも除く
            paths.append(path)
    return paths


def review_markers(directory: str):
    paths = worktree_paths(directory)
    if paths is None:
        # 一覧が取れなくても、今の worktree の印は見る。
        top = git_out(directory, "rev-parse", "--show-toplevel")
        if not top:
            return
        paths = [top]
    for path in paths:
        marker = os.path.join(path, REVIEW_MARKER)
        if os.path.isfile(marker):
            yield marker


PR_MUTATIONS = ("createPullRequest", "mergePullRequest", "markPullRequestReadyForReview", "enablePullRequestAutoMerge")


def graphql_review_pending(c: Cmd, written: set[str], fields: dict, file: str | None) -> str | None:
    """PR を進める操作があるなら "mutation"、本文が読めなければ "unreadable"、そうでなければ None。"""
    query = fields.get("query", "")
    if file or isinstance(query, FromFile):
        name = file or query
        # 標準入力や、このコマンドの中で書き換えるファイルは読めない。
        if name == "-" or "$" in name:
            return "unreadable"
        if not os.path.isabs(name) and not review_cwd_known(c):
            return "unreadable"
        path = os.path.join(c.cwd, *c.env_dirs, name)
        if "$" in path or os.path.normpath(path) in written or not os.path.isfile(path):
            return "unreadable"
        try:
            limit = 1024 * 1024  # フックで巨大なファイルを読み切らない
            with open(path, encoding="utf-8") as f:
                query = f.read(limit + 1)
            if len(query) > limit:
                return "unreadable"
            if file:  # --input はリクエスト全体の JSON、-F query=@... はクエリそのもの
                body = json.loads(query)
                if not isinstance(body, dict) or not isinstance(body.get("query"), str):
                    return "unreadable"
                query = body["query"]
        except (OSError, ValueError, RecursionError):
            return "unreadable"
    elif query.lstrip().startswith(("$", "__HEREDOC__")):
        return "unreadable"
    return "mutation" if any(action in query for action in PR_MUTATIONS) else None


def review_targets(c: Cmd, written: set[str]) -> tuple[str, str | None, bool] | None:
    """(手元の宛先, フックの cwd と Herdr 配下で照合する宛先, Herdr 配下も探すか)。空文字は全件、None は調べない。"""
    pick, _, _ = gh_parts(c)
    if pick[:1] == ["api"]:
        method, end, fields, file = api_parts(c)
        if method in ("GET", "HEAD"):
            return None
        end = end.partition("?")[0].strip("/").removeprefix("https://api.github.com/")
        if end == "graphql":
            kind = graphql_review_pending(c, written, fields, file)
            if kind is None:
                return None
            # 本文が読めないときは関係のないリポジトリを止めないよう、Herdr 配下の印には当てはめない。
            return "", "", kind == "mutation"
        if method == "PUT":
            match = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls/(?:\d+|\$[^/]+|\{\})/merge", end)
        elif method == "POST":
            match = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls", end)
        else:
            return None
        if not match:
            return None
        target = match[1]
        if "{owner}" in target or "{repo}" in target:
            return "", None, True
        return target, target, True
    if pick not in (["pr", "create"], ["pr", "new"], ["pr", "ready"], ["pr", "merge"]):
        return None
    args = list(pr_arguments(c, pick[1]))
    options = dict(args)
    if (options.get("--help") == "true"
            or pick[1] == "ready" and options.get("--undo") == "true"
            or pick[1] == "merge" and options.get("--disable-auto") == "true"):
        return None
    target = pr_target(c, args)
    # create は宛先が別でも手元の変更が PR になる。逆に別の場所から --head で作ることもある。
    local = "" if pick[1] in ("create", "new") else target
    return local, target or None, True


def check_review_pending(cmd: str, cwd: str) -> str | None:
    markers = set()
    sh = parse(cmd, cwd)
    for c in commands(cmd, cwd, "gh"):
        targets = review_targets(c, sh.written)
        if targets is None:
            continue
        local, target, search_herdr = targets
        roots = list(review_roots(c, cwd))
        for directory in roots:
            found = list(review_markers(directory))
            if found and not other_pr_repo(directory, local):
                markers.update(found)
        if not review_cwd_known(c):
            target = local  # 手元のリポジトリも特定できない
        elif target is None:
            continue
        else:
            # 宛先が書いてある（または graphql で絞れない）ときは、cd 先が確かでもフックの cwd のリポジトリの印も宛先と照合する。
            norm_cwd = os.path.normpath(cwd)
            if os.path.isabs(norm_cwd) and os.path.isdir(norm_cwd) and norm_cwd not in {os.path.normpath(r) for r in roots}:
                found = list(review_markers(norm_cwd))
                if found and not other_pr_repo(norm_cwd, target):
                    markers.update(found)
        if not search_herdr:
            continue
        for marker in herdr_markers():
            if marker not in markers and not other_pr_repo(os.path.dirname(marker), target):
                markers.add(marker)
    if markers:
        return ("\n".join(sorted(markers)) + "\n後回しのレビューがあるあいだは、このリポジトリの PR の作成・ready・マージは止まる。"
                "印のレビューを済ませ、その件を消してから打ち直す。")
    return None


def check_worktree_remove(cmd: str, cwd: str) -> str | None:
    """印は Git が無視するため、--force がなくても worktree と一緒に消えてしまう。"""
    markers = set()
    for c in commands(cmd, cwd, "git"):
        base, sub, args, _ = git_parts(c, os.path.join(c.cwd, *c.env_dirs))
        if sub != "worktree" or args[:1] != ["remove"]:
            continue
        for name in positional(args[1:]):
            path = os.path.join(base, name)
            if "$" in path or not os.path.isabs(path) or (not os.path.isabs(name) and not git_sure(c)):
                markers.update(herdr_markers())
                continue
            real = os.path.realpath(path)
            marker = os.path.join(real, REVIEW_MARKER)
            if os.path.isfile(marker):
                markers.add(marker)
            elif not os.path.isabs(name):
                # パスが worktree に当たらなければ、git は末尾一致（os.sep 区切り）で worktree を探す。
                trees = worktree_paths(base)
                if trees is None:
                    if not os.path.exists(path):
                        markers.update(herdr_markers())
                    continue
                real_trees = [os.path.realpath(t) for t in trees]
                if real in real_trees:
                    continue
                parts = [p for p in name.split(os.sep) if p]
                if not parts:
                    continue
                # Git の末尾一致に合わせる。設定を読めないときも、印を見落とさないよう大小を区別しない。
                ignorecase = git_out(base, "config", "--bool", "core.ignorecase") != "false"
                if ignorecase:
                    parts = [p.casefold() for p in parts]
                for tree in real_trees:
                    suffix = tree.split(os.sep)[-len(parts):]
                    if ignorecase:
                        suffix = [p.casefold() for p in suffix]
                    if suffix == parts:
                        m = os.path.join(tree, REVIEW_MARKER)
                        if os.path.isfile(m):
                            markers.add(m)
    if markers:
        return ("\n".join(sorted(markers)) + "\n後回しのレビューの印がある worktree は消さない。"
                "印のレビューを済ませ、その件を消してから打ち直す。")
    return None


# ---------- 他人の skill・plugin を入れる ----------
# 他人の skill は claude/skills.txt に書き、setup-agent-skills.sh が SkillSpector で調べてから入れる（readme）。
# その道を通らない入れ方を見る。lemo-opuscar を README のとおり plugin で入れてしまった（2026-12-11）

SKILL_ROUTE = ("claude/skills.txt（非公開のリポジトリなら ~/dotfiles-private/claude/skills.txt）に「owner/repo path/to/skill コミット」の 1 行を足し、./setup-agent-skills.sh で入れる"
               "（入れる前に skillspector scan --no-llm で調べる）")


def check_gh_skill(cmd: str, cwd: str) -> str | None:
    """gh skill install（別名 add）で、一時の場所（--dir）以外へ入れるもの。"""
    for c in commands(cmd, cwd, "gh"):
        pick, args, _ = gh_parts(c)
        if pick[:1] not in (["skill"], ["skills"]) or pick[1:2] not in (["install"], ["add"]):  # add は install の別名
            continue
        d = flag(args, "--dir")
        if d and in_temp(os.path.normpath(os.path.join(c.cwd, d))):
            continue  # 中身を見る・調べるために、一時の場所へ入れる
        return f"gh skill install で直接入れない。{SKILL_ROUTE}。"
    return None


def check_gh_skill_update(cmd: str, cwd: str) -> str | None:
    """gh skill update で、~/.claude/skills の中身を書き換えるもの（--dry-run と、一時の場所の --dir は除く）。"""
    for c in commands(cmd, cwd, "gh"):
        pick, args, _ = gh_parts(c)
        if pick[:1] not in (["skill"], ["skills"]) or pick[1:2] != ["update"] or {"--help", "-h"} & set(args):
            continue
        if flag(args + ["true"], "--dry-run") not in (None, "false") or "--dry-run" in args:
            continue
        d = flag(args, "--dir")
        if d and in_temp(os.path.normpath(os.path.join(c.cwd, d))):
            continue
        return ("gh skill update は、更新した中身を SkillSpector で調べ直さない。先に --dry-run で何が変わるかを見て、"
                "更新したら、その skill に skillspector scan --no-llm ~/.claude/skills/<名前> をかけ、結果をユーザーに見せる。"
                "--unpin で固定を外すと、claude/skills.txt の版とずれる。")
    return None


SKILLS_DIR = os.path.expanduser("~/.claude/skills")
# 自作の skill。公開のものは setup-agent-skills.sh が、非公開のものはそのリポジトリの CLAUDE.md の手順で手でリンクする
OWN_SKILLS = tuple(os.path.expanduser(f"~/Documents/personal/{r}/skills") for r in ("personal-agent-skills", "personal-agent-skills-private"))


def in_own_skill(path: str) -> bool:
    """path（まだなくてよい）の、今あるところまでのリンクをたどった先が、自作の skill のリポジトリの中か。"""
    head, tail = path, ""
    while head != os.path.dirname(head) and not os.path.exists(head):
        head, tail = os.path.dirname(head), os.path.join(os.path.basename(head), tail)
    real = os.path.join(os.path.realpath(head), tail)
    return any(real.startswith(os.path.realpath(o) + os.sep) for o in OWN_SKILLS)


def check_copy_skill(cmd: str, cwd: str) -> str | None:
    """git clone・gh repo clone・cp・mv・rsync・ln で、~/.claude/skills の中へ直接置くもの（自作の skill へのリンクは除く）。"""
    at = lambda c, base, a: os.path.normpath(os.path.join(base, os.path.expanduser(a)))
    inside = lambda p: p == SKILLS_DIR or p.startswith(SKILLS_DIR + os.sep)
    for c in commands(cmd, cwd, "git", "gh", "cp", "mv", "rsync", "ln"):
        if c.name == "gh":
            pick, args, _ = gh_parts(c)
            if pick[:2] != ["repo", "clone"]:
                continue
            pos = positional(args[:args.index("--")] if "--" in args else args)  # -- の後ろは git clone のオプション
            if not pos:
                continue
            base, dest, srcs = c.cwd, pos[1] if len(pos) > 1 else os.path.basename(pos[0].rstrip("/")).removesuffix(".git"), []
        elif c.name == "git":
            base, sub, args, _ = git_parts(c)
            if sub != "clone":
                continue
            pos = clone_positional(args)
            if not pos:
                continue
            dest = clone_dest(pos)
            srcs = []
        else:
            base, args = c.cwd, c.words[1:]
            pos = positional(args, "tSe" if c.name != "ln" else "t", ("--target-directory", "--suffix", "--rsh"))
            dest = flag(args, "-t", "--target-directory") or (pos[-1] if len(pos) > 1 else None)
            if c.name == "ln" and len(pos) == 1 and not dest:
                dest = "."  # ln は、置き先を書かなければ今のフォルダに置く
            srcs = [a for a in pos if a != dest]
            if not dest:
                continue
        if "$" in dest:
            continue
        # 置き先がフォルダなら、元はその中に元の名前で入る（cp -r /tmp/r/skills ~/.claude）。
        # rsync で元が / で終わるなら、元の中身が置き先に入る（rsync -a /tmp/r/.claude/ ~/.claude/）
        d = at(c, base, dest)
        targets = [d]
        for x in srcs:
            if c.name == "rsync" and x.endswith("/"):
                targets += [SKILLS_DIR] if SKILLS_DIR.startswith(d + os.sep) else []
            elif "$" not in x:
                targets.append(os.path.join(d, os.path.basename(x.rstrip("/"))))
        if not any(inside(p) for p in targets):
            continue
        if in_own_skill(at(c, base, dest)):
            continue  # 自作の skill へのリンクの先（実体は自作のリポジトリ）に書く
        if c.name in ("cp", "mv", "rsync") and srcs and all("$" not in x and inside(at(c, base, x)) for x in srcs):
            continue  # ~/.claude/skills の中から中へ（バックアップ・片付け）。外から新しく入れていない
        if c.name == "ln" and srcs:
            # ln -s の相対パスは、リンクを置くフォルダから解決される（置き先が今あるフォルダなら、その中に置く）
            d = at(c, base, dest)
            link_dir = d if dest.endswith("/") or (os.path.isdir(d) and not os.path.islink(d)) else os.path.dirname(d)
            src_base = link_dir if has_flag(c.words[1:], "s", "--symbolic") else base
            if all(at(c, src_base, s).startswith(tuple(o + os.sep for o in OWN_SKILLS)) for s in srcs):
                continue  # 自作の skill へのリンク
        return (f"~/.claude/skills に直接置かない（{c.name}）。他人の skill なら、{SKILL_ROUTE}。"
                f"自作の skill なら、{OWN_SKILLS[0]} に置いて ./setup-agent-skills.sh でリンクする"
                f"（非公開のものは {OWN_SKILLS[1]} に置き、ln -s でリンクする）。")
    return None


def check_npx_skills(cmd: str, cwd: str) -> str | None:
    """npx skills add（vercel の skills CLI。README によく書かれている）。bunx・pnpm dlx も同じ。"""
    for c in commands(cmd, cwd, "npx", "bunx", "pnpx", "pnpm"):
        w = [x for x in c.words[1:] if not x.startswith("-")]
        if c.name == "pnpm":
            if w[:1] != ["dlx"]:
                continue
            w = w[1:]
        if w[:1] and (w[0] == "skills" or w[0].startswith("skills@")) and w[1:2] in (["add"], ["install"], ["i"]):
            return f"npx skills add で直接入れない。{SKILL_ROUTE}。"
    return None


def check_plugin(cmd: str, cwd: str) -> str | None:
    """claude plugin install・update・claude plugin marketplace add。"""
    for c in commands(cmd, cwd, "claude"):
        # 前にグローバルのフラグ（--settings x.json など、値を取るものも）があるので、plugin の語から後ろを見る
        i = next((k for k, x in enumerate(c.words[1:], 1) if x in ("plugin", "plugins")), None)
        if i is None:
            continue
        if {"--help", "-h"} & set(c.words[i:]):
            continue  # 使い方を見るだけ
        w = [x for x in c.words[i:] if not x.startswith("-")]
        sub = w[:3] if w[1:3] == ["marketplace", "add"] else w[:2]
        # update も、調べていない中身が入る（enable は入れたものを戻すだけで、中身は install のときに聞いている）
        if w[1:2] in (["install"], ["i"], ["update"]) or w[1:3] == ["marketplace", "add"]:
            return (f"他人の plugin を入れる・更新する（{' '.join(sub)}）。skill だけなら plugin でなく、{SKILL_ROUTE}。"
                    "hooks などがあって plugin でしか入れられないなら、先に clone して skillspector scan --no-llm をかけ、結果をユーザーに見せる。")
    return None


# ---------- rm の消し先 ----------
# settings の Bash(rm *) の代わり：消し先が一時の場所なら聞かず、それ以外なら消し先を並べて聞く（2026-12-04）

def in_git(path: str) -> bool:
    p = path
    while p and not os.path.isdir(p):
        p = os.path.dirname(p)
    r = subprocess.run(["git", "-C", p or "/", "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    return r.returncode == 0


# 作り直せる生成物。gitignore されていて、名前がこれに当たるものだけを「戻せる」とみなす
# （.env や mise.local.toml も gitignore されているが、作り直せないので入れない）
REGENERABLE = re.compile(r"(?:node_modules|\.wrangler|dist|build|out|\.next|\.nuxt|\.svelte-kit|\.turbo|\.cache|"
                         r"\.parcel-cache|\.vite|coverage|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|"
                         r"\.venv|target|\.gradle|DerivedData|.*\.tmp(?:\..*)?|.*\.pyc)")


def git_run(path: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)


def reversible(p: str) -> bool:
    """消しても戻せるか：作り直せる生成物（gitignore 済み）か、コミット済みで変更のないものか。
    pstack の「元に戻せる作業は聞かない」に合わせた（2026-12-11）。読めないときは戻せないとみなす。"""
    if not os.path.lexists(p) or os.path.islink(p):
        return False
    d = p if os.path.isdir(p) else os.path.dirname(p)
    top = git_run(d, "rev-parse", "--show-toplevel")
    if top.returncode:
        return False
    root = os.path.realpath(top.stdout.strip())
    real = os.path.realpath(p)
    if real == root or os.path.exists(os.path.join(real, ".git")) or not real.startswith(root + os.sep):
        return False  # リポジトリそのもの・入れ子のリポジトリ（.git ごと消える）
    rel = os.path.relpath(real, root)
    parts = rel.split(os.sep)
    # 名前が当たった部分までのパス（tools/build）そのものが無視されているときだけ、作り直せる生成物とみなす
    if any(REGENERABLE.fullmatch(part) and git_run(root, "check-ignore", "-q", os.path.join(*parts[:i + 1])).returncode == 0
           for i, part in enumerate(parts)):
        return True
    tracked = git_run(root, "ls-files", "--", rel)
    status = git_run(root, "status", "--porcelain", "--ignored", "--", rel)
    return bool(tracked.stdout.strip()) and tracked.returncode == 0 and status.returncode == 0 and not status.stdout.strip()


class SessionMade:
    """このセッションで作ったファイルか（2026-12-11、ユーザーが「聞かなくていい」と決めた）。
    作ったとみなすのは、git で管理しておらず、作られた時刻がセッションの始まりより後で、作った証拠があるもの。
    証拠は、Write が「新しく作った」と返したパスと、成功した Bash の書き込み先（> のリダイレクト・touch・mkdir・tee・
    cp と mv の行き先・git clone の行き先）だけ。名前が出てきただけのもの、Edit や sed -i で書き換えただけのもの
    （作られた時刻は新しくなる）、失敗・拒否した呼び出しは数えない（レビュー R1）。
    始まりは、セッションの最初か、最後にコンパクションした時刻の遅いほう（要約で中身を覚えていないものは数えない）。
    フォルダは、フォルダそのものを作った証拠があり、中身が全部始まりより後に作られたときだけ。会話の記録は、要るときに 1 回だけ読む。"""

    def __init__(self, transcript: str | None, tool_use_id: str | None = None):
        self.transcript, self.tool_use_id, self.loaded = transcript, tool_use_id, False
        self.start, self.created, self.first = None, set(), {}  # first：パスを最初に触った操作が「作る」だったか

    def load(self):
        if self.loaded:
            return
        self.loaded = True
        if not self.transcript or not os.path.exists(self.transcript):
            return
        import datetime
        uses, results = [], {}
        with open(self.transcript, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("timestamp") and (self.start is None or e.get("subtype") == "compact_boundary"):
                    try:
                        t = datetime.datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).timestamp()
                        self.start = t if self.start is None else max(self.start, t)
                    except ValueError:
                        pass
                c = (e.get("message") or {}).get("content")
                for b in c if isinstance(c, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and b.get("id") != self.tool_use_id:
                        uses.append((b, e.get("cwd") or "/"))
                    elif b.get("type") == "tool_result":
                        body = b.get("content")
                        if isinstance(body, list):
                            body = " ".join(x.get("text", "") for x in body if isinstance(x, dict))
                        results[b.get("tool_use_id")] = (bool(b.get("is_error")), str(body or ""))
        for b, cwd in uses:
            error, body = results.get(b.get("id"), (True, ""))  # 結果のないもの（途中で止まった）は数えない
            if error:
                continue
            inp, name = b.get("input") or {}, b.get("name")
            if name in ("Edit", "MultiEdit", "NotebookEdit") and (inp.get("file_path") or inp.get("notebook_path")):
                self.first.setdefault(os.path.normpath(inp.get("file_path") or inp.get("notebook_path")), False)
            elif name == "Write" and inp.get("file_path"):
                self.first.setdefault(os.path.normpath(inp["file_path"]), body.lstrip().startswith("File created successfully"))
            elif name == "Bash":
                made, edited = self.bash_effects(inp.get("command", ""), cwd)
                for p in edited:  # 同じコマンドで作って書き換えたものは、作っていない側に倒す
                    self.first.setdefault(p, False)
                for p in made:
                    self.first.setdefault(p, True)
        # 最初に触った操作が「作る」だったものだけ。前からあるファイルを Edit・上書き・sed -i で書き換えると作られた時刻が新しくなるので、
        # そのあとに >> や touch で書いても、作ったとはみなさない（4 回目の確かめ役の指摘）
        self.created = {p for p, v in self.first.items() if v}

    @staticmethod
    def bash_effects(cmd: str, cwd: str) -> tuple[set[str], set[str]]:
        """Bash のコマンドが (作ったパス, 書き換えたパス)。"""
        sh = parse(cmd, cwd)
        if not sh:
            return set(), set()
        made, edited = {p for p in sh.written if p != "/dev/null"}, set()
        at = lambda c, a: os.path.normpath(os.path.join(c.cwd, os.path.expanduser(a)))
        for c in sh.cmds:
            args = [a for a in positional(c.words[1:]) if "$" not in a]
            if c.name in ("touch", "mkdir", "tee"):
                made |= {at(c, a) for a in args}
                if c.name == "mkdir" and has_flag(c.words[1:], "p", "--parents"):  # 親も作る。前からある親は、作られた時刻で外れる
                    for a in args:
                        p = os.path.dirname(at(c, a))
                        while p not in ("/", os.path.dirname(p)):
                            made.add(p)
                            p = os.path.dirname(p)
            elif c.name in ("cp", "mv") and len(args) >= 2:
                dst = at(c, args[-1])
                made |= {os.path.join(dst, os.path.basename(a)) for a in args[:-1]} if os.path.isdir(dst) else set()
                made.add(dst)
            elif c.name == "sed" and any(w == "-i" or w.startswith(("-i", "--in-place")) for w in c.words[1:]):
                edited |= {at(c, a) for a in args if os.path.isfile(at(c, a))}
            elif c.name == "git" and git_parts(c)[1] == "clone":
                rest = positional(git_parts(c)[2], "bocuj", ("--branch", "--origin", "--depth", "--config", "--reference",
                                                             "--template", "--jobs", "--filter"))
                if rest:
                    made.add(at(c, rest[1]) if len(rest) > 1 else at(c, re.sub(r"\.git$", "", rest[0].rstrip("/").rsplit("/", 1)[-1])))
        return made, edited

    def born_after(self, p: str) -> bool:
        try:
            return os.stat(p).st_birthtime >= self.start
        except (OSError, AttributeError):
            return False

    def __call__(self, p: str) -> bool:
        if not os.path.lexists(p) or os.path.islink(p):
            return False
        self.load()
        p = os.path.normpath(p)
        if self.start is None or p not in self.created or not self.born_after(p):
            return False
        if os.path.isdir(p):
            items = [os.path.join(r, n) for r, ds, fs in os.walk(p) for n in ds + fs]
            if len(items) > 5000 or not all(self.born_after(i) for i in items):
                return False
        d = p if os.path.isdir(p) else os.path.dirname(p)
        tracked = git_run(d, "ls-files", "--", p)
        return not (tracked.returncode == 0 and tracked.stdout.strip())


def rm_targets(cmd: str, cwd: str, made=None) -> list[tuple[str, str]]:
    """rm の消し先ごとに (パス, 説明) を返す。一時の場所のもの、戻せるもの（reversible）、
    このセッションで作ったもの（made。SessionMade）は入れない。"""
    out = []
    for c in commands(cmd, cwd, "rm"):
        if c.xargs:
            out.append(("xargs で渡すもの", "標準入力から来るので読めない"))
        for a in [a for a in positional(c.words[1:]) if not (c.xargs and "{}" in a)]:
            p = os.path.normpath(os.path.join(c.cwd, a))
            if "$" in p:
                out.append((a, "変数の中身が読めない"))
            elif in_temp(p) and not c.sure and not os.path.isabs(a) and not in_temp(os.path.join(cwd, a)):
                out.append((p, f"cd が失敗・省略されると、{os.path.normpath(os.path.join(cwd, a))} を消す"))
            elif not in_temp(p) and not (c.sure and "*" not in a and "?" not in a and (reversible(p) or (made and made(p)))):
                out.append((p,"git のリポジトリの中（コミットしていない変更は戻せない）" if in_git(p) else "git の外（戻せない）"))
    return out


def check_rm(cmd: str, cwd: str, made=None) -> str | None:
    targets = rm_targets(cmd, cwd, made)
    if not targets:
        return None
    return "消すもの：" + "、".join(f"{p}（{why}）" for p, why in targets)


def agent_transcript(d: dict) -> str | None:
    """サブエージェントの中で動いたとき、その会話の記録。transcript_path は、サブエージェントでもメインの記録を指す（2026-12-26）。"""
    main, agent = d.get("transcript_path"), d.get("agent_id")
    if not main or not agent or not re.fullmatch(r"[A-Za-z0-9_-]+", str(agent)):
        return None
    p = os.path.join(re.sub(r"\.jsonl$", "", main), "subagents", f"agent-{agent}.jsonl")
    return p if os.path.isfile(p) else None


def made_by(d: dict):
    """このセッションで作ったものかを見る関数。サブエージェントなら、自分の記録とメインの記録の両方を見る。
    メインが前からあるファイルとして書き換えたものは、サブエージェントが触っても、作ったとはみなさない。"""
    main = SessionMade(d.get("transcript_path"), d.get("tool_use_id"))
    path = agent_transcript(d)
    if not path:
        return main
    own = SessionMade(path, d.get("tool_use_id"))

    def made(p: str) -> bool:
        if main(p):
            return True
        return own(p) and main.first.get(os.path.normpath(p)) is not False
    return made


# ---------- 変更を捨てる git ----------
# settings の Bash(git branch -D*)・Bash(git checkout -- *) の代わり（2026-12-26）。settings の ask は場所や名前を見分けられず、
# サブエージェントの使い終わった worktree を片付けるだけで、確認の画面が 25 時間止めたことがある。

AGENT_BRANCH = re.compile(r"worktree-agent-[0-9a-f]+")  # Agent ツールが、サブエージェントの worktree に付ける名前


def discards_in_temp(c: Cmd) -> bool:
    """git checkout -- の働く作業ツリーが、確かに一時の場所の中か。フォルダが worktree でないと、外側のリポジトリに働くので、一番上で見る。"""
    path, _, _, opts = git_parts(c)
    if (c.words[0] != "git" or c.xargs or c.wrapped or any(k.startswith("GIT_") for k in c.env)  # GIT_DIR などで、別の場所に働く
            or any(o != "-C" and opts[k - 1:k] != ["-C"] for k, o in enumerate(opts))
            or not git_sure(c) or "$" in path or not os.path.isdir(path)):
        return False
    top = git_out(path, "rev-parse", "--show-toplevel")
    return bool(top) and in_temp(os.path.realpath(top))


def check_discard(cmd: str, cwd: str) -> str | None:
    found = []
    for c in commands(cmd, cwd, "git"):
        path, sub, args, _ = git_parts(c)
        if sub == "branch":
            force = has_flag(args, "D", "-D") or (has_flag(args, "d", "--delete") and has_flag(args, "f", "--force"))
            names = positional(args)
            if force and (c.xargs or not names or not all(AGENT_BRANCH.fullmatch(n) for n in names)):
                found.append(f"ブランチ {'・'.join(names) or '（読めない）'} を、マージしていなくても消す")
        elif sub == "checkout" and args[:1] == ["--"] and not discards_in_temp(c):
            found.append(f"{path} の {'・'.join(args[1:]) or '（読めない）'} の、コミットしていない変更を捨てる")
    return "。".join(found) or None


# ---------- 秘密の場所を読むコマンド ----------
# cat などで読むと、中身が会話（API に送られる）と会話の記録に入る。読む前に聞く（2026-12-11、PR #21 のレビュー R16）

READERS = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "sed", "awk", "bat", "xxd", "od", "hexdump",
           "strings", "base64", "nl", "sort", "uniq", "cut", "jq", "yq", "diff", "cmp", "column", "tac", "rev", "fold", "vim", "vi", "nano",
           "paste", "join", "comm"}
SECRET_FILES = [re.compile(x) for x in (
    r"/\.config/cctag/", r"/\.config/gws[^/]*/", r"(?:^|/)client_secret[^/]*\.json$",
    r"(?:^|/)\.env(?:\.(?!example$|sample$|template$|dist$)[^/]+)?$", r"/\.ssh/id_[^/]+(?<!\.pub)$", r"/\.aws/credentials$",
    r"/\.netrc$", r"(?:^|/)credentials\.json$", r"\.(?:pem|p12|key)$", r"/\.config/gh/hosts\.yml$")]
SECRET_DIRS = ["~/.config/cctag", "~/.config/gws", "~/.ssh", "~/.aws", "~/.config/gh"]


def check_git_output(cmd: str, cwd: str) -> str | None:
    """settings の allow にある git diff・log・show でも、--output を付けるとファイルを書く（PR #21 の確かめ役の 4）。
    git は --output を略せないので、--output と --output= だけを見る。"""
    sh = parse(cmd, cwd)
    for c in sh.cmds if sh else []:
        if c.name != "git":
            continue
        _, sub, args, _ = git_parts(c)
        args = args[:args.index("--")] if "--" in args else args
        if sub in ("diff", "log", "show", "whatchanged") and any(a == "--output" or a.startswith("--output=") for a in args):
            return f"git {sub} の --output で、ファイルを書く（上書きする）"
    return None


def check_secret_read(cmd: str, cwd: str) -> str | None:
    import glob
    sh = parse(cmd, cwd)
    if not sh:
        return None
    at = lambda c, a: os.path.normpath(os.path.join(c.cwd, os.path.expanduser(a)))
    paths, named, xargs_read = set(sh.reads), set(), False
    for c in sh.cmds:
        args = [a for a in c.words[1:] if not a.startswith("-") and "$" not in a]
        named |= {at(c, a) for a in args}  # 読むコマンドでなくても、名前に出したもの（ls … | xargs cat の形）
        if c.name in READERS:
            paths |= {at(c, a) for a in args}
            xargs_read = xargs_read or c.xargs
            recursive = c.name == "rg" or (c.name in ("grep", "egrep", "fgrep") and (has_flag(c.words[1:], "r", "--recursive")
                                                                                      or has_flag(c.words[1:], "R", "--dereference-recursive")))
            if recursive and len(args) <= 1:
                paths.add(c.cwd)  # パスを書かないと、今いるフォルダを丸ごと読む
    if xargs_read:
        paths |= named
    paths = {q for p in paths for q in (glob.glob(p) if any(ch in p for ch in "*?[") else [p])}
    dirs = [os.path.expanduser(d) for d in SECRET_DIRS]
    # 本当にあるパスだけを見る（jq のフィルタや grep のパターンを、ファイルと取り違えない。4 回目の確かめ役の指摘）
    hits = sorted(p for p in paths if (os.path.isfile(p) and any(rx.search(p) for rx in SECRET_FILES))
                  or (os.path.isdir(p) and any(d == p or d.startswith(p.rstrip("/") + "/") for d in dirs)))
    if not hits:
        return None
    return f"秘密の値が入っているかもしれない場所を読む：{'、'.join(hits)}。中身が会話と記録に入る"


# ---------- 確認の画面に出す説明 ----------

LABELS = {"rm": "消す", "mkdir": "フォルダを作る", "cd": "移動", "cp": "写す", "mv": "動かす・名前を変える",
          "python3": "Python を動かす", "python": "Python を動かす", "cat": "読む・書き出す", "echo": "出す",
          "ls": "一覧", "grep": "探す", "sed": "置き換える・読む", "head": "読む", "tail": "読む"}


def summarize(cmd: str, cwd: str = "/") -> str:
    """動くコマンドを数えて、日本語で並べる（例：git commit 1 つ、rm（消す）1 つ）。"""
    if parse(cmd, cwd) is None:
        return "読み取れない"
    counts = {}
    for c in commands(cmd, cwd):
        if c.name == "git":
            name = f"git {git_parts(c)[1]}".strip()
        elif c.name == "gh":
            name = " ".join(["gh", *gh_parts(c)[0]]) if gh_parts(c)[0][:1] != ["api"] else "gh api"
        elif c.name in ("brew", "npm", "uv", "mise"):
            name = " ".join([c.name, *[w for w in c.words[1:] if re.fullmatch(r"[a-z][a-z-]*", w)][:1]])
        else:
            name = c.name + (f"（{LABELS[c.name]}）" if c.name in LABELS else "")
        counts[name] = counts.get(name, 0) + 1
    return "、".join(f"{k} {v} つ" for k, v in counts.items())


# ---------- 説明（description）のないコマンド ----------

def needs_description(inp: dict) -> str | None:
    """確認の画面が出るコマンドに、説明がなければ止める。画面が出ないコマンドは見ない
    （メインのセッションでも 5% ほど説明がなく、全部に求めると打ち直しが増えるため。2026-12-04）。"""
    if (inp.get("description") or "").strip():
        return None
    return ("Bash の description（何をするコマンドかの説明）がない。確認の画面には description が出るので、"
            "ユーザーが判断できるよう、日本語で description を付けて打ち直す。")


# ---------- 外へ出すコマンドの説明 ----------
# settings に ask のルールはなく、ここで聞く。ルールがあると、確認の画面にこの説明が出ないため（2026-12-04）

def git_out(path: str, *args) -> str | None:
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def push_args(args: list[str]) -> tuple[list[str], set[str]]:
    """git push の (リモートと refspec, オプション)。-uf のような、まとめた 1 文字も分ける。"""
    pos, flags, repo, i = [], set(), None, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            pos += args[i:]
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            if name in ("--push-option", "--receive-pack", "--exec", "--repo"):
                if not eq:
                    val = args[i] if i < len(args) else ""
                    i += 1
                repo = val if name == "--repo" else repo
            else:
                flags.add(name)
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 1):
                if ch == "o":  # 残りか次の語が、-o の値
                    i += k == len(a) - 1
                    break
                flags.add("-" + ch)
        else:
            pos.append(a)
    return (pos or ([repo] if repo else [])), flags


def push_urls(sh: Shell, c: Cmd) -> list[tuple[str, str]] | None:
    """push の送り先の (URL, 相対パスの基点) の一覧。送り先が変わりうる・読み取れないときは None。
    リポジトリをこのコマンドの中で作るときは、git remote add と git clone の引数を読む。"""
    path, _, args, opts = git_parts(c)
    if sh.tainted or "$" in path or any(k.startswith(("GIT_DIR", "GIT_CONFIG", "GIT_COMMON", "GIT_WORK")) for k in c.env):
        return None
    if any(o != "-C" and opts[k - 1:k] != ["-C"] and o != "--no-pager" for k, o in enumerate(opts)):
        return None  # -c や --git-dir で、送り先が変わりうる
    if not git_sure(c):
        return None  # cd が失敗すると、元のフォルダのリポジトリから送る
    pos, _ = push_args(args)
    remote = pos[0] if pos else None
    if remote and ("/" in remote or ":" in remote or remote.startswith(".")):
        urls = [(remote, path)]
    else:
        top = git_out(path, "rev-parse", "--show-toplevel") or path
        urls = [(u, d) for d, n, u in sh.remotes if d in (path, top) and remote in (None, n)]
        names = [remote] if remote else (git_out(path, "remote") or "").split()
        for n in names:
            urls += [(u, top) for u in (git_out(path, "remote", "get-url", "--push", "--all", n) or "").splitlines()]
    return urls or None


def stays_in_temp(sh: Shell, c: Cmd) -> bool:
    """push の送り先が、全部一時の場所の中のリポジトリか。打つ場所ではなく送り先で見る（/tmp に clone しても GitHub に届く）。"""
    urls = push_urls(sh, c)
    return bool(urls) and all(
        is_local(u) and in_temp(os.path.realpath(os.path.join(base, re.sub(r"^file://", "", u)))) for u, base in urls)


# 確認なしで push してよいリポジトリ：(手元のフォルダ, 送り先の URL)。工数や作業ログを、ほかのセッションも頻繁に書くため（2026-12-07）
TRUSTED_PUSH = [(os.path.expanduser("~/Documents/task-management-data"),
                 re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)QwerTayu/task-management-data(?:\.git)?/?"))]


def trusted_root(path: str) -> str | None:
    """path が、確認なしで push してよいリポジトリの中なら、その手元のフォルダ。"""
    common = git_out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return None
    root = os.path.realpath(os.path.dirname(common) if common.endswith("/.git") else common)
    return next((root for r, _ in TRUSTED_PUSH if root == os.path.realpath(r)), None)


def trusted_push(sh: Shell, c: Cmd) -> bool:
    """このリポジトリから、決めた送り先の main へのふつうの push か。決めた書き方だけを許す（PR #17 のレビュー）。"""
    path, sub, args, opts = git_parts(c)
    if sub != "push" or not plain_git(c):
        return False
    pos, flags = push_args(args)
    if not flags <= {"-q", "--quiet", "-u", "--set-upstream", "-v", "--verbose", "--porcelain", "--no-progress"}:
        return False  # 省略形（--dele・--mirr・--tag）も、許すものに入らないので外れる
    if [p for p in args if not p.startswith("-")] != pos or pos not in ([], ["origin"], *[["origin", r] for r in ("main", "HEAD", "HEAD:main", "main:main")]):
        return False
    root, urls = trusted_root(path), push_urls(sh, c)
    pattern = next((p for r, p in TRUSTED_PUSH if os.path.realpath(r) == root), None)
    if not root or not urls or (pos == [] and git_out(path, "branch", "--show-current") != "main"):
        return False
    return all(pattern.fullmatch(u) for u, _ in urls)


def plain_git(c: Cmd) -> bool:
    """前置き・環境変数・git 自体のオプション（-C のほか）・パス付きの名前・xargs のない git か。"""
    _, _, _, opts = git_parts(c)
    extra = [o for k, o in enumerate(opts) if o not in ("-C", "--no-pager") and opts[k - 1:k] != ["-C"]]
    return c.words[0] == "git" and not c.xargs and not c.wrapped and not extra and all(v == "$" + k for k, v in c.env.items())


SAFE_GIT = {  # 確認なしで許すリポジトリの中で、push と一緒に打ってよい git。値は、許すオプション
    "pull": {"-q", "--quiet", "--rebase", "-r", "--autostash", "--ff-only", "--no-edit"},
    "fetch": {"-q", "--quiet", "--prune"},
    "status": {"-s", "-b", "-sb", "--short", "--branch", "--porcelain"},
    "add": {"-A", "-u", "--all", "--update"},
    "commit": {"-q", "--quiet", "-a", "--all", "-m", "-F", "--message", "--file", "--allow-empty"},
    "log": {"--oneline", "--stat", "--no-decorate", "-n"},
    "rev-parse": {"--show-toplevel", "--short", "--abbrev-ref", "HEAD", "--verify", "-q"},
}
SAFE_TOOLS = {"cd", "echo", "printf", "true", ":", "sleep", "break", "continue", "tail", "head", "wc", "cat", "grep"}


def safe_companion(sh: Shell, c: Cmd, root: str) -> bool:
    """push と一緒に打ってよいコマンドか。ファイルを読み書きせず、ほかのリポジトリにも触らないもの。"""
    if c.xargs or c.wrapped or "/" in c.words[0] or any(v != "$" + k for k, v in c.env.items()):
        return False
    args = c.words[1:]
    if c.name == "git":
        path, sub, gargs, _ = git_parts(c)
        allowed = SAFE_GIT.get(sub)
        if allowed is None or not plain_git(c) or not git_sure(c) or repo_root(path) != root:
            return False
        gargs = [p for a in gargs for p in (["-" + ch for ch in a[1:]] if re.fullmatch(r"-[qam]{2,}", a) else [a])]  # -qam を -q -a -m に
        i = 0
        while i < len(gargs):
            a = gargs[i]
            i += 1
            if a == "--":
                continue
            if a.startswith("-"):
                name = a.split("=", 1)[0]
                if not (name in allowed or re.fullmatch(r"-\d+", a) or (sub == "log" and re.fullmatch(r"--(?:format|pretty)=[^\n]*", a))):
                    return False
                if name in ("-m", "-F", "--message", "--file", "-n") and "=" not in a:
                    val = gargs[i] if i < len(gargs) else ""
                    i += 1
                    if name in ("-F", "--file") and val != "-" and not inside(os.path.join(path, val), root):
                        return False
            elif sub in ("add", "commit"):
                if not inside(os.path.join(path, a), root):
                    return False
            elif sub == "log":
                if not re.fullmatch(r"[\w./^~-]*\.\.[\w./^~-]*|HEAD|origin/main", a):
                    return False
            elif sub in ("pull", "fetch"):
                if a not in ("origin", "main"):
                    return False
            elif sub != "rev-parse":
                return False
        return True
    if c.name == "cd":
        return len(args) == 1 and inside(os.path.join(c.cwd, args[0]) if not os.path.isabs(args[0]) else args[0], root)
    if c.name in ("tail", "head", "wc", "cat"):  # パイプの受け手としてだけ（ファイルを読まない）
        return all(re.fullmatch(r"-(?:\d+|[nqlwcm]+)", a) or (a.isdigit() and args[k - 1:k] == ["-n"]) for k, a in enumerate(args))
    if c.name == "grep":
        pos = [a for a in args if not a.startswith("-")]
        return len(pos) <= 1 and all(re.fullmatch(r"-[ivcqEFxwn]+", a) for a in args if a.startswith("-"))
    if c.name == "sleep":
        return all(re.fullmatch(r"\d+(?:\.\d+)?", a) for a in args)
    return c.name in SAFE_TOOLS


def inside(p: str, root: str) -> bool:
    p = os.path.realpath(p)
    return p == root or p.startswith(root.rstrip("/") + "/")


def allow_trusted(cmd: str, cwd: str) -> str | None:
    """push が全部、確認なしでよいリポジトリへのふつうの push で、ほかのコマンドも決めた形だけなら、その説明を返す。"""
    sh = parse(cmd, cwd)
    if not sh or sh.opaque or sh.funcs or sh.tainted or sh.reads or not sh.written <= {"/dev/null"}:
        return None
    pushes = [c for c in sh.cmds if c.name == "git" and git_parts(c)[1] == "push"]
    if not pushes or not all(trusted_push(sh, c) for c in pushes):
        return None
    root = trusted_root(git_parts(pushes[0])[0])
    if not all(c in pushes or safe_companion(sh, c, root) for c in sh.cmds):
        return None
    return f"確認なしで push してよいリポジトリ（task-management-data）への push（{len(pushes)} 回）"


def repo_root(path: str) -> str | None:
    """worktree でも、元のリポジトリのフォルダ。"""
    common = git_out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(os.path.dirname(common) if common.endswith("/.git") else common) if common else None


# ---------- 個人のリポジトリへの push：漏れを調べ、なければ聞かない ----------
# push が怖いのは個人情報が漏れることなので、送るコミットを調べて何もなければ聞かない（2026-12-11、ユーザーが決めた）。
# Organization のリポジトリ（どのブランチでも）・force・タグ・削除・まとめての push は、今までどおり聞く。
OWNER = "QwerTayu"
PERSONAL_URL = re.compile(rf"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/){OWNER}/([A-Za-z0-9._-]+?)(?:\.git)?/?")
SCAN_LIST = os.path.expanduser("~/dotfiles-private/claude/push-scan.txt")  # 言葉のリスト自体が個人情報なので、非公開の側に置く
PLAIN_PUSH_FLAGS = {"-q", "--quiet", "-u", "--set-upstream", "-v", "--verbose", "--porcelain", "--no-progress"}


def scan_patterns(path: str = SCAN_LIST) -> list | None:
    """漏らしたくない言葉。1 行 1 つの正規表現で、「 # 」から後はその説明。ファイルがなければ None。"""
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return None
    out = []
    for line in lines:
        pat, _, note = line.partition(" # ")
        if pat.strip() and not pat.lstrip().startswith("#"):
            out.append((note.strip() or "個人情報", re.compile(pat.strip(), re.I)))
    return out


@functools.lru_cache(maxsize=None)
def repo_meta(name: str) -> tuple[str | None, bool | None, str | None]:
    """GitHub のリポジトリの (持ち主, 非公開か, fork なら親の owner/名前)。分からないものは None。"""
    try:
        r = subprocess.run(["gh", "api", f"repos/{OWNER}/{name}", "--jq", '[.owner.login, .private, (.parent.full_name // "")] | @tsv'],
                           capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return None, None, None
    owner, private, parent = (r.stdout.rstrip("\n").split("\t") + ["", "", ""])[:3] if r.returncode == 0 else ("", "", "")
    return owner or None, {"true": True, "false": False}.get(private), parent or None


def repo_info(name: str) -> tuple[str | None, bool | None]:
    """(持ち主, 非公開か)。分からなければ None（公開として扱う）。
    移したリポジトリは、古い URL でも移った先の値が返るので、持ち主で見分ける（レビュー R5）。"""
    return repo_meta(name)[:2]


def fork_parent(name: str) -> str | None:
    return repo_meta(name)[2]


def fork_open_pr(parent: str, branch: str) -> bool | None:
    """fork の branch から、親（parent）に開いている PR があるか。分からなければ None（レビュー R15）。"""
    jq = f'[.[] | select(.headRefName == {json.dumps(branch)} and .headRepositoryOwner.login == "{OWNER}")] | length'
    try:
        r = subprocess.run(["gh", "pr", "list", "--repo", parent, "--author", OWNER, "--state", "open",
                            "--json", "headRefName,headRepositoryOwner", "--jq", jq], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return int(r.stdout.strip()) > 0 if r.returncode == 0 and r.stdout.strip().isdigit() else None


def push_range(path: str, remote: str, src: str, dst: str) -> tuple[str, str] | None:
    """送るコミットの範囲（base..src）。手元のブランチでない（タグなど）か、読めなければ None。"""
    if git_out(path, "rev-parse", "--verify", "-q", f"refs/tags/{src}") or not git_out(path, "rev-parse", "--verify", "-q", f"refs/heads/{src}"):
        return None
    target = f"{remote}/{dst}"
    base = target if git_out(path, "rev-parse", "--verify", "-q", f"refs/remotes/{target}") else (
        git_out(path, "rev-parse", "--abbrev-ref", f"{remote}/HEAD") or f"{remote}/main")
    return (base, src) if git_out(path, "rev-parse", "--verify", "-q", base) else None


def scan_push(path: str, base: str, src: str, patterns: list | None, binaries: bool = True) -> list[str]:
    """送るコミットの作者・メッセージ・ファイル名・足した行から、秘密の値と漏らしたくない言葉を探す。
    当たった文字そのものは返さない（確認の画面と記録に残さない）。"""
    # メッセージ・作者・コミッターは、差分と別に取る。メッセージに「diff --git 」の行があっても、差分と取り違えない（レビュー R8）
    meta = git_out(path, "log", "--no-color", "--format=%an <%ae>%n%cn <%ce>%n%B", f"{base}..{src}")
    text = git_out(path, "-c", "core.quotePath=false", "log", "-p", "--remerge-diff", "--no-color", "--no-ext-diff",
                   "--format=@@commit %h", f"{base}..{src}")
    # git は octopus マージ（親が 3 つ以上）の remerge-diff を作らないので、それだけは first-parent の差分で調べる
    octopus = git_out(path, "rev-list", "--min-parents=3", f"{base}..{src}")
    for sha in (octopus or "").split():
        diff = git_out(path, "-c", "core.quotePath=false", "show", "--diff-merges=first-parent", "--no-color", "--no-ext-diff",
                       "--format=@@commit %h", sha)
        text = None if diff is None or text is None else text + "\n" + diff
    if text is None or meta is None or octopus is None:
        return ["送るコミットを読み取れない"]
    keep, in_diff = [meta], False
    for line in text.splitlines():
        if line.startswith("@@commit "):
            in_diff = False
        elif line.startswith("diff --git "):
            in_diff = True
        elif in_diff and not line.startswith(("+", "Binary files")):
            continue  # 消した行・前後の行は、送っても新しく漏れるものではない
        keep.append(line)
    body = "\n".join(keep)
    found = [name for name, pat in SECRETS if any(is_secret(name, m) for m in re.finditer(pat, body))]
    found += [note for note, rx in patterns or [] if rx.search(body)]
    if binaries and re.search(r"(?m)^Binary files", body):
        found.append("画像などのバイナリ（中身を調べられない）")
    return found


PUSH_ASK_LIST = os.path.expanduser("~/dotfiles-private/claude/push-ask.txt")  # GitHub の外でデプロイするリポジトリなど
# publish は、公開のコマンドと PyPI に出す action だけ（publish-unit-test-result-action などを拾わない。PR #21 の確かめ役の 6）
DEPLOY_WORDS = re.compile(r"(?i)\b(?:deploy\w*|gh-pages|pages|wrangler|vercel|netlify|firebase|surge|pypi-publish|twine upload"
                          r"|(?:npm|pnpm|yarn(?: npm)?|bun|cargo|poetry|uv|flit|hatch|gem|dotnet nuget) (?:publish|push))\b")


def push_ask_list(path: str = PUSH_ASK_LIST) -> set[str]:
    """push をいつも聞くリポジトリの名前（1 行 1 つ。# から後は説明）。"""
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return set()
    return {l.split("#")[0].strip() for l in lines if l.split("#")[0].strip()}


def deploy_workflow(path: str, src: str, dst: str) -> str | None:
    """src の .github/workflows のうち、dst への push で動き、デプロイらしいもののファイル名（レビュー R14）。
    YAML を読まずに形で見るので大まか。ワークフローのフォルダがない・読めないときは「なし」とみなす
    （リポジトリ自体を読めないときは、scan_push が「読み取れない」で聞く）。"""
    names = git_out(path, "ls-tree", "--name-only", f"{src}:.github/workflows")
    for f in (names or "").splitlines():
        if not f.endswith((".yml", ".yaml")):
            continue
        t = git_out(path, "show", f"{src}:.github/workflows/{f}") or ""
        on = re.search(r"(?ms)^['\"]?on['\"]?\s*:(.*?)(?=^\S|\Z)", t)
        block = on.group(1) if on else ""
        if not re.search(r"\b(?:push|workflow_run)\b", block) or not DEPLOY_WORDS.search(t):
            continue
        pm = re.search(r"(?ms)^([ \t]*)(?:push|workflow_run)\s*:(.*?)(?=^\1\S|\Z)", block)  # workflow_run は、push のあとの CI から動く
        sub = pm.group(2) if pm else ""
        lists = {}
        for key in ("branches", "branches-ignore", "tags"):
            m = re.search(rf"(?m)^\s*{key}\s*:\s*\[([^\]]*)\]", sub)
            if m:
                lists[key] = [x.strip(" '\"") for x in m.group(1).split(",") if x.strip()]
                continue
            m = re.search(rf"(?ms)^([ \t]*){key}\s*:\s*\n((?:\1[ \t]+-.*\n?)*)", sub)
            if m:
                lists[key] = [x.strip().lstrip("-").strip(" '\"") for x in m.group(2).splitlines() if x.strip()]
        if "tags" in lists and "branches" not in lists and "branches-ignore" not in lists:
            continue  # タグでだけ動く
        import fnmatch
        if "branches" in lists and not any(fnmatch.fnmatch(dst, b) for b in lists["branches"]):
            continue
        if any(fnmatch.fnmatch(dst, b) for b in lists.get("branches-ignore", [])):
            continue
        return f
    return None


def personal_push(sh: Shell, c: Cmd) -> tuple[str, str, list] | None:
    """個人のリポジトリへのふつうの push なら (リポジトリ名, フォルダ, 送る範囲の一覧)。そうでなければ None。"""
    path, sub, args, _ = git_parts(c)
    if sub != "push" or not plain_git(c) or c.loop:
        return None
    pos, flags = push_args(args)
    if not flags <= PLAIN_PUSH_FLAGS or [a for a in args if not a.startswith("-")] != pos:
        return None
    if git_out(path, "config", "--type=bool", "--get", "push.followTags") == "true":
        return None  # タグも一緒に送られる（確かめ役の指摘）
    urls = push_urls(sh, c)
    matches = [PERSONAL_URL.fullmatch(u) for u, _ in urls or []]
    if not matches or not all(matches) or len({m.group(1) for m in matches}) != 1:
        return None
    current = git_out(path, "branch", "--show-current")
    remote, specs = (pos[0] if pos else None), pos[1:]
    if not specs:
        # refspec がないときに送るものは、git の設定で変わる。今のブランチだけを送る設定のときだけ見る（レビュー R9）
        name = remote or (current and git_out(path, "config", f"branch.{current}.pushRemote")) or git_out(
            path, "config", "remote.pushDefault") or (current and git_out(path, "config", f"branch.{current}.remote")) or "origin"
        if (git_out(path, "config", "--get", "push.default") not in (None, "simple", "current", "upstream")
                or git_out(path, "config", "--get-all", f"remote.{name}.push") is not None
                or git_out(path, "config", "--get", f"remote.{name}.mirror") is not None):
            return None
        up_remote = current and git_out(path, "config", f"branch.{current}.remote")
        merge = current and git_out(path, "config", f"branch.{current}.merge")
        if not up_remote or up_remote == "." or not merge or re.sub("^refs/heads/", "", merge) != current:
            return None
        remote, specs = remote or up_remote, [current]
    ranges = []
    for spec in specs:
        if spec.startswith("+") or "$" in spec:
            return None
        if ":" in spec and spec.partition(":")[2] in ("HEAD", "refs/heads/HEAD"):
            return None  # 送り先の HEAD は、HEAD という名前のブランチを作る（今のブランチに読み替えるのは送り元だけ）
        src, dst = (re.sub("^refs/heads/", "", p) for p in spec.partition(":")[::2])
        if src.startswith("refs/") or dst.startswith("refs/"):
            return None  # refs/tags/ などへ送る形（タグを作る）や、書き方の決まらない形は、今までどおり聞く
        src = current if src == "HEAD" else src
        dst = re.sub("^refs/heads/", "", dst or src)
        dst = current if dst == "HEAD" else dst
        r = src and dst and remote and push_range(path, remote, src, dst)
        if not r:
            return None
        ranges.append(r + (dst,))
    return matches[0].group(1), path, ranges


def judge_personal_push(cmd: str, cwd: str) -> tuple[str, str] | None:
    """個人のリポジトリへのふつうの push だけのコマンドなら、送るコミットを調べて ("allow", 説明) か ("ask", 見つかったもの)。
    そうでなければ None（今までどおり explain_push で聞く）。"""
    sh = parse(cmd, cwd)
    if not sh or sh.opaque or sh.funcs or sh.tainted or sh.reads or not sh.written <= {"/dev/null"}:
        return None
    pushes = [c for c in sh.cmds if c.name == "git" and git_parts(c)[1] == "push"]
    infos = [personal_push(sh, c) for c in pushes]
    if not pushes or not all(infos):
        return None
    roots = {repo_root(i[1]) for i in infos}
    root = roots.pop() if len(roots) == 1 else None
    # 同じコマンドでコミットを作ると、作る前の今は中身を調べられないので、一緒に打つものはコミットを作らないものだけ
    if not root or not all(c in pushes or (safe_companion(sh, c, root) and not (c.name == "git" and git_parts(c)[1] in MAKES_COMMITS))
                           for c in sh.cmds):
        return None
    infos_meta = {name: repo_info(name) for name, _, _ in infos}
    if any(owner not in (None, OWNER) for owner, _ in infos_meta.values()):
        return None  # 持ち主が変わった（Organization に移した）リポジトリは、今までどおり聞く
    patterns, found = scan_patterns(), []
    for name, path, ranges in infos:
        private = infos_meta[name][1]
        if not private and patterns is None:
            found.append(f"漏らしたくない言葉のリスト（{SCAN_LIST}）を読めない")
        for base, src, _ in ranges:
            found += scan_push(path, base, src, None if private else patterns, binaries=not private)
    notes = []  # 漏れのほかに、push で起きること（デプロイなど）
    for name, path, ranges in infos:
        if infos_meta[name][0] is None:
            # push は osxkeychain のトークンで動くので、gh だけが失敗することがある。持ち主（Organization に移したか）と
            # fork かどうかが分からないので聞く（ユーザーが決めた。2026-12-11）
            notes.append(f"gh で {name} の持ち主・fork かどうかを調べられない（gh のログイン切れ・通信の失敗など）")
        if name in push_ask_list():
            notes.append(f"いつも聞くと決めたリポジトリ（{PUSH_ASK_LIST}）")
        parent = fork_parent(name)
        for _, src, dst in ranges:
            if parent and fork_open_pr(parent, dst) is not False:
                notes.append(f"fork の {dst} から親（{parent}）に開いている PR があるか、分からない（push すると相手に通知が飛ぶ）")
            wf = deploy_workflow(path, src, dst)
            if wf:
                notes.append(f"{dst} への push で、デプロイのワークフロー（{wf}）が動く")
    names = "・".join(sorted({i[0] for i in infos}))
    if found or notes:
        msg = [f"{names} へ送るコミットに、次のものが入っているかもしれない：{'・'.join(dict.fromkeys(found))}" if found else "",
               "・".join(dict.fromkeys(notes))]
        return "ask", "。".join(m for m in msg if m) + "。中身を見て判断する"
    return "allow", f"個人のリポジトリ（{names}）へのふつうの push。送るコミットに秘密の値・個人情報は見つからなかった"


CURRENT = re.compile(r"\$\(\s*git (?:branch --show-current|rev-parse --abbrev-ref HEAD)\s*\)")
MAKES_COMMITS = {"commit", "merge", "rebase", "pull", "cherry-pick", "revert", "am", "switch", "checkout", "reset"}


def explain_push(cmd: str, cwd: str, skip_temp: bool = False) -> str | None:
    sh = parse(cmd, cwd)
    parts, before = [], []
    for c in sh.cmds if sh else []:
        if c.name != "git":
            continue
        path, sub, args, _ = git_parts(c)
        if sub != "push":
            before += [sub] if sub in MAKES_COMMITS else []
            continue
        if skip_temp and (stays_in_temp(sh, c) or trusted_push(sh, c)):
            continue
        note = "。くり返しの中なので、何回も動く" if c.loop else ""
        common = git_out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common is None:
            parts.append(f"push する（どのリポジトリか読み取れない：{path}）{note}")
            continue
        repo = os.path.basename(os.path.dirname(common) if common.endswith("/.git") else common)  # worktree でも元の名前
        pos, flags = push_args(args)
        force = bool(flags & {"-f", "--force", "--force-with-lease"})
        note = ("。強制 push（リモートの履歴を書き換える）" if force else "") + (
            "。手元にないリモートのブランチを消す（--prune）" if "--prune" in flags else "") + note
        if flags & {"-n", "--dry-run"}:
            note += "。試しに打つだけで、送らない（--dry-run）"
        whole = next((w for f, w in (("--mirror", "リポジトリをまるごと（mirror）"), ("--all", "ブランチを全部"),
                                     ("--branches", "ブランチを全部")) if f in flags), None)
        if whole:
            parts.append(f"{repo} の{whole} push する{note}")
            continue
        current = git_out(path, "branch", "--show-current") or "HEAD"
        remote, specs = (pos[0] if pos else None), pos[1:]
        if flags & {"-d", "--delete"}:
            parts.append(f"{repo} のリモート {remote} のブランチ {'・'.join(specs)} を消す{note}")
            continue
        if "--tags" in flags:
            parts.append(f"{repo} のタグを全部 push する{note}")
            if not specs:
                continue
        if not specs:
            # rev-parse の @{upstream} は、手元のブランチだと / がなく、リモートの名前も分けられないので、設定を読む
            up_remote = git_out(path, "config", f"branch.{current}.remote")
            merge = git_out(path, "config", f"branch.{current}.merge")
            if up_remote == "." and merge:
                parts.append(f"{repo} の {current} を、手元の {re.sub('^refs/heads/', '', merge)} へ push する（外には出ない）{note}")
                continue
            if not up_remote or not merge:
                parts.append(f"{repo} の {current} を push する（送り先が決まっていない：upstream がない。"
                             f"このままだと失敗するか、push.autoSetupRemote があれば同じ名前の新しいブランチになる）{note}")
                continue
            dst = re.sub("^refs/heads/", "", merge)
            default = git_out(path, "config", "push.default") or "simple"
            if default == "current" or (default == "simple" and remote not in (None, up_remote)):
                dst = current
            elif default == "simple" and dst != current:
                parts.append(f"{repo} の {current} を push しようとする（upstream が {up_remote}/{dst} で、ブランチの名前と違うので、"
                             f"このままだと失敗して何も送らない。送るなら git push origin HEAD）{note}")
                continue
            remote, specs = remote or up_remote, [f"{current}:{dst}"]
        for spec in specs:
            plus = "。強制 push（リモートの履歴を書き換える）" if spec.startswith("+") and not force else ""
            spec = CURRENT.sub("HEAD", spec.lstrip("+"))
            if "$" in spec:
                parts.append(f"{repo} を {remote} へ push する（どのブランチか読み取れない：{spec}）{plus}{note}")
                continue
            src, colon, dst = spec.partition(":")
            if colon and dst in ("HEAD", "refs/heads/HEAD") and src:
                # 送り先の HEAD は今のブランチに読み替えられず、HEAD という名前のブランチを作る（PR #21 の review-fix の追加 2）
                src = current if src == "HEAD" else re.sub("^refs/heads/", "", src)
                parts.append(f"{repo} の {src} を、{remote} の HEAD という名前のブランチへ push する（今のブランチではない。"
                             f"新しく作ると、ほかの git から HEAD と見分けにくくなる）{plus}{note}")
                continue
            dst = re.sub("^refs/heads/", "", dst or src)
            src = current if src == "HEAD" else src
            dst = current if dst == "HEAD" else dst
            if not src:
                parts.append(f"{repo} のリモート {remote} のブランチ {dst} を消す{note}")
                continue
            if git_out(path, "rev-parse", "--verify", "-q", f"refs/tags/{src}"):
                parts.append(f"{repo} のタグ {src} を {remote} へ push する{plus}{note}")
                continue
            target = f"{remote}/{dst}"
            exists = git_out(path, "rev-parse", "--verify", "-q", f"refs/remotes/{target}")
            base = target if exists else (git_out(path, "rev-parse", "--abbrev-ref", f"{remote}/HEAD") or f"{remote}/main")
            log = git_out(path, "log", "--format=%h %s", f"{base}..{src}")
            commits = [l for l in (log or "").splitlines() if l]
            coauth = git_out(path, "log", "--format=%(trailers:key=Co-Authored-By,valueonly)", f"{base}..{src}") or ""
            n_co = sum(1 for l in coauth.splitlines() if l.strip())
            count = "コミットの数は読み取れない" if log is None else f"コミット {len(commits)} 件、うち Co-Authored-By 付き {n_co} 件"
            if before:
                count += f"（同じコマンドで先に打つ git {'・'.join(dict.fromkeys(before))} の分は入っていない）"
            parts.append(f"{repo} の {src} を push する（{target} へ{'' if exists else '。新しいブランチ'}）。{count}{plus}{note}"
                         + "".join(f"\n    {l}" for l in commits[:8]) + ("\n    …" if len(commits) > 8 else ""))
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
    if b and "__HEREDOC__" in b:
        return "本文は heredoc（読み取らない）"
    if b:
        return f"本文：「{preview(b)}」"
    f = flag(words, *file)
    if f in ("-", "/dev/stdin"):
        return "本文は標準入力（heredoc など。読み取らない）"
    return f"本文はファイル {f}" if f else None


# gh の、値を取るオプション（これ以外の 1 文字は、まとめて書ける）
GH_VALUES = {"create": "tbFBHalmprTR", "new": "tbFBHalmprTR", "ready": "R", "merge": "tbFAR", "comment": "bFR", "review": "bFR", "close": "cR"}
GH_LONG = ("--body", "--body-file", "--title", "--subject", "--comment", "--repo", "--reason", "--author-email", "--match-head-commit")


def split_short(words: list[str], values: str) -> list[str]:
    """-sd を -s -d に分ける。値を取るものが混ざっていたら分けない。"""
    out = []
    for w in words:
        if re.fullmatch(r"-[A-Za-z]{2,}", w) and not set(w[1:]) & set(values):
            out += ["-" + ch for ch in w[1:]]
        else:
            out.append(w)
    return out


def gh_parts(c: Cmd) -> tuple[list[str], list[str], str | None]:
    """gh のコマンドの (pr merge などの 2 語, 残りの引数, -R のリポジトリ)。-R は途中にも書ける。"""
    pick, repo, w, i = [], None, c.words, 1
    while i < len(w) and len(pick) < 2:
        if w[i] in ("-R", "--repo"):
            repo = w[i + 1] if i + 1 < len(w) else None
            i += 1
        elif w[i].startswith("--repo="):
            repo = w[i].split("=", 1)[1]
        elif not w[i].startswith("-"):
            pick.append(w[i])
        i += 1
    return pick, w[i:], repo or flag(w[i:], "-R", "--repo")


API_LONG = ("--method", "--field", "--raw-field", "--header", "--jq", "--template", "--input", "--cache", "--hostname", "--preview")
# 宛先の最後の語：(POST で何をするか, DELETE で何をするか, PUT・PATCH で何をするか)
API_ACTS = {
    "labels": ("にラベルを付ける", "のラベルを外す", "のラベルを置き換える"), "assignees": ("に担当を付ける", "の担当を外す", ""),
    "requested_reviewers": ("のレビューを頼む", "のレビューの依頼を取り消す", ""), "reactions": ("にリアクションを付ける", "のリアクションを外す", ""),
    "lock": ("", "のロックを外す", "をロックする"), "dismissals": ("", "", "のレビューを取り消す"), "events": ("のレビューを確定して送る", "", ""),
    "update-branch": ("", "", "に base を取り込む"), "replies": ("に返信する", "", ""), "reviews": ("にレビューを投稿する", "のレビューを消す", "のレビューを書き換える"),
    "comments": ("にコメントする", "のコメントを消す", "のコメントを書き換える"), "merge": ("", "", "をマージする"),
}
API_EVENTS = {"APPROVE": "承認", "REQUEST_CHANGES": "修正の依頼", "COMMENT": "コメント"}


class FromFile(str):
    """-F body=@x.md の x.md。-f は @ で始まっても文字のまま送る。"""


def api_parts(c: Cmd) -> tuple[str, str, dict, str | None] | None:
    """gh api のコマンドの (メソッド, 宛先, -f・-F の中身, --input のファイル)。"""
    if gh_parts(c)[0][:1] != ["api"]:
        return None
    args, method, fields, file, i = c.words[c.words.index("api") + 1:], None, {}, None, 0
    args = [p for a in args for p in ([("-" + a.lstrip("-i"))] if re.match(r"-i+[XfFHqtp]", a) else [a])]  # -iX DELETE：-i は値を取らない
    ends = positional(args, "XfFHqtp", API_LONG)
    while i < len(args):
        m = re.fullmatch(r"(?:(-[XfF])|(--(?:method|raw-field|field|input))(?==|$))=?(.*)", args[i], re.S)
        i += 1
        if not m:
            continue
        name, val = m.group(1) or m.group(2), m.group(3)
        if not val:
            val = args[i] if i < len(args) else ""
            i += 1
        if name in ("-X", "--method"):
            method = val.upper()
        elif name == "--input":
            file = val
        else:
            key, _, v = val.partition("=")
            fields[key] = FromFile(v[1:]) if name in ("-F", "--field") and v.startswith("@") else v
    return method or ("POST" if fields or file else "GET"), ends[0] if ends else "", fields, file


def api_unclear(end: str) -> bool:
    """宛先が pulls・issues の下かどうかを読み取れないか（変数や xargs から来る）。"""
    if not end or "{}" in end or end.startswith("$"):
        return True
    seg = re.sub(r"\$\(.*?\)(?=/|$)", "$x", end.split("?")[0].strip("/"), flags=re.S).split("/")
    if seg[0] != "repos" or len(seg) < 3:
        return False
    kind = seg[3] if len(seg) > 3 else ""
    if seg[1].startswith("$") and not kind.isalpha():  # repos/$R/issues/3：$R が a/b のとき
        kind = seg[2]
    return kind.startswith("$")


def explain_api(c: Cmd, cmd: str, written: set[str]) -> str | None:
    """gh api で PR・issue に書き込むとき（コメント・返信・レビュー・編集・マージなど）の説明。読むだけなら None。"""
    method, end, fields, file = api_parts(c) or ("GET", "", {}, None)
    if re.search(r"(?:^|/)graphql/?$", end) and "repos/" not in end:
        query = fields.get("query", "")
        if "mutation" in query:
            return f"GitHub の API（graphql）で書き込む：{preview(query)}" + "".join(
                f"\n    {k}: {preview(v)}" for k, v in fields.items() if k != "query")
        if file or isinstance(query, FromFile) or query.startswith(("$", "__HEREDOC__")):
            return "GitHub の API（graphql）を呼ぶ（中身を読み取れないので、書き込みかもしれない）"
        return None
    if method in ("GET", "HEAD") or not (re.search(r"(?:^|/)(?:pulls|issues)(?:/|$|\?)", end) or api_unclear(end)):
        return None
    m = re.search(r"(?:repos/(.+?)/)?(pulls|issues)(?:/(\d+|\$\(.*?\)|\$\{[^}]*\}|\$\w+))?(?=/|$|\?)(.*)", end, re.S)
    if not m:
        return f"GitHub の API で書き込む：{method} {end}（宛先を読み取れない）"
    repo, kind, num, rest = m.groups()
    what = {"pulls": "PR", "issues": "issue"}[kind] + (f" {num}" if num else "") + (f"（{repo}）" if repo else "")
    data, raw = dict(fields), None
    # 同じコマンドの中で書くファイルは、いま読むと書き直す前の中身になる
    fresh = bool(file) and (os.path.normpath(os.path.join(c.cwd, file)) in written or cmd.count(os.path.basename(file)) > 1)
    if file and file != "-" and "$" not in file and not fresh:
        try:
            with open(os.path.join(c.cwd, file), encoding="utf-8") as f:
                raw = json.load(f)
            data.update(raw if isinstance(raw, dict) else {})
        except (OSError, ValueError):
            pass
    words = [w for w in re.sub(r"\$\(.*?\)(?=/|$)", "$x", rest.split("?")[0], flags=re.S).split("/") if w]
    key = next((w for w in reversed(words) if w in API_ACTS), None)
    col = {"POST": 0, "DELETE": 1}.get(method, 2)
    if key and API_ACTS[key][col]:
        act = API_ACTS[key][col]
    elif not words and (num or method == "POST"):
        act = {"POST": "に書き込む" if num else "を作る", "DELETE": "を消す"}.get(method, "を書き換える")
    else:  # 知らない宛先は、言い切らずにそのまま出す
        act = f"の {'/'.join(words)} に {method} を送る" if words else f"に {method} を送る"
    text = f"{what} {act}（gh api の {method} {preview(end, 90)}。相手に通知が飛ぶことがある）"
    if col == 2 and not words and data.get("state") in ("closed", "open"):
        text += "。" + {"closed": "閉じる", "open": "開き直す"}[data["state"]]
    if isinstance(data.get("merge_method"), str):
        text += f"。方法は {data['merge_method']}"
    if isinstance(data.get("event"), str):
        text += f"。{API_EVENTS.get(data['event'], data['event'])}"
    if isinstance(data.get("comments"), list):
        text += f"。行へのコメント {len(data['comments'])} 件"
    if isinstance(data.get("title"), str) and data["title"]:
        text += f"。題：「{preview(data['title'])}」"
    body = data.get("body")
    if isinstance(body, str) and body:
        text += ("。本文は heredoc（読み取らない）" if "__HEREDOC__" in body else "。本文は標準入力（読み取らない）" if isinstance(body, FromFile) and body == "-"
                 else f"。本文はファイル {body}" if isinstance(body, FromFile) else f"。本文：「{preview(body)}」")
    elif raw is not None and not any(k in data for k in ("title", "event", "comments")):
        text += f"。中身：{preview(json.dumps(raw, ensure_ascii=False))}"
    elif file and raw is None:
        text += "。中身は標準入力（読み取らない）" if file == "-" else f"。中身はファイル {file}（{'このコマンドの中でも使うので、読んでいない' if fresh else 'まだ読めない'}）"
    return text


def explain_gh(cmd: str, cwd: str = "/") -> str | None:
    parts = []
    sh = parse(cmd, cwd)
    for c in commands(cmd, cwd, "gh"):
        pick, words, repo = gh_parts(c)
        api = explain_api(c, cmd, sh.written)
        if api:
            parts.append(api + ("。くり返しの中なので、何回も動く" if c.loop else ""))
            continue
        if len(pick) < 2 or pick[0] not in ("pr", "issue") or pick[1] not in GH_VALUES:
            continue
        if pick[1] == "ready" and pick[0] != "pr":
            continue
        if {"--help", "-h"} & set(words):
            continue  # 使い方を見るだけ
        kind, verb = pick
        words = split_short(words, GH_VALUES[verb])
        num = "" if verb in ("create", "new") else (positional(words, GH_VALUES[verb], GH_LONG) or [""])[0]
        what = {"pr": "PR", "issue": "issue"}[kind] + (f" {num}" if num else "") + (f"（{repo}）" if repo else "")
        body = body_of(words, ("--body", "-b"), ("--body-file", "-F"))
        if verb in ("create", "new"):
            if "--fill" in words or "-f" in words:
                title = "題と本文はコミットから"
            else:
                t = flag(words, "--title", "-t")
                title = f"「{preview(t)}」" if t else "（題の指定なし）"
            base = flag(words, "--base", "-B")
            text = f"{what} を作る：{title}" + (f"（{base} へ）" if base else "") + (f"。{body}" if body else "")
        elif verb == "ready":
            undo = dict(pr_arguments(c, verb)).get("--undo") == "true"
            text = f"{what} を下書きに戻す" if undo else f"{what} を ready にする（レビューを頼める状態にする）"
        elif verb == "merge":
            labels = {"--merge": "マージコミット", "--squash": "squash", "--rebase": "rebase", "--delete-branch": "ブランチを消す",
                      "--admin": "保護を無視する（--admin）", "--auto": "条件がそろったら自動で"}
            shorts = {"--merge": "-m", "--squash": "-s", "--rebase": "-r", "--delete-branch": "-d"}
            opts = [labels[o] for o in labels if o in words or shorts.get(o) in words]
            text = f"{what} をマージする" + (f"（{'・'.join(opts)}）" if opts else "")
        elif verb == "review":
            how = next((label for o, label in (("--approve", "承認する"), ("-a", "承認する"),
                                                ("--request-changes", "修正を求める"), ("-r", "修正を求める"),
                                                ("--comment", "コメントする"), ("-c", "コメントする")) if o in words), "レビューする")
            text = f"{what} を{how}（相手に通知が飛ぶ）" + (f"。{body}" if body else "")
        elif verb == "comment":
            text = f"{what} にコメントする（相手に通知が飛ぶ）" + (f"。{body}" if body else "。本文の指定なし")
        else:
            t = flag(words, "--comment", "-c")
            text = f"{what} を閉じる" + ("（ブランチを消す）" if {"-d", "--delete-branch"} & set(words) else "") + (f"。コメント：「{preview(t)}」" if t else "")
        parts.append(text + ("。くり返しの中なので、何回も動く" if c.loop else ""))
    return "\n  ".join(parts) if parts else None


# 構文を読み取れないとき（引用符が閉じていないなど）と、guard.py が落ちたときに、外へ出すコマンドらしいかを文字だけで見る
LOOSE = re.compile(r"\bgit\b[^;&|\n]*\bpush\b|\bgh\b[^;&|\n]*\b(?:pr|issue)\b[^;&|\n]*\b(?:create|new|ready|merge|comment|review|close)\b")


LOOSE_API = re.compile(r"\bgh\b[^;&|\n]*\bapi\b[^;&|\n]*")
LOOSE_WRITE = re.compile(r"\s(?:-i*[XfF]|--(?:method|field|raw-field|input)\b)")


def looks_api_write(flat: str) -> bool:
    """同じ gh api のコマンドの中に、宛先（pulls・issues・graphql）と、書き込みのオプションがあるか。"""
    for m in LOOSE_API.finditer(flat):
        line = m.group(0)
        if (re.search(r"\b(?:pulls|issues)\b", line) and LOOSE_WRITE.search(line)) or (re.search(r"\bgraphql\b", line) and "mutation" in flat):
            return True
    return False


def looks_outward(cmd: str) -> bool:
    flat = cmd.replace("\\\n", " ")
    return bool(LOOSE.search(flat)) or looks_api_write(flat)


DISCARD = (r"\bgit\b[^;&|\n]*\b(?:branch\b[^;&|\n]*\s(?:-[a-zA-Z]*D|--delete\b[^;&|\n]*\s--force|--force\b[^;&|\n]*\s--delete)\b|checkout\s+--\s)")
LOOSE_LOCAL = [("rm", r"\brm\s+\S"), ("ブランチや変更を捨てる git", DISCARD), ("git のブランチを切る操作", r"\bgit\b[^;&|\n]*\b(?:switch\b[^;&|\n]*\s(?:-c|-C|--create)|checkout\b[^;&|\n]*\s-[bB])\s"),
               ("brew install", r"\bbrew\s+(?:re)?install\b"), ("gws", r"\bgws\s+\w"), ("hc", r"(?:^|[\s;&|(])hc\s+\w"),
               ("herdr-core hold", r"\bherdr-core\s+hold\b")]


def explain_opaque(cmd: str, cwd: str) -> str | None:
    """読み取れたが、中身の分からないコマンド（$f や、パイプで渡した bash など）があり、push か gh の書き込みらしい語もある。"""
    sh = parse(cmd, cwd)
    if not sh or not sh.opaque:
        return None
    push = re.search(r"\bgit\b", cmd) and re.search(r"(?<!stash )\bpush\b", cmd)
    gh = re.search(r"\bgh\b", cmd) and re.search(r"\b(?:pr|issue)\b", cmd) and re.search(r"\b(?:create|new|ready|merge|comment|review|close)\b", cmd)
    if not push and not gh and not looks_api_write(cmd.replace("\\\n", " ")):
        return None
    return "中身を読み取れないコマンド（変数・パイプ・heredoc で渡すもの）があり、push か gh の書き込みが入っているらしい。コマンドを見て判断する"


def explain_unreadable(cmd: str, cwd: str) -> str | None:
    """読み取れないときは、ほかの判定が何も見ないので、文字だけで見て聞く。bash は、構文エラーの前の行までは動かす。"""
    if parse(cmd, cwd) is not None:
        return None
    flat = cmd.replace("\\\n", " ")
    found = (["push か gh の書き込み"] if looks_outward(cmd) else []) + [name for name, pat in LOOSE_LOCAL if re.search(pat, flat)]
    if not found:
        return None
    return f"コマンドの形を読み取れないが、{'・'.join(found)}が入っているらしい。コマンドを見て判断する"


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


# guard.py が聞く、送信系の MCP ツール（settings に ask のルールはない。settings.json の PreToolUse の matcher と合わせる）
SEND_TOOLS = re.compile(
    r"mcp__slack-[a-z]+__slack_(?:send_message|schedule_message)"
    r"|mcp__claude_ai_Gmail__(?:send_message|reply|forward)"
    r"|mcp__claude_ai_Google_Calendar__(?:create_event|update_event|delete_event|respond_to_event)")


# ---------- 判定 ----------

def decide(d: dict) -> tuple[str, str] | None:
    res = judge(d)
    return res and res[:2]


def judge(d: dict) -> tuple[str, str, str] | None:
    """decide と同じ判定に、どの決まりに当たったか（種類。記録と集計に使う）を足して返す。"""
    tool = d.get("tool_name")
    inp = d.get("tool_input") or {}
    cwd = d.get("cwd") or os.getcwd()
    if tool == "Bash":
        cmd = inp.get("command", "")
        r = check_heredoc(cmd)
        if r:
            return "deny", r + HEREDOC_HINT, "heredoc"
        r = check_secrets(cmd)
        if r:
            return "deny", r, "secret"
        for kind, r in (("herdr", check_herdr(cmd)), ("gws", check_gws(cmd, cwd)), ("branch", check_branch(cmd, cwd)),
                        ("review-pending", check_review_pending(cmd, cwd)),
                        ("worktree-remove", check_worktree_remove(cmd, cwd)),
                        ("skill", check_gh_skill(cmd, cwd) or check_npx_skills(cmd, cwd))):
            if r:
                return "deny", r, kind
        r = allow_trusted(cmd, cwd)
        if r:
            return "allow", r, "trusted-push"  # 調べずに許すと決めたリポジトリを、先に見る（レビュー R10）
        pp = judge_personal_push(cmd, cwd)
        if pp and pp[0] == "allow":
            return "allow", pp[1], "safe-push"  # auto モードの判断でも止めず、確認の画面も出さない
        asks = [(k, r) for k, r in (("secret-read", check_secret_read(cmd, cwd)), ("git-output", check_git_output(cmd, cwd)), ("brew", check_brew(cmd)), ("plugin", check_plugin(cmd, cwd)), ("skill", check_gh_skill_update(cmd, cwd) or check_copy_skill(cmd, cwd)),
                                    ("rm", check_rm(cmd, cwd, made_by(d))), ("discard", check_discard(cmd, cwd)),
                                    ("push", explain_push(cmd, cwd, skip_temp=True)), ("gh", explain_gh(cmd, cwd)),
                                    ("unreadable", explain_unreadable(cmd, cwd))) if r]
        asks += [("scan", pp[1])] if pp else []
        asks = asks or [(k, r) for k, r in (("opaque", explain_opaque(cmd, cwd)),) if r]
        if asks:
            kind = "+".join(k for k, _ in asks)
            r = needs_description(inp)
            if r:
                return "deny", r, f"description:{kind}"  # 説明がないので止めた。何で聞くはずだったかも残す
            return "ask", "\n  ".join(r for _, r in asks) + "\n  このコマンドの中身：" + summarize(cmd, cwd), kind
        r = allow_trusted(cmd, cwd)
        if r:
            return "allow", r, "trusted-push"  # auto モードの判断でも止めず、確認の画面も出さない
    elif tool in ("Write", "Edit"):
        text = inp.get("content", "") + inp.get("new_string", "")
        r = check_secrets(text)
        if r:
            return "deny", r, "secret"
    elif tool and SEND_TOOLS.fullmatch(tool):
        return "ask", explain_mcp(tool, inp), "send"
    return None


def fail_closed(d: dict) -> bool:
    """settings の ask のルールを外して guard.py だけで聞いている操作か。guard.py が落ちても、これは聞く。"""
    tool = d.get("tool_name") or ""
    cmd = (d.get("tool_input") or {}).get("command", "") if tool == "Bash" else ""
    return bool(SEND_TOOLS.fullmatch(tool) or looks_outward(cmd) or re.search(DISCARD, cmd.replace("\\\n", " ")))


def main():
    try:
        d = json.load(sys.stdin)
        assert isinstance(d, dict)
    except Exception as e:  # 何を打つのかも分からない：失敗で終わり、onFailure に任せる（Bash と送信は止まり、Write・Edit は通る）
        print(f"guard.py: 入力を読めない：{type(e).__name__}", file=sys.stderr)
        sys.exit(1)
    try:
        res = judge(d)
    except Exception as e:
        print(f"guard.py: {e}", file=sys.stderr)
        # ほかの操作は、フックの失敗で作業を止めない。push・gh・送信は settings のルールがないので、落ちても聞く（2026-12-04）
        try:
            res = ("ask", f"guard.py が落ちたので、中身を説明できない（{type(e).__name__}: {e}）。コマンドを見て判断する",
                   "crash") if fail_closed(d) else None
        except Exception:
            res = None
        if not res:
            return
    if res:
        decision, reason, kind = res
        try:  # 記録（asklog.py）が壊れていても、判定は返す
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I では、このフォルダが読み込み先にない
            sys.dont_write_bytecode = True  # dotfiles の中に __pycache__ を作らない
            import asklog
            asklog.record(d, "guard", decision, kind, reason)
        except Exception as e:
            print(f"guard.py: 記録できない：{type(e).__name__}: {e}", file=sys.stderr)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": f"[guard] {reason}",
        }}))  # ensure_ascii のまま：壊れた絵文字（片方だけのサロゲート）があっても、書き出しで落ちない


if __name__ == "__main__":
    main()
