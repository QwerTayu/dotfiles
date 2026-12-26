#!/usr/bin/env python3
"""一時プロファイルで起動して親を失った Chrome を止める。"""
import argparse
import ctypes
import math
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime

TEMP = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")
BROWSERS = ("Google Chrome", "Google Chrome for Testing", "Chromium")
TIMEOUT = 30  # ps と lsof を待つ秒数
GONE = (("PIPE", ""), ("unix", "->(none)"))  # lsof が、相手の閉じた fd 3・4 に出す種類と名前


def seconds(etime):
    days, _, clock = etime.rpartition("-")
    hours, minutes, secs = ([0] + list(map(int, clock.split(":"))))[-3:]
    return ((int(days or 0) * 24 + hours) * 60 + minutes) * 60 + secs


def command(pid):
    # ps の command 列では空白と引数の境界を区別できない。
    # Darwin の KERN_PROCARGS2 は argc、実行パス、パディング、argv、環境変数の順。
    mib = (ctypes.c_int * 3)(1, 49, pid)
    buf = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
    size = ctypes.c_size_t(len(buf))
    if ctypes.CDLL(None).sysctl(mib, 3, buf, ctypes.byref(size), None, 0):
        return None
    raw = buf.raw[:size.value]
    count = int.from_bytes(raw[:4], "little")
    path, _, rest = raw[4:].partition(b"\0")
    if not 0 < count < len(rest):
        return None
    fields = rest.lstrip(b"\0").split(b"\0", count)
    if len(fields) == count + 1:
        return (os.fsdecode(path), *map(os.fsdecode, fields[:-1]))


def switch(args, name):
    values = []
    for arg in args:
        if arg == "--":
            break
        # Chrome は = の形でしか値を受け取らず、ハイフン 1 本もスイッチとして読む。
        # 値のないものは空の値として数える。
        key, _, value = arg.partition("=")
        if key in ("--" + name, "-" + name):
            values.append(value)
    return values


def profile(args):
    values = switch(args, "user-data-dir")
    if len(values) == 1:
        path = values[0]
        if path.startswith(TEMP) and os.path.realpath(path).startswith(TEMP):
            return path


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    age: int
    cmd: tuple
    directory: str
    helper: bool
    pipe: bool


def processes(output, read=command):
    result = {}
    for line in output.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4:
            continue
        pid, parent, elapsed, name = fields
        if not any(word in name for word in (*BROWSERS, "chrome-headless-shell")):
            continue
        try:
            pid, parent, age = int(pid), int(parent), seconds(elapsed)
        except ValueError:
            continue
        cmd = read(pid)
        if not cmd:
            continue
        path, _, *args = cmd
        helper = any(arg.startswith("--type=") for arg in args)
        browser = (path.endswith(tuple("/Contents/MacOS/" + b for b in BROWSERS))
                   or os.path.basename(path) == "chrome-headless-shell")
        if not browser and not (helper and re.fullmatch(
                r"(Google Chrome(?: for Testing)?|Chromium) Helper( \([^)]+\))?",
                os.path.basename(path))):
            continue
        directory = profile(args)
        if directory and pid > 1:
            result[pid] = Process(pid, parent, age, cmd, directory, helper,
                                  bool(switch(args, "remote-debugging-pipe")))
    return result


def snapshot(pid=None, run=subprocess.run):
    select = ["-p", str(pid)] if pid else ["-U", str(os.getuid())]
    try:
        ps = run(["/bin/ps", "-ww", *select, "-o", "pid=,ppid=,etime=,comm="],
                 capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise OSError("ps が時間切れ")
    if ps.returncode and not (pid and ps.returncode == 1 and not ps.stderr):
        raise OSError(ps.stderr.strip() or "ps に失敗")
    return processes(ps.stdout)


def connected(pid, run=subprocess.run):
    # 確立済みの TCP 接続があれば、エージェントが CDP で使っている最中とみなす。
    # ふだんの Chrome 本体は TCP を持たない（ページの通信は NetworkService の Helper が持つ）ので、
    # ポートの指定の形によらず調べる。
    # 見送るときはログに書く理由を返し、止めてよいときは None を返す。
    # lsof が失敗したときと時間切れのときも、接続を確かめられないとして見送る。
    # lsof は -p で絞っても起動時にすべてのマウントを stat し、NFS が応答しないと WARNING を出す。
    # -b で stat をやめ、-w でそれによる WARNING を消す。
    try:
        lsof = run(["/usr/sbin/lsof", "-b", "-w", "-nP", "-a", "-p", str(pid),
                    "-iTCP", "-sTCP:ESTABLISHED"],
                   capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return "接続を確かめられないので見送り"
    if lsof.stdout.strip():
        return "使用中なので見送り"
    if lsof.returncode != 1 or lsof.stderr.strip():
        return "接続を確かめられないので見送り"


def piped(pid, run=subprocess.run):
    # --remote-debugging-pipe の Chrome は fd 3 で CDP を受け、fd 4 で返す。
    # 相手の側を誰かが持っていれば、lsof の名前が ->0x… になる。種類によらず、使用中として見送る。
    # lsof が WARNING を出していても、相手が見えれば使用中を先にする。
    # 相手が閉じると、パイプ（PIPE）は名前が空に、UNIX ソケット（unix。Node が起こすとこちら）は ->(none) になる。
    # fd 3・4 がすべてこの 2 つの形（GONE）のときだけ、相手がいないとして None を返す（TCP の接続で決める）。
    # ほかの形（名前付きパイプ、パスに bind した UNIX ソケット、種類か名前の行がないものなど）は、
    # 相手を確かめられないので見送る。
    # fd 3・4 がなければ、何も出さずに 0 で終わるので、None を返す。
    # lsof の打ち方と、失敗・時間切れの扱いは connected() と同じ。
    try:
        lsof = run(["/usr/sbin/lsof", "-b", "-w", "-nP", "-a", "-p", str(pid), "-d", "3,4",
                    "-F", "ftn"],
                   capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return "接続を確かめられないので見送り"
    files = []  # -d 3,4 で絞った fd ごとに、行の頭の文字（t・n）から中身を引く
    for line in lsof.stdout.splitlines():
        if line[:1] == "f":
            files.append({})
        elif files and line[:1] in ("t", "n"):
            files[-1][line[0]] = line[1:]
    if any(f.get("n", "").startswith("->") and f["n"] != "->(none)" for f in files):
        return "パイプで使用中なので見送り"
    if lsof.returncode or lsof.stderr.strip():
        return "接続を確かめられないので見送り"
    if not lsof.stdout.strip():
        return None
    if not files or any((f.get("t"), f.get("n")) not in GONE for f in files):
        return "接続を確かめられないので見送り"


def log(p, action):
    print(f"{datetime.now().isoformat(timespec='seconds')} pid={p.pid} "
          f"etime={p.age}s --user-data-dir={p.directory!r} {action}", flush=True)


def reap(hours=1, apply=False, scan=snapshot, kill=os.kill,
         sleep=time.sleep, clock=time.monotonic, busy=connected, held=piped):
    def check(p):
        current = scan(p.pid).get(p.pid)
        if not current:
            log(p, "終了または再確認できず")
        elif (current.cmd != p.cmd or current.age < p.age
              or current.directory != p.directory
              or current.parent != p.parent and not (p.helper and current.parent == 1)):
            log(p, "プロセスが変わったので見送り")
        else:
            return current

    def send(p, sig):
        try:
            kill(p.pid, sig)
        except OSError as error:
            log(p, f"{sig.name} 失敗 {error}")
            return False
        log(p, f"{sig.name} 送信")
        return True

    for p in scan().values():
        if p.helper or p.parent != 1 or p.age < hours * 3600:
            continue
        # パイプの Chrome はパイプが閉じると自分で終わるので、パイプの相手がいれば使用中とみなす。
        # 本体が固まって終われずに残ったものは相手がいないので、パイプでない Chrome と同じく TCP で決める。
        reason = (held(p.pid) if p.pipe else None) or busy(p.pid)
        if reason:
            log(p, reason)
            continue
        if not apply:
            log(p, "候補")
            continue
        current = check(p)
        if not current or not send(current, signal.SIGTERM):
            continue
        deadline = clock() + 10
        while (remaining := deadline - clock()) > 0:
            sleep(min(1, remaining))
            current = check(current)
            if not current:
                break
        else:
            helpers = [h for h in scan().values() if h.helper and h.parent == p.pid
                       and h.directory == p.directory]
            current = check(current)
            if current and send(current, signal.SIGKILL):
                for helper in helpers:
                    if verified := check(helper):
                        send(verified, signal.SIGKILL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=1)
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    if not math.isfinite(options.hours) or options.hours <= 0:
        parser.error("--hours には正の有限値を指定してください")
    try:
        reap(options.hours, options.apply)
    except OSError as error:
        parser.exit(1, f"プロセスを確認できません {error}\n")
