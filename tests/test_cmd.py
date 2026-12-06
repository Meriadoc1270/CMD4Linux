import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
TARGET = os.environ.get("CMD4LINUX_TEST_BINARY")
ENTRY = [str(Path(TARGET).resolve())] if TARGET else [sys.executable, "-B", str(ROOT / "cmd")]


class CmdTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="cmd tests ")
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name)

    def run_cmd(self, *args, input=None, code=0, env=None):
        result = subprocess.run(
            [*ENTRY, *args], cwd=self.cwd, env=env, input=input,
            capture_output=True, text=True, timeout=12,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def script(self, name, contents):
        (self.cwd / name).write_bytes(contents.strip().replace("\n", "\r\n").encode("utf-8"))

    def test_help_and_version(self):
        self.assertIn("--gui", self.run_cmd("/?"))
        self.assertIn("CMD for Linux", self.run_cmd("/c", "ver"))

    def test_command_help(self):
        lines = self.run_cmd("/c", "HELP").splitlines()
        names = [line[:12].strip() for line in lines[2:]]
        self.assertEqual(names, sorted(set(names)))
        self.assertIn("CHDIR", names)
        self.assertIn("DIR         列出目录中的文件和子目录。", lines)
        for name in ("DIR", "IF", "FOR", "CHDIR"):
            detail = self.run_cmd("/c", "help " + name.lower())
            self.assertEqual(detail, self.run_cmd("/c", name + " /?"))
            self.assertIn("\n" + name + " ", detail)
            self.assertIn("示例", detail)
        self.run_cmd("/c", "HELP nosuchcommand", code=1)

    def test_paths_files_and_redirection(self):
        output = self.run_cmd(
            "/c", 'md "one two"&&pushd "one two"&&echo first>out.txt&&echo second>>out.txt'
            '&&copy /y out.txt copied.txt>NUL&&ren copied.txt renamed.txt'
            '&&move /y renamed.txt moved.txt>NUL&&type moved.txt'
            '&&del /q *.txt&&popd&&rd "one two"',
        )
        self.assertEqual(output.splitlines(), ["first", "second"])
        self.assertFalse((self.cwd / "one two").exists())

    def test_directory_matching(self):
        (self.cwd / "no-ext").touch()
        (self.cwd / "a.txt").touch()
        (self.cwd / ".secret").touch()
        (self.cwd / "directory").mkdir()
        self.assertEqual(self.run_cmd("/c", "dir /b /a:-d *.*").splitlines(),
                         [".secret", "a.txt", "no-ext"])
        self.assertEqual(self.run_cmd("/c", "dir /b /a:d").strip(), "directory")

    def test_null_device(self):
        output = self.run_cmd("/c", "copy /y NUL empty.txt>NUL&&if exist NUL type NUL")
        self.assertEqual(output, "")
        self.assertEqual((self.cwd / "empty.txt").stat().st_size, 0)
        self.run_cmd("/c", "del NUL", code=1)

    def test_pipeline_and_find(self):
        output = self.run_cmd("/c", "(echo Beta&echo alpha&echo Apple)|find /i a|sort")
        self.assertEqual(output.splitlines(), ["alpha", "Apple", "Beta"])
        self.assertEqual(self.run_cmd("/c", "(echo yes&echo no)|find /v yes").strip(), "no")
        self.run_cmd("/c", "echo no|find yes", code=1)

    def test_stderr_redirection_and_conditionals(self):
        output = self.run_cmd(
            "/c", "missing-cmd4linux-command>error.txt 2>&1||echo failed&&type error.txt",
        )
        self.assertEqual(output.splitlines(), ["failed", "CMD: Command not found: missing-cmd4linux-command"])
        self.assertEqual(self.run_cmd("/v:on", "/c", "cmd /c exit 7 & echo !ERRORLEVEL!", code=7).strip(), "7")

    def test_carets_quotes_and_stdin(self):
        output = self.run_cmd("/c", 'echo red^&blue^|green&echo "quoted & text"&echo.')
        self.assertEqual(output.splitlines(), ["red&blue|green", '"quoted & text"', ""])
        self.assertEqual(self.run_cmd(
            "/k", "set answer=ready", input="echo %ANSWER%\necho abc^\ndef\nexit\n",
        ).splitlines(), ["ready", "abcdef"])

    def test_interactive_for_and_redirection(self):
        output = self.run_cmd(
            "/c", '(for /l %i in (3,-1,1) do echo %i)>numbers.txt&set /p num=<numbers.txt&echo done',
        )
        self.assertEqual(output.strip(), "done")
        self.assertEqual((self.cwd / "numbers.txt").read_text().splitlines(), ["3", "2", "1"])

    def test_batch_arguments_loops_and_scope(self):
        self.script("space script.cmd", r"""
@echo off
set "original=outside"
setlocal EnableDelayedExpansion
set original=inside
set /a "n=0"
for /l %%i in (1,1,3) do (
    set /a "n+=%%i"
    echo !n!
)
if /i "%~1"=="some arg" (
    echo matched
) else (
    echo mismatch
)
call :sub "two words"
if errorlevel 7 echo returned
endlocal
echo %original%
shift /1
echo %~1
goto :eof
:sub
echo %~1
exit /b 7
""")
        output = self.run_cmd("/c", '"space script.cmd" "some arg" second', code=7)
        self.assertEqual(output.splitlines(), ["1", "3", "6", "matched", "two words", "returned", "outside", "second"])

    def test_batch_call_and_exit_code(self):
        self.script("outer.cmd", r"""
@echo off
call inner.cmd 42
if not errorlevel 9 exit /b 1
echo done
exit /b 0
""")
        self.script("inner.cmd", r"""
@echo off
echo %1
exit /b 9
""")
        self.assertEqual(self.run_cmd("/c", "outer").splitlines(), ["42", "done"])

    def test_variable_name_case_and_arithmetic(self):
        output = self.run_cmd("/v:on", "/c", 'set "Value=4"&set /a "value+=2, quotient=-7/3"&echo !VALUE! !Quotient!')
        self.assertEqual(output, "-26 -2\n")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux process and path behavior")
    def test_linux_programs_and_early_pipe_exit(self):
        output = self.run_cmd("/c", r'/usr/bin/yes text|/usr/bin/head -n 3')
        self.assertEqual(output.splitlines(), ["text"] * 3)
        self.assertEqual(self.run_cmd("/c", r'cd C:\tmp&&/bin/pwd').strip(), "/tmp")
        output = self.run_cmd("/c", r'echo standalone', env={**os.environ, "PATH": "/nonexistent"})
        self.assertEqual(output.strip(), "standalone")


if __name__ == "__main__":
    unittest.main()
