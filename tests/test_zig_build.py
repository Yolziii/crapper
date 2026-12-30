"""The lines are those that `std.zig.SubprocessCommand.format` of Zig 0.17.1 writes."""

import os
from pathlib import Path

from crapper.zig_build import compile_commands, words_of


def test_words_with_and_without_quotes():
    assert words_of(r'zig test -Mroot=src/a.zig') == ["zig", "test", "-Mroot=src/a.zig"]
    assert words_of(r'"C:\\a b\\zig.exe" --name "it\"s \$1 \!"') == ["C:\\a b\\zig.exe", "--name", 'it"s $1 !']
    assert words_of(r'"" x') == ["", "x"]


def test_characters_outside_ascii_are_bytes():
    assert words_of(r'"\321\202\320\265\321\201\321\202\t\n\001\E"') == ["тест\t\n\x01\x1b"]


def test_only_the_commands_that_compile_tests(tmp_path):
    output = r"""
info(verbose): "C:\\zig\\zig.exe" build-exe "-Mroot=src\\main.zig" --name main --listen=-
info(verbose): "C:\\zig\\zig.exe" test "-Mroot=src\\a.zig" --name test --listen=-
info(verbose): ".\\.zig-cache\\o\\12\\test.exe" "--cache-dir=.\\.zig-cache" --seed=0x9d --listen=-
info(verbose): "C:\\tool.exe" test
Build Summary: 4/4 steps succeeded; 3/3 tests passed
"""
    [command] = compile_commands(output, tmp_path)
    assert command.words == ["C:\\zig\\zig.exe", "test", "-Mroot=src\\a.zig", "--name", "test"]
    assert command.cwd == tmp_path
    assert command.environment == {}


def test_the_directory_has_no_quotes_and_variables_come_before_the_program(tmp_path):
    directory = os.path.join(str(tmp_path), "a dir")
    output = f'info(verbose): cd {directory} && LEVEL=3 NAME="a b" zig test a.zig --listen=-\n'
    [command] = compile_commands(output, tmp_path / "other")
    assert command.words == ["zig", "test", "a.zig"]
    assert command.cwd == Path(directory)
    assert command.environment == {"LEVEL": "3", "NAME": "a b"}


def test_a_program_with_an_equals_sign_is_no_variable(tmp_path):
    [command] = compile_commands('info(verbose): "a=b" test x.zig --listen=-\n', tmp_path)
    assert command.words[0] == "a=b"
    assert command.environment == {}
