#!/usr/bin/env python3
"""Submit, read and collect the issue #921 Ts = 20 us fleet jobs.

    python3 sim/sampler-core-sizing-study/submit-ts20u.py submit [--variants gate,base,gatex]
    python3 sim/sampler-core-sizing-study/submit-ts20u.py status
    python3 sim/sampler-core-sizing-study/submit-ts20u.py collect

`submit` uploads each request with `klt sim --backend batch --submit-only
--wait-for-capacity 600` (never a hand-launched local grid), records the job
id in the request directory (`submit.json`, one line per attempt appended to
`submit-attempts.log`) and skips a directory that already holds a job id.
Set `KLT_CMD` to the pinned submission client (see `KLT` below): the fleet
runner is klt 0.9.0 and refuses any client whose major.minor differs.
`status` reads every recorded job with `--job-status`. `collect` attaches to
each finished job into a scratch directory and copies ONLY `report.json` into
the request directory (only a completed `pass`/`fail` report of the job in
`submit.json`; an infrastructure error is kept as `error-<job>-<n>.json` and
exits non-zero) -- the raw artifacts (a 40 us transient of every saved
vector) are not evidence and are not committed.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
from loadmod import load_module  # noqa: E402

gen = load_module("make_ts20u_requests", HERE / "make-ts20u-requests.py")

DEFAULT_CORNERS = HERE / "corners"
CAPACITY_WAIT_S = 600
#: The klt invocation every call uses. The fleet runner gate requires the
#: client's klt major.minor to equal the runner's; the fleet runner is 0.9.0
#: (job klt-sim-80e5cadb23cd, exit 87 from this host's 0.10 client), so the
#: pinned submission client is the 0.9 line in a throwaway environment:
#:   KLT_CMD="uvx --from klayout-tools==0.9.2 klt" UV_CACHE_DIR=/tmp/<dir> \
#:       python3 submit-ts20u.py submit
KLT = shlex.split(os.environ.get("KLT_CMD", "klt"))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(cmd: list[str]) -> tuple[int, dict | None, str]:
    p = subprocess.run(cmd, capture_output=True, text=True)
    err_tail = p.stderr.strip().splitlines()[-1] if p.stderr.strip() else ""
    try:
        return p.returncode, json.loads(p.stdout), err_tail
    except ValueError:
        return p.returncode, None, (err_tail + " " + p.stdout[-300:]).strip()


def _dirs(corners: Path, variants: list[str]) -> list[Path]:
    out: list[Path] = []
    for v in variants:
        for tag in ("m40C", "125C"):
            out.append(corners / f"{v}-ts20u-{tag}-1.98V")
    return out


def cmd_submit(args: argparse.Namespace, dirs: list[Path]) -> int:
    rc_all = 0
    for d in dirs:
        if (d / "submit.json").is_file():
            job = json.loads((d / "submit.json").read_text()).get("job_id")
            print(f"skip   {d.name}: already submitted ({job})")
            continue
        log = d / "submit-attempts.log"
        n = len(log.read_text().splitlines()) + 1 if log.is_file() else 1
        rc, env, tail = _run([
            *KLT, "sim", str(d / "request.json"), "--backend", "batch",
            "--submit-only", "--wait-for-capacity", str(CAPACITY_WAIT_S),
            "--format", "json"])
        if rc == 0 and env and env.get("job_id"):
            (d / "submit.json").write_text(json.dumps(env, indent=2) + "\n")
            with log.open("a") as f:
                f.write(f"attempt {n} rc=0 {_now()} job {env['job_id']} "
                        f"(submit-only, --wait-for-capacity {CAPACITY_WAIT_S})\n")
            print(f"submitted {d.name}: job {env['job_id']}", flush=True)
        else:
            code = (env or {}).get("error", {}).get("code", "?") if env else "?"
            with log.open("a") as f:
                f.write(f"attempt {n} rc={rc} {_now()} refused {code}"
                        f" (submit-only, --wait-for-capacity {CAPACITY_WAIT_S}): {tail[:200]}\n")
            print(f"REFUSED  {d.name}: rc={rc} {code}: {tail[:300]}", flush=True)
            rc_all = 1
    return rc_all


def cmd_status(_args: argparse.Namespace, dirs: list[Path]) -> int:
    pending = 0
    for d in dirs:
        sub = d / "submit.json"
        if not sub.is_file():
            print(f"{d.name:<28} not submitted")
            pending += 1
            continue
        job = json.loads(sub.read_text())["job_id"]
        # the request file is passed because clients before #5810 (the 0.9
        # line) require it to resolve the bucket/region/profile
        rc, env, tail = _run([*KLT, "sim", str(d / "request.json"),
                              "--job-status", job, "--format", "json"])
        state = (env or {}).get("state") or (env or {}).get("status") or tail[:120]
        extra = ""
        if isinstance(env, dict):
            for k in ("exit_code", "elapsed_seconds"):
                if env.get(k) is not None:
                    extra += f" {k}={env[k]}"
        done = isinstance(env, dict) and str(state) in ("done", "failed", "error", "cancelled", "terminated")
        print(f"{d.name:<28} {job} {state}{extra}", flush=True)
        if not done:
            pending += 1
    return 0 if pending == 0 else 2


#: a simulation that RAN. klt exit 3 (a limit missed) reports `fail` and is
#: usable evidence; `error`/`inconclusive` mean the job produced none.
COMPLETED = ("pass", "fail")


def _report_job(report: object) -> str | None:
    env = report.get("environment") if isinstance(report, dict) else None
    remote = env.get("remote") if isinstance(env, dict) else None
    return remote.get("job_id") if isinstance(remote, dict) else None


def _read_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _archive(d: Path, src: Path, stem: str) -> Path:
    """Move `src` to a name that cannot overwrite earlier evidence."""
    dst = d / f"{stem}.json"
    n = 1
    while dst.exists():
        n += 1
        dst = d / f"{stem}-{n}.json"
    shutil.move(str(src), dst)
    return dst


def collect_one(d: Path) -> int:
    sub = d / "submit.json"
    if not sub.is_file():
        print(f"ERR    {d.name}: not submitted")
        return 1
    job = json.loads(sub.read_text())["job_id"]
    saved = _read_json(d / "report.json")
    if isinstance(saved, dict) and saved.get("status") in COMPLETED and _report_job(saved) == job:
        print(f"skip   {d.name}: report.json is job {job}'s completed report")
        return 0
    with tempfile.TemporaryDirectory(prefix="issue-921-collect-") as tmp:
        rc, env, tail = _run([
            *KLT, "sim", str(d / "request.json"), "--backend", "batch",
            "--attach", job, "-o", tmp, "--format", "json"])
        report = Path(tmp) / "report.json"
        if env is None or "status" not in env:
            print(f"ERR    {d.name}: rc={rc} {tail[:300]} :: "
                  f"{json.dumps(env)[:300] if env else ''}", flush=True)
            return 1
        # klt's own <outdir>/report.json copy when it wrote one, else the
        # stdout envelope: the same report either way.
        got = _read_json(report) if report.is_file() else env
        if not isinstance(got, dict):
            got = env
        got_job = _report_job(got)
        if got.get("status") not in COMPLETED or (got_job is not None and got_job != job):
            # an infrastructure error (or another job's report): keep it as its own
            # file, never as this directory's report.json, and tell the caller
            n = 1
            while (d / f"error-{job}-{n}.json").exists():
                n += 1
            (d / f"error-{job}-{n}.json").write_text(json.dumps(got, indent=2) + "\n")
            print(f"ERR    {d.name}: job {job} produced no completed report "
                  f"(status={got.get('status')}, report job={got_job}); "
                  f"kept as error-{job}-{n}.json", flush=True)
            return 1
        if (d / "report.json").is_file():
            # a report from an earlier job or an infrastructure error: archive, never overwrite
            old = _read_json(d / "report.json")
            oj = _report_job(old) or "unknown"
            kept = _archive(d, d / "report.json", f"report-superseded-{oj}")
            print(f"note   {d.name}: archived the previous report.json as {kept.name}")
        (d / "report.json").write_text(json.dumps(got, indent=2) + "\n")
    print(f"collected {d.name}: job {job} status={got.get('status')} passed={got.get('passed')} "
          f"failed={got.get('failed')} errored={got.get('errored')}", flush=True)
    return 0


def cmd_collect(args: argparse.Namespace, dirs: list[Path]) -> int:
    rc_all = 0
    for d in dirs:
        rc_all = collect_one(d) or rc_all
    return rc_all


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("submit", "status", "collect"))
    ap.add_argument("--corners", type=Path, default=DEFAULT_CORNERS)
    ap.add_argument("--variants", default="gate,base,gatex")
    ap.add_argument("--only", default=None,
                    help="restrict to request directories whose name contains this "
                         "substring (e.g. gate-ts20u-m40C)")
    args = ap.parse_args(argv)
    variants = [v for v in args.variants.split(",") if v]
    bad = [v for v in variants if v not in gen.VARIANTS]
    if bad:
        ap.error(f"unknown variant(s): {bad}")
    dirs = _dirs(args.corners, variants)
    if args.only:
        dirs = [d for d in dirs if args.only in d.name]
        if not dirs:
            ap.error(f"--only {args.only!r} matches no request directory")
    return {"submit": cmd_submit, "status": cmd_status, "collect": cmd_collect}[args.command](args, dirs)


if __name__ == "__main__":
    raise SystemExit(main())
