"""context-gemini.py runs few processes, however many conversations agy has kept.

Run: python3 -m unittest discover -s codex-gemini-claude/scripts/tests
"""
import contextlib
import io
import json
import os
import runpy
import subprocess
import tempfile
import time
import unittest
from unittest import mock

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "context-gemini.py")


class Run:
    """subprocess.run stand-in: records argv, answers like ps and lsof."""

    def __init__(self, agy_pids=()):
        self.calls = []
        self.agy_pids = agy_pids

    def __call__(self, argv, **_):
        self.calls.append(argv)
        out = ""
        if argv[0] == "ps":
            out = "".join(f"{pid} /opt/homebrew/bin/agy -p hello\n" for pid in self.agy_pids)
        return subprocess.CompletedProcess(argv, 0, out, "")


class ContextGeminiTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.tmp = tempfile.mkdtemp()
        self.folder = os.path.realpath(tempfile.mkdtemp())
        agy = f"{self.home}/.gemini/antigravity-cli"
        os.makedirs(f"{agy}/presence")
        os.makedirs(f"{agy}/conversations")
        os.makedirs(f"{agy}/log")
        # Logged out: the script must not start a real `agy acp`.
        with open(f"{agy}/log/cli-1.log", "w") as f:
            f.write("silent auth failed")
        for n in range(300):
            open(f"{agy}/presence/{n:04}.lock", "w").close()
        for n in range(400):
            with open(f"{agy}/conversations/{n:04}.db", "wb") as f:
                f.write(f"file://{self.folder}/src/a.ts".encode())

    def run_script(self, run):
        out = io.StringIO()
        env = {"HOME": self.home}
        with mock.patch.dict(os.environ, env), mock.patch.object(tempfile, "tempdir", self.tmp), \
                mock.patch.object(subprocess, "run", run), contextlib.redirect_stdout(out):
            try:
                runpy.run_path(SCRIPT, run_name="__main__")
            except SystemExit:
                pass
        return json.loads(out.getvalue())

    def args(self):
        return ["context-gemini.py", "--json", "--cwd", self.folder, "--since", "0"]

    def test_one_scan_for_all_locks_and_conversations(self):
        run = Run()
        with mock.patch("sys.argv", self.args()):
            self.run_script(run)
        lsofs = [c for c in run.calls if c[0] == "lsof"]
        self.assertLessEqual(len(run.calls), 2)
        self.assertEqual(len(lsofs), 1)

    def test_print_runs_take_one_lsof_for_every_pid(self):
        run = Run(agy_pids=[101, 102, 103])
        with mock.patch("sys.argv", self.args()):
            self.run_script(run)
        lsofs = [c for c in run.calls if c[0] == "lsof"]
        self.assertEqual(len(lsofs), 2)
        self.assertIn("101,102,103", lsofs[1])

    def test_sessions_share_a_recent_scan(self):
        first, second = Run(), Run()
        with mock.patch("sys.argv", self.args()):
            self.run_script(first)
            self.run_script(second)
        self.assertGreater(len(first.calls), 0)
        self.assertEqual(second.calls, [])

    def test_a_scan_in_progress_is_not_repeated(self):
        import fcntl
        lock = open(os.path.join(self.tmp, "codex-gemini-claude-scan.lock"), "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            run = Run()
            with mock.patch("sys.argv", self.args()):
                result = self.run_script(run)
            self.assertEqual(run.calls, [])
            self.assertFalse(result["running"])
        finally:
            lock.close()


if __name__ == "__main__":
    unittest.main()
