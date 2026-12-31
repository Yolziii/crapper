import os
import platform
import shutil
from pathlib import Path

import pytest

from crapper import runners
from crapper.analyze import analyze_files
from crapper.coverage import load_bundle, parse_lcov
from crapper.discover import iter_source_files

SOURCE = """const std = @import("std");

pub fn twice(comptime T: type, x: T, big: bool) T {
    if (big) {
        return x * 100;
    }
    return x * 2;
}

pub fn half(x: u32) u32 {
    if (x == 1) {
        return 0;
    }
    return x / 2;
}

pub fn notCompiled(x: u32) u32 {
    return x;
}

pub fn change(x: *u32, fail: bool) error{Failed}!void {
    defer x.* += 1;
    errdefer x.* += 10;
    if (fail) return error.Failed;
    x.* += 100;
}

test "each copy of twice runs another line" {
    var x: u32 = 0;
    try change(&x, false);
    try std.testing.expectEqual(101, x);
    try std.testing.expectEqual(4, twice(u32, 2, false));
    try std.testing.expectEqual(200, twice(u64, 2, true));
    try std.testing.expectEqual(4, half(8));
}
"""

BUILD = """const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const tests = b.addTest(.{ .root_module = b.createModule(.{ .root_source_file = b.path("src/numbers.zig"), .target = target }) });
    b.step("test", "Run the tests").dependOn(&b.addRunArtifact(tests).step);
}
"""

windows_zig = pytest.mark.skipif(
    os.name != "nt" or platform.machine() != "AMD64" or shutil.which(os.environ.get("ZIG", "zig")) is None,
    reason="needs Zig on 64-bit Windows",
)


def _project(root: Path, source: str = SOURCE) -> list[Path]:
    (root / "src").mkdir(parents=True)
    (root / "src" / "numbers.zig").write_text(source, encoding="utf-8")
    (root / "build.zig").write_text(BUILD, encoding="utf-8")
    return iter_source_files([root])


def test_lcov_has_each_line_once_and_only_lines_of_the_project(tmp_path):
    from crapper.line_hits import write_lcov

    inside = tmp_path / "src" / "a.zig"
    inside.parent.mkdir()
    inside.write_text("one\ntwo\nthree\n", encoding="utf-8")
    dependency = tmp_path / "zig-pkg" / "d" / "b.zig"
    dependency.parent.mkdir(parents=True)
    dependency.write_text("one\n", encoding="utf-8")
    report = tmp_path / "lcov.info"
    hits = {
        (str(inside), 1): 0,
        (str(inside), 2): 3,
        (str(inside), 40): 1,  # the debug information can name a line that the file does not have
        (str(dependency), 1): 1,
        (str(tmp_path.parent / "std.zig"), 1): 1,
        (str(tmp_path / "missing.zig"), 1): 1,
    }
    write_lcov(report, tmp_path, hits)
    [(name, record)] = parse_lcov(report.read_text(encoding="utf-8")).items()
    assert name.endswith("src/a.zig")
    assert dict(record) == {1: (0, 1), 2: (1, 1)}


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    """One project for the tests below: Zig needs some time to build the first one."""

    root = tmp_path_factory.mktemp("zig") / "проєкт 1"
    files = _project(root)
    runners.run_coverage(root, files, None)
    return root, files


def _report(root: Path) -> Path:
    return root / "target" / "coverage" / "zig" / "lcov.info"


@windows_zig
def test_a_line_is_covered_if_one_copy_of_the_function_reaches_it(measured):
    root, _ = measured
    record = next(value for key, value in load_bundle(root).lcov.items() if key.endswith("src/numbers.zig"))
    covered = {line for line, (hit, _) in record.items() if hit}
    assert {4, 5, 7, 11, 14} <= covered
    assert 12 in record and 12 not in covered
    assert not {17, 18} & set(record)


@windows_zig
def test_a_deferred_statement_has_a_copy_at_each_exit(measured):
    root, _ = measured
    record = next(value for key, value in load_bundle(root).lcov.items() if key.endswith("src/numbers.zig"))
    lines = SOURCE.splitlines()
    assert record[lines.index("    defer x.* += 1;") + 1][0] == 1
    assert record[lines.index("    errdefer x.* += 10;") + 1][0] == 0


@windows_zig
def test_a_function_that_zig_did_not_compile_scores_zero(measured):
    root, files = measured
    scores = {entry.name: entry.coverage for entry in analyze_files(files, root, load_bundle(root))}
    assert scores["twice"] == 100.0
    assert 0 < scores["half"] < 100
    assert scores["notCompiled"] == 0.0


@windows_zig
def test_a_second_run_measures_again(measured):
    root, files = measured
    first = _report(root).read_text(encoding="utf-8")
    runners.run_coverage(root, files, None)
    assert _report(root).read_text(encoding="utf-8") == first


@windows_zig
def test_failed_tests_are_reported_and_leave_no_coverage(measured, capsys):
    root, files = measured
    (root / "src" / "numbers.zig").write_text(
        SOURCE.replace("expectEqual(4, half(8))", "expectEqual(5, half(8))"), encoding="utf-8"
    )
    runners.run_coverage(root, files, None)
    error = capsys.readouterr().err
    assert "Zig coverage exited" in error
    assert not _report(root).exists()


def test_without_build_zig_there_is_a_warning(tmp_path, capsys):
    source = tmp_path / "a.zig"
    source.write_text("fn f() void {}\n", encoding="utf-8")
    runners.run_coverage(tmp_path, [source], None)
    assert "No build.zig; skipping Zig coverage." in capsys.readouterr().err


def test_other_systems_need_a_coverage_command(tmp_path, capsys, monkeypatch):
    files = _project(tmp_path)
    monkeypatch.setattr(runners, "_zig_coverage_supported", lambda: False)
    runners.run_coverage(tmp_path, files, None)
    assert "--coverage-command" in capsys.readouterr().err
    assert not (tmp_path / "target" / "coverage" / "zig" / "lcov.info").exists()
