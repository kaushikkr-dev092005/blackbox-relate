"""Static code graph (files, symbols, call edges) from Python source using only `ast`.

Call resolution is best-effort and deliberately conservative. Each CALLS edge records how
it was resolved in `resolution`:

  direct        a bare name that is a function/class in the same module or a `from m import name`
  module        `alias.name(...)` where alias is an imported project module
  self          `self.name(...)` inside a class that defines `name`
  class         `ClassName.name(...)` for a project class
  unique-method `obj.name(...)` where `name` is a method defined by exactly one project class
                (a name-based heuristic: the receiver's type is not inferred)

Calls that cannot be mapped to a project symbol are counted, never silently dropped:
`external_calls` (builtins and imported non-project names) and `unresolved_calls`
(attribute calls on values whose type is unknown and whose method name is ambiguous or foreign).
"""
from __future__ import annotations

import ast
import builtins
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SymbolInfo:
    id: str
    qname: str
    kind: str  # function | method | class
    signature: str
    file: str
    line_start: int
    line_end: int
    body_hash: str
    module: str
    owner_class: str | None = None


@dataclass
class CodeGraph:
    files: list[str] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)
    calls: dict[tuple[str, str], dict] = field(default_factory=dict)  # (caller, callee) -> {count, resolution}
    external_calls: int = 0
    unresolved_calls: int = 0
    exports: dict = field(default_factory=dict)   # improved mode: module -> {name: project symbol} that `from module import name` yields (re-exports followed)
    resolved_calls: int = 0           # call sites mapped to a project symbol (every site is counted exactly once: resolved, external or unresolved)

    def by_id(self) -> dict[str, SymbolInfo]:
        return {s.id: s for s in self.symbols}

    def neighbours(self) -> dict[str, set[str]]:
        adj: dict[str, set[str]] = defaultdict(set)
        for (a, b) in self.calls:
            adj[a].add(b)
            adj[b].add(a)
        return adj

    def hops(self, start: str, goal: str) -> int | None:
        """Undirected CALLS distance, or None."""
        if start == goal:
            return 0
        adj = self.neighbours()
        seen, frontier, d = {start}, [start], 0
        while frontier:
            d += 1
            nxt = []
            for n in frontier:
                for m in adj[n]:
                    if m == goal:
                        return d
                    if m not in seen:
                        seen.add(m)
                        nxt.append(m)
            frontier = nxt
        return None


def _module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def node_hash(node: ast.AST) -> str:
    return hashlib.sha256(ast.unparse(node).encode("utf-8")).hexdigest()[:16]


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"def {node.name}({ast.unparse(node.args)}){ret}"


def build_code_graph(root: Path | str, package: str = "ledger", improved: bool = False) -> CodeGraph:
    """`improved` adds the resolution the impact analysis needs: relative imports, re-exports through `__init__`, inheritance, `super()`,
    overrides (dynamic-dispatch candidates) and properties. The default keeps the baseline rules the guard recording was built with."""
    root = Path(root)
    graph = CodeGraph()
    pkg_dir = root / package
    paths = sorted(p for p in pkg_dir.rglob("*.py") if "__pycache__" not in p.parts)
    trees: dict[str, tuple[ast.Module, str, str]] = {}  # module -> (tree, relpath, source)
    for path in paths:
        rel = path.relative_to(root)
        source = path.read_text(encoding="utf-8")
        mod = _module_name(rel)
        trees[mod] = (ast.parse(source, filename=str(rel)), rel.as_posix(), source)
        graph.files.append(rel.as_posix())

    # pass 1: symbols
    by_qname: dict[str, SymbolInfo] = {}
    class_methods: dict[str, dict[str, SymbolInfo]] = defaultdict(dict)  # class qname -> name -> sym
    for mod, (tree, relpath, _src) in trees.items():
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                s = SymbolInfo(f"{mod}.{node.name}", f"{mod}.{node.name}", "function", _signature(node),
                               relpath, node.lineno, node.end_lineno or node.lineno, node_hash(node), mod)
                graph.symbols.append(s)
                by_qname[s.qname] = s
            elif isinstance(node, ast.ClassDef):
                cq = f"{mod}.{node.name}"
                cs = SymbolInfo(cq, cq, "class", _signature(node), relpath, node.lineno,
                                node.end_lineno or node.lineno, node_hash(node), mod)
                graph.symbols.append(cs)
                by_qname[cq] = cs
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        mq = f"{cq}.{sub.name}"
                        ms = SymbolInfo(mq, mq, "method", _signature(sub), relpath, sub.lineno,
                                        sub.end_lineno or sub.lineno, node_hash(sub), mod, owner_class=cq)
                        graph.symbols.append(ms)
                        by_qname[mq] = ms
                        class_methods[cq][sub.name] = ms
    method_owners: dict[str, list[SymbolInfo]] = defaultdict(list)
    for methods in class_methods.values():
        for name, sym in methods.items():
            method_owners[name].append(sym)

    project_modules = set(trees)
    builtin_names = set(dir(builtins))
    exports: dict[str, dict[str, str]] = defaultdict(dict)       # module -> name -> project symbol qname (what `from module import name` yields)
    class_bases: dict[str, list[str]] = {}                          # class qname -> project base class qnames, in order
    properties: dict[str, list[SymbolInfo]] = defaultdict(list)    # property name -> methods decorated @property

    def absolute(mod: str, node: ast.ImportFrom) -> str | None:
        if node.level == 0:
            return node.module
        parts = mod.split(".")
        is_pkg = trees[mod][1].endswith("__init__.py")
        keep = len(parts) - (node.level - (1 if is_pkg else 0))
        if keep < 0:
            return None
        return ".".join([*parts[:keep], *(node.module.split(".") if node.module else [])]) or None

    if improved:
        for _ in range(3):                                          # re-exports can chain (a imports from b, which imports from c)
            for mod, (tree, _relpath, _src) in trees.items():
                for node in tree.body:
                    if isinstance(node, ast.ImportFrom):
                        base = absolute(mod, node)
                        for a in node.names:
                            full = f"{base}.{a.name}" if base else a.name
                            target = full if full in by_qname else exports.get(base or "", {}).get(a.name)
                            if target:
                                exports[mod][a.asname or a.name] = target
        for mod, (tree, _relpath, _src) in trees.items():
            local_alias = {n: f"{mod}.{n}" for n in (nd.name for nd in tree.body if isinstance(nd, ast.ClassDef))}
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    bases = []
                    for b in node.bases:
                        name = b.id if isinstance(b, ast.Name) else None
                        q = local_alias.get(name) or exports[mod].get(name or "")
                        if q in class_methods:
                            bases.append(q)
                    class_bases[f"{mod}.{node.name}"] = bases
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(isinstance(d, ast.Name) and d.id == "property" for d in sub.decorator_list):
                            properties[sub.name].append(by_qname[f"{mod}.{node.name}.{sub.name}"])

    def mro(cq: str) -> list[str]:
        out, todo = [], [cq]
        while todo:
            c = todo.pop(0)
            if c not in out:
                out.append(c)
                todo += class_bases.get(c, [])
        return out

    def lookup(cq: str, name: str, skip_self: bool = False) -> SymbolInfo | None:
        for c in mro(cq)[1 if skip_self else 0:]:
            if name in class_methods.get(c, {}):
                return class_methods[c][name]
        return None

    def subclasses(cq: str) -> list[str]:
        return [c for c in class_bases if cq in mro(c)[1:]]

    # pass 2: calls
    for mod, (tree, _relpath, _src) in trees.items():
        module_aliases: dict[str, str] = {}   # alias -> project module
        name_aliases: dict[str, str] = {}     # alias -> project symbol qname
        external_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    alias = a.asname or a.name.split(".")[0]
                    (module_aliases.__setitem__(alias, a.name) if a.name in project_modules
                     else external_names.add(alias))
            elif isinstance(node, ast.ImportFrom) and ((node.module and node.level == 0) or (improved and (node.level or node.module))):
                base = absolute(mod, node) if improved else node.module
                for a in node.names:
                    alias = a.asname or a.name
                    full = f"{base}.{a.name}"
                    if full in project_modules:
                        module_aliases[alias] = full
                    elif full in by_qname:
                        name_aliases[alias] = full
                    elif improved and exports.get(base or "", {}).get(a.name):
                        name_aliases[alias] = exports[base][a.name]                 # a re-export: `from pkg import name` where pkg/__init__ imports it
                    else:
                        external_names.add(alias)

        receiver: list[str | None] = [None]    # the class whose instance a method call is made on, when the source says so (for override candidates)

        def resolve(call: ast.Call, owner_class: str | None):
            receiver[0] = None
            fn = call.func
            if isinstance(fn, ast.Name):
                n = fn.id
                local = f"{mod}.{n}"
                target = local if local in by_qname else name_aliases.get(n)
                if target:
                    return _ctor_or_symbol(target), "direct"
                if n in builtin_names or n in external_names:
                    return None, "external"
                return None, "unresolved"
            if isinstance(fn, ast.Attribute):
                attr = fn.attr
                base = fn.value
                if isinstance(base, ast.Name):
                    b = base.id
                    if b in module_aliases:
                        q = f"{module_aliases[b]}.{attr}"
                        if q in by_qname:
                            return _ctor_or_symbol(q), "module"
                        return None, "unresolved"
                    if b == "self" and owner_class and attr in class_methods.get(owner_class, {}):
                        receiver[0] = owner_class
                        return class_methods[owner_class][attr].id, "self"
                    if improved and b == "self" and owner_class and lookup(owner_class, attr):
                        receiver[0] = owner_class
                        return lookup(owner_class, attr).id, "inherited"
                    local_cls = f"{mod}.{b}"
                    cq = local_cls if local_cls in class_methods else name_aliases.get(b)
                    if cq in class_methods and attr in class_methods[cq]:
                        receiver[0] = cq
                        return class_methods[cq][attr].id, "class"
                    if improved and cq in class_methods and lookup(cq, attr):
                        receiver[0] = cq
                        return lookup(cq, attr).id, "inherited"
                if (improved and owner_class and isinstance(base, ast.Call) and isinstance(base.func, ast.Name) and base.func.id == "super"
                        and lookup(owner_class, attr, skip_self=True)):
                    return lookup(owner_class, attr, skip_self=True).id, "super"
                    if b in external_names or b in builtin_names:
                        owners = method_owners.get(attr, [])
                        if not owners:
                            return None, "external"
                owners = method_owners.get(attr, [])
                if len(owners) == 1:
                    return owners[0].id, "unique-method"
                return None, "unresolved"
            return None, "unresolved"

        def _ctor_or_symbol(qname: str) -> str:
            if qname in class_methods:
                found = lookup(qname, "__init__") if improved else class_methods[qname].get("__init__")
                if found:
                    return found.id
            return qname

        def scan(func: ast.AST, caller_id: str, owner_class: str | None):
            if improved and properties:
                called = {id(s.func) for s in ast.walk(func) if isinstance(s, ast.Call)}
                for sub in ast.walk(func):
                    if isinstance(sub, ast.Attribute) and id(sub) not in called and sub.attr in properties and isinstance(sub.ctx, ast.Load):
                        owners = properties[sub.attr]
                        own = lookup(owner_class, sub.attr) if owner_class and isinstance(sub.value, ast.Name) and sub.value.id == "self" else None
                        target = own if own and own.id in {o.id for o in owners} else (owners[0] if len(owners) == 1 else None)
                        if target and target.id != caller_id:
                            key = (caller_id, target.id)
                            graph.calls.setdefault(key, {"count": 0, "resolution": "property"})["count"] += 1
            for sub in ast.walk(func):
                if not isinstance(sub, ast.Call):
                    continue
                target, how = resolve(sub, owner_class)
                if target is not None and target != caller_id:
                    graph.resolved_calls += 1
                if target is None:
                    if how == "external":
                        graph.external_calls += 1
                    else:
                        graph.unresolved_calls += 1
                    continue
                if target == caller_id:
                    continue
                key = (caller_id, target)
                if key in graph.calls:
                    graph.calls[key]["count"] += 1
                else:
                    graph.calls[key] = {"count": 1, "resolution": how}
                    if receiver[0]:
                        graph.calls[key]["recv"] = receiver[0]

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scan(node, f"{mod}.{node.name}", None)
            elif isinstance(node, ast.ClassDef):
                cq = f"{mod}.{node.name}"
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        scan(sub, f"{cq}.{sub.name}", cq)
    graph.exports = {m: dict(v) for m, v in exports.items()}
    if improved:
        for (caller, callee), info in list(graph.calls.items()):
            sym = by_qname.get(callee)
            if sym is None or sym.owner_class is None or info["resolution"] == "property":
                continue
            name = sym.qname.rsplit(".", 1)[-1]
            for sub in subclasses(info.get("recv") or sym.owner_class):     # only classes the receiver can actually be an instance of
                over = class_methods.get(sub, {}).get(name)
                if over and over.id != caller and (caller, over.id) not in graph.calls:
                    graph.calls[(caller, over.id)] = {"count": info["count"], "resolution": "override"}
    return graph


def resolution_histogram(graph: CodeGraph) -> dict[str, int]:
    return dict(Counter(v["resolution"] for v in graph.calls.values()))
