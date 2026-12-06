"""Interactive shell, process execution, and batch-file state."""

import concurrent.futures
import datetime
import os
import random
import re
import shutil
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .syntax import (
    CommandError, IncompleteCommand, Token, group_end, render, split_at_top, tokenize,
)


VERSION = "CMD for Linux 0.1"
TEXT_ENCODING = "utf-8"
NULL_NAME = re.compile(r"(?i)(?:[a-z]:)?nul:?(?:\.[^/\\]*)?")
BATCH_SUFFIXES = {".bat", ".cmd"}
PERCENT = re.compile(r"%%|%~([fdpnxFDPNX]*)([0-9])|%([0-9*])|%([^%\s&<>()|]+)%")
LOOP_REF = re.compile(r"%~([fdpnxFDPNX]*)([a-zA-Z])|%([a-zA-Z])")
DELAYED = re.compile(r"!([^!]+)!")
LABEL = re.compile(r"^\s*:([^:\s]+)")


class ExitShell(Exception):
    def __init__(self, code):
        self.code = code


class ReturnBatch(ExitShell):
    pass


class JumpBatch(Exception):
    pass


@dataclass
class Batch:
    path: Path
    lines: list
    arguments: list
    original_arguments: str
    index: int = 0
    local_depth: int = 0
    labels: dict = field(init=False)

    def __post_init__(self):
        self.labels = {}
        for index, line in enumerate(self.lines):
            match = LABEL.match(line)
            if match:
                self.labels.setdefault(match[1].casefold(), index + 1)

    def readline(self):
        if self.index >= len(self.lines):
            return None
        line = self.lines[self.index]
        self.index += 1
        return line


def text_file(path, mode):
    return open(path, mode, encoding=TEXT_ENCODING, errors="surrogateescape")


def word_value(raw):
    value = []
    quoted = False
    chars = iter(raw)
    for char in chars:
        if char == '"':
            quoted = not quoted
        elif char == "^" and not quoted:
            value.append(next(chars, ""))
        else:
            value.append(char)
    return "".join(value)


def echo_value(raw):
    # Carets escape characters outside quotes. ECHO itself keeps quote characters.
    quoted = False
    chars = iter(raw)
    value = []
    for char in chars:
        if char == '"':
            quoted = not quoted
        if char == "^" and not quoted:
            char = next(chars, "")
        value.append(char)
    return "".join(value)


class Shell:
    def __init__(self, cwd=None, env=None, *, echo=True, delayed=False):
        self.cwd = Path.cwd() if cwd is None else cwd
        self.env = dict(os.environ if env is None else env)
        self.echo = echo
        self.delayed = delayed
        self.errorlevel = 0
        self.frames = []
        self.locals = []
        self.directories = []
        self.loop_vars = {}

    def child(self):
        child = Shell(self.cwd, self.env, echo=self.echo, delayed=self.delayed)
        child.errorlevel = self.errorlevel
        child.loop_vars = self.loop_vars.copy()
        return child

    def env_key(self, name):
        if name in self.env:
            return name
        return next((key for key in self.env if key.casefold() == name.casefold()), name)

    def set_var(self, name, value):
        if not name or "=" in name or "\0" in name or "\0" in value:
            raise CommandError("Invalid environment variable.")
        key = self.env_key(name)
        if value:
            self.env[key] = value
        else:
            self.env.pop(key, None)

    def get_var(self, name, default=""):
        key = self.env_key(name)
        if key in self.env:
            return self.env[key]
        name = name.upper()
        if name == "CD":
            return self.cmd_path(self.cwd)
        if name == "ERRORLEVEL":
            return str(self.errorlevel)
        if name == "RANDOM":
            return str(random.randrange(32768))
        if name == "DATE":
            return datetime.date.today().isoformat()
        if name == "TIME":
            return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-4]
        return default

    @staticmethod
    def cmd_path(path):
        if os.name == "nt":
            return str(path)
        return "C:" + str(path).replace("/", "\\")

    def path(self, name, *, devices=False):
        if NULL_NAME.fullmatch(name):
            if devices:
                return Path(os.devnull)
            raise CommandError(f"NUL is a device: {name}")
        name = name.replace("\\", os.sep)
        if os.name != "nt":
            if name.startswith("//"):
                raise CommandError("UNC paths are unavailable on Linux.")
            if re.match(r"^[a-zA-Z]:", name):
                if name[0].lower() != "c":
                    raise CommandError("Only the C: drive is available.")
                name = name[2:]
        return self.cwd / name

    def matches(self, name, *, devices=False):
        path = self.path(name, devices=devices)
        if devices and NULL_NAME.fullmatch(name):
            return [path]
        if "*" not in name and "?" not in name:
            return [path] if path.exists() or path.is_symlink() else []
        mask = path.relative_to(path.anchor).as_posix()
        if path.name == "*.*":
            mask = path.with_name("*").relative_to(path.anchor).as_posix()
        # CMD wildcards do not give square brackets any special meaning.
        mask = re.sub(r"\*+", "*", mask).replace("[", "[[]")
        return sorted(
            Path(path.anchor).glob(mask),
            key=lambda entry: entry.name.casefold(),
        )

    @property
    def frame(self) -> Optional[Batch]:
        return self.frames[-1] if self.frames else None

    @property
    def prompt(self):
        pattern = self.get_var("PROMPT", "$P$G")
        symbols = {
            "P": self.cmd_path(self.cwd), "N": self.cmd_path(self.cwd)[:1],
            "G": ">", "L": "<", "S": " ", "B": "|", "Q": "=", "A": "&",
            "C": "(", "F": ")", "_": "\n", "$": "$", "E": "\x1b",
            "D": self.get_var("DATE"), "T": self.get_var("TIME"), "V": VERSION,
        }
        return re.sub(r"\$(.)", lambda match: symbols.get(match[1].upper(), match[0]), pattern)

    def modified_argument(self, value, modifiers):
        value = word_value(value)
        if not value or not modifiers:
            return value
        path = Path(os.path.abspath(self.path(value)))
        modifiers = modifiers.lower()
        if "f" in modifiers:
            return self.cmd_path(path)
        pieces = {
            "d": self.cmd_path(path)[:2],
            "p": self.cmd_path(path.parent)[2:].rstrip("\\") + "\\",
            "n": path.stem,
            "x": path.suffix,
        }
        return "".join(pieces[key] for key in "dpnx" if key in modifiers)

    def expand_percent(self, source):
        def substitute(match):
            if match[0] == "%%":
                return "%" if self.frame else match[0]
            modifiers, modified_index, index, variable = match.groups()
            if variable is not None:
                return self.get_var(variable, "" if self.frame else match[0])
            if self.frame is None:
                return match[0]
            if index == "*":
                return self.frame.original_arguments
            position = int(modified_index or index)
            value = self.frame.arguments[position] if position < len(self.frame.arguments) else ""
            return self.modified_argument(value, modifiers) if modified_index else value

        return PERCENT.sub(substitute, source)

    def expand_word(self, token, *, delayed=True):
        if token.kind != "word":
            return token

        def loop(match):
            key = match[2] or match[3]
            if key not in self.loop_vars:
                return match[0]
            value = self.loop_vars[key]
            return self.modified_argument(value, match[1]) if match[2] else value

        raw = LOOP_REF.sub(loop, token.raw)
        value = word_value(raw)
        if delayed and self.delayed:
            raw = DELAYED.sub(lambda match: self.get_var(match[1]), raw)
            value = DELAYED.sub(lambda match: self.get_var(match[1]), value)
        return replace(token, raw=raw, value=value)

    def restore_local(self):
        self.env, self.delayed = self.locals.pop()

    def set_status(self, status):
        if status is not None:
            self.errorlevel = status
            return status
        return 0

    def run_source(self, line, streams, readline=None, *, batch_echo=False):
        if line.lstrip().startswith("::"):
            return 0
        source = line
        while True:
            expanded = self.expand_percent(source).lstrip()
            quiet = expanded.startswith("@")
            if quiet:
                expanded = expanded[1:].lstrip()
            try:
                tokens = tokenize(expanded)
                split_at_top(tokens, ("&", "&&", "||", "|"))
                break
            except IncompleteCommand as error:
                following = readline() if readline else None
                if following is None:
                    raise
                if error.continued:
                    source = source.removesuffix("^") + following
                else:
                    source += "\n" + following
        if batch_echo and self.echo and not quiet and tokens:
            print(self.prompt + expanded, file=streams[1], flush=True)
        return self.execute(tokens, streams)

    def execute(self, tokens, streams):
        status = 0
        for operator, part in split_at_top(tokens, ("&", "&&", "||")):
            if not part:
                if operator in ("&&", "||"):
                    raise CommandError("Missing command after " + operator + ".")
                continue
            if (operator == "&&" and status != 0) or (operator == "||" and status == 0):
                continue
            try:
                pipeline = [stage for _, stage in split_at_top(part, ("|",))]
                if any(not stage for stage in pipeline):
                    raise CommandError("Missing command next to |.")
                status = self.run_pipeline(pipeline, streams)
            except (CommandError, OSError, ValueError) as error:
                print(f"CMD: {error}", file=streams[2], flush=True)
                status = self.set_status(1)
        return status

    def run_pipeline(self, stages, streams):
        if len(stages) == 1:
            return self.run_command(stages[0], streams)

        def run_stage(shell, stage, stage_streams, owned_streams):
            try:
                with ExitStack() as stack:
                    for stream in owned_streams:
                        stack.enter_context(stream)
                    return shell.execute(stage, stage_streams)
            except ExitShell as signal:
                return signal.code
            except BrokenPipeError:
                return 1

        with ExitStack() as stack:
            pipes = []
            for _ in stages[1:]:
                read_fd, write_fd = os.pipe()
                reader = os.fdopen(read_fd, "r", encoding=TEXT_ENCODING, errors="surrogateescape")
                writer = os.fdopen(write_fd, "w", encoding=TEXT_ENCODING, errors="surrogateescape")
                stack.callback(reader.close)
                stack.callback(writer.close)
                pipes.append((reader, writer))
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(stages)) as executor:
                futures = []
                for index, stage in enumerate(stages):
                    # Each pipeline stage owns its pipe endpoints and has private CMD state.
                    left = pipes[index - 1][0] if index else streams[0]
                    right = pipes[index][1] if index < len(pipes) else streams[1]
                    owned = ([left] if index else []) + ([right] if index < len(pipes) else [])
                    futures.append(executor.submit(
                        run_stage, self.child(), stage, (left, right, streams[2]), owned,
                    ))
                statuses = [future.result() for future in futures]
        return self.set_status(statuses[-1])

    def redirect(self, tokens, streams, stack):
        remaining = []
        result = list(streams)
        index = 0
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if token.kind != "redirect":
                remaining.append(token)
                continue
            fd, operator = int(token.raw[0]), token.raw[1:]
            if token.value:
                result[fd] = result[int(token.value)]
                continue
            if index >= len(tokens) or tokens[index].kind != "word":
                raise CommandError("Missing redirection filename.")
            name = self.expand_word(tokens[index]).value
            index += 1
            mode = {"<": "r", ">": "w", ">>": "a"}[operator]
            result[fd] = stack.enter_context(text_file(self.path(name, devices=True), mode))
        return remaining, tuple(result)

    def run_command(self, tokens, streams, *, called=False):
        from . import commands

        tokens = list(tokens)
        while tokens and tokens[0].kind == "word" and tokens[0].raw.startswith("@"):
            first = tokens.pop(0)
            if len(first.raw) > 1:
                tokens.insert(0, replace(first, raw=first.raw[1:], value=first.value[1:]))
                break
        if not tokens:
            return 0
        if tokens[0].kind == "(":
            end = group_end(tokens)
            with ExitStack() as stack:
                extra, redirected = self.redirect(tokens[end + 1:], streams, stack)
                if extra:
                    raise CommandError("Unexpected text after a command group.")
                return self.execute(tokens[1:end], redirected)
        first = self.expand_word(tokens[0]).value.lower()
        asking_help = len(tokens) > 1 and tokens[1].raw == "/?"
        if first == "rem" and not asking_help:
            return 0
        if first in ("if", "for") and not asking_help:
            handler = commands.cmd_if if first == "if" else commands.cmd_for
            return handler(self, tokens[1:], streams)
        with ExitStack() as stack:
            args, redirected = self.redirect(tokens, streams, stack)
            try:
                return self.dispatch(args, redirected, called=called)
            except BrokenPipeError:
                return self.set_status(1)
            except (CommandError, OSError, ValueError) as error:
                print(f"CMD: {error}", file=redirected[2], flush=True)
                return self.set_status(1)

    def dispatch(self, tokens, streams, *, called):
        from . import commands

        tokens = [self.expand_word(token) for token in tokens]
        if not tokens:
            return 0
        name = tokens[0].value
        key = name.lower()
        args = tokens[1:]
        if key.startswith(("echo.", "echo(", "echo:")):
            suffix = tokens[0].raw[5:]
            text = suffix + "".join(token.gap + token.raw for token in args)
            print(echo_value(text), file=streams[1], flush=True)
            return 0
        if key.startswith(("cd.", "cd\\", "cd/")):
            args = [Token("word", tokens[0].raw[2:], name[2:]), *args]
            key = "cd"
        if re.fullmatch(r"[a-z]:", key) and not args:
            if os.name == "nt":
                self.cwd = Path(os.path.abspath(name))
            else:
                self.path(name)
            return 0
        if key in commands.BUILTINS:
            command = commands.BUILTINS[key]
            if len(args) == 1 and args[0].raw == "/?":
                print(commands.HELP_TOPICS[key].detail(), file=streams[1], flush=True)
                return 0
            return self.set_status(command(self, args, streams))
        return self.run_program(name, args, streams, called=called)

    def run_program(self, name, args, streams, *, called=False):
        path = self.path(name)
        explicit = any(separator in name for separator in ("/", "\\")) or re.match(r"^[a-zA-Z]:", name)
        search_dirs = self.get_var("PATH").split(os.pathsep) if not explicit else []
        candidates = [path, *(self.cwd / directory / name for directory in search_dirs)]
        program = None
        for candidate in candidates:
            is_batch = candidate.suffix.lower() in BATCH_SUFFIXES
            if not is_batch and candidate.is_file() and (os.access(candidate, os.X_OK) or explicit):
                program = str(candidate)
                break
            batches = [candidate] if is_batch else []
            if not candidate.suffix:
                batches = [candidate.with_suffix(suffix) for suffix in (".bat", ".cmd", ".BAT", ".CMD")]
            for batch in batches:
                if not batch.is_file():
                    continue
                code = self.run_batch(batch, [token.raw for token in args], streams)
                if self.frame and not called:
                    raise ReturnBatch(code)
                return self.set_status(code)
        if program is None:
            search_path = os.pathsep.join(str(self.cwd / folder) for folder in search_dirs)
            program = None if explicit else shutil.which(name, path=search_path)
            if program is None:
                print(f"CMD: Command not found: {name}", file=streams[2], flush=True)
                return self.set_status(9009)
        for stream in set(streams[1:]):
            stream.flush()
        result = subprocess.run(
            [program, *(token.value for token in args)], cwd=self.cwd, env=self.env,
            stdin=streams[0], stdout=streams[1], stderr=streams[2], check=False,
        )
        return self.set_status(result.returncode if result.returncode >= 0 else 128 - result.returncode)

    def run_batch(self, path, arguments, streams, *, subroutine=None):
        if len(self.frames) >= 32:
            raise CommandError("Batch nesting limit reached.")
        if subroutine is None:
            lines = path.read_text(encoding="utf-8-sig", errors="surrogateescape").split("\n")
        else:
            lines = self.frame.lines
        original = " ".join(arguments)
        name = self.cmd_path(Path(os.path.abspath(path)))
        if " " in name:
            name = '"' + name + '"'
        frame = Batch(path, lines, [name, *arguments], original, local_depth=len(self.locals))
        if subroutine is not None:
            frame.index = self.label_index(frame, subroutine)
        self.frames.append(frame)
        try:
            while (line := frame.readline()) is not None:
                if line.lstrip().startswith(":"):
                    continue
                try:
                    self.run_source(line, streams, frame.readline, batch_echo=True)
                except JumpBatch:
                    continue
                except (CommandError, OSError, ValueError) as error:
                    print(f"CMD: {error}", file=streams[2], flush=True)
                    self.set_status(1)
        except ReturnBatch as signal:
            return signal.code
        finally:
            self.frames.pop()
            while len(self.locals) > frame.local_depth:
                self.restore_local()
        return self.errorlevel

    @staticmethod
    def label_index(frame, target):
        label = target.removeprefix(":").casefold()
        try:
            return frame.labels[label]
        except KeyError:
            raise CommandError(f"Label not found: {target}") from None


USAGE = """CMD for Linux
  cmd [/Q] [/D] [/V:ON | /V:OFF] [/S] [/C command | /K command]
  cmd --gui

  /C  Run the command and exit.
  /K  Run the command and keep reading commands.
  /Q  Turn batch command echo off.
  /D  Accepted for compatibility (there are no AutoRun entries).
  /S  Strip the first and last quotes from a quoted /C or /K command.
  /V  Enable or disable delayed !variable! expansion.
  /?  Show this help. Type HELP at the prompt for built-in commands.
"""


def launch(shell, options, streams):
    mode = None
    strip_quotes = False
    for index, option in enumerate(options):
        key = option.lower()
        if key in ("/c", "/k"):
            mode = key
            command = " ".join(options[index + 1:])
            break
        if key == "/q":
            shell.echo = False
        elif key == "/s":
            strip_quotes = True
        elif key in ("/v:on", "/v:off"):
            shell.delayed = key == "/v:on"
        elif key in ("/?", "--help", "-h"):
            print(USAGE, file=streams[1], end="")
            return 0
        elif key == "--version":
            print(VERSION, file=streams[1])
            return 0
        elif key != "/d":
            raise CommandError(f"Unknown CMD option: {option}")

    try:
        if mode:
            if not command:
                raise CommandError(f"Expected a command after {mode.upper()}.")
            if command.startswith('""') and command.endswith('"'):
                command = command[1:-1]
            elif strip_quotes and command.startswith('"') and command.endswith('"'):
                command = command[1:-1]
            elif command.startswith('"') and command.endswith('"') and command.count('"') == 2:
                inner = command[1:-1]
                if any(char in inner for char in "&|<>()^") or not shell.path(inner).is_file():
                    command = inner
            shell.run_source(command, streams)
            if mode == "/c":
                return shell.errorlevel
        return repl(shell, streams, banner=mode is None)
    except ExitShell as signal:
        return signal.code


def repl(shell, streams, *, banner):
    stdin, stdout, stderr = streams
    interactive = stdin.isatty() and stdout.isatty()
    if interactive and stdin is sys.stdin and stdout is sys.stdout:
        try:
            import readline  # noqa: F401
        except ImportError:
            pass
    if interactive and banner:
        print(VERSION, file=stdout, flush=True)

    def read_line(prompt=""):
        if interactive and stdin is sys.stdin and stdout is sys.stdout:
            try:
                return input(prompt)
            except EOFError:
                return None
        line = stdin.readline()
        return line.rstrip("\r\n") if line else None

    while True:
        try:
            line = read_line(shell.prompt)
            if line is None:
                if interactive:
                    print(file=stdout, flush=True)
                return shell.errorlevel
            shell.run_source(line, streams, lambda: read_line("More? "))
        except KeyboardInterrupt:
            print(file=stdout, flush=True)
            shell.set_status(130)
        except (CommandError, OSError, ValueError) as error:
            print(f"CMD: {error}", file=stderr, flush=True)
            shell.set_status(1)


def main(argv=None):
    options = sys.argv[1:] if argv is None else argv
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        # PyInstaller's bundled libraries are only for this interpreter.
        original_library_path = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original_library_path is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original_library_path
    try:
        if options == ["--gui"]:
            if not sys.platform.startswith("linux"):
                raise CommandError("The desktop window is available on Linux.")
            try:
                from .gui import run_gui
            except ImportError as error:
                raise CommandError(f"Could not load the desktop components: {error}") from None
            return run_gui()
        return launch(Shell(env=env), options, (sys.stdin, sys.stdout, sys.stderr))
    except (CommandError, OSError, ValueError) as error:
        print(f"CMD: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
