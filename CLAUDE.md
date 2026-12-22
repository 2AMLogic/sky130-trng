# sky130-trng — agent instructions

Open-source canary block: a true random number generator on SkyWater sky130,
a 130 nm CMOS open PDK, designed and verified by AI agents. Apache-2.0.

- **PDK**: SkyWater sky130 (open PDK, google/skywater-pdk, distributed via
  open_pdks). Open-source flow: xschem + ngspice for design/sim,
  klayout-tools (`klt`) for layout work. sky130 is fully supported by the
  toolchain — nothing here is blocked on the resolver.
- **The PDK is the variable, not the design.** This block is a port of the
  fleet's proven [`gf180-trng`](https://github.com/2AMLogic/gf180-trng) *on
  purpose*. Start from that repo's spec, decision records, and
  entropy-source architecture rather than from a blank page. Anything that
  breaks should be assumed to be the PDK, the deck, or the tools before it
  is assumed to be the circuit.
- **Re-derive, don't copy, the numbers.** sky130's device leakage and noise
  corners differ from gf180mcu's, so the entropy source's bias points and
  the health-monitor thresholds (which are derived from the min-entropy
  assumption) are expected to need re-derivation for this process, not
  transplanting. That re-derivation is exactly the friction this canary
  exists to surface — record it, don't shortcut it.
- **Friction protocol (the canary's job)**: every time klayout-tools is
  awkward, missing a capability, or wrong for what you need, file an issue
  at `2AMLogic/klayout-tools` describing the need generically — describe
  the tool gap, not the design. A tool issue that only makes sense to
  someone who has read this repo's spec is a bad tool issue.
- **Verification is the product**: no claim without a testbench. PVT corners
  on every recorded result; `sim/` results are append-only evidence. For a
  TRNG that includes entropy evidence: statistical test suites (e.g. NIST
  SP 800-22-style batteries) run on simulated bitstreams, with the standing
  caveat that simulation-derived entropy claims are provisional until
  measured on silicon.
- **Signoff evidence is minted at milestones, not after every change**
  (fleet rule: 2AMLogic/2am `FLEET.md` §"Signoff evidence cadence",
  [2am#9146](https://github.com/2AMLogic/2am/issues/9146)). Keep a record
  and its producer across documentation, a behaviour-preserving refactor,
  or a klt patch that leaves the verdict unchanged. Mint fresh evidence for
  a release or tape-out gate (dispatch `ci.yml` on the candidate; see
  `signoff/README.md` §"Milestone signoff record") or when a cited design
  input a claim rests on changes, and surface a failed check immediately.
  Freshness findings between milestones go to this repo's **one** open
  freshness tracker issue — search for it and add the citation; never file
  an issue per record or per pass, and Hermit and Auditor reuse it. Grader
  re-pins are batched: at most one per repo per klt minor release.
- Spec changes go through `spec/` with a decision record; agents do not
  relax the ratified spec to make results pass.

<!-- BEGIN LOOM ORCHESTRATION -->
This repository uses [Loom](https://github.com/rjwalters/loom) for AI-powered development orchestration — see the Loom repository for the full guide (roles, labels, worktrees, configuration). When installed, Loom also writes a locally-substituted copy of that guide to `.loom/CLAUDE.md`.
<!-- END LOOM ORCHESTRATION -->

<!-- BEGIN REPO-SKILLS -->
This repository has [Repo Skills](https://github.com/2AMLogic/repo) v0.29.20 installed —
general repository hygiene and environment commands invoked as `/repo:<command>`. Run
`/repo:help` for the command list, or see `.claude/skills/repo/SKILL.md` for the full
guide. Hygiene commands apply safe, reversible fixes by default and report each
change; run with `--ask` to review first, and `--prune` to allow irreversible
removals. Managed by `install.sh` — edit outside the markers only.
<!-- END REPO-SKILLS -->

## Direction

Where this project is going, and what is next, is in [`docs/ROADMAP.md`](docs/ROADMAP.md).
Read it before proposing or planning work. `WORK_PLAN.md` is a generated
snapshot of the tracker, not direction.
