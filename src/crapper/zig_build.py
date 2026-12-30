"""The source lines that the tests of a Zig project reach.

`zig build test --verbose` runs the tests and prints its commands. Tests that passed before may stay in the
cache of Zig, but the command that compiles them is always printed. With `--test-no-exec` and `-femit-bin`
it leaves the test program where we want it, and the program runs under the debugger. The format of a
printed command is that of `std.zig.SubprocessCommand.format`.
"""

import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from crapper.line_hits import LineHits

_LOG_PREFIX = "info(verbose): "
_LISTEN = "--listen=-"
_WORD = re.compile(r'(?:[^\s"\\]|"(?:\\.|[^"\\])*")+', re.DOTALL)
_QUOTED = re.compile(r'"((?:\\.|[^"\\])*)"', re.DOTALL)
_ESCAPE = re.compile(rb"\\([0-7]{3}|.)", re.DOTALL)
_VARIABLE = re.compile(r"(\w+)=(.*)", re.DOTALL)
_CONTROL = {b"a": 7, b"b": 8, b"t": 9, b"n": 10, b"v": 11, b"f": 12, b"r": 13, b"E": 27}


class TestsFailed(Exception):
    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


@dataclass
class Command:
    words: list[str]
    cwd: Path
    environment: dict[str, str]


def _character(match: re.Match) -> bytes:
    code = match[1]
    if len(code) == 3:
        return bytes([int(code, 8)])
    return bytes([_CONTROL[code]]) if code in _CONTROL else code


def _unquote(word: str) -> str:
    def text(match: re.Match) -> str:
        return _ESCAPE.sub(_character, match[1].encode()).decode("utf-8", errors="replace")

    return _QUOTED.sub(text, word)


def words_of(line: str) -> list[str]:
    return [_unquote(word) for word in _WORD.findall(line)]


def _command_of(line: str, module: Path) -> Command | None:
    line = line.removeprefix(_LOG_PREFIX)
    cwd = module
    if line.startswith("cd ") and " && " in line:
        directory, line = line.removeprefix("cd ").split(" && ", 1)
        cwd = module / directory
    words = _WORD.findall(line)
    # The build talks to the compiler and to the test programs with this argument.
    if _LISTEN not in words:
        return None
    environment = {}
    # A program with `=` in its name is in quotes.
    while match := _VARIABLE.fullmatch(words[0]):
        environment[match[1]] = _unquote(match[2])
        words.pop(0)
    return Command([_unquote(word) for word in words if word != _LISTEN], cwd, environment)


def compile_commands(output: str, module: Path) -> list[Command]:
    """The commands `zig test ...`, one for each test program."""

    commands = [_command_of(line, module) for line in output.splitlines()]
    return [command for command in commands if command is not None and command.words[1:2] == ["test"]]


def _run(command: Command, report: Callable[[str], None]) -> str:
    report(f"+ ({command.cwd}) {' '.join(command.words)}")
    done = subprocess.run(
        command.words,
        cwd=command.cwd,
        env={**os.environ, **command.environment},
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if done.returncode != 0:
        report("\n".join(done.stderr.splitlines()[-20:]))
        raise TestsFailed(done.returncode)
    return done.stderr


def line_hits(module: Path, zig: str, report: Callable[[str], None]) -> LineHits:
    """The lines of the project that its tests reach. Only on 64-bit Windows."""

    from crapper import windows_debugger

    hits: LineHits = {}
    output = _run(Command([zig, "build", "test", "--verbose"], module, {}), report)
    with tempfile.TemporaryDirectory(prefix="crapper-") as directory:
        for number, command in enumerate(compile_commands(output, module)):
            program = Path(directory) / f"test{number}.exe"
            command.words += ["--test-no-exec", f"-femit-bin={program}"]
            _run(command, report)
            code, reached = windows_debugger.run([str(program)], module, module)
            if code != 0:
                raise TestsFailed(code)
            for line, count in reached.items():
                hits[line] = hits.get(line, 0) + count
    return hits
