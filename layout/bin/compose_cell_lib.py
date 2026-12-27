"""Library half of ``layout/bin/compose-cell.py`` (issue #831): the
PDK-free, ``klt``-free pure-Python half of the per-cell compose chain.

Everything here is text work over an xschem-exported SPICE file and the
cell descriptor -- ``extract_subckt`` / ``build_reference`` (the reference
netlist rewrite), ``build_variant_reference`` / ``repoint_variant_instances``
/ ``build_lvs_reference`` (the ``lvs.dependency_variants`` assembly) and
``resolve_cell_block`` (what a ``blocks[].cell`` entry's ``gds_path`` is
relative to) -- so ``layout/test_compose_cell.py`` exercises it directly on
the PR-blocking CI path with no ``klt``, no ``klayout``, no PDK and no GDS,
and ``layout/ro_array_core-placement-poc/array-reference.py`` imports it by
name instead of through an ``importlib.util.spec_from_file_location``
loader. Nothing here imports ``klayout.db`` and nothing runs ``klt``: the
``gen -> gen-compose -> DRC -> extract -> LVS`` driver (``compose_stage`` /
``compose_cell`` / ``check_cell`` / ``main``) stays in the CLI entry point
``layout/bin/compose-cell.py``, which imports this module by name and
re-exports the six public functions so its callers are unchanged -- the
same seam ``verify_whole_lib.py`` (issue #173, extended by #495),
``compose_whole_lib.py`` (issue #775) and ``physical_estimates_lib.py``
(issue #818) already cut.

The 8 definitions and their 2 module constants moved verbatim out of
``compose-cell.py``: a structural move only -- generated reference bytes,
error messages and the CLI contract are unchanged. The narrative that the
docstrings below point at ("The reference-netlist unit rewrite", "A
same-subckt, differently-parametrized reference", "Re-placing an earlier
stage with hand-declared ports") stays in the entry point's docstring, so
those references name ``compose-cell.py``. ``BuildError`` comes from
``_klt_common``; no local fork of it.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _klt_common import BuildError  # noqa: E402


_SUBCKT_RE = r"^\.subckt\s+{name}\b"
_GEOMETRY_RE = re.compile(
    r"\b([LW])=([0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)(?![0-9a-zA-Z.])"
)


def extract_subckt(netlist: Path, subckt: str) -> list[str]:
    """The ``.subckt <subckt> ... .ends`` block of ``netlist``, as lines."""
    start = re.compile(_SUBCKT_RE.format(name=re.escape(subckt)), re.IGNORECASE)
    lines = netlist.read_text().splitlines()
    for index, line in enumerate(lines):
        if start.match(line):
            for end in range(index, len(lines)):
                if lines[end].lower().startswith(".ends"):
                    return lines[index : end + 1]
            raise BuildError(f"{netlist}: .subckt {subckt} has no .ends")
    raise BuildError(f"{netlist}: no .subckt {subckt}")


def build_reference(
    lines: list[str],
    *,
    params: dict[str, float] | None,
    drop_prefixes: tuple[str, ...],
    drop_kwargs: tuple[str, ...] = (),
) -> list[str]:
    """Rewrite an xschem-exported subckt into a klt-lvs-ready reference.

    Four transformations, each deliberately minimal and each visible in the
    written-out result:

    1. ``params`` values are substituted for the subckt's own parameter names
       wherever they appear as an ``=<name>`` value token (this design's
       starve devices are sized ``L=lstv W=wstv``, so this covers ``L=``/
       ``W=`` in particular, but is not limited to them), and the parameter
       defaults are dropped from the ``.subckt`` line. A bare occurrence of
       the parameter name *inside* a quoted expression (e.g. the ``wstv`` in
       ``ad='int((1 + 1)/2) * wstv / 1 * 0.29'``, not immediately preceded by
       ``=``) is deliberately left unevaluated, unchanged from this script's
       original single-subckt behaviour -- see "The LVS match is
       width-sensitive" in ``layout/README.md`` for why that is fine (``klt
       lvs`` does not compare ``ad``/``as``/``pd``/``ps`` for these devices).
    2. A pass-through keyword argument on an instance-call line (``name=name``
       -- e.g. ``xg ro en n1 vddr vss ro_nand2 wstv=wstv lstv=lstv cld=cld``,
       ``ro_ring5``'s own forwarding of its parameters to each sub-gate
       instance) is dropped entirely rather than substituted, once a
       multi-subckt reference (``lvs.dependencies``, below) needs to
       instantiate one already-parameterized subckt from another: the callee
       subckt's own header no longer declares that parameter (transformation
       1 already stripped it, replacing every internal use with a literal),
       so passing it by keyword would name an undeclared parameter.
       ``drop_kwargs`` extends this to a pass-through parameter that is *not*
       in ``params`` because nothing surviving the rewrite reads it -- e.g.
       ``cld``, whose only use is the ``Cld`` load capacitor transformation 3
       removes. Left in place, ``klt lvs``'s SPICE reader warns
       ``Not a known parameter for circuit 'RO_STAGE': 'CLD'`` once per
       instance line and silently ignores it, so dropping it is cosmetic
       for the verdict but keeps the generated reference free of warnings a
       reviewer would otherwise have to triage.
    3. Element cards whose name starts with one of ``drop_prefixes`` are
       removed -- for this design that is ``ro_stage``/``ro_nand2``'s ``Cld``
       lumped load capacitor, a *simulation* load model with no physical
       counterpart in the layout, not a device the layout omits.
    4. Unitless ``L=``/``W=`` values gain an explicit ``u`` suffix -- see
       ``compose-cell.py``'s docstring for why (klayout-tools#1492).
    """
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith(".subckt"):
            # Drop `name=value` parameter defaults from the port list.
            head = [tok for tok in stripped.split() if "=" not in tok]
            out.append(" ".join(head))
            continue
        if drop_prefixes and stripped.upper().startswith(
            tuple(p.upper() for p in drop_prefixes)
        ):
            continue
        for name in drop_kwargs:
            line = re.sub(rf"\s+{re.escape(name)}={re.escape(name)}\b", "", line)
        if params:
            for name, value in params.items():
                line = re.sub(
                    rf"\s+{re.escape(name)}={re.escape(str(name))}\b", "", line
                )
                line = re.sub(rf"=({re.escape(name)})\b", f"={value}", line)
        out.append(_GEOMETRY_RE.sub(r"\1=\2u", line))
    return out


def build_variant_reference(
    netlist: Path,
    variant: dict,
    instance: dict,
    *,
    default_drop_prefixes: tuple[str, ...],
    default_drop_kwargs: tuple[str, ...],
) -> list[str]:
    """One renamed, parametrized copy of a same-subckt LVS dependency.

    ``variant`` is one ``lvs.dependency_variants[]`` entry (``subckt`` plus
    that subckt's own ``nested`` dependencies, e.g. ``ro_ring5`` naming
    ``["ro_nand2", "ro_stage"]``); ``instance`` is one of its ``instances[]``
    entries (``rename``, ``params``, and the ``drop_prefixes``/``drop_kwargs``
    this instance's own rewrite uses, each falling back to the variant's own,
    then to the caller's default). See ``compose-cell.py``'s docstring,
    "A same-subckt, differently-parametrized reference", for why a shared
    ``lvs.dependencies`` entry cannot express this.

    Every whole-word occurrence of ``subckt`` or a ``nested`` name in the
    rewritten output is suffixed with ``instance["rename"]`` -- including
    inside ``nested``'s own instance-call lines, so a renamed dependency
    keeps calling its own renamed siblings rather than the shared unrenamed
    originals.
    """
    # Nested (innermost) dependencies first, the variant's own subckt last --
    # mirrors the dependency order a hand-written reference would use, and
    # matches this design's own ring hierarchy (ro_nand2/ro_stage inside
    # ro_ring5).
    names = [*variant.get("nested", ()), variant["subckt"]]
    rename = instance["rename"]
    params = instance.get("params", variant.get("params"))
    drop_prefixes = tuple(
        instance.get(
            "drop_prefixes", variant.get("drop_prefixes", default_drop_prefixes)
        )
    )
    drop_kwargs = tuple(
        instance.get("drop_kwargs", variant.get("drop_kwargs", default_drop_kwargs))
    )
    out: list[str] = []
    for name in names:
        rewritten = build_reference(
            extract_subckt(netlist, name),
            params=params,
            drop_prefixes=drop_prefixes,
            drop_kwargs=drop_kwargs,
        )
        for line in rewritten:
            for sibling in names:
                line = re.sub(rf"\b{re.escape(sibling)}\b", sibling + rename, line)
            out.append(line)
        out.append("")
    return out


def repoint_variant_instances(
    lines: list[str], dependency_variants: list[dict]
) -> list[str]:
    """Repoint the *top* subckt's own instance-call lines at renamed variants.

    Unlike ``build_reference``'s ``drop_kwargs`` (which strips only the
    ``name=name`` pass-through form), a top subckt's own instance-call lines
    pass **literal** overrides (``xr1 ... ro_ring5 wstv=0.42 lstv=2
    cld=0.5f``), so this strips ``key=<any value>`` for each of the matched
    instance's own ``params`` keys **plus** the variant/instance's own
    ``drop_kwargs`` (e.g. ``cld``, which is never in ``params`` -- nothing
    surviving the rewrite reads it -- but is still a literal override on the
    top subckt's own instance-call line).
    """
    out: list[str] = []
    for line in lines:
        for variant in dependency_variants:
            subckt = variant["subckt"]
            for instance in variant.get("instances", ()):
                if not re.search(instance["top_instance_pattern"], line):
                    continue
                if not re.search(rf"\b{re.escape(subckt)}\b", line):
                    continue
                line = re.sub(
                    rf"\b{re.escape(subckt)}\b", subckt + instance["rename"], line
                )
                drop_names = set(instance.get("params", {})) | set(
                    instance.get("drop_kwargs", variant.get("drop_kwargs", ()))
                )
                for name in drop_names:
                    line = re.sub(rf"\s+{re.escape(name)}=\S+", "", line)
        out.append(line)
    return out


def build_lvs_reference(
    reference_source: Path, lvs_spec: dict
) -> tuple[list[str], list[str]]:
    """Assemble a cell's whole LVS reference netlist from its ``lvs`` block.

    Returns ``(lines, variant_names)`` -- the reference body (dependencies,
    then renamed dependency variants, then the top subckt) and the renamed
    variant subckt names, for the generated file's own provenance header.

    **Every** emitted subckt body is put through
    :func:`repoint_variant_instances`, not just the top one. A plain
    ``lvs.dependencies`` entry can itself instantiate a variant subckt --
    ``ro_array_core``'s own ``xr1``..``xr4`` call ``ro_ring5`` at four
    different ``wstv`` widths, and only the renamed ``ro_ring5_r1``..``_r4``
    copies are ever emitted -- so skipping it there leaves the generated
    reference calling a bare, undefined name.

    That failure is silent, which is why it is called out here: ``klt lvs``
    does **not** error on an unresolvable instance call, it drops the
    instance and compares what is left. Before this, ``layout/sampler_core``'s
    own generated reference was short by exactly its four dropped
    ``ro_ring5`` instances -- 176 devices where the schematic has 264 -- and
    nothing in the run said so. The only visible symptom was a reference
    device count a reader had to already know was wrong.
    """
    params = lvs_spec.get("params")
    drop_prefixes = tuple(lvs_spec.get("drop_prefixes", ()))
    drop_kwargs = tuple(lvs_spec.get("drop_kwargs", ()))
    dependency_subckts = lvs_spec.get("dependencies", ())
    dependency_variants = lvs_spec.get("dependency_variants", ())

    def rewritten(subckt: str) -> list[str]:
        lines = build_reference(
            extract_subckt(reference_source, subckt),
            params=params,
            drop_prefixes=drop_prefixes,
            drop_kwargs=drop_kwargs,
        )
        if dependency_variants:
            lines = repoint_variant_instances(lines, dependency_variants)
        return lines

    out: list[str] = []
    for dependency in dependency_subckts:
        out.extend(rewritten(dependency))
        out.append("")
    variant_names: list[str] = []
    for variant in dependency_variants:
        for instance in variant.get("instances", ()):
            out.extend(
                build_variant_reference(
                    reference_source,
                    variant,
                    instance,
                    default_drop_prefixes=drop_prefixes,
                    default_drop_kwargs=drop_kwargs,
                )
            )
            variant_names.append(variant["subckt"] + instance["rename"])
    out.extend(rewritten(lvs_spec["subckt"]))
    return out, variant_names


def resolve_cell_block(
    cell_ref: dict,
    *,
    block_id: str,
    spec_dir: Path,
    out_dir: Path,
    stage_responses: dict[str, str],
) -> dict:
    """Resolve one ``blocks[].cell`` entry into a ``klt gen-compose`` block.

    Two sources, which differ *only* in what their ``gds_path`` is relative
    to -- and getting that wrong is silent, which is why this is its own
    function with its own unit coverage:

    A committed sibling cell (``gds_path``)
        A previously-composed, already-committed
        ``layout/<other-cell>/<other-cell>.gds`` this cell.json did not
        (re)generate, placed via ``klt gen-compose``'s own ``blocks[].cell``
        request shape (``{gds_path, cell_name, ports[], bbox_um}``, #1189 in
        klayout-tools). No ``klt gen`` call: there is nothing to generate,
        only an existing stream to place. See
        ``layout/ro_ring5-connectivity-poc/README.md`` for why this needs
        hand-declared ``ports[]`` (a pre-existing cell never reported a
        ``ports[]`` list to any ``klt gen`` response the way a fresh
        primitive does). Its ``gds_path`` is written relative to the
        **cell.json** (e.g. ``"../ro_nand2/ro_nand2.gds"``), which keeps the
        repo-relative spelling that keeps absolute home paths out of the
        committed provenance. Rebuilding in place (``out_dir`` is the cell's
        own directory) that resolves correctly as written; ``--check``
        rebuilds into a temporary directory instead, where it resolves to
        nothing -- so there, and only there, the resolved absolute path of
        the sibling cell's committed stream is substituted.

    An earlier stage of this same cell.json (``from_stage``)
        See ``compose-cell.py``'s docstring, "Re-placing an earlier stage with
        hand-declared ports". That stream is written into ``out_dir`` by
        **this** run, so its path is relative to the *output* directory and
        must NOT be absolutized against ``spec_dir``: doing so would point a
        ``--check`` rebuild at the *committed* stage stream instead of the
        one it just rebuilt, quietly turning the reproducibility check into a
        no-op for every stage after the first.

    ``from_stage`` must name an **earlier** stage (one already present in
    ``stage_responses``); naming a later stage, or a typo, raises rather than
    composing against whatever stale stream happens to be on disk.
    """
    resolved = dict(cell_ref)
    from_stage = resolved.pop("from_stage", None)
    if from_stage is None:
        gds_path = resolved["gds_path"]
        if out_dir.resolve() != spec_dir.resolve():
            gds_path = str((spec_dir / gds_path).resolve())
        return {**resolved, "gds_path": gds_path}
    if from_stage not in stage_responses:
        raise BuildError(
            f"{block_id}: cell.from_stage {from_stage!r} does not name an "
            f"earlier stage (have: {sorted(stage_responses) or 'none'})"
        )
    resolved.setdefault("cell_name", from_stage)
    return {**resolved, "gds_path": f"{from_stage}.gds"}
