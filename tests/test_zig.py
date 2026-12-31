from pathlib import Path

from crapper.discover import is_test_file, iter_source_files, language_of
from crapper.languages.zig import functions_in_source


def _entries(source: str, path: str = "src/tank.zig") -> list[tuple[str, str, int]]:
    return [(fn.namespace, fn.name, fn.complexity) for fn in functions_in_source(source, path)]


def _complexity(body: str) -> int:
    [(_, _, complexity)] = _entries("fn f(a: ?u32, b: u32, c: bool) !u32 {\n" + body + "\n}\n")
    return complexity


def test_a_function_without_decisions_has_complexity_one():
    assert _complexity("return b;") == 1


def test_each_kind_of_decision_counts_once():
    assert _complexity("if (c) return 1;\nreturn 2;") == 2
    assert _complexity("if (a) |x| return x else return 2;") == 2
    assert _complexity("return if (c) 1 else 2;") == 2
    assert _complexity("while (c) {}\nreturn b;") == 2
    assert _complexity("var i: u32 = 0;\nwhile (i < b) : (i += 1) {}\nreturn i;") == 2
    assert _complexity("for (0..b) |_| {}\nreturn b;") == 2
    assert _complexity("return for (0..b) |i| {\n    if (i == 2) break i;\n} else 0;") == 3
    assert _complexity("return a orelse b;") == 2
    assert _complexity("return g() catch b;") == 2
    assert _complexity("const x = c and b == 1 or b == 2;\n_ = x;\nreturn b;") == 3


def test_each_prong_of_a_switch_counts_like_a_case_of_go():
    assert _complexity("return switch (b) {\n    0 => 1,\n    1, 2 => 2,\n    3...9 => 3,\n    else => 4,\n};") == 5


def test_passing_an_error_on_is_no_decision():
    assert _complexity("try g();\ndefer h();\nerrdefer h();\nreturn a.?;") == 1


def test_words_in_strings_and_comments_do_not_count():
    assert _complexity('// if (c) or while\nconst s = "a or b and if (x)";\n_ = s;\nreturn b;') == 1


def test_the_namespace_is_the_module_and_the_containers():
    source = """const std = @import("std");

pub fn free() void {}

pub const Tank = struct {
    level: u32,

    pub fn fill(tank: *Tank) void {
        if (tank.level < 10) tank.level = 10;
    }

    const Valve = union(enum) {
        open,

        fn close(_: Valve) void {}
    };
};

const Kind = enum {
    a,

    fn isA(kind: Kind) bool {
        return kind == .a;
    }
};
"""
    assert _entries(source, "src/plant/tank.zig") == [
        ("plant.tank", "free", 1),
        ("plant.tank.Tank", "fill", 2),
        ("plant.tank.Tank.Valve", "close", 1),
        ("plant.tank.Kind", "isA", 1),
    ]


def test_a_generic_type_is_named_by_its_function():
    source = """pub fn List(comptime T: type) type {
    return struct {
        items: []T,

        pub fn isEmpty(list: @This()) bool {
            return list.items.len == 0 or false;
        }
    };
}
"""
    assert _entries(source) == [("tank", "List", 1), ("tank.List", "isEmpty", 2)]


def test_a_function_of_a_local_type_is_its_own_entry():
    source = """fn sort(items: []u32) void {
    std.mem.sort(u32, items, {}, struct {
        fn lessThan(_: void, a: u32, b: u32) bool {
            return if (a == b) false else a < b;
        }
    }.lessThan);
}
"""
    assert _entries(source) == [("tank", "sort", 1), ("tank.sort", "lessThan", 2)]


def test_only_functions_with_a_body_that_are_no_tests_are_entries():
    source = """extern "kernel32" fn GetLastError() u32;

test "a tank" {
    const Local = struct {
        fn helper() void {}
    };
    if (true) Local.helper();
}

fn @"and"(a: bool, b: bool) bool {
    return a and b;
}
"""
    assert _entries(source) == [("tank", '@"and"', 2)]


def test_the_bytes_of_an_entry_tell_functions_on_one_line_apart():
    source = "fn f() void { sort(struct { fn less() bool { return true; } }.less); }"
    assert {fn.name: source[fn.start_byte : fn.end_byte] for fn in functions_in_source(source, "a.zig")} == {
        "f": source,
        "less": "fn less() bool { return true; }",
    }


def test_lines_and_language_of_an_entry():
    [entry] = functions_in_source("\npub fn two() u32 {\n    return 2;\n}\n", "two.zig")
    assert (entry.start_line, entry.end_line, entry.language, entry.path) == (2, 4, "zig", "two.zig")


def test_zig_files_are_found_and_tests_and_build_output_are_not(tmp_path: Path):
    for name in (
        "build.zig",
        "src/tank.zig",
        "src/tank_test.zig",
        "test/helper.zig",
        ".zig-cache/o/1/generated.zig",
        "zig-cache/old.zig",
        "zig-out/bin/copy.zig",
        "zig-pkg/dependency/root.zig",
    ):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("fn f() void {}\n", encoding="utf-8")
    assert language_of("src/tank.zig") == "zig"
    assert is_test_file("src/tank_test.zig")
    found = [file.relative_to(tmp_path.resolve()).as_posix() for file in iter_source_files([tmp_path])]
    assert found == ["build.zig", "src/tank.zig"]


def test_a_function_that_makes_a_type_runs_only_in_the_compiler():
    source = """
pub fn List(comptime T: type) type {
    return struct {
        items: []T,
        pub fn first(list: @This()) T {
            return list.items[0];
        }
    };
}
fn Pointer(comptime T: type) error{Bad}!type { return *T; }
fn named(kind: Kind) Kind.type { return kind; }
"""
    assert {fn.name: fn.has_coverage for fn in functions_in_source(source, "a.zig")} == {
        "List": False, "first": True, "Pointer": False, "named": True,
    }
