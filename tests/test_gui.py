import importlib.util
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path


GUI_AVAILABLE = (
    sys.platform.startswith("linux")
    and os.environ.get("DISPLAY")
    and importlib.util.find_spec("tkinter")
    and importlib.util.find_spec("pyte")
)


@unittest.skipUnless(GUI_AVAILABLE, "Requires Linux X11, Tkinter, and pyte")
class DesktopTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from cmdlinux.gui import DesktopTerminal

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGINT, previous)
        self.root = tk.Tk()
        self.app = DesktopTerminal(self.root)
        self.addCleanup(self.app.close)

    def until(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.01)
        self.fail(self.output())

    def output(self):
        return self.app.text.get("1.0", "end")

    def test_session_scroll_clipboard_and_restart(self):
        self.until(lambda: "CMD for Linux" in self.output() and ">" in self.output())
        self.app.send(b"md example&&cd example&&echo success>result.txt\r")
        self.until(lambda: Path("example/result.txt").is_file())
        self.assertEqual(Path("example/result.txt").read_text(), "success\n")

        self.root.clipboard_clear()
        self.root.clipboard_append("for /l %i in (1,1,80) do echo line-%i\n")
        self.app.paste()
        self.until(lambda: "\nline-80\n" in self.output())
        self.app.move_scroll(70)
        self.until(lambda: "\nline-10\n" in self.output() and "\nline-80\n" not in self.output())
        self.app.move_scroll(-70)
        self.until(lambda: "\nline-80\n" in self.output())
        self.app.send(b"/bin/sleep 15\r")
        self.until(lambda: "/bin/sleep 15\n" in self.output())
        self.app.text.focus_force()
        self.root.update()
        self.app.text.event_generate("<Control-KeyPress-c>")
        self.until(lambda: "^C" in self.output())
        self.app.send(b"echo resumed>resumed.txt\r")
        self.until(lambda: Path("example/resumed.txt").is_file())
        self.app.send(b"exit 23\r")
        self.until(lambda: self.app.pid is None)
        self.assertIn("退出码 23", self.app.status.cget("text"))

        self.app.start()
        self.until(lambda: "CMD for Linux" in self.output() and ">" in self.output())
        self.assertNotIn("line-80", self.output())

    def test_help_window(self):
        self.until(lambda: ">" in self.output())
        self.app.text.focus_force()
        self.root.update()
        self.app.text.event_generate("<F1>")
        self.until(lambda: self.app.help_window is not None)
        window = self.app.help_window
        window.query.set("dir")
        self.assertIn("DIR /B", window.detail.get("1.0", "end"))
        window.query.set("上级目录")
        self.assertIn("MD", window.commands.get(0, "end"))
        window.query.set("nosuchcommand")
        self.assertEqual(window.commands.size(), 0)
        window.destroy()
        self.app.menu.invoke("命令帮助 (HELP)")
        self.assertTrue(self.app.help_window.winfo_exists())


if __name__ == "__main__":
    unittest.main()
