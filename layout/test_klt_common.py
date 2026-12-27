#!/usr/bin/env python3
"""Contract tests for ``layout/bin/_klt_common.py``'s shared ``klt`` readers
(issue #500) and the #535 / #613 helper consolidations.

Standalone script, following ``layout/test_hashing.py``'s convention:

    python3 layout/test_klt_common.py

No real ``klt``, no PDK: every case drives a fake ``klt`` shell script whose
response is written by the test, which is what lets the negative controls
exist at all (a real ``klt`` cannot be asked to emit a malformed response).

What these guard, because the two defects behind #500 were both invisible
while every producer happened to agree with itself:

- ``klt_version`` must return the BARE version (``"0.8.0"``), never the
  ``klt --version`` banner spelling (``"klt 0.8.0"``). Three string-equality
  pin gates compare ``klt_version`` across producers, and 391 of the 392
  committed ``klt_version`` values are bare -- so a prefixed read makes a
  correctly-pinned host fail the gate unconditionally (the #372 trap).
- ``pdk_find`` must always request ``--format json``. The outlier it replaces
  scraped ``klt pdk find``'s human-readable rendering with
  ``re.search(r"^\\s*libs_ref:\\s*(\\S+)\\s*$", out, re.M)``, which takes the
  FIRST match -- so a ``warning:`` line or a second install block bearing a
  ``libs_ref:`` silently won. The decoy control below is that exact shape.
- ``pdk_find`` must hand back the whole response, so ``compatibility`` /
  ``ambiguous_roots`` / ``broken_symlinks`` -- which the text scrape discarded
  -- reach the caller that is picking a Liberty deck.
- ``pdk_root`` must honour a preset ``$PDK_ROOT`` without invoking klt at all
  (the short-circuit ``verify-whole.py`` established), and must otherwise read
  ``root`` from the JSON response.
- a malformed response must raise ``BuildError``, never return a wrong answer:
  no ``version`` field, no ``assets.libs_ref``, an ``error`` object.

And the #535 consolidation guards, because the forks it retired had already
diverged in the failure direction:

- ``load_json`` must fail as a ``BuildError`` naming the path (the
  compose-whole contract), never resurface as a raw traceback.
- ``klt_env`` must force ``PDK=sky130A``, honour an explicit ``pdk_root``
  over the ambient ``$PDK_ROOT``, and inherit the ambient environment
  otherwise.
- the two layout entry points that select a PDK install root (issue #1006)
  must build their klt environment with ``klt_env()`` and read the root
  through ``pdk_root()``: ``lvs-digital-macro.py``'s private copy of the
  root-selection policy and ``verify-whole.py``'s redundant
  ``klt_env(os.environ.get("PDK_ROOT"))`` are gone, and the dispatch each
  klt call sees is pinned over the three root settings -- ``PDK=sky130A``
  whatever the ambient ``$PDK``, a preset root passed through with no
  lookup, exactly one lookup for an empty or an absent root, and a lookup
  response carrying no root stopping the producer before it writes.
- ``klayout_db`` must fail as a ``BuildError`` when the python klayout
  package is missing.
- ``dumps`` must stay byte-equal to :func:`write_json`'s file content, so a
  string-built artifact and a file-written one can never drift.
- the five helpers must not grow back as per-script forks in ``layout/bin``.
- the four GDS geometry helpers must stay in ``_gds_geometry.py``: no
  per-script fork, and no ``spec_from_file_location`` loader of
  ``compose-whole.py``, in every ``layout/bin`` script but the one that
  defines them (#617's guard).
- the ngspice ``+``-line folder ``join_continuations`` must stay in
  ``_pex_rewrite.py``: no per-script fork in any other ``layout/bin``
  script -- #638's own guard names only the three scripts it consolidated,
  so ``verify_whole_lib.py``'s copy outlived it -- and the consumer whose
  fork #881 retired must import the shared one (#881's guard).
- the non-test ``sim/`` harnesses must reach klt through the shared readers:
  no raw ``klt --version`` argv, no direct ``["pdk", "find", ...]`` call,
  no ``startswith(str(REPO_ROOT))`` ``rel()`` fork, anywhere under
  ``layout/`` or ``sim/`` but the shared home itself (#653's guard, after
  #597 regrew the banner read in sim/pex-sampler-core unnoticed; #502
  retired the two functional-verification carve-outs it used to name).
- the two functional-verification harnesses (#502) gate on the BARE simulator
  pin through ``klt_version`` and resolve their PDK through ``pdk_find``,
  and the SDF record names each of its two klt executables by its own
  version: ``pins.artifact_writer`` is the ``klt`` on PATH, while
  ``pins.klt_version_reported`` and ``tools.klt`` are the simulator
  ``--klt`` selected.
- the standalone ``test_*.py`` scripts must share one test harness: no
  per-script ``def _check`` / ``def _raises`` fork (two had regrown after
  #55, one ``_raises`` with its parameters swapped), and every PR-blocking
  script imports ``design/_test_check.py`` (issue #845's guard).
- the sim-side library-seam probes must stay in ``design/_test_check.py``:
  no test under ``sim/`` defines the poisoned-import helper or collects
  imports by walking ``ast.Import`` inline again, and the four suites #928
  consolidated import the shared harness (issue #928's guard).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import io
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
from _hashing import sha256_text  # noqa: E402
from _klt_common import (  # noqa: E402
    REPO_ROOT,
    BuildError,
    compatibility_status,
    dumps,
    klt_env,
    klayout_db,
    klt_version,
    libs_ref,
    libs_ref_of,
    load_json,
    pdk_find,
    pdk_root,
    pdk_root_of,
    rel,
    run_klt_rc,
    write_json,
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "design"))
from _test_check import (  # noqa: E402
    BY_PATH_FORK,
    Checker,
    import_with_file_access_poisoned,
    imports_of,
    load_entry_point,
    sim_campaign_sources,
)

_checker = Checker()
_check = _checker.check
_raises = functools.partial(_checker.raises, exc_type=BuildError)


def _fake_klt(directory: Path, body: str) -> str:
    """Write an executable fake ``klt`` whose Python *body* prints a response.

    *body* runs with ``argv`` bound to klt's arguments and may print anything
    and exit with any status -- the point of a fake is to be able to answer
    wrongly.
    """
    exe = directory / "klt"
    exe.write_text("#!/usr/bin/env python3\n"
                   "import json, sys\n"
                   "argv = sys.argv[1:]\n"
                   + body)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


# ``klt version --format json``'s real shape, and the banner that is NOT it.
_VERSION_OK = """
if argv[:1] != ["version"]:
    sys.exit(2)
print(json.dumps({"version": "0.8.0", "schema_version": 1}))
"""

# The real ``klt pdk find --format json`` response shape, including the three
# fields the text scrape discarded.
_PDK_RESPONSE = {
    "root": "/fake/.ciel",
    "resolved_via": "search root: ~/.ciel",
    "assets": {"libs_ref": "/fake/.ciel/sky130A/libs.ref",
               "libs_tech": "/fake/.ciel/sky130A/libs.tech"},
    "compatibility": "mismatch",
    "ambiguous_roots": ["/fake/.volare"],
    "broken_symlinks": ["/fake/.ciel/sky130A/libs.ref/dangling"],
}

# A fake that REFUSES to answer unless --format json was requested, and whose
# text rendering carries a decoy ``libs_ref:`` warning line ahead of the real
# one -- the exact shape that defeats a first-match regex scrape.
_PDK_JSON_ONLY = """
if argv[:2] != ["pdk", "find"]:
    sys.exit(2)
if "--format" not in argv or argv[argv.index("--format") + 1] != "json":
    print("root: /fake/.ciel")
    print("warning: shadowed same-variant install: libs_ref: /DECOY/libs.ref")
    print("assets:")
    print("  libs_ref: /fake/.ciel/sky130A/libs.ref")
    sys.exit(0)
print(json.dumps(%s))
""" % json.dumps(_PDK_RESPONSE)

#: The two functional-verification harnesses issue #502 moved onto the shared
#: readers: the last hand-rolled version / PDK pair, and the pair the harness
#: checks below drive.
_FV_RUNNER = "sim/digital-functional-verification/harness/fv-cosim.py"
_FV_SDF_RUNNER = "sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py"


def _fake_klt_logging(directory: Path, version: str, libs_ref: Path, log: Path) -> str:
    """A fake ``klt`` for the harness checks: answers ``version --format
    json`` with *version* and ``pdk find`` with a JSON response whose
    ``assets.libs_ref`` is *libs_ref*, refuses every other subcommand, and
    appends the argv of each invocation to *log* -- so a check can tell how
    far a harness got and what it asked for."""
    response = {"root": "/fake/.ciel", "assets": {"libs_ref": str(libs_ref)},
                "variant": "sky130A", "version": "open_pdks fake",
                "compatibility": "match", "ambiguous_roots": [],
                "broken_symlinks": []}
    body = (
        f"with open({str(log)!r}, 'a') as fh:\n"
        "    fh.write(json.dumps(argv) + '\\n')\n"
        "if argv[:1] == ['version']:\n"
        f"    print(json.dumps({{'version': {version!r}}}))\n"
        "elif argv[:2] == ['pdk', 'find']:\n"
        f"    print(json.dumps({response!r}))\n"
        "else:\n"
        "    sys.exit(2)\n"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return _fake_klt(directory, body)


def _fake_iverilog(directory: Path) -> None:
    """A stand-in ``iverilog``: it only has to exist for a harness's
    missing-tool gate and to answer ``-V``."""
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "iverilog"
    exe.write_text('#!/bin/sh\necho "Icarus Verilog version 13.0 (fake)"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []


def check_klt_version_is_bare() -> None:
    """The bare spelling, from the JSON response -- never the banner."""
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), _VERSION_OK)
        got = klt_version(env=dict(os.environ), klt=klt)
        _check("klt_version returns the bare version", got == "0.8.0", got)
        _check("klt_version never returns the 'klt ' banner prefix",
               not got.startswith("klt "), got)
        _check("klt_version's result is what a bare pin compares equal to",
               got == "0.8.0" and got != "klt 0.8.0", got)
        _check("klt_version defaults env to the ambient environment",
               klt_version(klt=klt) == "0.8.0")


def check_klt_version_fails_closed() -> None:
    cases = {
        "no version field": ('print(json.dumps({"schema_version": 1}))',
                             "no 'version'"),
        "non-string version": ('print(json.dumps({"version": 80}))',
                               "no 'version'"),
        "empty version": ('print(json.dumps({"version": ""}))', "no 'version'"),
        "error object": ('print(json.dumps({"error": {"message": "boom"}}))',
                         "boom"),
        "not JSON at all": ('print("klt 0.8.0")', "no JSON response"),
    }
    for label, (body, needle) in cases.items():
        with tempfile.TemporaryDirectory() as t:
            klt = _fake_klt(Path(t), body)
            _raises(f"klt_version raises on {label}",
                    lambda klt=klt: klt_version(env=dict(os.environ), klt=klt),
                    needle)


def check_pdk_find_always_asks_for_json() -> None:
    """The defect: the outlier omitted --format json and scraped the text."""
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), _PDK_JSON_ONLY)
        got = pdk_find("sky130A", env=dict(os.environ), klt=klt)
        _check("pdk_find requested --format json (fake refuses otherwise)",
               got.get("root") == "/fake/.ciel", got)
        _check("pdk_find hands back compatibility",
               got.get("compatibility") == "mismatch", got.get("compatibility"))
        _check("pdk_find hands back ambiguous_roots",
               got.get("ambiguous_roots") == ["/fake/.volare"])
        _check("pdk_find hands back broken_symlinks",
               got.get("broken_symlinks") == ["/fake/.ciel/sky130A/libs.ref/dangling"])


def check_libs_ref_is_not_fooled_by_a_decoy() -> None:
    """A first-match ``libs_ref:`` scrape would have returned /DECOY."""
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), _PDK_JSON_ONLY)
        got = libs_ref("sky130A", env=dict(os.environ), klt=klt)
        _check("libs_ref reads assets.libs_ref from the JSON response",
               got == Path("/fake/.ciel/sky130A/libs.ref"), got)
        _check("libs_ref is not the decoy a first-match text scrape would take",
               "DECOY" not in str(got), got)
        _check("libs_ref returns a Path", isinstance(got, Path), type(got))


def check_libs_ref_fails_closed() -> None:
    cases = {
        "no assets": ('print(json.dumps({"root": "/fake"}))', "assets.libs_ref"),
        "assets without libs_ref":
            ('print(json.dumps({"root": "/fake", "assets": {"libs_tech": "/x"}}))',
             "assets.libs_ref"),
        "non-string libs_ref":
            ('print(json.dumps({"assets": {"libs_ref": None}}))', "assets.libs_ref"),
    }
    for label, (body, needle) in cases.items():
        with tempfile.TemporaryDirectory() as t:
            klt = _fake_klt(Path(t), body)
            _raises(f"libs_ref raises on {label}",
                    lambda klt=klt: libs_ref("sky130A", env=dict(os.environ),
                                             klt=klt),
                    needle)


def check_pdk_root_short_circuits_a_preset_root() -> None:
    """A preset $PDK_ROOT wins without invoking klt at all."""
    with tempfile.TemporaryDirectory() as t:
        # a fake that fails every invocation: reaching it at all is the failure
        klt = _fake_klt(Path(t), 'sys.exit(1)')
        env = {**os.environ, "PDK_ROOT": "/preset/root"}
        got = pdk_root("sky130A", env=env, klt=klt)
        _check("pdk_root returns a preset $PDK_ROOT without running klt",
               got == "/preset/root", got)

        env_empty = {**os.environ, "PDK_ROOT": ""}
        _raises("pdk_root treats an EMPTY $PDK_ROOT as unset and asks klt",
                lambda: pdk_root("sky130A", env=env_empty, klt=klt),
                "no JSON response")


def check_pdk_root_reads_root_from_the_response() -> None:
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), _PDK_JSON_ONLY)
        env = {k: v for k, v in os.environ.items() if k != "PDK_ROOT"}
        got = pdk_root("sky130A", env=env, klt=klt)
        _check("pdk_root reads root from the JSON response",
               got == "/fake/.ciel", got)
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), 'print(json.dumps({"assets": {}}))')
        env = {k: v for k, v in os.environ.items() if k != "PDK_ROOT"}
        _raises("pdk_root raises when the response carries no root",
                lambda: pdk_root("sky130A", env=env, klt=klt), "'root'")


def check_pdk_root_of_reads_one_response() -> None:
    """``pdk_root_of`` is ``root``'s single-response reader (issue #653),
    the mirror of :func:`libs_ref_of`: the P&R harness needs the root AND
    other fields of the same ``klt pdk find`` response, so it must not
    fork a second subprocess per field -- and a missing ``root`` must be
    a BuildError, not a raw ``KeyError``."""
    got = pdk_root_of(_PDK_RESPONSE)
    _check("pdk_root_of reads root from a fetched response",
           got == "/fake/.ciel", got)
    _raises("pdk_root_of names the klt and pdk it was asked for",
            lambda: pdk_root_of({}, pdk="sky130A", klt="/x/klt"),
            "/x/klt pdk find --pdk sky130A")
    _check("pdk_root() and pdk_root_of agree on the response's root",
           pdk_root_of(_PDK_RESPONSE) == _PDK_RESPONSE["root"])
    for label, response in {
        "no root": {},
        "non-string root": {"root": None},
        "empty root": {"root": ""},
    }.items():
        _raises(f"pdk_root_of raises on {label}",
                lambda response=response: pdk_root_of(response), "'root'")


def check_pdk_find_names_the_pdk_it_was_asked_for() -> None:
    body = ('print(json.dumps({"root": "/r", "asked": argv}))')
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), body)
        got = pdk_find("sky130B", env=dict(os.environ), klt=klt)
        _check("pdk_find passes `pdk find --pdk <pdk>`",
               got["asked"][:4] == ["pdk", "find", "--pdk", "sky130B"],
               got["asked"])


def check_run_klt_rc_reports_the_exit_status() -> None:
    """``run_klt_rc`` exists so a caller recording klt's exit code can adopt
    the shared contract without losing it (erc-negative-controls.py's
    ``klt_exit`` field)."""
    body = ('print(json.dumps({"erc_status": "fail", "erc_finding_count": 2}))\n'
            'sys.exit(3)\n')
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t), body)
        rc, resp = run_klt_rc(["erc", "x.gds", "s.json", "--findings-only"],
                              env=dict(os.environ), klt=klt)
        _check("run_klt_rc hands back klt's exit status", rc == 3, rc)
        _check("run_klt_rc hands back the parsed response",
               resp["erc_finding_count"] == 2, resp)

    # an `error` object is still fatal, which is the divergence #133 retired
    with tempfile.TemporaryDirectory() as t:
        klt = _fake_klt(Path(t),
                        'print(json.dumps({"error": {"message": "bad deck"}}))\n'
                        'sys.exit(3)\n')
        _raises("run_klt_rc still refuses a response carrying an error object",
                lambda: run_klt_rc(["erc", "x.gds"], env=dict(os.environ),
                                   klt=klt),
                "bad deck")


def check_compatibility_status_accepts_both_klt_spellings() -> None:
    """klt reports ``compatibility`` as a bare string on older builds and as a
    dict with a ``status`` since 0.9.x. Reading the dict form as a string
    compares a dict against ``"match"`` -- never equal -- so every HEALTHY
    install would be reported as flagged. This host's klt uses the dict
    form, which is how that false alarm was found."""
    cases = {
        "bare string (the shape the issue's text rendering showed)":
            ({"compatibility": "match"}, "match"),
        "dict with status (klt 0.9.x, this host)":
            ({"compatibility": {"status": "match", "package": "open_pdks-sky130",
                                "expected": {"value": "open_pdks f6eeac7"},
                                "installed": {"value": "open_pdks f6eeac7"}}},
             "match"),
        "dict reporting a real mismatch":
            ({"compatibility": {"status": "mismatch"}}, "mismatch"),
        "bare string reporting a real mismatch":
            ({"compatibility": "mismatch"}, "mismatch"),
        "absent": ({}, None),
        "dict without a status": ({"compatibility": {"package": "x"}}, None),
        "a shape that is neither": ({"compatibility": 7}, None),
    }
    for label, (response, want) in cases.items():
        got = compatibility_status(response)
        _check(f"compatibility_status reads {label}", got == want, got)

    _check("a healthy dict-form install is NOT reported as flagged",
           compatibility_status({"compatibility": {"status": "match"}}) == "match")


def check_pdk_find_warns_only_on_actionable_flags(capsys=None) -> None:
    """``ambiguous_roots`` is non-empty on every healthy call from a host that
    has both ~/.ciel and ~/.volare, so it must not warn; a broken symlink and
    a real compatibility mismatch must."""
    import subprocess as sp
    runner = Path(__file__).resolve().parent / "bin"

    def stderr_of(payload: dict) -> str:
        with tempfile.TemporaryDirectory() as t:
            klt = _fake_klt(Path(t), "print(json.dumps(%s))" % json.dumps(payload))
            code = ("import sys; sys.path.insert(0, %r)\n"
                    "from _klt_common import pdk_find\n"
                    "pdk_find('sky130A', klt=%r)\n" % (str(runner), klt))
            r = sp.run([sys.executable, "-c", code], capture_output=True, text=True)
            return r.stderr

    healthy = {"root": "/r", "compatibility": {"status": "match"},
               "ambiguous_roots": [{"root": "/home/u/.volare"}],
               "broken_symlinks": []}
    out = stderr_of(healthy)
    _check("a healthy install (with a shadowed root) warns about nothing",
           out.strip() == "", out)

    out = stderr_of({**healthy, "compatibility": {"status": "mismatch"}})
    _check("a compatibility mismatch warns", "compatibility 'mismatch'" in out, out)

    out = stderr_of({**healthy, "broken_symlinks": ["/r/dangling"]})
    _check("a broken symlink warns", "broken_symlinks" in out, out)


def check_against_the_real_klt_response_shape() -> None:
    """The fakes above encode an ASSUMPTION about klt's response. Check that
    assumption against the real tool where one is installed, so a fake that
    has drifted from klt cannot keep the suite green on its own terms.

    Skipped (not failed) with no klt and no PDK, which is the CI path."""
    import shutil
    import subprocess as sp
    if shutil.which("klt") is None:
        print("SKIP: no klt on PATH (expected on the PR-blocking CI path)")
        return
    r = sp.run(["klt", "pdk", "find", "--pdk", "sky130A", "--format", "json"],
               capture_output=True, text=True)
    try:
        real = json.loads(r.stdout)
    except json.JSONDecodeError:
        print(f"SKIP: no PDK install to resolve (klt exit {r.returncode})")
        return
    _check("the real response carries a string 'root'",
           isinstance(real.get("root"), str) and real["root"], real.get("root"))
    _check("the real response carries assets.libs_ref, and libs_ref_of reads it",
           libs_ref_of(real) == Path(real["assets"]["libs_ref"]))
    _check("compatibility_status reads the real response's compatibility",
           compatibility_status(real) in ("match", "mismatch", None),
           real.get("compatibility"))
    _check("the real response carries the three fields the text scrape dropped",
           all(k in real for k in ("compatibility", "ambiguous_roots",
                                   "broken_symlinks")),
           sorted(real))


def check_the_bare_spelling_is_the_repo_convention() -> None:
    """``klt_version`` returns the spelling this repo's pins are written in."""
    repo = Path(__file__).resolve().parent.parent
    pdk_json = json.loads((repo / "layout" / "pdk.json").read_text())
    pin = pdk_json["klt_version_pin"]
    _check("layout/pdk.json's klt_version_pin is bare, as klt_version() returns",
           not pin.startswith("klt "), pin)


def check_the_migrated_sites_no_longer_scrape_text() -> None:
    """Defect 2's regression guard: the resolver this consolidated must not
    grow a text scrape back. A ``libs_ref:``-matching regex over klt's
    human-readable rendering is the exact shape that was retired -- it took
    the first match, so a ``warning:`` line could win."""
    repo = Path(__file__).resolve().parent.parent
    for rel in ("sim/post-layout-whole-block/make-gate-model.py",
                "sim/digital-electrical-repair/analysis/final_route_audit.py",
                "sim/digital-electrical-repair/analysis/derive_limits.py",
                "layout/bin/verify-whole.py"):
        text = (repo / rel).read_text()
        # the regex form, not the prose: a docstring may name the retired shape
        code = "\n".join(ln for ln in text.splitlines()
                          if "libs_ref:" in ln and "re.search" in ln)
        _check(f"{rel} does not regex-scrape a libs_ref: line", not code, code)
        _check(f"{rel} runs no raw `klt pdk find` subprocess",
               'subprocess.run([a.klt, "pdk"' not in text
               and 'subprocess.run(["klt", "pdk"' not in text
               and 'subprocess.run([args.klt, "pdk"' not in text)


def check_sim_harnesses_share_the_klt_readers() -> None:
    """Issue #653's regression guard: #500/#535 consolidated the klt
    readers into ``_klt_common``, and #597 then regrew the retired
    ``klt --version`` banner read in sim/pex-sampler-core unnoticed,
    because the no-fork guards covered ``layout/bin`` and four named files
    only. This scans every non-test ``.py`` under ``layout/`` and ``sim/``
    for the three fork shapes:

    - a raw ``[klt, "--version"]`` / ``[args.klt, "--version"]`` argv (the
      banner read, which fails open; the shared ``klt_version()`` asks
      ``klt version --format json`` and fails closed);
    - a direct ``["pdk", "find", ...]`` argv (bypasses ``pdk_find``'s
      compatibility / broken_symlinks warnings and the fail-closed
      ``libs_ref_of`` / ``pdk_root_of`` field reads);
    - a ``startswith(str(REPO_ROOT))`` ``rel()`` fork (crashes with a
      ValueError on a sibling directory sharing the repo's name prefix).

    Sole carve-out: ``_klt_common.py`` itself (the shared home). The two
    functional-verification harnesses were the other carve-out until issue
    #502 moved them onto the shared readers, so they are scanned like every
    other harness now. ``design/netlist.py``'s minimum-floor ``--version``
    probe is outside the scan roots (and returns ``str | None`` by design,
    #316); ngspice's own ``--version`` reads do not match the klt-shaped
    regex.
    """
    repo = Path(__file__).resolve().parent.parent
    exempt = {"layout/bin/_klt_common.py"}
    version_fork = re.compile(r'\[\s*(?:args\.)?klt\s*,\s*"--version"\s*\]')
    pdk_find_fork = re.compile(r'\[\s*"pdk"\s*,\s*"find"\s*,')
    rel_fork = re.compile(r"startswith\(str\(REPO_ROOT\)\)")
    forks = (("klt --version argv", version_fork),
             ("direct pdk find argv", pdk_find_fork),
             ("startswith rel() fork", rel_fork))
    seen: set[str] = set()
    for root in ("layout", "sim"):
        for path in sorted((repo / root).rglob("*.py")):
            relpath = path.relative_to(repo).as_posix()
            if relpath in exempt or path.name.startswith("test_"):
                continue
            seen.add(relpath)
            text = path.read_text()
            for label, pattern in forks:
                hit = pattern.search(text)
                _check(f"{relpath} carries no {label}",
                       hit is None, hit.group(0) if hit else None)
    targets = ("sim/pex-sampler-core/harness/pex-measure.py",
               "sim/digital-pnr/harness/pnr-and-verify.py",
               "sim/digital-synthesis/harness/synthesize-and-verify.py",
               "sim/digital-synthesis/harness/synthesize-lagcount-prototype.py",
               _FV_RUNNER, _FV_SDF_RUNNER)
    _check("the scan covers the four harnesses #653 migrated and the two FV harnesses #502 did",
           all(t in seen for t in targets),
           sorted(t for t in targets if t not in seen))
    for relpath in (_FV_RUNNER, _FV_SDF_RUNNER):
        roots, _ = imports_of(repo / relpath)
        _check(f"{relpath} takes the shared readers from _klt_common",
               "_klt_common" in roots, sorted(roots))
    # Negative controls (#617's convention): each regex must be shown able
    # to fail, and stay silent on the legitimate near-misses that share a
    # token but not a shape.
    _check("the version regex catches the #597 regrowth shape",
           version_fork.search('subprocess.run([klt, "--version"], '
                               'capture_output=True, text=True)') is not None)
    _check("the version regex catches the args.klt spelling the FV pair used before #502",
           version_fork.search('subprocess.run([args.klt, "--version"])')
           is not None)
    _check("the version regex stays silent on ngspice --version",
           version_fork.search('subprocess.run(["ngspice", "--version"])')
           is None)
    _check("the version regex stays silent on the shared version subcommand",
           version_fork.search('run_klt(["version"], env=env, klt=klt)')
           is None)
    _check("the pdk-find regex catches a direct run_klt call",
           pdk_find_fork.search('run_klt(["pdk", "find", "--pdk", pdk], '
                                'env=env)') is not None)
    _check("the pdk-find regex stays silent on prose mentioning klt pdk find",
           pdk_find_fork.search("# klt pdk find --format json is the "
                                "documented spelling") is None)
    _check("the rel-fork regex catches the retired lambda's guard",
           rel_fork.search("if str(Path(p).resolve()).startswith(str(REPO_ROOT))"
                           " else str(p)") is not None)


def check_fv_harnesses_gate_on_the_shared_version_reader() -> None:
    """Issue #502: both functional-verification harnesses read the simulator
    version through the shared JSON reader and compare it, bare, against the
    bare pin ``"0.8.0"``. The retired read took ``klt --version``'s banner
    and compared it with a banner-spelled pin, so bumping one without the
    other armed a failure on a correctly pinned host. Each harness is run
    as it would be on a cold start, against a stub: one answering ``0.8.0``
    must get as far as ``pdk find``, asked as JSON; one answering ``0.7.0``
    must exit 2 before any PDK lookup, naming both versions. The PDK answer
    names an install with no Verilog models, so a harness that passes the
    version gate stops at its own model check instead of simulating."""
    import subprocess as sp
    repo = Path(__file__).resolve().parent.parent
    version_ask = ["version", "--format", "json"]
    pdk_ask = ["pdk", "find", "--pdk", "sky130A", "--format", "json"]
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        _fake_iverilog(tmp / "path")
        env = {**os.environ,
               "PATH": f"{tmp / 'path'}{os.pathsep}{os.environ.get('PATH', '')}"}
        for n, harness in enumerate((_FV_RUNNER, _FV_SDF_RUNNER)):
            for version in ("0.8.0", "0.7.0"):
                case = tmp / f"case{n}-{version}"
                libs_ref = case / "libs.ref"
                klt = _fake_klt_logging(case, version, libs_ref, case / "calls.log")
                r = sp.run([sys.executable, str(repo / harness), "--klt", klt],
                           capture_output=True, text=True, env=env, cwd=repo,
                           check=False)
                calls = _calls(case / "calls.log")
                tag = f"{Path(harness).name} with a klt reporting {version}"
                _check(f"{tag}: exits 2", r.returncode == 2,
                       (r.returncode, r.stderr[-300:]))
                _check(f"{tag}: reads the version as JSON",
                       calls[:1] == [version_ask], calls)
                _check(f"{tag}: fails without a traceback",
                       "Traceback" not in r.stderr, r.stderr[-300:])
                if version == "0.8.0":
                    _check(f"{tag}: proceeds to the PDK lookup, asked as JSON",
                           calls == [version_ask, pdk_ask], calls)
                    missing = libs_ref / "sky130_fd_sc_hd" / "verilog" / "primitives.v"
                    _check(f"{tag}: resolves the models from the PDK JSON response",
                           f"PDK Verilog source missing: {missing}" in r.stderr,
                           r.stderr[-300:])
                else:
                    _check(f"{tag}: exits before the PDK lookup",
                           calls == [version_ask], calls)
                    _check(f"{tag}: names the reported version and the enforced pin",
                           "'0.7.0'" in r.stderr and "'0.8.0'" in r.stderr,
                           r.stderr[-300:])


def check_sdf_record_names_each_klt_by_its_own_version() -> None:
    """Issue #502: the SDF record attributes each version to the executable
    that produced it. The simulator ``--klt`` selected runs every request and
    supplies ``pins.klt_version_reported`` and ``tools.klt``; the
    artifact-capable ``klt`` on PATH -- the default executable and
    environment ``artifact_store.preflight()`` and publication use --
    supplies ``pins.artifact_writer``. The two are driven by stubs reporting
    DIFFERENT versions, with the campaign's native runs and the publication
    stubbed, so a record that takes the simulator's version for both, or the
    writer's for both, cannot pass -- and neither can a writer read routed
    through the simulator, which the simulator stub's call log would show.
    The harness runs its real assembly path over the committed inputs of the
    retired four-word macro (``--target fourword``: the one with a published
    request reference), so its own request-digest gate is live here as well."""
    repo = Path(__file__).resolve().parent.parent
    sdf = load_entry_point(repo / _FV_SDF_RUNNER, "fv_sdf_cosim_502")
    cycles, phases = sdf.rtl_cosim.build_program(sdf.DEFAULT_SEED)
    n_cycles, n_tests = len(cycles), len(phases) + 2
    latencies = {"bus_rdata": [310.0, 310.0], "out_data": [280.0, 280.0],
                 "startup_done": [412.0, 412.0]}

    def fake_run_fv(klt, request, rdir, *, env_extra=None, mutations=None):
        """One native run, answered the way the controls need: an annotated
        request passes with SDF-shaped latencies (the +137 ps variant moves
        exactly ``SHIFT_SIGNAL``), the mistargeted SDF is refused on stderr,
        the +15000 ns arc and the 5 ns clock fail the oracle, and an
        unannotated request passes with every latency 0."""
        rdir.mkdir(parents=True, exist_ok=True)
        (rdir / "request.json").write_text(json.dumps(request, indent=2) + "\n")
        sdf_opt = request["options"].get("sdf")
        variant = Path(sdf_opt["file"]).name.split(".")[1] if sdf_opt else None
        run = {"request_path": rdir / "request.json", "cmd": [klt], "dir": rdir}
        if variant == "mistargeted":
            run.update(rc=1, report=None, stderr=json.dumps(
                {"error": {"message": "SDF did not fully apply"}}))
            (rdir / "report.json").write_text("")
            return run
        annotated = sdf_opt is not None
        failing = variant == "delay-fail" or (
            variant == "baseline" and env_extra["TRNG_FV_CLK_NS"] == str(
                sdf.resolve_target("fourword").clock_fail_ns))
        status = "failed" if failing else "passed"
        report = {"status": "fail" if failing else "pass", "test_count": n_tests,
                  "passed_count": 0 if failing else n_tests,
                  "failed_count": 1 if failing else 0, "skipped_count": 0,
                  "tests": [{"name": f"test_{i:02d}", "status": status}
                            for i in range(n_tests)],
                  "environment": {
                      "sdf": {"annotated": True, "corner": sdf.SDF_CORNER,
                              "partial": True} if annotated else None,
                      "cocotb_version": sdf.PINS["cocotb"],
                      "engine_version": sdf.PINS["icarus"]}}
        (rdir / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        obs = Path(env_extra["TRNG_FV_OBS_OUT"])
        obs.mkdir(parents=True, exist_ok=True)
        for nm in ("stimulus", "observations", "model-observations"):
            (obs / f"{nm}.txt").write_text(
                "".join(f"{i:08x} 00000000 00000000 0 0\n" for i in range(n_cycles)))
        shift = sdf.SHIFT_PS if variant == "delay-shift" else 0
        probe = {sig: ([x + shift if sig == sdf.SHIFT_SIGNAL else x for x in xs]
                       if annotated else [0.0] * len(xs))
                 for sig, xs in latencies.items()}
        Path(env_extra["TRNG_FV_TIMING_OUT"]).write_text(
            json.dumps({"probe": {sig: {"clk_to_out_ps": xs}
                                  for sig, xs in probe.items()}}))
        run.update(rc=3 if failing else 0, report=report, stderr="")
        return run

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        verilog = tmp / "libs.ref" / "sky130_fd_sc_hd" / "verilog"
        verilog.mkdir(parents=True)
        for name in ("primitives.v", "sky130_fd_sc_hd.v"):
            (verilog / name).write_text("// fake cell model\n")
        sim_klt = _fake_klt_logging(tmp / "sim", "0.8.0", tmp / "libs.ref",
                                    tmp / "sim-calls.log")
        _fake_klt_logging(tmp / "writer", "0.9.0", tmp / "libs.ref",
                          tmp / "writer-calls.log")
        _fake_iverilog(tmp / "writer")
        minted: dict = {}

        def fake_mint(**kwargs):
            minted.update(kwargs)
            return "20260101-000000-fake0000"

        path = f"{tmp / 'writer'}{os.pathsep}{os.environ.get('PATH', '')}"
        try:
            with (mock.patch.dict(os.environ, {"PATH": path}),
                  mock.patch.object(tempfile, "tempdir", str(tmp)),
                  mock.patch.object(sdf, "run_fv", fake_run_fv),
                  mock.patch.object(sdf, "mint_behavioral_record", fake_mint),
                  contextlib.redirect_stdout(io.StringIO()),
                  contextlib.redirect_stderr(io.StringIO())):
                rc = sdf.main(["--klt", sim_klt, "--target", "fourword", "--emit-record"])
        except Exception as exc:
            rc = exc
        _check("the SDF harness assembles a record from a clean stubbed campaign",
               rc == 0, repr(rc)[:400])
        if rc != 0:
            return
        _check("the simulator stub was asked for its version once, as JSON, and the PDK once",
               _calls(tmp / "sim-calls.log")
               == [["version", "--format", "json"],
                   ["pdk", "find", "--pdk", "sky130A", "--format", "json"]],
               _calls(tmp / "sim-calls.log"))
        _check("the PATH writer stub was asked for its version, as JSON",
               _calls(tmp / "writer-calls.log") == [["version", "--format", "json"]],
               _calls(tmp / "writer-calls.log"))
        pins, tools = minted["summary"]["pins"], minted["tools"]
        _check("pins.artifact_writer is the PATH writer's version",
               pins.get("artifact_writer") == "0.9.0", pins)
        _check("pins.klt_version_reported is the simulator's version",
               pins.get("klt_version_reported") == "0.8.0", pins)
        _check("tools.klt is the simulator's version",
               tools.get("klt") == "0.8.0", tools)
        _check("the writer's version is nowhere recorded as the simulator's",
               "0.9.0" not in json.dumps(tools)
               and "0.9.0" not in minted["body_md"], tools)
        _check("the simulator pin and the recorded versions are bare",
               pins.get("klt") == "0.8.0"
               and "klt 0.8.0" not in json.dumps(minted, default=str),
               pins.get("klt"))
        _check("pins.pdk keeps the variant and version of the simulator's PDK lookup",
               pins.get("pdk") == {"variant": "sky130A", "version": "open_pdks fake"},
               pins.get("pdk"))
        repro = minted["summary"]["reproduction"]
        _check("the generated reproduction command installs the enforced pin",
               "klayout-tools==0.8.0" in repro and "0.7.0" not in repro, repro)
        _check("the generated reproduction command passes an absolute --klt",
               '--klt "$PWD/.venv/bin/klt"' in repro, repro)
        _check("the report body names the simulator's bare version",
               "(0.8.0)" in minted["body_md"])
        _check("publication was handed the staged private archive and public run files",
               [p.name for p in minted["artifacts"]] == ["private-evidence.tar.gz"]
               and [p.name for p in minted["public_artifacts"]]
               == list(sdf.PUBLIC_RUN_FILES),
               ([p.name for p in minted["artifacts"]],
                [p.name for p in minted["public_artifacts"]]))


def check_rel_spells_repo_relative_posix() -> None:
    """Under the repo: a relative POSIX path. Outside it: the absolute
    POSIX spelling, not a ValueError -- a scratch-dir path must not crash
    a provenance line."""
    got = rel(REPO_ROOT / "layout" / "bin" / "_klt_common.py")
    _check("rel() spells a repo file repo-relative",
           got == "layout/bin/_klt_common.py", got)
    got = rel(REPO_ROOT / "layout" / "bin" / ".." / "bin" / "_klt_common.py")
    _check("rel() resolves .. segments (Path.resolve)",
           got == "layout/bin/_klt_common.py", got)
    _check("rel() accepts a str and spells it identically",
           rel(str(REPO_ROOT / "layout" / "bin" / "_klt_common.py"))
           == "layout/bin/_klt_common.py")
    with tempfile.TemporaryDirectory() as t:
        outside = Path(t) / "x.json"
        outside.write_text("{}\n")
        got = rel(outside)
        _check("rel() falls back to the absolute POSIX spelling outside the repo",
               got == outside.as_posix(), got)
    # The exact fork #653 retired: `startswith(str(REPO_ROOT))` guarding a
    # bare relative_to, which CRASHED on a sibling directory sharing the
    # repo's name prefix (the string prefix matched, the subpath relation
    # did not). The shared helper must return the absolute spelling.
    sibling = REPO_ROOT.parent / f"{REPO_ROOT.name}-study" / "req.json"
    _check("rel() does not crash on a sibling dir sharing the repo's prefix",
           rel(sibling) == sibling.as_posix(), rel(sibling))


def check_load_json_fails_closed() -> None:
    """The compose-whole contract: a missing or unparsable input is a
    BuildError naming the path -- the divergence between the two former
    copies that motivated the consolidation."""
    with tempfile.TemporaryDirectory() as t:
        good = Path(t) / "good.json"
        good.write_text('{"k": 1}')
        _check("load_json reads valid JSON", load_json(good) == {"k": 1},
               load_json(good))
        _raises("load_json raises on a missing file",
                lambda: load_json(Path(t) / "nope.json"), "missing input")
        _raises("load_json names the path on a missing file",
                lambda: load_json(Path(t) / "nope.json"), "nope.json")
        bad = Path(t) / "bad.json"
        bad.write_text("{not json")
        _raises("load_json raises on invalid JSON",
                lambda: load_json(bad), "not valid JSON")
        _raises("load_json names the path on invalid JSON",
                lambda: load_json(bad), "bad.json")


def check_klt_env_sets_the_pdk_and_optional_root() -> None:
    """PDK=sky130A always; an explicit pdk_root wins over the ambient
    $PDK_ROOT; no argument inherits the ambient environment untouched."""
    ambient = os.environ.get("PDK_ROOT")
    try:
        os.environ.pop("PDK_ROOT", None)
        _check("klt_env forces PDK=sky130A",
               klt_env()["PDK"] == "sky130A", klt_env().get("PDK"))
        _check("klt_env leaves PDK_ROOT unset with no argument and none ambient",
               "PDK_ROOT" not in klt_env(), klt_env().get("PDK_ROOT"))
        os.environ["PDK_ROOT"] = "/ambient/root"
        _check("klt_env inherits the ambient PDK_ROOT with no argument",
               klt_env().get("PDK_ROOT") == "/ambient/root", klt_env().get("PDK_ROOT"))
        _check("an explicit pdk_root wins over the ambient one",
               klt_env("/preset/root")["PDK_ROOT"] == "/preset/root",
               klt_env("/preset/root").get("PDK_ROOT"))
        _check("klt_env keeps the rest of the ambient environment",
               klt_env().get("PATH") == os.environ.get("PATH"))
    finally:
        if ambient is None:
            os.environ.pop("PDK_ROOT", None)
        else:
            os.environ["PDK_ROOT"] = ambient


#: Issue #1006: the two layout entry points that select a PDK install root.
#: The digital macro's signoff LVS producer used to carry a private copy of
#: ``pdk_root``'s policy; the whole-block verifier used to hand ``klt_env``
#: the ambient ``$PDK_ROOT`` it already inherits.
_DIGITAL_LVS_PRODUCER = "layout/bin/lvs-digital-macro.py"
_WHOLE_BLOCK_VERIFIER = "layout/bin/verify-whole.py"

#: The three ambient ``$PDK_ROOT`` settings both must read the same way: a
#: preset wins without a lookup; an empty and an absent one each ask once.
_ROOT_SETTINGS = (("preset", "/preset/root"), ("empty", ""), ("absent", None))

#: A native extraction fixture for the producer: one pin-only standard-cell
#: stub carrying the substrate pin ``strip_substrate_pins`` removes, one
#: instance of it under the macro's top, and nothing else.
_LVS_NATIVE = (".subckt sky130_fd_sc_hd__inv_1 A VPWR VGND VPB VNB Y\n"
               ".ends\n\n"
               ".subckt trng_digital A Y VPWR VGND VPB\n"
               "X0 A Y VPWR VGND VPB VNB sky130_fd_sc_hd__inv_1\n"
               ".ends\n")


class _Stop(Exception):
    """A patched stage's stop signal: the dispatch reached it."""


def _recording_klt(directory: Path, log: Path, *, version: str, root: str | None) -> str:
    """A fake ``klt`` for the #1006 dispatch checks: answers ``version`` with
    *version* and ``pdk find`` with a clean install at *root* -- or a
    response carrying no root when *root* is None -- refuses every other
    subcommand, and logs each invocation's argv, cwd, ``$PDK`` and
    ``$PDK_ROOT``."""
    response = {"root": root, "assets": {"libs_ref": f"{root}/sky130A/libs.ref"},
                "compatibility": "match", "ambiguous_roots": [], "broken_symlinks": []}
    body = (
        "import os\n"
        f"with open({str(log)!r}, 'a') as fh:\n"
        "    fh.write(json.dumps({'argv': argv, 'cwd': os.getcwd(), "
        "'PDK': os.environ.get('PDK'), 'PDK_ROOT': os.environ.get('PDK_ROOT')}) + '\\n')\n"
        "if argv[:1] == ['version']:\n"
        f"    print(json.dumps({{'version': {version!r}}}))\n"
        "elif argv[:2] == ['pdk', 'find']:\n"
        f"    print(json.dumps({response!r}))\n"
        "else:\n"
        "    sys.exit(2)\n"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return _fake_klt(directory, body)


def _records(log: Path) -> list[dict]:
    return [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []


def _under_pdk_root(value: str | None, fn):
    """``fn()`` with ``$PDK_ROOT`` set to *value* (None: unset) and ``$PDK``
    set to a decoy variant the shared environment must override; the
    ambient environment is restored afterwards."""
    changes = {"PDK": "sky130B"}
    if value is not None:
        changes["PDK_ROOT"] = value
    with mock.patch.dict(os.environ, changes, clear=False):
        if value is None:
            os.environ.pop("PDK_ROOT", None)
        return fn()


def check_layout_entry_points_share_the_environment_and_root_lookup() -> None:
    """Issue #1006's regression guard: both entry points are driven through
    their real code with every klt invocation recorded, over the three root
    settings. The producer's ``main`` runs over a fixture macro directory
    with the fake refusing the compare -- the dispatch up to that refusal
    is what is under test. The verifier's ``build_baseline`` runs up to its
    tool-pin step, and its three audit paths up to their first klt stage,
    with those stages patched to capture the environment they are handed.
    A lookup response carrying no root must stop the producer before it
    writes anything into the macro directory. The dispatch is the same
    before and after #1006 by design, so the regrowth guard comes first:
    the inline ``{**os.environ, "PDK": ...}`` fork and the redundant
    ``klt_env(os.environ.get("PDK_ROOT"))`` hand-back are both spelled
    ``os.environ``, and neither entry point may carry that spelling."""
    repo = Path(__file__).resolve().parent.parent
    found = "/fake/.ciel"
    lookup = ["pdk", "find", "--pdk", "sky130A", "--format", "json"]
    own_read = re.compile(r"os\.environ\b")
    for relpath in (_DIGITAL_LVS_PRODUCER, _WHOLE_BLOCK_VERIFIER):
        hit = own_read.search((repo / relpath).read_text())
        _check(f"{relpath} reads no ambient environment itself (klt_env's job, #1006)",
               hit is None, hit.group(0) if hit else None)
        _, taken = imports_of(repo / relpath)
        _check(f"{relpath} takes klt_env from _klt_common",
               "klt_env" in taken.get("_klt_common", set()), sorted(taken.get("_klt_common", set())))
    for spelling in ('env = {**os.environ, "PDK": PDK}', 'env = klt_env(os.environ.get("PDK_ROOT"))'):
        _check(f"the regrowth regex catches the retired spelling {spelling}",
               own_read.search(spelling) is not None, spelling)
    _check("the regrowth regex stays silent on the shared spelling",
           own_read.search("env = klt_env()") is None
           and own_read.search("os.path.relpath(gds, workdir)") is None)

    producer = load_entry_point(repo / _DIGITAL_LVS_PRODUCER, "lvs_digital_macro_1006")
    pinned = json.loads(producer.PINS.read_text())["klt_version"]
    # (ambient $PDK_ROOT, the root the fake's lookup response carries): the
    # three root settings over a clean install, then a response with no root
    cases = tuple((label, ambient, found) for label, ambient in _ROOT_SETTINGS) + (("absent", None, None),)
    for label, ambient, response in cases:
        with tempfile.TemporaryDirectory(prefix="klt-common-1006-") as t:
            tmp = Path(t)
            macro = tmp / "trng_digital_depth2"
            macro.mkdir()
            compare = ["lvs", str(macro / producer.REQUEST), "--format", "json"]
            (macro / producer.NATIVE).write_text(_LVS_NATIVE)
            (macro / "extract.json").write_text(dumps({"netlist_sha256": sha256_text(_LVS_NATIVE)}))
            klt = _recording_klt(tmp / "bin", tmp / "calls.log", version=pinned, root=response)

            def run():
                with mock.patch.object(producer, "MACRO", macro):
                    try:
                        producer.main(["--klt", klt])
                    except BuildError as exc:
                        return str(exc)
                return ""

            error = _under_pdk_root(ambient, run)
            records = _records(tmp / "calls.log")
            written = sorted(p.name for p in macro.iterdir())
        tag = f"lvs-digital-macro ({label} $PDK_ROOT"
        if response is None:
            _check(f"{tag}, lookup without a root): fails naming the missing root",
                   "carried no 'root' string" in error, error)
            _check(f"{tag}, lookup without a root): no compare is attempted",
                   [r["argv"] for r in records] == [["version", "--format", "json"], lookup],
                   [r["argv"] for r in records])
            _check(f"{tag}, lookup without a root): writes nothing into the macro directory",
                   written == sorted([producer.NATIVE, "extract.json"]), written)
            continue
        # every klt call after the version gate: what it was asked, from
        # where, and under which $PDK / $PDK_ROOT
        dispatch = [(r["argv"], r["cwd"], r["PDK"], r["PDK_ROOT"]) for r in records[1:]]
        lookups = [] if ambient else [(lookup, str(repo), "sky130A", ambient)]
        _check(f"{tag}): version gate, {'no lookup' if ambient else 'one lookup'} and the compare, "
               f"under PDK=sky130A and the {'preset' if ambient else 'found'} root",
               dispatch == lookups + [(compare, str(macro), "sky130A", ambient if ambient else found)],
               dispatch)
        _check(f"{tag}): the refused compare is a BuildError, not a traceback",
               "produced no JSON response" in error, error)

    try:
        vw = load_entry_point(repo / _WHOLE_BLOCK_VERIFIER, "verify_whole_1006")
    except Exception as exc:  # noqa: BLE001 -- optional deps of the entry point
        print(f"skip   verify-whole dispatch (cannot import verify-whole.py: {exc})")
        return
    # build_baseline's tool-pin step is where the resolved root and the
    # environment land; the three audit paths only pass the environment on
    for label, ambient in _ROOT_SETTINGS:
        root = ambient if ambient else found
        seen: dict = {}

        def hand_off(klt, env, pdk_root=None):
            seen.update(env=dict(env), pdk_root=pdk_root)
            raise _Stop

        with tempfile.TemporaryDirectory(prefix="klt-common-1006-") as t:
            tmp = Path(t)
            log = tmp / "calls.log"

            def stage(call):
                """``call(klt)`` under this root setting, with the entry
                point's first klt stage patched to ``hand_off``: what that
                stage was handed, the klt calls made, and the ambient
                environment at that moment."""
                klt = _recording_klt(tmp / "bin", log, version="0.8.0", root=found)

                def run():
                    log.write_text("")
                    try:
                        call(klt)
                    except _Stop:
                        pass
                    return dict(seen, ambient=dict(os.environ), records=_records(log))

                return _under_pdk_root(ambient, run)

            def baseline(klt):
                vw.build_baseline(argparse.Namespace(klt=klt, allow_tool_drift=False), tmp)

            with contextlib.ExitStack() as stack:
                for name, replacement in (("Inputs", lambda: None), ("tool_pins", hand_off),
                                          ("audit_check", hand_off), ("compute_audit", hand_off),
                                          ("estimates_check", lambda: [])):
                    stack.enter_context(mock.patch.object(vw, name, replacement))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                got = {
                    "build_baseline": stage(baseline),
                    "check --audit-only": stage(lambda klt: vw.main(["check", "--audit-only", "--klt", klt])),
                    "check": stage(lambda klt: vw.main(["check", "--klt", klt])),
                    "audit": stage(lambda klt: vw.main(["audit", "--no-publish", "--klt", klt])),
                }
        for site, resolves in (("build_baseline", True), ("check --audit-only", False),
                               ("check", False), ("audit", False)):
            tag = f"verify-whole {site} ({label} $PDK_ROOT)"
            lookups = [r["argv"] for r in got[site]["records"] if r["argv"][:2] == ["pdk", "find"]]
            _check(f"{tag}: reaches its klt stage", "env" in got[site], sorted(got[site]))
            if "env" not in got[site]:
                continue
            env = got[site]["env"]
            # everything but $PDK inherited untouched; $PDK forced; $PDK_ROOT
            # the preset (passed through), the empty/absent setting, or --
            # for build_baseline only -- the root the single lookup found
            inherited = {k: v for k, v in env.items() if k not in ("PDK", "PDK_ROOT")}
            ambient_rest = {k: v for k, v in got[site]["ambient"].items() if k not in ("PDK", "PDK_ROOT")}
            _check(f"{tag}: its klt stage is handed PDK=sky130A, the ambient environment, and "
                   f"the {'resolved' if resolves else 'ambient'} root {root if resolves else ambient!r}",
                   env.get("PDK") == "sky130A" and inherited == ambient_rest
                   and env.get("PDK_ROOT") == (root if resolves else ambient)
                   and (not resolves or got[site]["pdk_root"] == root),
                   (env.get("PDK"), env.get("PDK_ROOT"), got[site]["pdk_root"],
                    sorted(set(inherited) ^ set(ambient_rest))))
            _check(f"{tag}: {'exactly one' if resolves and not ambient else 'no'} PDK lookup, asked as JSON",
                   len(lookups) == (1 if resolves and not ambient else 0)
                   and all(a == lookup for a in lookups), lookups)


def check_klayout_db_fails_closed_without_klayout() -> None:
    """A missing python klayout package is a BuildError, not a raw
    ImportError traceback. The None-in-sys.modules trick makes the import
    fail without uninstalling anything."""
    saved = sys.modules.get("klayout.db")
    sys.modules["klayout.db"] = None
    try:
        _raises("klayout_db raises BuildError without the klayout package",
                klayout_db, "klayout")
    finally:
        if saved is None:
            sys.modules.pop("klayout.db", None)
        else:
            sys.modules["klayout.db"] = saved
    try:
        import klayout.db  # noqa: PLC0415

        have = True
    except ImportError:
        have = False
    if have:
        _check("klayout_db hands back the klayout.db module",
               hasattr(klayout_db(), "Layout"))
    else:
        print("SKIP: python klayout not importable "
              "(the BuildError branch above is the live path here)")


def check_dumps_matches_write_json() -> None:
    """dumps is write_json's serialization without the file write."""
    doc = {"z": 1, "a": {"nested": [1, 2]}}
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "x.json"
        write_json(p, doc)
        _check("dumps is byte-equal to write_json's file content",
               dumps(doc) == p.read_text(), dumps(doc)[:40])
    _check("dumps ends with exactly one trailing newline",
           dumps(doc).endswith("\n") and not dumps(doc).endswith("\n\n"),
           repr(dumps(doc)[-4:]))
    _check("dumps preserves insertion order (no sort_keys)",
           dumps(doc).index('"z"') < dumps(doc).index('"a"'))


def _scanned_bin_scripts(bin_dir: Path, home: str) -> list[str]:
    """Every ``layout/bin/*.py`` but *home* -- the file that defines the
    helpers a no-fork guard watches over -- and any ``test_*`` file. Found by
    glob rather than listed (issue #784), so a sibling library such as
    ``verify_whole_lib.py`` is scanned the moment it lands."""
    return sorted(path.name for path in bin_dir.glob("*.py")
                  if path.name != home
                  and not path.name.startswith("test_"))


_NO_FORK_ANCHORS = ("compose-whole.py", "drc_coverage_audit.py",
                    "physical_estimates.py", "verify-whole.py",
                    "compose_whole_lib.py", "verify_whole_lib.py",
                    "physical_estimates_lib.py", "compose-cell.py",
                    "compose_cell_lib.py", "pex-netlist.py",
                    "pex_netlist_lib.py")


def check_the_consolidated_helpers_live_in_one_place() -> None:
    """Issue #535's regression guard: the five helpers must not grow back
    as per-script forks in layout/bin. A docstring may name them; a ``def``
    may not."""
    bin_dir = Path(__file__).resolve().parent / "bin"
    shared = (bin_dir / "_klt_common.py").read_text()
    for name in ("rel", "load_json", "klt_env", "klayout_db", "dumps"):
        _check(f"_klt_common.py defines {name}()",
               re.search(rf"^def {name}\(", shared, re.M) is not None)
    pattern = re.compile(r"^def (rel|load_json|klt_env|_klayout|dumps)\b", re.M)
    scripts = _scanned_bin_scripts(bin_dir, home="_klt_common.py")
    for script in scripts:
        text = (bin_dir / script).read_text()
        hit = pattern.search(text)
        _check(f"{script} carries no local fork of the five helpers",
               hit is None, hit.group(0) if hit else None)
    _check("the scan covers the five-helper anchor scripts (#535, #784)",
           all(t in scripts for t in _NO_FORK_ANCHORS),
           sorted(t for t in _NO_FORK_ANCHORS if t not in scripts))


def check_the_gds_geometry_helpers_live_in_one_place() -> None:
    """Issue #617's regression guard over the #613 consolidation: the four
    GDS geometry helpers live in _gds_geometry.py and must not grow back as
    per-script forks, nor be reached again through a spec_from_file_location
    loader of compose-whole.py -- the two loaders #613 deleted. A docstring
    may name them; a ``def`` may not, and a loader of any other file is not
    this guard's business."""
    bin_dir = Path(__file__).resolve().parent / "bin"
    shared = (bin_dir / "_gds_geometry.py").read_text()
    for name in ("flat_extract", "net_labels", "probe",
                 "canonical_geometry_hash"):
        _check(f"_gds_geometry.py defines {name}()",
               re.search(rf"^def {name}\(", shared, re.M) is not None)
    fork = re.compile(
        r"^def (flat_extract|net_labels|probe|canonical_geometry_hash)\b", re.M)
    loader = re.compile(r"spec_from_file_location\([^)]*compose-whole", re.S)
    scripts = _scanned_bin_scripts(bin_dir, home="_gds_geometry.py")
    for script in scripts:
        text = (bin_dir / script).read_text()
        hit = fork.search(text)
        _check(f"{script} carries no local fork of the geometry helpers",
               hit is None, hit.group(0) if hit else None)
        hit = loader.search(text)
        _check(f"{script} reaches no compose-whole.py loader by path",
               hit is None, hit.group(0) if hit else None)
    _check("the scan covers the geometry-helper anchor scripts (#613, #784)",
           all(t in scripts for t in _NO_FORK_ANCHORS),
           sorted(t for t in _NO_FORK_ANCHORS if t not in scripts))
    # Negative controls, so both regexes are shown able to fail: the caught
    # shapes are the ones #613 deleted; the three near-misses must stay
    # silent (issue #617's test plan).
    _check("the fork regex catches a copied top-level helper def",
           fork.search("def probe(db, l2n, regions, layer_key, x_um, y_um):\n"
                       "    return set()\n") is not None)
    _check("the fork regex stays silent on a longer name (probe_clusters)",
           fork.search("def probe_clusters(path):\n    return path\n") is None)
    _check("the fork regex stays silent on a prose mention",
           fork.search("# net_labels, probe and canonical_geometry_hash live\n"
                       "# in _gds_geometry.py\n") is None)
    _check("the loader regex catches the one-line verify-whole.py loader",
           loader.search('_cw_spec = importlib.util.spec_from_file_location('
                         '"compose_whole", HERE / "compose-whole.py")\n')
           is not None)
    _check("the loader regex catches the multiline physical_estimates.py "
           "loader",
           loader.search('    spec = importlib.util.spec_from_file_location('
                         '"physical_estimates_compose_whole",\n'
                         '                                  here / '
                         '"compose-whole.py")\n') is not None)
    _check("the loader regex stays silent on a loader of another file",
           loader.search('    spec = importlib.util.spec_from_file_location('
                         '"hashing", here / "_hashing.py")\n') is None)


def check_the_continuation_folder_lives_in_one_place() -> None:
    """Issue #881's regression guard over the #638 helper ``join_continuations``:
    the ngspice ``+``-line folder lives in _pex_rewrite.py and must not grow
    back as a per-script fork in any other layout/bin script. #638's own guard
    (``test_pex_netlist.py``) watches only the three scripts it consolidated,
    so ``verify_whole_lib.py``'s pre-#638 copy -- which silently swallowed an
    orphan leading ``+`` line where the shared one refuses -- was never seen.
    A docstring, a comment or the import from the shared home may name it; a
    ``def`` may not."""
    bin_dir = Path(__file__).resolve().parent / "bin"
    shared = (bin_dir / "_pex_rewrite.py").read_text()
    _check("_pex_rewrite.py defines join_continuations()",
           re.search(r"^def join_continuations\(", shared, re.M) is not None)
    fork = re.compile(r"^def join_continuations\b", re.M)
    scripts = _scanned_bin_scripts(bin_dir, home="_pex_rewrite.py")
    for script in scripts:
        hit = fork.search((bin_dir / script).read_text())
        _check(f"{script} carries no local fork of the continuation folder",
               hit is None, hit.group(0) if hit else None)
    _check("the scan covers the anchor scripts (#638, #784)",
           all(t in scripts for t in _NO_FORK_ANCHORS),
           sorted(t for t in _NO_FORK_ANCHORS if t not in scripts))
    # The consumer whose fork #881 retired must reach the shared home: the
    # no-fork scan alone would also pass had the folder merely been dropped.
    _, taken = imports_of(bin_dir / "verify_whole_lib.py")
    _check("verify_whole_lib.py takes join_continuations from _pex_rewrite",
           "join_continuations" in taken.get("_pex_rewrite", set()),
           sorted(taken.get("_pex_rewrite", set())))
    # Negative controls (#617's convention): the caught shape is the fork #881
    # deleted; the sanctioned spellings that share the token must stay silent.
    _check("the fork regex catches the copied verify_whole_lib.py folder",
           fork.search('def join_continuations(text: str) -> list[str]:\n'
                       "    out: list[str] = []\n"
                       '    for line in text.split("\\n"):\n'
                       '        if line.startswith("+") and out:\n'
                       '            out[-1] += " " + line[1:].strip()\n'
                       "        else:\n"
                       "            out.append(line)\n"
                       "    return out\n") is not None)
    _check("the fork regex stays silent on a longer name (join_continuations_into)",
           fork.search("def join_continuations_into(lines):\n    return lines\n") is None)
    _check("the fork regex stays silent on a prose mention",
           fork.search("# join_continuations lives in _pex_rewrite.py\n"
                       '"""folds ``+`` lines via join_continuations"""\n') is None)
    _check("the fork regex stays silent on the import from the shared home",
           fork.search("from _pex_rewrite import join_continuations  # noqa: E402\n")
           is None)


def _local_test_forks(path: Path) -> list[str]:
    """Every ``def _check`` / ``def _raises`` in the module at *path*, by
    AST and at any depth (nested, ``async`` and method definitions
    included). A docstring or comment may name the helpers; a ``def`` may
    not -- and the sanctioned ``_check = _checker.check`` /
    ``partial(_checker.raises, ...)`` bindings are assignments, not defs."""
    tree = ast.parse(path.read_text(), filename=str(path))
    return sorted(f"{node.name} (line {node.lineno})"
                  for node in ast.walk(tree)
                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.name in ("_check", "_raises"))


#: The eight standalone ``test_*.py`` scripts on the PR-blocking CI path
#: (``.github/workflows/ci.yml``). Found by glob, not listed; this only
#: pins that the scan reaches every one of them.
_TEST_CHECK_ANCHORS = (
    "design/test_netlist_xschem_version.py",
    "design/test_pdk_search.py",
    "layout/test_compose_cell.py",
    "layout/test_compose_whole.py",
    "layout/test_hashing.py",
    "layout/test_klt_common.py",
    "layout/test_pex_netlist.py",
    "layout/test_verify_whole.py",
)

#: The one standalone script excused from importing the harness: the
#: xschem/PDK integration fixture, run under pdk-nightly, which skips itself
#: without the tools and reports its own verdict.
_TEST_CHECK_CARVE_OUTS = {"design/test_netlist_erc.py"}


def check_standalone_tests_share_test_check() -> None:
    """Issue #845's regression guard: ``design/_test_check.py`` (issue #55)
    is the one test harness for the standalone ``test_*.py`` scripts under
    ``design/`` and ``layout/``. After #55, two suites regrew a local
    ``_check`` and three carried a local ``_raises`` -- one with its first
    two parameters silently swapped, the exact hazard #55 retired -- so a
    ``def`` of either must fail here, and every PR-blocking script must
    import the shared harness. The carve-out must stay honest too: a
    fixture that starts importing the harness makes it stale."""
    repo = Path(__file__).resolve().parent.parent
    scripts = sorted(path.relative_to(repo).as_posix()
                     for folder in ("design", "layout")
                     for path in (repo / folder).glob("test_*.py"))
    for relpath in scripts:
        forks = _local_test_forks(repo / relpath)
        _check(f"{relpath} defines no local _check/_raises fork", not forks, forks)
        roots, _ = imports_of(repo / relpath)
        if relpath in _TEST_CHECK_CARVE_OUTS:
            _check(f"{relpath} still does not import _test_check (else drop its carve-out)",
                   "_test_check" not in roots)
        else:
            _check(f"{relpath} imports the shared _test_check harness",
                   "_test_check" in roots)
    _check("the scan covers the eight PR-blocking standalone scripts",
           all(a in scripts for a in _TEST_CHECK_ANCHORS),
           sorted(a for a in _TEST_CHECK_ANCHORS if a not in scripts))
    _check("the carve-out names a script that exists",
           all(c in scripts for c in _TEST_CHECK_CARVE_OUTS),
           sorted(c for c in _TEST_CHECK_CARVE_OUTS if c not in scripts))
    # Positive and negative controls (#617's convention): each fork shape must
    # be shown catchable, and the sanctioned spellings that share a token but
    # are not a def must stay silent, so the guard cannot rot into a no-op.
    with tempfile.TemporaryDirectory() as td:
        fork_shapes = {
            "copied-_check": "def _check(name, ok, detail=None):\n    return ok\n",
            "copied-_raises": "def _raises(label, fn, needle):\n    pass\n",
            "parameter-swapped-_raises": "def _raises(fn, label, fragment) -> None:\n    pass\n",
            "nested": "def run():\n    def _check(ok):\n        pass\n",
            "async": "async def _raises(fn):\n    pass\n",
            "method": "class T:\n    def _raises(self, fn):\n        pass\n",
        }
        near_misses = {
            "checker-binding": ("_checker = Checker()\n_check = _checker.check\n"
                                "_raises = partial(_checker.raises, exc_type=BuildError)\n"),
            "longer-name": "def _checks():\n    pass\n\n\ndef _raises_build_error(fn):\n    pass\n",
            "prose": ('"""A docstring may say _check and _raises live in _test_check."""\n'
                      "# and so may a comment: def _check(name, ok)\n"),
        }
        for name, text in fork_shapes.items():
            p = Path(td) / (name + ".py")
            p.write_text(text)
            found = _local_test_forks(p)
            _check(f"the guard catches the {name} fork shape", len(found) == 1, found)
        for name, text in near_misses.items():
            p = Path(td) / (name + ".py")
            p.write_text(text)
            found = _local_test_forks(p)
            _check(f"the guard stays silent on the {name} near-miss", found == [], found)
        # the import probe: both spellings of importing the harness count,
        # a look-alike module name does not
        for name, text, wanted in (
            ("from-import", "from _test_check import Checker\n", True),
            ("plain-import", "import _test_check\n", True),
            ("look-alike", "from _test_checks import Checker\n", False),
        ):
            p = Path(td) / (name + ".py")
            p.write_text(text)
            roots, _ = imports_of(p)
            _check(f"the import probe {'sees' if wanted else 'stays silent on'} the {name} spelling",
                   ("_test_check" in roots) == wanted, sorted(roots))


def check_sim_tests_share_the_seam_probes() -> None:
    """Issue #928's regression guard: the sim-side library-seam probes live
    in ``design/_test_check.py`` -- ``imports_of``,
    ``import_with_file_access_poisoned``, ``sim_campaign_sources`` and
    ``BY_PATH_FORK`` -- so a test under ``sim/`` must neither define the
    poisoned-import helper nor walk ``ast.Import`` / ``ast.ImportFrom``
    inline again (the five collectors and two helper copies #928 retired),
    and the four suites it consolidated must import the shared harness.
    Two fork scans read the aliases an import binds for their own sake --
    the bundle-gz IO-call scan and the ``isclose`` scan -- and are carved
    out; a carve-out that stops naming the node is stale. Each probe is then
    shown live: the shapes it must refuse, and the near-misses it must leave
    alone."""
    repo = Path(__file__).resolve().parent.parent
    tests = sorted(path.relative_to(repo).as_posix()
                   for path in (repo / "sim").rglob("test_*.py"))
    fork = re.compile(r"^\s*(?:async\s+)?def _import_with_file_access_poisoned\b"
                      r"|\bast\.Import(?:From)?\b", re.M)
    carve_outs = {
        "sim/tests/test_evidence_record_artifacts.py",
        "sim/tests/test_replay_equal.py",
    }
    for relpath in tests:
        hit = fork.search((repo / relpath).read_text())
        if relpath in carve_outs:
            _check(f"{relpath} still walks ast.Import (else drop its carve-out)", hit is not None)
        else:
            _check(f"{relpath} carries no fork of the shared seam probes",
                   hit is None, hit.group(0) if hit else None)
    _check("the carve-outs name scripts that exist",
           all(c in tests for c in carve_outs), sorted(c for c in carve_outs if c not in tests))
    anchors = (
        "sim/tests/test_raw_bit_battery.py",
        "sim/tests/test_raw_bit_volume_model.py",
        "sim/tests/test_ro_array_math.py",
        "sim/tests/test_signoff_attest.py",
    )
    _check("the scan covers the four suites #928 consolidated",
           all(a in tests for a in anchors), sorted(a for a in anchors if a not in tests))
    for relpath in anchors:
        roots, _ = imports_of(repo / relpath)
        _check(f"{relpath} takes the seam probes from the shared harness",
               "_test_check" in roots, sorted(roots))
    fork_shapes = {
        "helper": "def _import_with_file_access_poisoned(path):\n    pass\n",
        "method": "class T:\n    def _import_with_file_access_poisoned(self, path):\n        pass\n",
        "async": "async def _import_with_file_access_poisoned(path):\n    pass\n",
        "import-walk": "for node in ast.walk(tree):\n    if isinstance(node, ast.Import):\n        pass\n",
        "importfrom-walk": "elif isinstance(n, ast.ImportFrom) and n.level == 0:\n    pass\n",
    }
    near_misses = {
        "shared-call": "fresh = import_with_file_access_poisoned(REPO_ROOT / lib)\n",
        "call-walk": "called = {n.func.id for n in ast.walk(fn) if isinstance(n.func, ast.Call)}\n",
        "prose": '"""The probe _import_with_file_access_poisoned lives in _test_check."""\n',
    }
    for name, text in fork_shapes.items():
        found = fork.findall(text)
        _check(f"the guard catches the {name} fork shape", len(found) == 1, found)
    for name, text in near_misses.items():
        found = fork.findall(text)
        _check(f"the guard stays silent on the {name} near-miss", found == [], found)
    for text in ('m = __import__("loadmod")', "er = __import__('evidence_record')",
                 'if 0: load_module("x", None)', "from loadmod import load_module",
                 "import evidence_record", "from evidence_record.mint import mint_record"):
        _check(f"the by-path fork probe catches {text}", BY_PATH_FORK.search(text) is not None, text)
    for text in ("`evidence_record.mint_record` instead carries an `analysis` key",
                 "Does not call load_module at import time.", "from loadmod_x import y",
                 '__import__("math")'):
        _check(f"the by-path fork probe stays silent on {text!r}", BY_PATH_FORK.search(text) is None, text)
    with tempfile.TemporaryDirectory() as td:
        clean = Path(td) / "clean.py"
        clean.write_text("from pathlib import Path\n\ndef read(p):\n    return p.read_text()\n")
        fresh = import_with_file_access_poisoned(clean)
        _check("the poisoned import probe imports a module that reads no file at import",
               fresh.read(clean) == clean.read_text())
        scanning = Path(td) / "scanning.py"
        scanning.write_text("from pathlib import Path\nlist(Path('records').glob('*.json'))\n")
        _checker.raises("the poisoned import probe catches an import-time record scan",
                        lambda: import_with_file_access_poisoned(scanning),
                        "import-time file access in scanning.py", exc_type=AssertionError)
        fake = Path(td) / "repo"
        for rel in ("sim/a/x.py", "sim/bin/y.py", "sim/a/notes.txt", "other/z.py",
                    "sim/tests/test_x.py", "sim/tests/helper.py", "sim/tests/deep/test_y.py"):
            (fake / rel).parent.mkdir(parents=True, exist_ok=True)
            (fake / rel).write_text(rel)
        _check("the campaign walk reads sim/ outside sim/tests/ only",
               sim_campaign_sources(fake) == [("sim/a/x.py", "sim/a/x.py"), ("sim/bin/y.py", "sim/bin/y.py")],
               sim_campaign_sources(fake))


def main() -> int:
    check_klt_version_is_bare()
    check_klt_version_fails_closed()
    check_pdk_find_always_asks_for_json()
    check_libs_ref_is_not_fooled_by_a_decoy()
    check_libs_ref_fails_closed()
    check_pdk_root_short_circuits_a_preset_root()
    check_pdk_root_reads_root_from_the_response()
    check_pdk_root_of_reads_one_response()
    check_pdk_find_names_the_pdk_it_was_asked_for()
    check_run_klt_rc_reports_the_exit_status()
    check_compatibility_status_accepts_both_klt_spellings()
    check_pdk_find_warns_only_on_actionable_flags()
    check_against_the_real_klt_response_shape()
    check_the_bare_spelling_is_the_repo_convention()
    check_the_migrated_sites_no_longer_scrape_text()
    check_sim_harnesses_share_the_klt_readers()
    check_fv_harnesses_gate_on_the_shared_version_reader()
    check_sdf_record_names_each_klt_by_its_own_version()
    check_rel_spells_repo_relative_posix()
    check_load_json_fails_closed()
    check_klt_env_sets_the_pdk_and_optional_root()
    check_layout_entry_points_share_the_environment_and_root_lookup()
    check_klayout_db_fails_closed_without_klayout()
    check_dumps_matches_write_json()
    check_the_consolidated_helpers_live_in_one_place()
    check_the_gds_geometry_helpers_live_in_one_place()
    check_the_continuation_folder_lives_in_one_place()
    check_standalone_tests_share_test_check()
    check_sim_tests_share_the_seam_probes()
    return _checker.summary("layout/test_klt_common.py")


if __name__ == "__main__":
    sys.exit(main())
