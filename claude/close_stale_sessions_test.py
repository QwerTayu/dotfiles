"""close-stale-sessions.py を、偽の hc（testdata/fakehc）と仮の sessions・projects に向けて動かすテスト。
本物の herdr-core・本物の ~/.claude には触れない。

  python3 -I claude/close_stale_sessions_test.py -v
"""
import contextlib
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "close-stale-sessions.py"
FAKE = HERE / "testdata/fakehc"
EXIT = ["/", "e", "x", "i", "t"]


def load():
    spec = importlib.util.spec_from_file_location("css", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def orphan_sleep() -> int:
    """テストのプロセスの子にならない sleep を作る（子だと、終わってもゾンビで残り kill(pid, 0) が通るため）。"""
    out = subprocess.run(["/bin/sh", "-c", "sleep 300 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True)
    return int(out.stdout.strip())


def iso(days_ago: float) -> str:
    t = time.time() - days_ago * 86400
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        (self.tmp / "sessions").mkdir()
        (self.tmp / "projects/p").mkdir(parents=True)
        self.state = self.tmp / "state.json"
        self.terms = {}
        self.pids = []
        self.css = load()
        self.css.HC = str(FAKE)
        self.css.SESSIONS = self.tmp / "sessions"
        self.css.PROJECTS = self.tmp / "projects"
        self.css.core_running = lambda: True
        self.css.user_idle_seconds = lambda: 3600.0  # 人は 1 時間触っていない
        self._env = os.environ.get("FAKEHC_STATE")
        os.environ["FAKEHC_STATE"] = str(self.state)

    def tearDown(self):
        for p in self.pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(p, signal.SIGKILL)
        if self._env is None:
            os.environ.pop("FAKEHC_STATE", None)
        else:
            os.environ["FAKEHC_STATE"] = self._env
        self._tmp.cleanup()

    def transcript(self, sid: str, lines: list[dict], project: str = "p"):
        d = self.tmp / "projects" / project
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{sid}.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))

    def term(self, addr, *, status="idle", days=10.0, input="", agent="claude-code", pid=None, sid=None,
             session_file=True, **extra):
        if pid is None:
            pid = orphan_sleep()
            self.pids.append(pid)
        sid = sid or f"sid-{addr.replace('/', '-')}-0000"
        if session_file:
            (self.tmp / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid}))
            self.transcript(sid, [{"type": "user", "timestamp": iso(days)}, {"type": "mode"}])
        self.terms[addr] = {"agent": agent, "status": status, "pid": pid, "cwd": f"/work/{addr}", "input": input, **extra}
        return pid

    def run_script(self, *argv):
        self.state.write_text(json.dumps({"terminals": self.terms, "log": []}))
        out, err = io.StringIO(), io.StringIO()
        old = sys.argv
        sys.argv = ["close-stale-claude", *argv]
        exc = None
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = self.css.main()
        except BaseException as e:  # スクリプトが落ちたら、そのまま記録する（argparse の SystemExit も）
            rc, exc = None, e
        finally:
            sys.argv = old
        st = json.loads(self.state.read_text())
        return rc, exc, out.getvalue(), err.getvalue(), st

    @staticmethod
    def keys_to(st, addr):
        return [e[2:] for e in st["log"] if e[0] == "keys" and e[1] == addr]


class Safety(Base):
    """キーが届くのは「idle か done」かつ「7 日より古い」会話だけ。
    Enter が押されるのは、打ったあとの入力欄が /exit だけのときだけ。"""

    def test_only_stale_idle_empty_sessions_get_enter(self):
        p = {}
        p["working"] = self.term("t1", status="working", days=10)
        p["blocked"] = self.term("t2", status="blocked", days=10)
        p["error"] = self.term("t3", status="error", days=10)
        p["recent"] = self.term("t4", status="idle", days=6.9)
        p["draft"] = self.term("t5", status="idle", days=10, input="abc")
        p["empty_idle"] = self.term("t7", status="idle", days=10)
        p["empty_done"] = self.term("t8", status="done", days=7.1)
        p["shell"] = self.term("t9", status=None, agent="bash", fg_name="bash", days=10)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(rc, 0)
        for a in ("t1", "t2", "t3", "t4", "t9"):
            self.assertEqual(self.keys_to(st, a), [], a)
        self.assertNotIn(["enter"], self.keys_to(st, "t5"))
        self.assertEqual(st["terminals"]["t5"]["input"], "abc")
        for a in ("t7", "t8"):
            self.assertEqual(st["terminals"][a]["submitted"], ["/exit"], a)
        time.sleep(0.2)
        alive = {k: self.css.alive(v) for k, v in p.items()}
        self.assertEqual({k for k, v in alive.items() if not v}, {"empty_idle", "empty_done"})
        self.assertIn("2 個を閉じた", out)

    def test_without_apply_sends_no_keys(self):
        self.term("t7", status="idle", days=10)
        rc, exc, out, err, st = self.run_script()
        self.assertEqual([e for e in st["log"] if e[0] == "keys"], [])
        self.assertIn("候補 t7", out)


class InputBox(Base):
    """入力欄（上下が罫線で、❯ の次が NBSP の行）だけを見る。"""

    def test_no_keys_when_a_dialog_is_shown(self):
        # 入力欄の代わりに選ぶ画面が出ている。履歴の最後の依頼が /exit でも、そうでなくても、1 文字も打たない
        self.term("t1", status="idle", days=10, dialog=True, history="/exit")
        self.term("t2", status="done", days=10, dialog=True)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [])
        self.assertEqual(self.keys_to(st, "t2"), [])

    def test_no_enter_for_a_multiline_draft(self):
        # 1 行目が空で、2 行目に下書きがある（カーソルは 1 行目）
        self.term("t1", status="idle", days=10, below=["2 行目の大事な下書き"])
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertNotIn("submitted", st["terminals"]["t1"])

    def test_no_enter_for_a_leading_space_draft(self):
        self.term("t1", status="idle", days=10, input=" ")
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertEqual(st["terminals"]["t1"]["input"], " ")


class UserPresent(Base):
    def test_no_keys_while_someone_uses_the_mac(self):
        self.css.user_idle_seconds = lambda: 60.0  # 1 分前にキーボードかマウスを触った
        self.term("t1", status="idle", days=10)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual([e for e in st["log"] if e[0] == "keys"], [])
        self.assertIn("候補 t1", out)
        self.assertIn("0 個を閉じた", out)

    def test_stops_when_someone_comes_back_midway(self):
        # 1 つ目を閉じたあとで、人が戻ってきた
        seen = iter([3600.0, 3600.0, 5.0, 5.0, 5.0])
        self.css.user_idle_seconds = lambda: next(seen)
        self.term("t1", status="idle", days=10)
        self.term("t2", status="idle", days=10)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(st["terminals"]["t1"]["submitted"], ["/exit"])
        self.assertEqual(self.keys_to(st, "t2"), [])

    def test_real_idle_time_reads_a_number(self):
        v = load().user_idle_seconds()
        self.assertIsInstance(v, float)
        self.assertGreaterEqual(v, 0.0)


class NoBlindBackspace(Base):
    """打ったあと、入力欄の末尾が自分の打った /exit だと確かめられたときだけ消す。"""

    def typing_during_wait(self, addr, text):
        """/exit を打ったあとの 1 秒の待ちのあいだに、人が入力欄に text を足す（時計を差し替える）。"""
        state = self.state

        def sleep(_):
            st = json.loads(state.read_text())
            st["terminals"][addr]["input"] += text
            state.write_text(json.dumps(st))
            sleep_hook[0] = time.sleep  # 1 回だけ足す

        sleep_hook = [sleep]
        self.css.time = type("Clock", (), {"time": staticmethod(time.time),
                                           "sleep": staticmethod(lambda s: sleep_hook[0](s))})

    def test_user_text_after_exit_is_not_deleted(self):
        self.term("t1", status="idle", days=10)
        self.typing_during_wait("t1", "追記")
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertNotIn(["backspace"] * 5, self.keys_to(st, "t1"))
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertEqual(st["terminals"]["t1"]["input"], "/exit追記")  # 人の「追記」は残る
        self.assertIn("手で", err)

    def test_unreadable_screen_after_typing_is_not_deleted(self):
        self.term("t1", status="idle", days=10)
        state = self.state

        def sleep(_):  # 打ったあと、画面が読めなくなる
            st = json.loads(state.read_text())
            st["terminals"]["t1"]["read_fail"] = True
            state.write_text(json.dumps(st))

        self.css.time = type("Clock", (), {"time": staticmethod(time.time), "sleep": staticmethod(sleep)})
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [EXIT])

    def test_draft_is_not_touched(self):
        # 入力欄に文字がある（下書きか、薄く出る提案）。カーソルが途中にあると /exit が下書きの途中に入るので、1 文字も打たない
        for draft in ("abc", "あとで送る依頼", 'Try "how do I log an error?"'):
            with self.subTest(draft=draft):
                self.terms.clear()
                self.term("t1", status="idle", days=10, input=draft)
                rc, exc, out, err, st = self.run_script("--apply")
                self.assertIsNone(exc)
                self.assertEqual(self.keys_to(st, "t1"), [])
                self.assertEqual(st["terminals"]["t1"]["input"], draft)
                self.assertIn("入力欄に文字がある", err)
                self.assertNotIn(draft, out + err)  # 中身はログに書かない


class RecheckBeforeEnter(Base):
    """Enter の直前に、記録の時刻・状態・入力欄を見直す。見直しに失敗したら、打った /exit を残さない。"""

    def on_wait(self, fn):
        self.css.time = type("Clock", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: fn())})

    def test_used_while_typing_is_not_closed(self):
        pid = self.term("t1", status="done", days=10)

        def used():  # 記録を読んだあと、会話が使われた
            with (self.tmp / "projects/p/sid-t1-0000.jsonl").open("a") as f:
                f.write(json.dumps({"type": "assistant", "timestamp": iso(0)}) + "\n")

        self.on_wait(used)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertEqual(st["terminals"]["t1"]["input"], "")
        self.assertTrue(self.css.alive(pid))

    def test_failed_recheck_leaves_no_exit(self):
        # 見直しの hc get が 1 回だけ失敗した。同じ claude だと確かめ直せたので、打った /exit を消す
        self.term("t1", status="idle", days=10)

        def flaky():
            st = json.loads(self.state.read_text())
            st["terminals"]["t1"]["get_fail_once"] = True
            self.state.write_text(json.dumps(st))

        self.on_wait(flaky)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertEqual(st["terminals"]["t1"]["input"], "")

    def test_unconfirmable_terminal_keeps_exit_and_says_so(self):
        # 見直しの hc get が失敗し続ける。前に出ているのが同じ claude か分からないので、何も送らず、手で確かめるよう出す
        self.term("t1", status="idle", days=10)

        def gone():
            st = json.loads(self.state.read_text())
            st["terminals"]["t1"]["get_fail"] = True
            self.state.write_text(json.dumps(st))

        self.on_wait(gone)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [EXIT])
        self.assertIn("手で確かめる", err)

    def test_no_keys_to_another_program(self):
        # 打っているあいだに claude が終わり、別のプログラム（vim）が前に出た
        self.term("t1", status="idle", days=10)

        def replaced():
            st = json.loads(self.state.read_text())
            st["terminals"]["t1"].update(fg_name="vim", pid=1)
            self.state.write_text(json.dumps(st))

        self.on_wait(replaced)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [EXIT])  # vim には何も送らない

    def replace_with_vim(self, **extra):
        st = json.loads(self.state.read_text())
        st["terminals"]["t1"].update(fg_name="vim", pid=1, **extra)
        self.state.write_text(json.dumps(st))

    def test_no_backspace_to_another_program_after_a_draft(self):
        # 空白だけの下書き（打つ前は空に見える）に /exit を打った直後、claude が終わって vim が前に出た
        # （画面には「 /exit」が残り、末尾の /exit を消す枝を通る）
        self.term("t1", status="idle", days=10, input=" ")
        self.on_wait(self.replace_with_vim)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [EXIT])

    def test_no_backspace_to_another_program_when_recheck_fails(self):
        # /exit を打ったあと、前のプログラムが変わり、見直しの hc get も失敗した（画面には「/exit」が残る）
        self.term("t1", status="idle", days=10)
        self.on_wait(lambda: self.replace_with_vim(get_fail=True))
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [EXIT])

    def test_text_added_during_recheck_is_not_sent(self):
        self.term("t1", status="idle", days=10, append_on_second_get="追記")
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertNotIn(["enter"], self.keys_to(st, "t1"))
        self.assertNotIn("submitted", st["terminals"]["t1"])
        self.assertEqual(st["terminals"]["t1"]["input"], "/exit追記")


class Unreported(Base):
    def test_claude_without_state_is_logged_but_not_closed(self):
        # hc ls の agent が bash、状態が null でも、前に出ているのは claude（本物の t1n・t23 と同じ形）
        self.term("t1n", status=None, agent="bash", fg_name="claude", days=12.8)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertIn("t1n", out)
        self.assertIn("状態が分からない", out)
        self.assertEqual(self.keys_to(st, "t1n"), [])


class Remote(Base):
    def test_remote_terminal_is_skipped(self):
        # 手元の t1 は作業中。その pid と同じ番号の pid を、別のマシンの claude が持っている
        pid = self.term("t1", status="working", days=10)
        self.terms["nida/t9"] = {"agent": "claude-code", "status": "idle", "pid": pid, "cwd": "/home/x",
                                 "input": "", "remote": True}
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "nida/t9"), [])
        self.assertNotIn(["get", "nida/t9"], st["log"])


class OneFailure(Base):
    def test_keys_failure_does_not_stop_the_rest(self):
        self.term("t1", status="idle", days=10, keys_fail=True)  # get のあとで終わった端末（hc keys が exit 11）
        self.term("t2", status="idle", days=10)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertIn("t1", err)
        self.assertEqual(st["terminals"]["t2"]["submitted"], ["/exit"])

    def test_get_failure_does_not_stop_the_rest(self):
        self.term("t1", status="idle", days=10, get_fail=True)  # ls のあとで消えた端末（hc get が exit 3）
        self.term("t2", status="idle", days=10)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertIn("t1", err)
        self.assertEqual(st["terminals"]["t2"]["submitted"], ["/exit"])

    def test_broken_session_file_does_not_stop_the_rest(self):
        for broken in ("{壊れた", "null", "[]", '{"sessionId": 12345}', '{"sessionId": "../x"}'):
            with self.subTest(broken=broken):
                self.terms.clear()
                pid = self.term("t1", status="idle", days=10)
                (self.tmp / "sessions" / f"{pid}.json").write_text(broken)
                (self.tmp / "projects/p/12345.jsonl").write_text(json.dumps({"type": "user", "timestamp": iso(10)}) + "\n")
                self.term("t2", status="idle", days=10)
                rc, exc, out, err, st = self.run_script("--apply")
                self.assertIsNone(exc)
                self.assertEqual(self.keys_to(st, "t1"), [])
                self.assertEqual(st["terminals"]["t2"]["submitted"], ["/exit"])


class StateChanged(Base):
    def test_no_enter_when_state_changes_while_typing(self):
        for a, after in (("t1", "working"), ("t2", "blocked")):
            self.term(a, status="idle", days=10, status_after_keys=after)
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        for a in ("t1", "t2"):
            self.assertNotIn(["enter"], self.keys_to(st, a), a)
            self.assertNotIn("submitted", st["terminals"][a], a)
            self.assertEqual(st["terminals"][a]["input"], "", a)  # 打った /exit は消してある


class LastActivity(Base):
    def test_system_lines_do_not_count(self):
        self.term("t3t", status="idle", days=10)
        self.transcript("sid-t3t-0000", [
            {"type": "user", "timestamp": iso(10.8)},
            {"type": "assistant", "timestamp": iso(10.8)},
            # claude --resume で開き直したときや、Remote Control が切れたときに、人が触らなくても足される行
            {"type": "bridge-session"},
            {"type": "system", "subtype": "informational", "content": "Artifact comment monitor", "timestamp": iso(1.9)},
        ])
        rc, exc, out, err, st = self.run_script()
        self.assertIn("候補 t3t", out)

    def test_local_commands_count(self):
        # 10 日前にやり取りし、12 時間前に /rename を打った会話は、使っている
        self.term("t1", status="idle", days=10)
        self.transcript("sid-t1-0000", [
            {"type": "user", "timestamp": iso(10)},
            {"type": "system", "subtype": "local_command",
             "content": "<command-name>/rename</command-name>", "timestamp": iso(0.5)},
        ])
        rc, exc, out, err, st = self.run_script()
        self.assertNotIn("t1", out)

    def test_newest_of_duplicate_transcripts_counts(self):
        # 同じセッション ID の記録が 2 つのプロジェクトにある。どちらが glob の先頭に来ても、新しい方で決める
        self.term("t6", status="idle", days=10, sid="sid-dup-0000")
        for project in ("a-old", "z-old"):
            self.transcript("sid-dup-0000", [{"type": "user", "timestamp": iso(10)}], project)
        self.transcript("sid-dup-0000", [{"type": "user", "timestamp": iso(1 / 24)}], "m-fresh")
        rc, exc, out, err, st = self.run_script()
        self.assertNotIn("t6", out)


class Boundary(Base):
    def test_exactly_seven_days_is_not_stale(self):
        now = 1_800_000_000.0  # 秒の端数がない時刻に止める
        clock = type("Clock", (), {"time": staticmethod(lambda: now), "sleep": staticmethod(time.sleep)})
        self.css.time = clock
        self.term("t1", status="idle", days=0)
        stamp = datetime.fromtimestamp(now - 7 * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.transcript("sid-t1-0000", [{"type": "user", "timestamp": stamp}])
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIsNone(exc)
        self.assertEqual(self.keys_to(st, "t1"), [])  # 「7 日より長く」なので、ちょうど 7 日は閉じない


class LogFormat(Base):
    def test_full_session_id_for_resume(self):
        # ログから claude --resume <ID> に貼れるよう、ID を全部出す
        self.term("t1", status="idle", days=10, sid="0123abcd-4567-89ef-0123-456789abcdef")
        rc, exc, out, err, st = self.run_script()
        self.assertIn("0123abcd-4567-89ef-0123-456789abcdef", out)

    def test_lines_stay_in_order_in_one_file(self):
        # launchd と同じく、標準出力と標準エラーを 1 つのファイルに足す。起きた順に並ぶか
        self.term("t1", status="idle", days=10)               # 閉じる（標準出力）
        self.term("t2", status="idle", days=10, input="abc")  # 閉じない（標準エラー）
        self.term("t3", status="idle", days=10)               # 閉じる（標準出力）
        self.state.write_text(json.dumps({"terminals": self.terms, "log": []}))
        runner = self.tmp / "runner.py"
        runner.write_text(
            "import importlib.util, sys\n"
            "from pathlib import Path\n"
            f"spec = importlib.util.spec_from_file_location('css', {str(SCRIPT)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            f"m.HC = {str(FAKE)!r}\n"
            f"m.SESSIONS = Path({str(self.tmp / 'sessions')!r}); m.PROJECTS = Path({str(self.tmp / 'projects')!r})\n"
            "m.core_running = lambda: True\n"
            "m.user_idle_seconds = lambda: 3600.0\n"
            "sys.argv = ['x', '--apply']; sys.exit(m.main())\n"
        )
        log = self.tmp / "log.txt"
        with log.open("a") as f:
            subprocess.run([sys.executable, "-I", str(runner)], stdout=f, stderr=subprocess.STDOUT, check=True,
                           env={**os.environ, "FAKEHC_STATE": str(self.state)})
        kinds = [l.split()[2] for l in log.read_text().splitlines()]
        self.assertEqual(kinds, ["閉じた", "閉じなかった", "閉じた", "2"], log.read_text())


class Log(Base):
    def test_draft_is_not_written_to_the_log(self):
        self.term("t1", status="idle", days=10, input="未送信のメモ")
        rc, exc, out, err, st = self.run_script("--apply")
        self.assertIn("閉じなかった t1", err)
        self.assertNotIn("未送信のメモ", out + err)


class Args(Base):
    def test_bad_days_are_rejected_before_hc(self):
        self.term("t1", status="idle", days=1 / 1440)  # 1 分前に使った会話
        for bad in ("nan", "inf", "-1"):
            rc, exc, out, err, st = self.run_script("--days", bad, "--apply")
            self.assertIsInstance(exc, SystemExit, bad)
            self.assertNotEqual(exc.code, 0, bad)
            self.assertEqual(st["log"], [], bad)


class CoreRunning(unittest.TestCase):
    """偽の ps で、core_running が holder（herdr-core hold）だけを見つけるか。"""

    def fake_ps(self, procs: dict[int, tuple[str, str]]):
        """procs は {pid: (comm, args)}。-axo pid=,comm= と -o args= -p <pid> だけに答える ps を作る。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "procs.json"
        data.write_text(json.dumps({str(k): v for k, v in procs.items()}))
        ps = Path(tmp.name) / "ps"
        ps.write_text(
            "#!/usr/bin/env -S python3 -I\n"
            "import json, sys\n"
            f"procs = json.load(open({str(data)!r}))\n"
            "a = sys.argv[1:]\n"
            "if a[:2] == ['-axo', 'pid=,comm=']:\n"
            "    for pid, (comm, _) in procs.items(): print(f'{int(pid):5d} {comm}')\n"
            "elif a[:2] == ['-o', 'args=']:\n"
            "    print(procs[a[3]][1])\n"
        )
        ps.chmod(0o755)
        css = load()
        css.PS = str(ps)
        return css

    def test_other_programs_arguments_do_not_count(self):
        css = self.fake_ps({500: ("/opt/homebrew/bin/rg", "rg herdr-core hold readme.md"),
                            501: ("/usr/bin/grep", "grep -q [h]erdr-core hold")})
        self.assertFalse(css.core_running())

    def test_holder_counts(self):
        comm = "/Users/x/.local/share/herdr-core/active/Herdr Core.app/Contents/MacOS/herdr-core"
        css = self.fake_ps({1054: ("/Users/x/.local/bin/herdr-core", "/Users/x/.local/bin/herdr-core --hc-launchd /tmp/r"),
                            1101: (comm, f"{comm} hold --socket /x.sock")})
        self.assertTrue(css.core_running())

    def test_core_without_holder_does_not_count(self):
        css = self.fake_ps({1054: ("/Users/x/.local/bin/herdr-core", "/Users/x/.local/bin/herdr-core --hc-launchd /tmp/r")})
        self.assertFalse(css.core_running())


class Plist(unittest.TestCase):
    """launchd の plist のコマンドを、まっさらな HOME で動かす（新しい Mac で setup.sh した直後と同じ）。"""

    def run_plist(self, home: Path) -> subprocess.CompletedProcess:
        import plistlib
        plist = plistlib.loads((HERE.parent / "launchd/com.qwertayu.close-stale-claude.plist").read_bytes())
        return subprocess.run(plist["ProgramArguments"], env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                              capture_output=True, text=True, timeout=30)

    def test_no_python_yet_exits_quietly(self):
        with tempfile.TemporaryDirectory() as home:
            r = self.run_plist(Path(home))
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_logs_folder_is_created(self):
        with tempfile.TemporaryDirectory() as home:
            home = Path(home)
            bin_ = home / ".local/bin"
            bin_.mkdir(parents=True)
            (bin_ / "python3").symlink_to(sys.executable)
            script = bin_ / "close-stale-claude"
            script.write_text("print('ran')\n")  # 本物は動かさない（本物の hc に届くため）
            r = self.run_plist(home)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("ran", (home / "Library/Logs/close-stale-claude.log").read_text())


if __name__ == "__main__":
    unittest.main()
