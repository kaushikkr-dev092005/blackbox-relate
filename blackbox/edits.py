"""Locate and replace one symbol's source in a Python file, using the AST (not stored line numbers)."""
from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass
from pathlib import Path

from blackbox.astgraph import node_hash


class EditError(ValueError):
    pass


@dataclass
class Located:
    node: ast.AST
    start: int  # 1-based first line (including decorators)
    end: int    # 1-based last line
    col: int


def module_name_of(file_rel: str) -> str:
    parts = list(Path(file_rel).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def locate(source: str, file_rel: str, qname: str) -> Located:
    module = module_name_of(file_rel)
    if not qname.startswith(module + "."):
        raise EditError(f"{qname} is not defined in {file_rel}")
    path = qname[len(module) + 1:].split(".")
    body = ast.parse(source).body
    node = None
    for part in path:
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            raise EditError(f"symbol {qname} not found in {file_rel}")
        body = node.body
    start = min([node.lineno] + [d.lineno for d in node.decorator_list])
    return Located(node, start, node.end_lineno or node.lineno, node.col_offset)


def source_of(source: str, loc: Located) -> str:
    return "\n".join(source.splitlines()[loc.start - 1:loc.end])


def replace_symbol(source: str, file_rel: str, qname: str, new_source: str) -> tuple[str, str, str]:
    """Return (new_file_text, before_hash, after_hash). Raises EditError for invalid replacements."""
    loc = locate(source, file_rel, qname)
    name = qname.rsplit(".", 1)[-1]
    snippet = textwrap.dedent(new_source).strip("\n")
    try:
        tree = ast.parse(snippet)
    except SyntaxError as exc:
        raise EditError(f"new_source does not parse: {exc.msg} (line {exc.lineno})") from exc
    defs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    if len(tree.body) != 1 or len(defs) != 1 or defs[0].name != name:
        raise EditError(f"new_source must be exactly one definition named {name!r}")
    indented = textwrap.indent(snippet, " " * loc.col)
    lines = source.splitlines()
    new_lines = lines[:loc.start - 1] + indented.splitlines() + lines[loc.end:]
    new_text = "\n".join(new_lines) + "\n"
    after = locate(new_text, file_rel, qname)
    return new_text, node_hash(loc.node), node_hash(after.node)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
