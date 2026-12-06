"""Built-in commands and their CMD-style options."""

import datetime
import fnmatch
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .arithmetic import calculate
from .shell import (
    ReturnBatch, ExitShell, JumpBatch, VERSION, echo_value, launch, text_file, word_value,
)
from .syntax import CommandError, group_end, render, tokenize


BUILTINS = {}
HELP_TOPICS = {}


@dataclass(frozen=True)
class HelpTopic:
    summary: str
    syntax: str
    example: str
    options: str

    def detail(self):
        parts = [self.summary, self.syntax]
        if self.options:
            parts.append(self.options)
        parts.append("示例\n  " + self.example)
        return "\n\n".join(parts)


OPTIONS = {
    "help": "  命令名    查看指定命令的语法和示例，也可使用 命令名 /?。",
    "cmd": "  /C       执行命令后退出。\n  /K       执行命令后保留会话。\n"
           "  /Q       关闭批处理回显。\n  /V:ON    启用 !变量名! 延迟展开。\n"
           "  /S       处理 /C 或 /K 后命令的首尾引号。\n  /D       兼容选项，跳过自动运行设置。",
    "dir": "  /B       仅显示名称。\n  /S       同时搜索子目录。\n  /W       以方括号标识目录。\n"
           "  /A       D 表示目录，H 表示隐藏项，前置 - 排除该类。\n"
           "  /O       按名称 N、大小 S 或时间 D 排序，前置 - 倒序。",
    "del": "  /P       每次删除前询问。\n  /Q       关闭批量删除时的确认。\n"
           "  /S       同时搜索子目录。\n  /F       接受此兼容选项，删除权限由 Linux 决定。",
    "rd": "  /S       连同所有子目录和文件一起删除。\n  /Q       配合 /S 使用，省略确认。",
    "find": "  /I       忽略大小写。\n  /V       显示不含指定文本的行。\n"
            "  /C       输出匹配行数。\n  /N       显示行号。",
    "sort": "  /R       使用倒序。\n  /+n      从第 n 个字符开始比较。",
    "set": "  /P       提示用户输入变量值。\n  /A       计算整数表达式。\n"
           "  SET name= 删除变量。使用 %name% 读取变量。",
    "if": "  /I       比较时忽略大小写。NOT 表示条件取反。\n"
          "  EXIST 路径、DEFINED 变量名、ERRORLEVEL 数值（大于或等于）。\n"
          "  可用比较式 a==b，或用 EQU、NEQ、LSS、LEQ、GTR、GEQ 比较两个值。",
    "for": "  /D       匹配目录。\n  /L       使用 (起点,步长,终点) 数值序列。\n"
           "  /R       递归遍历目录。\n  在命令行中使用 %i，批处理文件中使用 %%i。",
    "exit": "  /B       从当前批处理返回。code 指定退出码。",
    "prompt": "  $P       当前路径。\n  $G       大于号。\n  $T       当前时间。\n  $$       美元符号。",
    "echo": "  ON 或 OFF 控制批处理回显。使用 ECHO. 输出空行。",
    "cd": "  ..       上级目录。\n  /D       允许指定盘符。C:\\ 对应 Linux 根目录。",
    "call": "  :label   调用当前批处理中的子程序。可用 EXIT /B 或 GOTO :EOF 返回。",
    "goto": "  :EOF     返回到调用处或结束当前批处理。",
}
OPTIONS["copy"] = OPTIONS["move"] = "  /Y       覆盖目标文件前跳过询问。\n  /-Y      覆盖前询问。"


def builtin(*names, summary, example):
    def register(function):
        syntax = function.__doc__.partition("    ")[0]
        for name in names:
            BUILTINS[name] = function
            _, separator, arguments = syntax.partition(" ")
            usage = name.upper() + separator + arguments
            HELP_TOPICS[name] = HelpTopic(summary, usage, example, OPTIONS.get(names[0], ""))
        return function
    return register


def say(streams, text=""):
    print(text, file=streams[1], flush=True)


def values(args):
    return [arg.value for arg in args]


def joined_value(args):
    return "".join((arg.gap if index else "") + arg.value for index, arg in enumerate(args))


def options(args, valid):
    switches, operands = [], []
    for arg in args:
        key = arg.value.lower()
        if arg.raw == arg.value and key in valid:
            switches.append(key)
        else:
            operands.append(arg.value)
    return switches, operands


def require(condition, usage):
    if not condition:
        raise CommandError(usage)


def confirm(streams, message):
    print(message + " [Y/N] ", file=streams[1], end="", flush=True)
    return streams[0].readline().strip().casefold() in ("y", "yes")


def number(value):
    try:
        return int(value, 10)
    except ValueError:
        raise CommandError(f"Expected an integer: {value}") from None


@builtin("help", summary="列出内置命令，或查看某条命令的用法。", example="HELP DIR")
def cmd_help(shell, args, streams):
    """HELP [command]    List built-ins or show a command's syntax."""
    if not args:
        say(streams, "键入 HELP 命令名 或 命令名 /? 可查看详细用法。例如 HELP DIR。\n")
        for name, topic in sorted(HELP_TOPICS.items()):
            say(streams, f"{name.upper():<12}{topic.summary}")
        return
    require(len(args) == 1, "用法为 HELP [命令名]。")
    topic = HELP_TOPICS.get(args[0].value.lower())
    require(topic is not None, f"找不到 {args[0].value} 的帮助。键入 HELP 查看命令列表。")
    say(streams, topic.detail())


@builtin("echo", summary="显示消息或控制批处理命令的回显。", example="ECHO Hello, Linux!")
def cmd_echo(shell, args, streams):
    """ECHO [ON | OFF | message]    Display a message or change batch echo."""
    if not args:
        say(streams, "ECHO is " + ("on." if shell.echo else "off."))
    elif len(args) == 1 and args[0].raw.lower() in ("on", "off"):
        shell.echo = args[0].raw.lower() == "on"
    else:
        say(streams, echo_value(render(args)))


@builtin("rem", summary="在批处理文件中加入注释。", example="REM 这里是注释")
def cmd_rem(shell, args, streams):
    """REM [comment]    Add a comment to a batch file."""


@builtin("ver", summary="显示 CMD for Linux 的版本。", example="VER")
def cmd_ver(shell, args, streams):
    """VER    Display the CMD for Linux version."""
    say(streams, VERSION)


@builtin("cls", summary="清除终端屏幕上的内容。", example="CLS")
def cmd_cls(shell, args, streams):
    """CLS    Clear the terminal screen."""
    if streams[1].isatty():
        print("\x1b[2J\x1b[H", file=streams[1], end="", flush=True)


@builtin("prompt", summary="设置命令提示符的格式。", example="PROMPT $P$G")
def cmd_prompt(shell, args, streams):
    """PROMPT [text]    Set the prompt. $P is the current path and $G is >."""
    shell.set_var("PROMPT", joined_value(args))


@builtin("title", summary="设置终端窗口的标题。", example="TITLE My Console")
def cmd_title(shell, args, streams):
    """TITLE [text]    Set the terminal window title."""
    if streams[1].isatty():
        title = "".join(char for char in joined_value(args) if char.isprintable())
        print(f"\x1b]0;{title}\x07", file=streams[1], end="", flush=True)


@builtin("date", summary="显示当前日期。", example="DATE /T")
def cmd_date(shell, args, streams):
    """DATE /T    Display the current date."""
    require(not args or values(args)[0].lower() == "/t", cmd_date.__doc__)
    say(streams, shell.get_var("DATE"))


@builtin("time", summary="显示当前时间。", example="TIME /T")
def cmd_time(shell, args, streams):
    """TIME /T    Display the current time."""
    require(not args or values(args)[0].lower() == "/t", cmd_time.__doc__)
    say(streams, shell.get_var("TIME"))


@builtin("cd", "chdir", summary="显示当前目录或切换到指定目录。", example="CD ..")
def cmd_cd(shell, args, streams):
    """CD [/D] [path]    Display or change the current directory."""
    if args and args[0].raw.lower() == "/d":
        args = args[1:]
    if args:
        path = shell.path(joined_value(args))
        require(path.is_dir(), f"Directory not found: {path}")
        shell.cwd = path.resolve()
    else:
        say(streams, shell.cmd_path(shell.cwd))


@builtin("pushd", summary="保存当前目录并切换到另一个目录。", example="PUSHD /tmp")
def cmd_pushd(shell, args, streams):
    """PUSHD path    Save the current directory and change to path."""
    require(args, cmd_pushd.__doc__)
    previous = shell.cwd
    cmd_cd(shell, args, streams)
    shell.directories.append(previous)


@builtin("popd", summary="返回上一次使用 PUSHD 保存的目录。", example="POPD")
def cmd_popd(shell, args, streams):
    """POPD    Restore the last directory saved with PUSHD."""
    require(shell.directories and not args, "The directory stack is empty or POPD received arguments.")
    path = shell.directories[-1]
    require(path.is_dir(), f"Directory not found: {path}")
    shell.cwd = shell.directories.pop()


@builtin("dir", summary="列出目录中的文件和子目录。", example="DIR /B /A:-D *.txt")
def cmd_dir(shell, args, streams):
    """DIR [path ...] [/B] [/S] [/W] [/A[:D|-D|H|-H]] [/O[:N|-N|S|-S|D|-D]]"""
    allowed = {
        "/b", "/s", "/w", "/a", "/a:d", "/a:-d", "/a:h", "/a:-h",
        "/o", "/o:n", "/o:-n", "/o:s", "/o:-s", "/o:d", "/o:-d",
    }
    switches, operands = options(args, allowed)
    attributes = next((option for option in reversed(switches) if option.startswith("/a")), "")
    order = next((option for option in reversed(switches) if option.startswith("/o")), "/o:n")
    recurse = "/s" in switches
    bare = "/b" in switches
    any_found = False
    for operand in operands or ["."]:
        path = shell.path(operand)
        folder, mask = (path, "*") if path.is_dir() else (path.parent, path.name)
        if not folder.is_dir():
            continue
        if mask == "*.*":
            mask = "*"
        folders = (Path(root) for root, _, _ in os.walk(folder)) if recurse else (folder,)
        for current in folders:
            entries = []
            for entry in current.iterdir():
                if not fnmatch.fnmatchcase(entry.name, mask.replace("[", "[[]")):
                    continue
                hidden = entry.name.startswith(".")
                directory = entry.is_dir()
                if not attributes and hidden and ("*" in mask or "?" in mask):
                    continue
                if attributes in ("/a:d", "/a:-d") and directory != (attributes == "/a:d"):
                    continue
                if attributes in ("/a:h", "/a:-h") and hidden != (attributes == "/a:h"):
                    continue
                entries.append((entry, directory, entry.lstat()))
            if not entries:
                continue
            any_found = True
            sort_key = {
                "n": lambda item: item[0].name.casefold(),
                "s": lambda item: item[2].st_size,
                "d": lambda item: item[2].st_mtime,
            }[order[-1] if order != "/o" else "n"]
            entries.sort(key=sort_key, reverse="-" in order)
            if not bare:
                say(streams, f" Directory of {shell.cmd_path(Path(os.path.abspath(current)))}")
            for entry, directory, info in entries:
                if bare:
                    say(streams, shell.cmd_path(Path(os.path.abspath(entry))) if recurse else entry.name)
                elif "/w" in switches:
                    say(streams, f"[{entry.name}]" if directory else entry.name)
                else:
                    stamp = datetime.datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")
                    size = "<DIR>" if directory else f"{info.st_size:,}"
                    say(streams, f"{stamp} {size:>14} {entry.name}")
    require(any_found, "File not found.")
    return 0


@builtin("md", "mkdir", summary="创建目录和所需的上级目录。", example="MD \"Project Files\"")
def cmd_mkdir(shell, args, streams):
    """MD path [...]    Create directories and any missing parents."""
    require(args, cmd_mkdir.__doc__)
    for name in values(args):
        shell.path(name).mkdir(parents=True)
    return 0


@builtin("rd", "rmdir", summary="删除指定的目录。", example="RD EmptyFolder")
def cmd_rmdir(shell, args, streams):
    """RD [/S [/Q]] path [...]    Remove directories. /S includes their contents."""
    switches, operands = options(args, {"/s", "/q"})
    require(operands, cmd_rmdir.__doc__)
    for name in operands:
        path = shell.path(name)
        require(path.is_dir() or path.is_symlink(), f"Directory not found: {name}")
        require(path.is_symlink() or path.resolve() not in (shell.cwd, *shell.cwd.parents),
                f"Cannot remove the current directory or an ancestor: {name}")
        if "/s" in switches and "/q" not in switches and not confirm(streams, f"Remove {name} and its contents?"):
            continue
        if path.is_symlink():
            path.unlink()
        elif "/s" in switches:
            shutil.rmtree(path)
        else:
            path.rmdir()
    return 0


@builtin("del", "erase", summary="删除一个或多个文件。", example="DEL /P *.tmp")
def cmd_del(shell, args, streams):
    """DEL [/P] [/Q] [/S] [/F] file [...]    Delete files. /S searches subdirectories."""
    switches, operands = options(args, {"/p", "/q", "/s", "/f"})
    require(operands, cmd_del.__doc__)
    for name in operands:
        path = shell.path(name)
        directory = path.is_dir() and not path.is_symlink()
        folder, mask = (path, "*") if directory else (path.parent, path.name)
        folders = (Path(root) for root, _, _ in os.walk(folder)) if "/s" in switches else (folder,)
        files = [
            entry for parent in folders for entry in shell.matches(str(parent / mask))
            if not entry.is_dir() or entry.is_symlink()
        ]
        require(files, f"File not found: {name}")
        if (directory or mask in ("*", "*.*")) and "/q" not in switches and "/p" not in switches:
            if not confirm(streams, f"Delete all matching files in {folder}?"):
                continue
        for path in files:
            if "/p" not in switches or confirm(streams, f"Delete {path}?"):
                path.unlink()
    return 0


def transfer(shell, args, streams, *, move):
    switches, operands = options(args, {"/y", "/-y", "/b"} if not move else {"/y", "/-y"})
    require(1 <= len(operands) <= 2 and (not move or len(operands) == 2),
            cmd_move.__doc__ if move else cmd_copy.__doc__)
    source_pattern = operands[0]
    sources = [
        path for path in shell.matches(source_pattern, devices=not move)
        if move or path.is_file() or path == Path(os.devnull)
    ]
    require(sources, f"File not found: {source_pattern}")
    destination = shell.path(operands[1], devices=not move) if len(operands) == 2 else shell.cwd
    require(len(sources) == 1 or destination.is_dir(), "Multiple source files require a destination directory.")
    policy = next((switch for switch in reversed(switches) if switch in ("/y", "/-y")), "")
    if not policy:
        policy = shell.get_var("COPYCMD").lower()
    ask = policy == "/-y" or (policy != "/y" and shell.frame is None)
    count = 0
    for source in sources:
        target = destination / source.name if destination.is_dir() else destination
        require(not target.is_dir(), f"Destination is a directory: {target}")
        if target.exists():
            require(not source.samefile(target), f"Source and destination are the same: {source}")
        if (target.exists() or target.is_symlink()) and target != Path(os.devnull) and ask:
            if not confirm(streams, f"Overwrite {target}?"):
                continue
        if move:
            shutil.move(str(source), str(target))
        elif target == Path(os.devnull) or source == Path(os.devnull):
            with source.open("rb") as file, target.open("wb") as sink:
                shutil.copyfileobj(file, sink)
        else:
            shutil.copyfile(source, target)
        count += 1
    say(streams, f"        {count} file(s) {'moved' if move else 'copied'}.")
    return 0


@builtin("copy", summary="将文件复制到指定位置。", example="COPY report.txt backup.txt")
def cmd_copy(shell, args, streams):
    """COPY [/Y | /-Y] source [destination]    Copy a file or a set of matching files."""
    return transfer(shell, args, streams, move=False)


@builtin("move", summary="移动文件或目录。", example="MOVE report.txt Archive")
def cmd_move(shell, args, streams):
    """MOVE [/Y | /-Y] source destination    Move files or directories."""
    return transfer(shell, args, streams, move=True)


@builtin("ren", "rename", summary="更改文件或目录的名称。", example="REN draft.txt final.txt")
def cmd_rename(shell, args, streams):
    """REN source new-name    Rename one file or directory in the same directory."""
    require(len(args) == 2, cmd_rename.__doc__)
    source, name = values(args)
    require(name not in ("", ".", "..") and not any(char in name for char in "/\\:*?"),
            "The new name must be a single filename.")
    path = shell.path(source)
    target = path.with_name(name)
    require(not target.exists() and not target.is_symlink(), f"Destination already exists: {target}")
    path.rename(target)
    return 0


@builtin("type", summary="显示文本文件的内容。", example="TYPE README.md")
def cmd_type(shell, args, streams):
    """TYPE file [...]    Write the contents of one or more files."""
    require(args, cmd_type.__doc__)
    output = streams[1]
    output.flush()
    for name in values(args):
        paths = shell.matches(name, devices=True)
        require(paths, f"File not found: {name}")
        for path in paths:
            with path.open("rb") as source:
                shutil.copyfileobj(source, output.buffer)
    output.flush()
    return 0


@builtin("find", summary="在文件或输入流中查找指定文本。", example="TYPE README.md | FIND /I \"Linux\"")
def cmd_find(shell, args, streams):
    """FIND [/I] [/V] [/C] [/N] "text" [file ...]    Find text in files or input."""
    flags = {"/i", "/v", "/c", "/n"}
    switches = []
    while args and args[0].raw.lower() in flags:
        switches.append(args[0].raw.lower())
        args = args[1:]
    require(args, cmd_find.__doc__)
    needle, *names = values(args)
    if "/i" in switches:
        needle = needle.casefold()

    def search(source):
        count = 0
        for index, line in enumerate(source, 1):
            text = line.casefold() if "/i" in switches else line
            if (needle in text) != ("/v" in switches):
                count += 1
                if "/c" not in switches:
                    prefix = f"[{index}]" if "/n" in switches else ""
                    say(streams, prefix + line.rstrip("\r\n"))
        if "/c" in switches:
            say(streams, str(count))
        return count

    found = 0
    if not names:
        found = search(streams[0])
    for name in names:
        paths = shell.matches(name)
        require(paths, f"File not found: {name}")
        for path in paths:
            say(streams, f"---------- {path.name}")
            with text_file(path, "r") as source:
                found += search(source)
    return 0 if found else 1


@builtin("sort", summary="按行排序文件或标准输入中的文本。", example="SORT /R names.txt")
def cmd_sort(shell, args, streams):
    """SORT [/R] [/+n] [file]    Sort a file or standard input."""
    reverse = False
    column = 0
    names = []
    for arg in args:
        if arg.raw.lower() == "/r":
            reverse = True
        elif re.fullmatch(r"/\+\d+", arg.raw):
            column = max(0, number(arg.raw[2:]) - 1)
        else:
            names.append(arg.value)
    require(len(names) <= 1, cmd_sort.__doc__)
    if names:
        with text_file(shell.path(names[0]), "r") as source:
            lines = list(source)
    else:
        lines = list(streams[0])
    for line in sorted(lines, key=lambda line: line[column:].casefold(), reverse=reverse):
        say(streams, line.rstrip("\r\n"))
    return 0


@builtin("pause", summary="暂停执行，按 Enter 键继续。", example="PAUSE")
def cmd_pause(shell, args, streams):
    """PAUSE    Wait for input before continuing."""
    print("Press Enter to continue . . .", file=streams[1], end="", flush=True)
    streams[0].readline()
    say(streams)


@builtin("set", summary="显示、设置或删除环境变量。", example="SET /A \"count=2+3\"")
def cmd_set(shell, args, streams):
    """SET [name[=value]] | SET /P name=[prompt] | SET /A expression"""
    if args and args[0].raw.lower() in ("/p", "/a"):
        if args[0].raw.lower() == "/a":
            result = calculate(shell, joined_value(args[1:]))
            if shell.frame is None:
                print(result, file=streams[1], end="", flush=True)
            return 0
        name, equals, prompt = joined_value(args[1:]).partition("=")
        require(equals and name, cmd_set.__doc__)
        print(prompt, file=streams[1], end="", flush=True)
        line = streams[0].readline().rstrip("\r\n")
        if not line:
            return 1
        shell.set_var(name, line)
        return 0
    text = joined_value(args)
    name, equals, value = text.partition("=")
    if equals:
        shell.set_var(name, value)
        return
    matches = sorted(key for key in shell.env if key.casefold().startswith(name.casefold()))
    require(matches or not name, f"Environment variable {name} is not defined.")
    for key in matches:
        say(streams, f"{key}={shell.env[key]}")


@builtin("setlocal", summary="在批处理中保存当前环境，开始局部设置。", example="SETLOCAL EnableDelayedExpansion")
def cmd_setlocal(shell, args, streams):
    """SETLOCAL [ENABLEDELAYEDEXPANSION | DISABLEDELAYEDEXPANSION]    Save the batch environment."""
    if shell.frame is None:
        return
    flags = [arg.value.lower() for arg in args]
    modes = {"enabledelayedexpansion", "disabledelayedexpansion", "enableextensions"}
    require(all(flag in modes for flag in flags), cmd_setlocal.__doc__)
    shell.locals.append((shell.env.copy(), shell.delayed))
    for flag in flags:
        if flag.endswith("delayedexpansion"):
            shell.delayed = flag.startswith("enable")
    return 0 if flags else 1


@builtin("endlocal", summary="恢复 SETLOCAL 保存的环境。", example="ENDLOCAL")
def cmd_endlocal(shell, args, streams):
    """ENDLOCAL    Restore the environment saved by SETLOCAL."""
    if shell.frame and len(shell.locals) > shell.frame.local_depth:
        shell.restore_local()


@builtin("if", summary="根据条件决定是否执行命令。", example="IF EXIST README.md (TYPE README.md) ELSE (ECHO Missing)")
def cmd_if(shell, args, streams):
    """IF [/I] [NOT] condition command [ELSE command]    Run a conditional command."""
    index = 0

    def take():
        nonlocal index
        require(index < len(args) and args[index].kind == "word", cmd_if.__doc__)
        token = shell.expand_word(args[index])
        index += 1
        return token

    insensitive = negate = False
    first = take()
    if first.raw.lower() == "/i":
        insensitive = True
        first = take()
    if first.raw.lower() == "not":
        negate = True
        first = take()
    key = first.raw.lower()
    if key == "exist":
        condition = bool(shell.matches(take().value, devices=True))
    elif key == "defined":
        condition = shell.env_key(take().value) in shell.env
    elif key == "errorlevel":
        condition = shell.errorlevel >= number(take().value)
    else:
        left, equals, right = first.raw.partition("==")
        if equals:
            operator = "=="
            if not right:
                right = take().raw
        else:
            op = take().raw
            if op.startswith("=="):
                operator = "=="
                right = op[2:] or take().raw
            else:
                operator, right = op.lower(), take().raw
        if insensitive:
            left, right = left.casefold(), right.casefold()
        if operator != "==" and re.fullmatch(r"-?\d+", left) and re.fullmatch(r"-?\d+", right):
            left, right = int(left), int(right)
        if operator in ("==", "equ"):
            condition = left == right
        elif operator == "neq":
            condition = left != right
        elif operator == "lss":
            condition = left < right
        elif operator == "leq":
            condition = left <= right
        elif operator == "gtr":
            condition = left > right
        elif operator == "geq":
            condition = left >= right
        else:
            raise CommandError(cmd_if.__doc__)
    body = args[index:]
    require(body, cmd_if.__doc__)
    if body[0].kind == "(":
        start = group_end(body) + 1
    else:
        start = len(body)
    for position in range(start, len(body)):
        token = body[position]
        if token.kind == "word" and token.raw.lower() == "else":
            require(position + 1 < len(body), "Missing command after ELSE.")
            return shell.run_command(body[:position] if condition != negate else body[position + 1:], streams)
    return shell.run_command(body, streams) if condition != negate else 0


@builtin("for", summary="按文件、目录或数值范围重复执行命令。", example="FOR /L %i IN (1,1,5) DO ECHO %i")
def cmd_for(shell, args, streams):
    """FOR [/D | /L | /R [path]] %i IN (set) DO command    Repeat a command. In batch use %%i."""
    mode = ""
    folder = shell.cwd
    if args and args[0].raw.lower() in ("/d", "/l", "/r"):
        mode = args[0].raw.lower()
        args = args[1:]
        if mode == "/r" and args and not args[0].raw.startswith("%"):
            folder = shell.path(shell.expand_word(args[0]).value)
            args = args[1:]
    require(len(args) >= 6 and re.fullmatch(r"%[a-zA-Z]", args[0].raw)
            and args[1].raw.lower() == "in" and args[2].kind == "(", cmd_for.__doc__)
    key = args[0].raw[1]
    end = group_end(args, 2)
    require(len(args) > end + 2 and args[end + 1].raw.lower() == "do", cmd_for.__doc__)
    items = [shell.expand_word(token) for token in args[3:end]]
    body = args[end + 2:]

    def entries():
        if mode == "/l":
            limits = re.split(r"[,\s]+", joined_value(items).strip())
            require(len(limits) == 3, "FOR /L requires (start,step,end).")
            start, step, stop = map(number, limits)
            require(step != 0, "FOR /L step must be nonzero.")
            for value in range(start, stop + (1 if step > 0 else -1), step):
                yield str(value)
            return
        folders = (Path(root) for root, _, _ in os.walk(folder)) if mode == "/r" else (None,)
        for parent in folders:
            for item in items:
                for raw in re.split(r'[,;](?=(?:[^"]*"[^"]*")*[^"]*$)', item.raw):
                    if not raw:
                        continue
                    pattern = word_value(raw)
                    wild = "*" in pattern or "?" in pattern
                    if parent is None and not wild:
                        if mode != "/d" or shell.path(pattern).is_dir():
                            yield raw
                        continue
                    path = (parent / pattern) if parent is not None else None
                    for match in shell.matches(str(path) if path is not None else pattern):
                        if wild and match.is_dir() != (mode == "/d"):
                            continue
                        absolute = path is not None or pattern.startswith(("/", "\\")) or ":" in pattern[:2]
                        display = shell.cmd_path(match) if absolute else os.path.relpath(match, shell.cwd)
                        yield f'"{display}"' if raw.startswith('"') else display

    status = 0
    old = shell.loop_vars.get(key)
    try:
        for value in entries():
            shell.loop_vars[key] = value
            status = shell.execute(body, streams)
    finally:
        if old is None:
            shell.loop_vars.pop(key, None)
        else:
            shell.loop_vars[key] = old
    return status


@builtin("call", summary="调用批处理文件或指定标签处的子程序。", example="CALL build.cmd release")
def cmd_call(shell, args, streams):
    """CALL file [arguments] or CALL :label [arguments]    Invoke a batch file or subroutine."""
    require(args, cmd_call.__doc__)
    name = args[0].value
    if name.startswith(":"):
        require(shell.frame is not None, "CALL :label requires a batch file.")
        return shell.run_batch(shell.frame.path, [arg.raw for arg in args[1:]], streams, subroutine=name)
    source = shell.expand_percent(render(args))
    return shell.run_command(tokenize(source), streams, called=True)


@builtin("goto", summary="跳转到批处理文件中的指定标签。", example="GOTO :EOF")
def cmd_goto(shell, args, streams):
    """GOTO label    Jump to :label, or return from the batch file with GOTO :EOF."""
    require(shell.frame is not None and len(args) == 1, cmd_goto.__doc__)
    name = args[0].value
    if name.lower() == ":eof":
        raise ReturnBatch(shell.errorlevel)
    try:
        shell.frame.index = shell.label_index(shell.frame, name)
    except CommandError as error:
        print(f"CMD: {error}", file=streams[2], flush=True)
        raise ReturnBatch(1) from None
    raise JumpBatch()


@builtin("shift", summary="移动批处理参数的位置。", example="SHIFT /1")
def cmd_shift(shell, args, streams):
    """SHIFT [/n]    Shift batch arguments starting at position n (0 through 8)."""
    require(not args or len(args) == 1 and re.fullmatch(r"/[0-8]", args[0].value), cmd_shift.__doc__)
    if shell.frame:
        index = int(args[0].value[1]) if args else 0
        if index < len(shell.frame.arguments):
            del shell.frame.arguments[index]


@builtin("exit", summary="退出命令解释器或返回批处理调用处。", example="EXIT /B 0")
def cmd_exit(shell, args, streams):
    """EXIT [/B] [code]    Exit CMD or return from the active batch file."""
    batch = bool(args and args[0].raw.lower() == "/b")
    if batch:
        args = args[1:]
    require(len(args) <= 1, cmd_exit.__doc__)
    code = number(args[0].value) if args else shell.errorlevel
    if batch and shell.frame:
        raise ReturnBatch(code)
    raise ExitShell(code)


@builtin("cmd", summary="启动新的 CMD 命令解释器。", example="CMD /C DIR /B")
def cmd_cmd(shell, args, streams):
    """CMD [/Q] [/D] [/V:ON | /V:OFF] [/S] [/C command | /K command]"""
    for index, arg in enumerate(args):
        if arg.value.lower() in ("/c", "/k"):
            return launch(shell.child(), [*values(args[:index + 1]), render(args[index + 1:])], streams)
    return launch(shell.child(), values(args), streams)
