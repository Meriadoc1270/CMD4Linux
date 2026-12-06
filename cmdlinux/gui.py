"""Linux desktop window backed by a real pseudo-terminal."""

import ctypes
import errno
import fcntl
import os
import pty
import re
import signal
import struct
import sys
import termios
import tkinter as tk
from itertools import groupby
from pathlib import Path
from tkinter import font, ttk

import pyte

from .commands import HELP_TOPICS
from .syntax import CommandError


FRAME = "#222222"
SCREEN = "#101010"
TEXT = "#d6d6d6"
MUTED = "#b8b8b8"
ANSI = {
    "black": "#101010", "red": "#ff838c", "green": "#82d9a4",
    "brown": "#ecc076", "blue": "#89adff", "magenta": "#d99af4",
    "cyan": "#79ddeb", "white": "#d0dcec",
    "brightblack": "#667c96", "brightred": "#ffa6ad", "brightgreen": "#a4edbc",
    "brightyellow": "#ffe2a7", "brightblue": "#abc5ff", "brightmagenta": "#efb9ff",
    "brightcyan": "#a4f1fb", "brightwhite": "#f4f9ff",
}
KEYS = {
    "Return": b"\r", "KP_Enter": b"\r", "BackSpace": b"\x7f",
    "Delete": b"\x1b[3~", "Insert": b"\x1b[2~", "Escape": b"\x1b",
    "Home": b"\x1b[H", "End": b"\x1b[F", "Tab": b"\t",
    "Up": b"\x1b[A", "Down": b"\x1b[B", "Right": b"\x1b[C", "Left": b"\x1b[D",
    "Prior": b"\x1b[5~", "Next": b"\x1b[6~",
}


def console_font(root):
    # Register the host's font files only for this process, without copying them.
    windows = Path("/mnt/c/Windows/Fonts")
    if windows.is_dir():
        try:
            config = ctypes.CDLL("libfontconfig.so.1")
            add_font = config.FcConfigAppFontAddFile
            add_font.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
            add_font.restype = ctypes.c_int
            for filename in ("consola.ttf", "consolab.ttf", "lucon.ttf"):
                path = windows / filename
                if path.is_file():
                    add_font(None, os.fsencode(path))
        except (OSError, AttributeError):
            pass
    available = set(font.families(root))
    for name in ("Consolas", "Lucida Console", "Liberation Mono", "DejaVu Sans Mono"):
        if name in available:
            return font.Font(root=root, family=name, size=-16)
    fallback = font.nametofont("TkFixedFont", root=root).copy()
    fallback.configure(size=-16)
    return fallback


class CommandHelp(tk.Toplevel):
    def __init__(self, root, mono):
        super().__init__(root)
        self.title("命令帮助 - CMD for Linux")
        self.transient(root)
        self.geometry("836x420")
        self.minsize(500, 300)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        self.bind("<Escape>", lambda event: self.destroy())
        ttk.Label(self, text="查找命令或说明").grid(row=0, column=0, padx=12, pady=12)
        self.query = tk.StringVar(self)
        self.search = ttk.Entry(self, textvariable=self.query)
        self.search.grid(row=0, column=1, sticky="ew", padx=(4, 12))
        self.query.trace_add("write", self.filter_topics)
        self.search.bind("<Down>", lambda event: self.commands.focus_set())
        sidebar = ttk.Frame(self)
        sidebar.grid(row=1, column=0, sticky="ns", padx=(12, 6))
        self.commands = tk.Listbox(sidebar, font=mono, width=13, exportselection=False,
                                   activestyle="none", selectmode="browse")
        scrollbar = ttk.Scrollbar(sidebar, command=self.commands.yview)
        self.commands.configure(yscrollcommand=scrollbar.set)
        self.commands.pack(side="left", fill="y")
        scrollbar.pack(side="right", fill="y")
        self.commands.bind("<<ListboxSelect>>", self.show_topic)
        content = ttk.Frame(self)
        content.grid(row=1, column=1, sticky="nsew", padx=(4, 12))
        self.detail = tk.Text(content, wrap="word", font=mono, padx=12, pady=10,
                              spacing3=4, bg=SCREEN, fg=TEXT, width=1, height=1)
        scroll = ttk.Scrollbar(content, command=self.detail.yview)
        self.detail.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.detail.pack(side="left", fill="both", expand=True)
        ttk.Button(self, text="关闭", command=self.destroy).grid(
            row=2, column=1, sticky="e", padx=12, pady=10)
        self.filter_topics()
        self.search.focus_set()

    def filter_topics(self, *_):
        query = self.query.get().strip().casefold()
        names = [name for name in sorted(HELP_TOPICS)
                 if query in name or query in HELP_TOPICS[name].summary.casefold()]
        self.commands.delete(0, "end")
        if names:
            self.commands.insert("end", *(name.upper() for name in names))
            preferred = query or "help"
            index = names.index(preferred) if preferred in names else 0
            self.commands.selection_set(index)
            self.commands.activate(index)
            self.commands.see(index)
        self.show_topic()

    def show_topic(self, event=None):
        selection = self.commands.curselection()
        text = "没有匹配的命令。"
        if selection:
            name = self.commands.get(selection[0]).lower()
            text = HELP_TOPICS[name].detail()
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")


def terminal_color(name, default):
    if name in ANSI:
        return ANSI[name]
    if re.fullmatch(r"[0-9a-f]{6}", name):
        return "#" + name
    return default


class DesktopTerminal:
    def __init__(self, root):
        self.root = root
        self.master = None
        self.pid = None
        self.input_queue = bytearray()
        self.render_job = None
        self.resize_job = None
        self.last_cursor = 0
        self.scroll_offset = 0
        self.screen = pyte.HistoryScreen(80, 24, history=2000)
        self.stream = pyte.ByteStream(self.screen)

        root.title("CMD for Linux")
        root.geometry("804x466")
        root.minsize(440, 240)
        root.configure(bg=FRAME)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.mono = console_font(root)
        self.help_window = None
        self.bold_mono = self.mono.copy()
        self.bold_mono.configure(weight="bold")
        self.text = tk.Text(root, font=self.mono, bg=SCREEN, fg=TEXT, relief="flat",
                            borderwidth=0, highlightthickness=0, state="disabled", wrap="none",
                            cursor="xterm", padx=7, pady=5, exportselection=False,
                            selectbackground="#d6d6d6", selectforeground="#171717")
        self.text.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = tk.Scrollbar(root, orient="vertical", width=13, command=self.scroll,
                                      bg="#606060", activebackground="#818181", troughcolor="#252525",
                                      borderwidth=0, highlightthickness=0, relief="flat",
                                      elementborderwidth=1)
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label="复制", accelerator="Ctrl+Shift+C", command=self.copy)
        self.menu.add_command(label="粘贴", accelerator="Ctrl+Shift+V", command=self.paste)
        self.menu.add_separator()
        self.menu.add_command(label="清屏", accelerator="Ctrl+L", command=self.clear)
        self.menu.add_command(label="新建会话", command=self.start)
        self.menu.add_separator()
        self.menu.add_command(label="命令帮助 (HELP)", accelerator="F1", command=self.open_help)
        self.text.bind("<Configure>", self.schedule_resize)
        self.text.bind("<KeyPress>", self.key)
        self.text.bind("<F1>", self.open_help)
        self.text.bind("<Control-KeyPress-c>", self.key)
        self.text.bind("<Control-KeyPress-C>", self.key)
        self.text.bind("<Button-3>", self.open_menu)
        self.text.bind("<Button-4>", lambda event: self.move_scroll(3))
        self.text.bind("<Button-5>", lambda event: self.move_scroll(-3))
        self.text.bind("<<Paste>>", self.paste)
        self.text.bind("<<Copy>>", self.copy)

        footer = tk.Frame(root, bg=FRAME)
        footer.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.status = tk.Label(footer, text="", fg=MUTED, bg=FRAME)
        self.status.pack(side="left", padx=7)
        tk.Label(footer, text="F1 命令帮助    右键菜单", fg=MUTED, bg=FRAME).pack(side="right", padx=7)
        self.tags = {}
        self.start()

    def start(self):
        if self.pid is not None:
            return
        self.screen.reset()
        self.stream = pyte.ByteStream(self.screen)
        self.root.title("CMD for Linux")
        self.scroll_offset = 0
        self.input_queue.clear()
        self.reset_text()
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command.append(str(Path(__file__).resolve().parent.parent / "cmd"))
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
        pid, master = pty.fork()
        if pid == 0:
            try:
                # A GUI started in the background may inherit ignored terminal signals.
                for signum in (signal.SIGINT, signal.SIGQUIT, signal.SIGHUP,
                               signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU):
                    signal.signal(signum, signal.SIG_DFL)
                os.execve(command[0], command, env)
            except OSError as error:
                os.write(2, f"CMD: {error}\r\n".encode("utf-8", "replace"))
                os._exit(127)
        self.pid, self.master = pid, master
        os.set_blocking(master, False)
        self.resize_pty()
        self.watch()
        self.menu.entryconfigure("新建会话", state="disabled")
        self.status.configure(text="会话运行中")
        self.text.focus_set()

    def watch(self):
        if self.master is not None:
            mask = tk.READABLE | (tk.WRITABLE if self.input_queue else 0)
            self.root.createfilehandler(self.master, mask, self.on_io)

    def on_io(self, fd, mask):
        if mask & tk.READABLE:
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                data = None
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                data = b""
            if data:
                self.stream.feed(data)
                title = "".join(char for char in self.screen.title if char.isprintable())[:100]
                self.root.title(title or "CMD for Linux")
                self.schedule_render()
            elif data == b"":
                self.release_master()
                self.finish()
                return
        if mask & tk.WRITABLE:
            self.write_queue()

    def write_queue(self):
        if self.master is None:
            return
        try:
            count = os.write(self.master, self.input_queue)
            del self.input_queue[:count]
        except BlockingIOError:
            pass
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            self.input_queue.clear()
        self.watch()

    def release_master(self):
        if self.master is not None:
            self.root.deletefilehandler(self.master)
            os.close(self.master)
            self.master = None
        self.input_queue.clear()

    def finish(self):
        pid, status = os.waitpid(self.pid, os.WNOHANG)
        if not pid:
            self.root.after(20, self.finish)
            return
        self.pid = None
        code = os.waitstatus_to_exitcode(status)
        self.status.configure(text=f"会话已结束 · 退出码 {code}")
        self.menu.entryconfigure("新建会话", state="normal")
        self.schedule_render()

    def close(self):
        self.release_master()
        if self.pid is not None:
            pid, _ = os.waitpid(self.pid, os.WNOHANG)
            if not pid:
                try:
                    os.kill(self.pid, signal.SIGHUP)
                except ProcessLookupError:
                    pass
        self.root.destroy()

    def send(self, data):
        if self.master is not None and data:
            if self.scroll_offset:
                self.move_scroll(-self.scroll_offset)
            self.input_queue.extend(data)
            self.write_queue()

    def key(self, event):
        control = event.state & 4
        shift = event.state & 1
        key = event.keysym
        if shift and key in ("Prior", "Next"):
            return self.page(-1 if key == "Prior" else 1)
        if control and key.lower() == "c" and (shift or self.text.tag_ranges("sel")):
            return self.copy()
        if control and shift and key.lower() == "v":
            return self.paste()
        if control and key.lower() == "l":
            self.clear()
            return "break"
        data = KEYS.get(key)
        if data is None:
            if control and len(key) == 1 and "a" <= key.lower() <= "z":
                data = bytes([ord(key.lower()) - ord("a") + 1])
            else:
                data = event.char.encode("utf-8")
            if event.state & 8 and data:
                data = b"\x1b" + data
        self.send(data)
        return "break"

    def copy(self, event=None):
        if self.text.tag_ranges("sel"):
            self.root.clipboard_clear()
            self.root.clipboard_append(self.text.get("sel.first", "sel.last"))
        self.text.focus_set()
        return "break"

    def open_help(self, event=None):
        if self.help_window is None or not self.help_window.winfo_exists():
            self.help_window = CommandHelp(self.root, self.mono)
        else:
            self.help_window.deiconify()
            self.help_window.lift()
            self.help_window.search.focus_set()
        return "break"

    def open_menu(self, event):
        self.menu.entryconfigure("复制", state="normal" if self.text.tag_ranges("sel") else "disabled")
        self.menu.entryconfigure("粘贴", state="normal" if self.master is not None else "disabled")
        self.menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def paste(self, event=None):
        try:
            clipboard = self.root.clipboard_get()
        except tk.TclError:
            return "break"
        self.send(clipboard.replace("\r\n", "\n").replace("\n", "\r").encode("utf-8"))
        self.text.focus_set()
        return "break"

    def clear(self):
        if self.master is None:
            self.scroll_offset = 0
            self.screen.reset()
            self.schedule_render()
        else:
            self.send(b"\x0c")
        self.text.focus_set()

    def page(self, direction):
        return self.move_scroll(-direction * (self.screen.lines - 1))

    def move_scroll(self, lines):
        self.scroll_offset = max(0, min(len(self.screen.history.top), self.scroll_offset + lines))
        self.screen.dirty.update(range(self.screen.lines))
        self.schedule_render()
        return "break"

    def scroll(self, action, value, unit=None):
        if action == "moveto":
            history = len(self.screen.history.top)
            offset = history - round(float(value) * (history + self.screen.lines))
            self.move_scroll(offset - self.scroll_offset)
        else:
            amount = self.screen.lines - 1 if unit == "pages" else 1
            self.move_scroll(-int(value) * amount)

    def schedule_resize(self, event=None):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(60, self.resize)

    def resize(self):
        self.resize_job = None
        columns = max(12, (self.text.winfo_width() - 14) // self.mono.measure("M"))
        lines = max(4, (self.text.winfo_height() - 10) // self.mono.metrics("linespace"))
        if (columns, lines) != (self.screen.columns, self.screen.lines):
            self.screen.resize(lines=lines, columns=columns)
            self.reset_text()
            self.resize_pty()

    def resize_pty(self):
        if self.master is not None:
            size = struct.pack("HHHH", self.screen.lines, self.screen.columns, 0, 0)
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, size)

    def reset_text(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n" * (self.screen.lines - 1))
        self.text.configure(state="disabled")
        self.screen.dirty.update(range(self.screen.lines))
        self.schedule_render()

    def schedule_render(self):
        if self.render_job is None:
            self.render_job = self.root.after_idle(self.render)

    def tag(self, style):
        if style not in self.tags:
            foreground, background, bold, underline, strike, reverse, cursor = style
            foreground = terminal_color(foreground, TEXT)
            background = terminal_color(background, SCREEN)
            if reverse:
                foreground, background = background, foreground
            if cursor:
                foreground, background = SCREEN, TEXT
            name = f"ansi-{len(self.tags)}"
            self.text.tag_configure(name, foreground=foreground, background=background,
                                    font=self.bold_mono if bold else self.mono,
                                    underline=underline, overstrike=strike)
            self.text.tag_raise("sel")
            self.tags[style] = name
        return self.tags[style]

    def render(self):
        self.render_job = None
        cursor = self.screen.cursor
        dirty = self.screen.dirty | {self.last_cursor, cursor.y}
        self.screen.dirty.clear()
        self.last_cursor = cursor.y
        history = self.screen.history.top
        offset = min(self.scroll_offset, len(history))
        if offset:
            dirty = range(self.screen.lines)
        total = len(history) + self.screen.lines
        self.scrollbar.set((len(history) - offset) / total, (total - offset) / total)
        self.text.configure(state="normal")
        for row in sorted(dirty):
            if not 0 <= row < self.screen.lines:
                continue
            index = row - offset
            line = history[index] if index < 0 else self.screen.buffer[index]
            fragments = []
            for column in range(self.screen.columns):
                cell = line[column]
                active = (not offset and self.master is not None and not cursor.hidden and row == cursor.y
                          and column == min(cursor.x, self.screen.columns - 1))
                style = (cell.fg, cell.bg, cell.bold, cell.underscore,
                         cell.strikethrough, cell.reverse, active)
                fragments.append((style, cell.data))
            # Keep cursor and colored backgrounds, but omit unused trailing spaces.
            blank = ("default", "default", False, False, False, False, False)
            while fragments and fragments[-1] == (blank, " "):
                fragments.pop()
            index = str(row + 1) + ".0"
            self.text.delete(index, index + " lineend")
            for style, group in groupby(fragments, key=lambda fragment: fragment[0]):
                content = "".join(fragment[1] for fragment in group)
                self.text.insert(index + " lineend", content, self.tag(style))
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)


def run_gui():
    try:
        root = tk.Tk(className="CmdForLinux")
    except tk.TclError as error:
        raise CommandError(f"Could not open the Linux desktop window: {error}") from None
    DesktopTerminal(root)
    root.mainloop()
    return 0
