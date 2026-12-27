import io
import runpy
import signal
import subprocess
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

r = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("kill-stale-headless.py"))))
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DIR = "/private/tmp/chrome profile"
FLAG = "--user-data-dir=" + DIR


def sample(*args, path=CHROME, parent=1, elapsed="01:00:00", pid=42):
    return r.processes(f"{pid} {parent} {elapsed} {path}", lambda _: (path, path, *args))


def lsof(code, out="", err=""):
    return lambda *a, **k: SimpleNamespace(returncode=code, stdout=out, stderr=err)


# パイプの Chrome に打った本物の lsof -F ftn -d 3,4 の出力（pid は 42 に書き換えた）。
# 親が os.pipe() で渡したとき（相手がいる・相手が閉じた）と、socketpair で渡したとき（Node はこちら）。
PIPE_HELD = "p42\nf3\ntPIPE\nn->0xc53c98826639fed0\nf4\ntPIPE\nn->0x97d945c0c2a7e9\n"
PIPE_GONE = "p42\nf3\ntPIPE\nn\nf4\ntPIPE\nn\n"
SOCKET_HELD = "p42\nf3\ntunix\nn->0x891cbadc150c4091\nf4\ntunix\nn->0xf3b39aad4b4fc9a4\n"
SOCKET_GONE = "p42\nf3\ntunix\nn->(none)\nf4\ntunix\nn->(none)\n"
# 片方だけ相手がいるとき（本物の行を組み合わせたもの）
HALF_HELD = ("p42\nf3\ntPIPE\nn\nf4\ntPIPE\nn->0x97d945c0c2a7e9\n",
             "p42\nf3\ntunix\nn->0x891cbadc150c4091\nf4\ntunix\nn->(none)\n")
# 相手が生きていても、lsof が相手を出さない形（本物の出力。パスは短くした）。
# fd 3・4 が名前付きパイプのときと、パスに bind した UNIX ソケットで accept した接続のとき。
FIFO = "p42\nf3\ntFIFO\nn/tmp/cdp/in.fifo\nf4\ntFIFO\nn/tmp/cdp/out.fifo\n"
UNIX_PATH = "p42\nf3\ntunix\nn/tmp/cdp/s\nf4\ntunix\nn/tmp/cdp/s\n"


class Reaper(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.enterContext(redirect_stdout(self.out))
        self.main = sample("--headless=new", FLAG)[42]
        self.row = {42: self.main}
        self.kill = Mock()
        self.held = Mock(return_value=None)
        self.now = 0

    def run_fake(self, scan, busy=None, held=None):
        def sleep(delay):
            self.now += delay

        r.reap(apply=True, scan=scan, kill=self.kill, sleep=sleep, clock=lambda: self.now,
               busy=busy or Mock(return_value=None), held=held or self.held)

    def actions(self):
        # ログの各行の、--user-data-dir より後ろ（何をしたか）
        return [line.partition(f"{DIR!r} ")[2] for line in self.out.getvalue().splitlines()]

    def test_time(self):
        self.assertEqual([r.seconds(t) for t in ("02:03", "01:02:03", "2-01:02:03")],
                         [123, 3723, 176523])

    def test_bad_lines(self):
        read = lambda _: (CHROME, CHROME, FLAG)
        rows = r.processes(f"\n42 1\n43 1 1:xx {CHROME}\nx 1 01:00:00 {CHROME}\n"
                           f"45 y 01:00:00 {CHROME}\n44 1 01:00:00 {CHROME}\n", read)
        self.assertEqual(list(rows), [44])

    def test_candidates(self):
        for path in (CHROME, CHROME + " for Testing", "/x/Contents/MacOS/Chromium",
                     "/x/chrome-headless-shell"):
            for flag in (FLAG, FLAG[1:]):
                rows = sample(flag, path=path)
                self.assertEqual(rows[42].directory, DIR)
                r.reap(scan=lambda: rows, kill=self.kill, busy=Mock(return_value=None))
        self.assertEqual(self.out.getvalue().count("候補"), 8)
        self.kill.assert_not_called()

    def test_type_after_separator(self):
        rows = sample(FLAG, "--", "--type=foo")
        self.assertFalse(rows[42].helper)
        r.reap(scan=lambda: rows, kill=self.kill, busy=Mock(return_value=None))
        self.assertIn("候補", self.out.getvalue())
        self.kill.assert_not_called()

    def test_helper_type_switches(self):
        for path in (CHROME, "/x/chrome-headless-shell"):
            for flag in ("-type=renderer", "--type"):
                with self.subTest(path=path, flag=flag):
                    rows = sample(FLAG, flag, path=path)
                    self.assertTrue(rows[42].helper)
                    self.run_fake(lambda pid=None: rows)
                    self.kill.assert_not_called()
                    self.assertEqual(self.out.getvalue(), "")

    def test_skip(self):
        for rows in (sample(), sample(FLAG, parent=23), sample("--type=gpu", FLAG),
                     sample(FLAG, elapsed="59:59"), sample(FLAG, path="/bin/sh"),
                     sample("--user-data-dir=/Users/me/Chrome"), sample("--", FLAG),
                     sample(FLAG, FLAG), sample("--user-data-dir=/tmp/../Users/me"),
                     sample("--title=foo " + FLAG),
                     sample("--user-data-dir", DIR, "about:blank"), sample("-user-data-dir"),
                     sample(FLAG, "-user-data-dir=/Users/me/Chrome"),
                     sample(FLAG, "-user-data-dir")):
            self.run_fake(lambda pid=None: rows)
        r.reap(hours=2, scan=lambda: self.row)
        self.kill.assert_not_called()
        self.assertEqual(self.out.getvalue(), "")

    def test_busy(self):
        # 見送るときは、つないでいるのか、接続を確かめられないのかを分けてログに書く。
        for run in (lsof(0, "Chrome 42 TCP\n"), lsof(1, err="lsof: WARNING")):
            busy = Mock(wraps=lambda pid: r.connected(pid, run))
            r.reap(scan=lambda: self.row, kill=self.kill, busy=busy)
            self.run_fake(lambda pid=None: self.row, busy)
            self.assertEqual([c.args for c in busy.call_args_list], [(42,), (42,)])
        self.kill.assert_not_called()
        self.assertEqual(self.actions(), ["使用中なので見送り"] * 2
                         + ["接続を確かめられないので見送り"] * 2)

    def test_any_port(self):
        # ポートの書き方によらず、つないでいれば見送り、つないでいなければ止める。
        for flags in ((), ("--remote-debugging-port=9222",), ("--remote-debugging-port=0",),
                      ("-remote-debugging-port=9222",)):
            rows = sample(FLAG, *flags)
            for using in ("使用中なので見送り", None):
                self.run_fake(Mock(side_effect=[rows, rows, {}]), Mock(return_value=using))
        self.assertEqual(self.kill.call_count, 4)
        self.assertEqual(self.out.getvalue().count("使用中なので見送り"), 4)
        self.held.assert_not_called()

    def test_pipe(self):
        # パイプで CDP を使う Chrome は、fd 3・4 のどちらかに相手がいれば、TCP を調べずに見送る。
        # 相手が見えれば、種類によらず（t の行がなくても）、lsof が WARNING を出しても使用中とする。
        # -- より後ろは見ない。
        self.assertFalse(sample(FLAG, "--", "--remote-debugging-pipe")[42].pipe)
        busy = Mock(return_value=None)
        runs = [lsof(0, out) for out in (
            PIPE_HELD, SOCKET_HELD, *HALF_HELD,
            "p42\nf3\nn->0xc53c98826639fed0\nf4\nn->0x97d945c0c2a7e9\n",
            "p42\nf3\ntFIFO\nn/tmp/cdp/in.fifo\nf4\ntunix\nn->0xf3b39aad4b4fc9a4\n")]
        runs.append(lsof(1, PIPE_HELD, "lsof: WARNING"))
        for flag in ("--remote-debugging-pipe", "-remote-debugging-pipe",
                     "--remote-debugging-pipe=cbor"):
            rows = sample(FLAG, flag)
            for run in runs:
                held = Mock(wraps=lambda pid: r.piped(pid, run))
                self.run_fake(lambda pid=None: rows, busy, held)
                held.assert_called_once_with(42)
        busy.assert_not_called()
        self.kill.assert_not_called()
        self.assertEqual(self.actions(), ["パイプで使用中なので見送り"] * 3 * len(runs))
        # 上の出力を打ったときと同じ形で lsof を打つ。
        run = Mock(return_value=SimpleNamespace(returncode=0, stdout=PIPE_HELD, stderr=""))
        r.piped(42, run)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("-p"):], ["-p", "42", "-d", "3,4", "-F", "ftn"])

    def test_pipe_closed(self):
        # パイプの相手がいない Chrome（本体が固まって終われずに残ったものなど）は、
        # パイプでない Chrome と同じく TCP の接続で決める。fd 3・4 がない（何も出さずに 0）ときも同じ。
        rows = sample(FLAG, "--remote-debugging-pipe")
        for out in (PIPE_GONE, SOCKET_GONE, ""):
            held = Mock(wraps=lambda pid: r.piped(pid, lsof(0, out)))
            r.reap(scan=lambda: rows, kill=self.kill, busy=Mock(return_value=None), held=held)
            self.run_fake(Mock(side_effect=[rows, rows, {}]), Mock(return_value=None), held)
            busy = Mock(return_value="使用中なので見送り")
            self.run_fake(lambda pid=None: rows, busy, held)
            busy.assert_called_once_with(42)
            self.assertEqual(held.call_count, 3)
        self.assertEqual(self.kill.call_args_list, [call(42, signal.SIGTERM)] * 3)
        self.assertEqual(self.actions(), ["候補", "SIGTERM 送信", "終了または再確認できず",
                                          "使用中なので見送り"] * 3)

    def test_pipe_unknown(self):
        # パイプを調べる lsof が失敗・時間切れなら、TCP を調べずに見送る。
        # 終わったプロセスを調べると、何も出さずに 1 で終わる。
        def broken(*a, **k):
            raise OSError("lsof がない")

        def hang(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        rows = sample(FLAG, "--remote-debugging-pipe")
        busy = Mock(return_value=None)
        runs = (broken, hang, lsof(1), lsof(2, PIPE_GONE), lsof(0, PIPE_GONE, "lsof: WARNING"))
        for run in runs:
            self.run_fake(lambda pid=None: rows, busy, lambda pid: r.piped(pid, run))
        busy.assert_not_called()
        self.kill.assert_not_called()
        self.assertEqual(self.actions(), ["接続を確かめられないので見送り"] * len(runs))

    def test_pipe_unknown_form(self):
        # 相手がいないと言えるのは、名前が空の PIPE と、->(none) の unix だけ。
        # ほかの形は、相手が生きていても相手を出さないことがあるので、TCP を調べずに見送る。
        rows = sample(FLAG, "--remote-debugging-pipe")
        busy = Mock(return_value=None)
        forms = (
            FIFO, UNIX_PATH,
            "p42\nf3\ntPIPE\nf4\ntPIPE\n", "p42\nf3\nf4\n",                  # n の行がない
            "p42\nf3\nn\nf4\nn\n", "p42\nf3\nn->(none)\nf4\nn->(none)\n",    # t の行がない
            "p42\nf3\ntPIPE\nn\nf4\ntFIFO\nn/tmp/cdp/out.fifo\n",            # 片方だけ知らない形
            "p42\nf3\ntunix\nn\nf4\ntunix\nn\n",                              # 名前が空の unix
            "p42\nf3\ntPIPE\nn->(none)\nf4\ntPIPE\nn->(none)\n",              # ->(none) の PIPE
            "p42\nf3\ntKQUEUE\nn\nf4\ntKQUEUE\nn\n",                          # 知らない種類
            "p42\n",                                                          # fd の行がない
        )
        for out in forms:
            self.assertEqual(r.piped(42, lsof(0, out)), "接続を確かめられないので見送り", out)
            self.run_fake(lambda pid=None: rows, busy, lambda pid: r.piped(pid, lsof(0, out)))
        busy.assert_not_called()
        self.kill.assert_not_called()
        self.assertEqual(self.actions(), ["接続を確かめられないので見送り"] * len(forms))

    def test_connected(self):
        def broken(*a, **k):
            raise OSError("lsof がない")

        self.assertIsNone(r.connected(42, lsof(1)))
        for run in (lsof(0, "COMMAND PID\nChrome 42 TCP\n"),
                    lsof(1, "Chrome 42 TCP\n", "lsof: error")):
            self.assertEqual(r.connected(42, run), "使用中なので見送り")
        for run in (lsof(1, err="lsof: error"), lsof(2), lsof(0), broken):
            self.assertEqual(r.connected(42, run), "接続を確かめられないので見送り")

    def test_mounts(self):
        # 応答しない NFS の WARNING で見送りにならないよう、lsof にマウントの stat をさせない。
        for check in (r.connected, r.piped):
            run = Mock(return_value=SimpleNamespace(returncode=1, stdout="", stderr=""))
            check(42, run)
            args = run.call_args.args[0]
            self.assertIn("-b", args)
            self.assertIn("-w", args)

    def test_hang(self):
        # lsof が時間切れなら確かめられないとして見送り、ps が時間切れなら OSError にする。
        def hang(cmd, **kwargs):
            self.assertIn("timeout", kwargs)
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        self.assertEqual(r.connected(42, hang), "接続を確かめられないので見送り")
        self.assertEqual(r.piped(42, hang), "接続を確かめられないので見送り")
        with self.assertRaises(OSError):
            r.snapshot(run=hang)

    def test_reused(self):
        for other in (replace(self.main, age=1), replace(self.main, cmd=("other",))):
            self.run_fake(Mock(side_effect=[self.row, {42: other}]))
        self.kill.assert_not_called()
        self.assertIn("見送り", self.out.getvalue())

    def test_term(self):
        self.run_fake(Mock(side_effect=[self.row, self.row, {}]))
        self.kill.assert_called_once_with(42, signal.SIGTERM)

    def test_timeout(self):
        rows = self.row.copy()
        for pid, flag in [(43, FLAG), (44, FLAG + "2")]:
            rows.update(sample("--type=gpu-process", flag, path=CHROME + " Helper (Aperitif)",
                               parent=42, pid=pid))
        self.run_fake(lambda pid=None: rows)
        self.assertEqual(self.now, 10)
        self.assertEqual([c.args for c in self.kill.call_args_list],
                         [(42, signal.SIGTERM), (42, signal.SIGKILL), (43, signal.SIGKILL)])


if __name__ == "__main__":
    unittest.main()
