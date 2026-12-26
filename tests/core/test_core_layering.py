"""The layers of the code: which package may import which.

The packages at the bottom are the ones everything else is built on, and the ones that
make a part replaceable: the search engine behind `trailgrep.engine`, the parsers in
`trailgrep.sources`, the alert destinations in `trailgrep.sinks`, the metadata store.
They stay replaceable only while they know nothing of the packages above them. This
test reads every import in `src/trailgrep` and fails when one of those packages starts
to import a package it did not import before.

A package that is not in `ALLOWED` is an upper layer (the API, the server, the command
line, the services that wire parts together) and may import what it needs.

To allow a new import on purpose, add it to the table below and say why in the change.
"""

import ast
import os
from typing import Dict, List, Set, Tuple

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "src",
                                     "trailgrep"))

#: package -> the packages it may import at module level.
ALLOWED: Dict[str, Set[str]] = {
    # Shared helpers: time, flattening, tokenising. Nothing below them.
    "core": set(),
    # The search engine boundary: the contract, the providers, the test engine.
    "engine": {"core"},
    # The query language: parser, compiler to the engine's query form, row checks.
    "query": {"core", "engine"},
    # The metadata store. From `core` it takes one shared rule, what a tenant ID may look
    # like (`core.tenancy`), which it checks before it binds a database to a tenant.
    # `core` imports nothing, so the store still knows nothing of what is built on it.
    "store": {"core"},
    # Parsers, one per source type.
    "sources": set(),
    # Alert destinations.
    "sinks": set(),
    # Kafka and Kinesis readers, and the request signing they share with object storage.
    "streams": set(),
    "aws": {"streams"},
    "objstore": {"aws"},
    # The client library must work on a machine that has nothing but itself.
    "sdk": set(),
    # Vendor API pulls and the enrichment steps that reuse their HTTP transport.
    "collect": {"core", "sinks"},
    "enrich": {"collect", "core"},
    # Decode, parse, normalise, enrich. It is handed an engine; it does not import one.
    "ingest": {"core", "enrich", "objstore", "sources"},
    "rulepacks": {"core", "query"},
    "translate": {"core", "query"},
    "health": {"core", "store"},
}

#: package -> what it may import inside a function, on top of `ALLOWED`. These are the
#: places where a lower package reaches up for one thing at the moment it is needed.
ALLOWED_LAZY: Dict[str, Set[str]] = {
    "store": {"auth", "sinks"},
    "sources": {"core", "query"},
    "sinks": {"objstore", "query"},
    "streams": {"aws"},
    "sdk": {"api", "auth"},
    "enrich": {"query"},
    "translate": {"detect", "sources"},
    # The health page says the engine's name as people write it (`provider_title`).
    "health": {"engine"},
    # The chunk engine keeps its indexes in a folder or in a bucket; it opens the object
    # store when its address names a bucket, and not before. And it hands the chunks of a
    # search to the search nodes of `cluster` when it is given their addresses.
    "engine": {"cluster", "objstore"},
}


def _packages() -> List[str]:
    return sorted(name for name in os.listdir(ROOT)
                  if os.path.isfile(os.path.join(ROOT, name, "__init__.py")))


def _target(node: ast.AST, parts: List[str]) -> List[str]:
    """The dotted names an import statement brings in, as absolute module names."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    if node.level:
        base = parts[:-1]
        if node.level > 1:
            base = base[:len(base) - (node.level - 1)]
        names = ["trailgrep"] + base + ([node.module] if node.module else [])
        if node.module:
            return [".".join(names)]
        return [".".join(names + [alias.name]) for alias in node.names]
    if node.module == "trailgrep":
        return ["trailgrep." + alias.name for alias in node.names]
    return [node.module] if node.module else []


def imports() -> Tuple[Dict[str, Dict[str, str]], Dict[str, Dict[str, str]]]:
    """`(module_level, lazy)`: package -> imported package -> one file that does it."""
    packages = set(_packages())
    top: Dict[str, Dict[str, str]] = {}
    lazy: Dict[str, Dict[str, str]] = {}
    for folder, _, names in os.walk(ROOT):
        for name in sorted(names):
            if not name.endswith(".py"):
                continue
            path = os.path.join(folder, name)
            parts = os.path.relpath(path, ROOT).split(os.sep)
            if len(parts) < 2 or parts[0] not in packages:
                continue
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), path)
            at_top = {id(node) for node in tree.body}
            for node in ast.walk(tree):
                for module in _target(node, parts):
                    pieces = module.split(".")
                    if len(pieces) < 2 or pieces[0] != "trailgrep":
                        continue
                    other = pieces[1]
                    if other == parts[0] or other not in packages:
                        continue
                    where = top if id(node) in at_top else lazy
                    where.setdefault(parts[0], {}).setdefault(
                        other, os.path.join("src", "trailgrep", *parts))
    return top, lazy


def test_the_lower_packages_import_only_what_the_table_allows():
    top, lazy = imports()
    problems = []
    for package, allowed in sorted(ALLOWED.items()):
        for other, path in sorted(top.get(package, {}).items()):
            if other not in allowed:
                problems.append("%s imports trailgrep.%s (%s)" % (package, other, path))
        may = allowed | ALLOWED_LAZY.get(package, set())
        for other, path in sorted(lazy.get(package, {}).items()):
            if other not in may:
                problems.append("%s imports trailgrep.%s inside a function (%s)"
                                % (package, other, path))
    assert not problems, "\n".join(problems)


def test_the_table_names_real_packages_and_nothing_stale():
    packages = set(_packages())
    top, lazy = imports()
    for table in (ALLOWED, ALLOWED_LAZY):
        for package, allowed in table.items():
            assert package in packages, package
            assert allowed <= packages, (package, sorted(allowed - packages))
    # An entry nobody uses any more should leave the table, so that it stays a true
    # picture of the code and not a list of old permissions.
    stale = []
    for package, allowed in sorted(ALLOWED.items()):
        for other in sorted(allowed - set(top.get(package, {}))):
            stale.append("%s no longer imports trailgrep.%s" % (package, other))
    for package, allowed in sorted(ALLOWED_LAZY.items()):
        used = set(lazy.get(package, {})) | set(top.get(package, {}))
        for other in sorted(allowed - used):
            stale.append("%s no longer imports trailgrep.%s inside a function"
                         % (package, other))
    assert not stale, "\n".join(stale)


def test_nothing_below_the_engine_boundary_imports_the_engine():
    """The engine is handed to the parts that need it. Parsers, ingest, the store, the
    sinks and the collectors must not reach for it themselves."""
    top, lazy = imports()
    for package in ("core", "store", "sources", "sinks", "streams", "aws", "objstore",
                    "sdk", "collect", "enrich", "ingest", "rulepacks"):
        assert "engine" not in top.get(package, {}), package
        assert "engine" not in lazy.get(package, {}), package


def test_only_the_named_packages_import_the_engine_at_all():
    """Everything that imports `trailgrep.engine`, so that a new use is a decision."""
    top, lazy = imports()
    users = sorted(package for package in _packages()
                   if "engine" in top.get(package, {}) or "engine" in lazy.get(package, {}))
    assert users == ["api", "cli", "cluster", "connections", "detect", "health", "lifecycle",
                     "mcp", "query", "queryapi", "server", "sysindex"], users
