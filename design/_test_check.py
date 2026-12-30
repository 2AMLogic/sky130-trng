#!/usr/bin/env python3
"""Shared mini test-harness for this repo's standalone (no-pytest) test
scripts.

There is no pytest suite in this repository: the standalone ``test_*.py``
scripts under ``design/`` and ``layout/`` are run directly (``python3
<path>``), the eight on the PR-blocking CI path all importing this harness
(``layout/test_klt_common.py``'s ``check_standalone_tests_share_test_check``
lists them; ``design/test_netlist_erc.py``, the xschem/PDK integration
fixture under pdk-nightly, is the one carve-out). They used to hand-roll an
identical mini harness: a module-level list of failure messages, a
``_check()`` helper that prints ``ok``/``FAIL`` per assertion and records
failures, and a ``main()`` that runs checks then prints a ``PASS``/``FAIL``
summary and returns an exit code. Two of the first three copies were
byte-for-byte identical; the third had silently swapped its first two
parameters. Extracted per issue #55, following ``layout/bin/_klt_common.py``'s
precedent (issues #49/#52) and ``design/_pdk_search.py``'s before that
(issue #25): shared plumbing lives here once instead of as a copy per script.

Import it the way ``design/test_pdk_search.py`` already imports
``_pdk_search`` -- these are scripts, not an installed package, so the
importer puts this file's own directory on ``sys.path`` and imports it by
bare module name::

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _test_check import Checker  # noqa: E402

A script outside ``design/`` reaches this the way ``sim/bin/corner-run.py``
already reaches ``design/_pdk_search.py`` -- computing the repo root and
inserting ``REPO_ROOT / "design"``::

    REPO_ROOT = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(REPO_ROOT / "design"))
    from _test_check import Checker  # noqa: E402

``Checker.raises`` is the shared form of the per-script ``_raises`` helper
three ``layout/`` suites had each copied -- one, silently, with its first two
parameters swapped: the hazard #55 retired, regrown on a helper #55 did not
cover (issue #845).

:func:`import_with_refused` is the shared form of the subprocess
``sys.meta_path`` import-refusal probe the ``*_lib.py`` seam checks run
(``layout/test_verify_whole.py`` since issue #818,
``layout/test_compose_cell.py`` since #831): ``layout/test_compose_cell.py``
and ``layout/test_verify_whole.py`` each carried a copy, and
``layout/test_pex_netlist.py`` would have become a third (issue #834).
:meth:`Checker.library_seam` is the shared form of the seam check itself,
which those three suites had then each written around the probe (issue #845).

:func:`import_with_file_access_poisoned`, :func:`sim_campaign_sources` and
:data:`BY_PATH_FORK` are the shared forms of the three sim-side seam probes
four ``sim/tests`` suites had each hand-rolled (issue #928): a fresh import
with file access poisoned ("reads no file at import"), the walk of every
campaign script under ``sim/`` outside ``sim/tests/``, and the code shapes of
a by-path fork of a shared library -- ``load_module(...)``, and ``loadmod`` or
``evidence_record`` as an import target, as a statement or through
``__import__``. Code shapes, not bare substrings: a docstring may still name
``evidence_record.mint_record``. Five import collectors among those suites
collapsed onto :func:`imports_of` at the same time; ``layout/test_klt_common.py``'s
``check_sim_tests_share_the_seam_probes`` holds them there.
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import re
import subprocess
import sys
import types
from collections.abc import Callable, Collection
from pathlib import Path
from unittest import mock


def imports_of(path: Path) -> tuple[set[str], dict[str, set[str]]]:
    """The imports of the module at *path*, read from its AST: the set of
    import roots (``a`` for both ``import a.b`` and ``from a.sub import x``)
    and, per ``from X import`` module, the names taken from it."""
    tree = ast.parse(path.read_text(), filename=str(path))
    roots: set[str] = set()
    taken: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            roots.add(module.split(".")[0])
            taken.setdefault(module, set()).update(alias.name for alias in node.names)
    return roots, taken


BY_PATH_FORK = re.compile(
    r"\bload_module\s*\("
    r"|\b__import__\s*\(\s*['\"](?:loadmod|evidence_record)\b"
    r"|\b(?:from|import)\s+(?:loadmod|evidence_record)\b"
)


def sim_campaign_sources(repo_root: Path) -> list[tuple[str, str]]:
    """Every ``.py`` under ``repo_root / "sim"`` outside ``sim/tests/``, as
    ``(repo-relative posix path, text)`` in path order: the campaign and
    harness scripts a by-path scan of the CLIs reads."""
    out: list[tuple[str, str]] = []
    for path in sorted((repo_root / "sim").rglob("*.py")):
        rel = path.relative_to(repo_root).as_posix()
        if not rel.startswith("sim/tests/"):
            out.append((rel, path.read_text()))
    return out


def import_with_file_access_poisoned(path: Path) -> types.ModuleType:
    """Import the module at *path* fresh -- not through ``sys.modules`` --
    with ``Path.glob``, ``Path.read_text`` and ``open`` poisoned to raise
    ``AssertionError``, so a record scan at import time fails loudly instead
    of passing as "it imported"."""
    why = f"import-time file access in {path.name}"
    with mock.patch.object(Path, "glob", side_effect=AssertionError(why)), \
            mock.patch.object(Path, "read_text", side_effect=AssertionError(why)), \
            mock.patch("builtins.open", side_effect=AssertionError(why)):
        return load_entry_point(path, path.stem + "_import_probe")


def defined_functions(module: types.ModuleType) -> set[str]:
    """The public functions *module* defines itself -- not ones it imports
    or re-exports from elsewhere."""
    return {n for n, v in vars(module).items()
            if not n.startswith("_") and inspect.isfunction(v) and v.__module__ == module.__name__}


def public_names(module: types.ModuleType) -> set[str]:
    """A module's public names: not underscore-private, and not a module or
    ``__future__`` feature it merely imported."""
    return {n for n, v in vars(module).items()
            if not n.startswith("_") and not isinstance(v, types.ModuleType)
            and type(v).__module__ != "__future__"}


def load_entry_point(path: Path, name: str) -> types.ModuleType:
    """Execute the entry point at *path* as a module called *name*: the
    hyphenated scripts have no importable name, so this is the only way to
    get hold of what they re-export."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Checker:
    """Accumulates ``check()`` results and reports a ``PASS``/``FAIL`` summary.

    Matches the printed output format every prior hand-rolled copy already
    used, so consolidating onto this class changes no CI log output for the
    two scripts whose copies were already identical.
    """

    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, label: str, condition: bool, detail: object = "") -> None:
        if condition:
            print(f"ok     {label}")
        else:
            msg = f"{label}" + (f": {detail}" if detail is not None and detail != "" else "")
            print(f"FAIL   {msg}")
            self.failures.append(msg)

    def raises(self, label: str, fn: Callable[[], object], needle: str = "", *,
               exc_type: type[Exception] = Exception) -> None:
        """Assert ``fn()`` raises *exc_type* carrying *needle* in its message.

        Fails closed when nothing is raised, and when the message lacks
        *needle* (``""`` asks only for the exception). Only *exc_type* is
        caught: a ``TypeError`` or ``AttributeError`` bug in the call
        propagates as a traceback instead of passing as "it raised".
        """
        try:
            fn()
        except exc_type as exc:
            self.check(label, needle in str(exc),
                       f"{type(exc).__name__} without {needle!r}: {exc}")
        else:
            self.check(label, False, f"no {exc_type.__name__} raised")

    def library_seam(
        self,
        *,
        lib_path: Path,
        lib: types.ModuleType,
        surface: Collection[str],
        reexporter: types.ModuleType,
        roots: set[str],
        refused: tuple[str, ...],
        refusal_target: str,
        refusal_names: tuple[str, ...],
        from_imports: dict[str, set[str]] | None = None,
        surface_of: Callable[[types.ModuleType], set[str]] = defined_functions,
        reexported: Collection[str] | None = None,
    ) -> None:
        """Pin the seam between a pure library and its entry point.

        *lib* (source at *lib_path*) must import exactly the *roots* given
        and, per *from_imports* module, exactly the names listed; must import
        in a fresh interpreter with every root in *refused* refused; must
        expose exactly *surface* (measured by *surface_of*); every name in
        *reexported* (default: all of *surface*) must be the same object on
        *reexporter* as on *lib* (a copied-back fork passes every behavioural
        check and still drifts);
        and loading *refusal_target* (a module name or ``.py`` path) with
        *refusal_names* refused must fail naming what it was refused.
        """
        name = lib.__name__
        found_roots, taken = imports_of(lib_path)
        self.check(f"{name} imports nothing but {', '.join(sorted(roots))}",
                   found_roots == roots, sorted(found_roots ^ roots))
        for module, names in sorted((from_imports or {}).items()):
            self.check(f"{name} takes only {', '.join(sorted(names))} from {module}",
                       taken.get(module) == names, sorted(taken.get(module, set())))
        alone = import_with_refused(lib_path.parent, name, refused)
        self.check(f"{name} imports with {', '.join(refused)} refused",
                   alone.returncode == 0, alone.stderr.strip()[-400:])
        found = surface_of(lib)
        self.check(f"{name}'s public surface is exactly the contracted {len(surface)} names",
                   found == set(surface), sorted(found ^ set(surface)))
        shared = surface if reexported is None else reexported
        which = "contracted" if reexported is None else "re-exported"
        self.check(f"every {which} name is the same object on {reexporter.__name__} and {name}",
                   all(getattr(reexporter, n, None) is getattr(lib, n) for n in shared),
                   sorted(n for n in shared if getattr(reexporter, n, None) is not getattr(lib, n)))
        ctl = import_with_refused(lib_path.parent, refusal_target, refusal_names)
        shown = Path(refusal_target).name if refusal_target.endswith(".py") else refusal_target
        self.check(f"the refusal is live: {shown} does not load "
                   f"with {', '.join(refusal_names)} refused",
                   ctl.returncode != 0 and any(f"refused for the seam test: {m}" in ctl.stderr
                                               for m in refusal_names),
                   ctl.stderr.strip()[-400:])

    def summary(self, name: str) -> int:
        """Print the ``PASS``/``FAIL`` summary line and return an exit code."""
        if self.failures:
            print(f"FAIL   {len(self.failures)} check(s) failed")
            return 1
        print(f"PASS   {name}")
        return 0


def import_with_refused(
    search_dir: Path, target: str, refused: tuple[str, ...]
) -> subprocess.CompletedProcess[str]:
    """Import *target* in a fresh interpreter whose import machinery refuses
    every root named in *refused*; return the child process for the caller
    to judge.

    *search_dir* is put on the child's ``sys.path``. *target* is a module
    name found there (``compose_cell_lib``) or a ``.py`` path -- the
    hyphenated entry point, which has no importable name. A refused import
    surfaces as a non-zero exit whose stderr names the refusal
    (``refused for the seam test: <name>``); the caller asserts on
    ``returncode`` and ``stderr`` either way, so one probe serves both the
    "the pure library imports with ``klt`` refused" check and its
    "the refusal is live" control.
    """
    probe = (
        "import importlib.util, sys\n"
        "refused = set(sys.argv[3:])\n"
        "class Refuse:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in refused:\n"
        "            raise ImportError(f'refused for the seam test: {name}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, Refuse())\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "target = sys.argv[2]\n"
        "if target.endswith('.py'):\n"
        "    spec = importlib.util.spec_from_file_location('seam_entry', target)\n"
        "    module = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(module)\n"
        "else:\n"
        "    __import__(target)\n"
    )
    return subprocess.run(
        [sys.executable, "-c", probe, str(search_dir), target, *refused],
        capture_output=True, text=True, check=False,
    )
