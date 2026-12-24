import io
import runpy
import signal
import subprocess
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

r = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("kill-stale-headless.py"))))
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DIR = "/private/tmp/chrome profile"
FLAG = "--user-data-dir=" + DIR


def sample(*args, path=CHROME, parent=1, elapsed="01:00:00", pid=42):
    return r.processes(f"{pid} {parent} {elapsed} {path}", lambda _: (path, path, *args))


class Reaper(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.enterContext(redirect_stdout(self.out))
        self.main = sample("--headless=new", FLAG)[42]
        self.row = {42: self.main}
        self.kill = Mock()
        self.now = 0

    def run_fake(self, scan, busy=None):
        def sleep(delay):
            self.now += delay

        r.reap(apply=True, scan=scan, kill=self.kill, sleep=sleep, clock=lambda: self.now,
               busy=busy or Mock(return_value=False))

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
                r.reap(scan=lambda: rows, kill=self.kill, busy=Mock(return_value=False))
        self.assertEqual(self.out.getvalue().count("候補"), 8)
        self.kill.assert_not_called()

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
        rows = sample("--headless=new", FLAG, "--remote-debugging-port=9222")
        busy = Mock(return_value=True)
        r.reap(scan=lambda: rows, kill=self.kill, busy=busy)
        self.run_fake(lambda pid=None: rows, busy)
        self.kill.assert_not_called()
        self.assertEqual([c.args for c in busy.call_args_list], [(42,), (42,)])
        self.assertEqual(self.out.getvalue().count("使用中なので見送り"), 2)
        self.assertNotIn("候補", self.out.getvalue())

    def test_any_port(self):
        # ポートの書き方によらず、つないでいれば見送り、つないでいなければ止める。
        for flags in ((), ("--remote-debugging-port=9222",), ("--remote-debugging-port=0",),
                      ("-remote-debugging-port=9222",)):
            rows = sample(FLAG, *flags)
            for using in (True, False):
                self.run_fake(Mock(side_effect=[rows, rows, {}]), Mock(return_value=using))
        self.assertEqual(self.kill.call_count, 4)
        self.assertEqual(self.out.getvalue().count("使用中なので見送り"), 4)

    def test_pipe(self):
        # パイプで CDP を使う Chrome は、接続がなくても lsof を呼ばずに見送る。-- より後ろは見ない。
        self.assertFalse(sample(FLAG, "--", "--remote-debugging-pipe")[42].pipe)
        busy = Mock(return_value=False)
        for flag in ("--remote-debugging-pipe", "-remote-debugging-pipe",
                     "--remote-debugging-pipe=cbor"):
            rows = sample(FLAG, flag)
            self.run_fake(lambda pid=None: rows, busy)
        busy.assert_not_called()
        self.kill.assert_not_called()
        self.assertEqual(self.actions(), ["使用中なので見送り"] * 3)

    def test_connected(self):
        def run(code, out="", err=""):
            return lambda *a, **k: SimpleNamespace(returncode=code, stdout=out, stderr=err)

        def broken(*a, **k):
            raise OSError("lsof がない")

        self.assertFalse(r.connected(42, run(1)))
        self.assertTrue(r.connected(42, run(0, "COMMAND PID\nChrome 42 TCP\n")))
        self.assertTrue(r.connected(42, run(1, err="lsof: error")))
        self.assertTrue(r.connected(42, run(2)))
        self.assertTrue(r.connected(42, broken))

    def test_mounts(self):
        # 応答しない NFS の WARNING で使用中と答えないよう、lsof にマウントの stat をさせない。
        run = Mock(return_value=SimpleNamespace(returncode=1, stdout="", stderr=""))
        r.connected(42, run)
        args = run.call_args.args[0]
        self.assertIn("-b", args)
        self.assertIn("-w", args)

    def test_hang(self):
        # lsof が時間切れなら使用中とみなし、ps が時間切れなら OSError にする。
        def hang(cmd, **kwargs):
            self.assertIn("timeout", kwargs)
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        self.assertTrue(r.connected(42, hang))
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
