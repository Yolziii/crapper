"""Zig functions and cyclomatic complexity.

Decision points are `if`, `while`, `for`, each prong of a `switch` including
`else`, `catch`, `orelse`, `and`, and `or`. An `if` or a loop counts once as a
statement and as an expression, with or without a payload. These are not
decisions: `try`, which passes an error on, `.?`, `defer`, and `errdefer`.

The namespace is the dotted module path and the names around the function: the
constant that holds a container (`tank.Tank.Valve`), and the function that
returns or uses one (`tank.List` for a generic type). A function of a local
type is its own entry, and its decisions are not also charged to the function
around it. A `test` block, everything in it, and a function without a body
(`extern fn`) are not entries. A function that returns a type runs only in the
compiler: it is an entry without coverage.
"""

from crapper.languages.treesitter import (
    ancestor_names,
    child_of_type,
    complexity,
    descendants,
    end_line,
    node_text,
    parse,
    start_line,
    strip_root,
    strip_src,
)
from crapper.model import Function

_DECISIONS = {
    "if_statement",
    "if_expression",
    "if_type_expression",
    "while_statement",
    "while_expression",
    "for_statement",
    "for_expression",
    "switch_case",
    "catch_expression",
}
_OPERATORS = {"and", "or", "orelse"}


def _is_decision(node) -> bool:
    if node.type in _DECISIONS:
        return True
    return node.type == "binary_expression" and any(
        child.type in _OPERATORS for child in node.children
    )


def _skip_functions_in(function):
    """Functions of types that are declared inside `function`."""

    return lambda node: node.type == "function_declaration" and node.id != function.id


def _module(path: str, source_root: str | None) -> str:
    relative = strip_src(strip_root(path.replace("\\", "/"), source_root))
    return relative.removesuffix(".zig").replace("/", ".")


def _in_test(node) -> bool:
    current = node.parent
    while current is not None:
        if current.type == "test_declaration":
            return True
        current = current.parent
    return False


def _names_around(data: bytes, node) -> list[str]:
    kinds = ("variable_declaration", "function_declaration")
    return ancestor_names(data, node, kinds, "identifier")


def _makes_type(data: bytes, function) -> bool:
    """The function returns `type`, or an error or `type`."""

    before = child_of_type(function, "block").prev_named_sibling
    return node_text(data, before).rpartition("!")[2].strip() == "type"


def functions_in_source(
    source: str, path: str, source_root: str | None = None
) -> list[Function]:
    data, tree = parse(source, "zig")
    module = _module(path, source_root)
    found: list[Function] = []
    for node in descendants(tree.root_node):
        if node.type != "function_declaration" or child_of_type(node, "block") is None:
            continue
        ident = child_of_type(node, "identifier")
        if ident is None or _in_test(node):
            continue
        found.append(
            Function(
                name=node_text(data, ident),
                namespace=".".join([module, *_names_around(data, node)]),
                complexity=complexity(node, _is_decision, _skip_functions_in(node)),
                start_line=start_line(node),
                end_line=end_line(node),
                path=path,
                language="zig",
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                has_coverage=not _makes_type(data, node),
            )
        )
    return found
