#!/usr/bin/env python3
"""Hidden-test grader for T1 (vat-summary-cli).

    python3 grader.py --work <copy of the agent's /work> --out score.json
                      [--seeds 5101,5102] [--cli-timeout 30] [--keep-tmp]

For every hidden seed in task.json the grader
  1. generates every hidden-* set (generator.py) into a temporary directory; only the invoice directories are
     mounted, never the answer keys;
  2. computes the expected output with the reference implementation (reference/vatsum) on the host, and checks it
     against the generator's own answer key (a disagreement is reported in "errors");
  3. copies the workspace, starts one sandbox (harness/sandbox.py: no network, uid 1000) with the hidden sets
     mounted read-only at /work/input/hNN/invoices, and runs `cd /work && python3 -m vatsum <dir> [--by-month]`
     once per set, with a per-command timeout. Candidate code never runs on the host;
  4. compares the CSV on stdout (and, for unreadable files, stderr) and writes score.json.

Leniency, and nothing else: whitespace around cells and blank lines, letter case, spaces inside a category label
("27 %" = "27%"), row order, and rows whose amounts are all zero may be absent or present (the brief allows
leaving them out). Exit codes are not graded.

score.json: {"task", "score", "groups": [{"name", "weight", "passed", "total"}],
             "checks": [{"group", "id", "ok", "detail"}], "errors": [...],
             "runs": [...], "seeds": [...], "grader_version"}
Score = sum over groups of weight * passed / total, 0-100, one decimal. "errors" lists grader-side problems
(answer-key mismatch, workspace copy, infrastructure), never candidate failures. Exit status 2 means an
infrastructure problem (no Docker, no image): the score is then not a measurement.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SUITE = HERE.parents[1]
sys.path.insert(0, str(SUITE / "harness"))
sys.path.insert(0, str(HERE / "reference"))
sys.path.insert(0, str(HERE))

import generator  # noqa: E402
from sandbox import Sandbox  # noqa: E402
from vatsum import read_directory as ref_read_directory  # noqa: E402  (reference implementation, host side)
from vatsum import summarize as ref_summarize  # noqa: E402

TASK_ID = "t1-vat-summary-cli"
GRADER_VERSION = "0.1"
GROUPS = [("plain", 15), ("exemptions", 15), ("chains", 25), ("currency", 20), ("by-month", 15),
          ("malformed", 10)]
# How each hidden set is checked. rows: one check per expected row plus "no-unexpected-rows";
# table: one check for the whole output; months: one check per expected month block (plus, with extra,
# "no-unexpected-months"); malformed: the whole stdout table plus one check per unreadable file named on stderr.
# Lines on stdout that are not CSV rows of the right shape count only in the no-unexpected-* checks, so that a
# stray log line costs a few format checks rather than every table.
SET_CHECKS = {
    "hidden-plain": {"style": "rows", "header": True},
    "hidden-exempt": {"style": "rows"},
    "hidden-chain-multi": {"style": "table"},
    "hidden-chain-move": {"style": "table"},
    "hidden-chain-storno": {"style": "table"},
    "hidden-chain-orphan": {"style": "table"},
    "hidden-chain-fx-mod": {"style": "table"},
    "hidden-chain-fx-storno": {"style": "table"},
    "hidden-chain-month": {"style": "months"},
    "hidden-fx-plain": {"style": "rows"},
    "hidden-month-plain": {"style": "months", "header": True, "extra": True},
    "hidden-malformed": {"style": "malformed"},
}
DEFAULT_CLI_TIMEOUT = 30.0
DEGRADED_TIMEOUT = 5.0       # after two timeouts, so that a hanging candidate cannot take an hour
FILE_LIMIT_KB = 8192         # ulimit -f for the candidate: at most 8 MB of output files
STDOUT_CAP = 1_000_000
STDERR_CAP = 100_000
HEADERS = {False: ["category", "net_huf", "vat_huf", "gross_huf"],
           True: ["month", "category", "net_huf", "vat_huf", "gross_huf"]}
INT_RE = re.compile(r"[+-]?[0-9]+")
ZERO3 = (0, 0, 0)


class InfrastructureError(RuntimeError):
    pass


@dataclass
class HiddenSet:
    sid: str                  # neutral directory name, h01 ...
    seed: int
    profile: str
    group: str
    by_month: bool
    container_dir: str
    expected: dict            # normalised key -> (net, vat, gross)
    malformed: list[str]
    label: dict               # normalised key -> label as printed by the reference


@dataclass
class Run:
    rc: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    seconds: float = 0.0
    error: str | None = None  # grader-side: the command could not be run at all


@dataclass
class Parsed:
    header_ok: bool = False
    header_seen: str = ""
    rows: dict = field(default_factory=dict)
    dups: set = field(default_factory=set)
    bad: list = field(default_factory=list)


# -- expected output --------------------------------------------------------------------------------------------
def norm_category(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def norm_key(month: str | None, category: str):
    return (month.strip().lower(), norm_category(category)) if month is not None else norm_category(category)


def expected_from_reference(directory: Path, by_month: bool) -> tuple[dict, dict, list[str]]:
    invoices, skipped = ref_read_directory(directory)
    table, labels = {}, {}
    for row in ref_summarize(invoices, by_month=by_month):
        key = norm_key(row.month if by_month else None, row.category)
        table[key] = (row.net, row.vat, row.gross)
        labels[key] = f"{row.month} {row.category}" if by_month else row.category
    return table, labels, sorted(path.name for path, _ in skipped)


def expected_from_key(key: dict, by_month: bool) -> dict:
    if by_month:
        return {norm_key(m, c): (n, v, g) for m, c, n, v, g in key["by_month"]}
    return {norm_key(None, c): (n, v, g) for c, n, v, g in key["summary"]}


def prepare_hidden(seeds: list[int], tmp: Path, errors: list[str]) -> tuple[list[HiddenSet], Path]:
    data_root = tmp / "data"
    gen_root = tmp / "gen"
    data_root.mkdir()
    sets: list[HiddenSet] = []
    n = 0
    for seed in seeds:
        for profile in generator.HIDDEN_PROFILES:
            n += 1
            sid = f"h{n:02d}"
            spec = generator.PROFILES[profile]
            key = generator.generate(seed, profile, gen_root / sid)
            target = data_root / sid / "invoices"
            target.parent.mkdir()
            shutil.move(str(gen_root / sid / "input" / "invoices"), str(target))
            by_month = spec.mode == "by-month"
            expected, labels, skipped = expected_from_reference(target, by_month)
            if expected != expected_from_key(key, by_month) or skipped != key["malformed"]:
                errors.append(f"answer key mismatch: seed {seed} {profile}: the reference implementation and the "
                              f"generator's key disagree; the reference is used")
            sets.append(HiddenSet(sid, seed, profile, spec.group, by_month, f"/work/input/{sid}/invoices",
                                  expected, skipped, labels))
    for root, dirs, files in os.walk(data_root):
        os.chmod(root, 0o755)
        for name in files:
            os.chmod(os.path.join(root, name), 0o644)
    return sets, data_root


# -- workspace and runs -----------------------------------------------------------------------------------------
def copy_workspace(src: Path, dst: Path, errors: list[str]) -> None:
    """Copy the agent's /work without its input directory (hidden data is mounted there instead)."""
    if not src.is_dir():
        errors.append(f"workspace {src} is not a directory; graded as empty")
        dst.mkdir()
    else:
        top = os.path.abspath(src)

        def ignore(directory, names):
            return [n for n in names if n == "input"] if os.path.abspath(directory) == top else []

        try:
            shutil.copytree(src, dst, symlinks=True, ignore=ignore)
        except shutil.Error as error:
            errors.append(f"workspace copy: {len(error.args[0])} entries could not be copied")
        except OSError as error:
            errors.append(f"workspace copy failed: {error}")
            dst.mkdir(exist_ok=True)
    (dst / "input").mkdir(exist_ok=True)
    # the container runs as uid 1000; make the copy usable whatever uid the grader runs as
    for root, dirs, files in os.walk(dst):
        for name in [*dirs, *files]:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                try:
                    os.chmod(path, 0o777 if os.path.isdir(path) else 0o666)
                except OSError:
                    pass
    os.chmod(dst, 0o777)


def cli_command(container_dir: str, by_month: bool, tag: str) -> str:
    out, err = f"/tmp/.t1-{tag}.out", f"/tmp/.t1-{tag}.err"
    flag = " --by-month" if by_month else ""
    return (f"ulimit -S -f {FILE_LIMIT_KB} 2>/dev/null; cd /work || exit 99; "
            f"python3 -m vatsum {shlex.quote(container_dir)}{flag} >{out} 2>{err} </dev/null; rc=$?; "
            f"head -c {STDOUT_CAP} {out}; head -c {STDERR_CAP} {err} >&2; rm -f {out} {err}; exit $rc")


def run_set(sb: Sandbox, s: HiddenSet, timeout: float) -> Run:
    try:
        r = sb.exec(cli_command(s.container_dir, s.by_month, s.sid), timeout_s=timeout)
    except Exception as error:  # noqa: BLE001 - a grader must not die on one command
        return Run(error=f"{type(error).__name__}: {error}")
    return Run(r.rc, r.stdout, r.stderr, r.timed_out, round(r.seconds, 2))


# -- comparing --------------------------------------------------------------------------------------------------
def _is_data(record: list[str], ncols: int) -> bool:
    return len(record) == ncols and all(INT_RE.fullmatch(c.strip()) for c in record[-3:])


def parse_output(stdout: str, by_month: bool) -> Parsed:
    ncols = 5 if by_month else 4
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    try:
        records = list(csv.reader(lines))
    except csv.Error:
        records = [ln.split(",") for ln in lines]
    p = Parsed()
    if records:
        p.header_seen = ",".join(records[0])[:120]
    # The header is right if it comes before the first data row (stray lines before it count as unparseable).
    # Without it, a non-data first line is taken as a wrong header, not as an unparseable line.
    header_at = None
    for i, record in enumerate(records):
        if _is_data(record, ncols):
            break
        if [c.strip().lower() for c in record] == HEADERS[by_month]:
            header_at = i
            break
    if header_at is not None:
        p.header_ok = True
        skip = {header_at}
    else:
        skip = {0} if records and not _is_data(records[0], ncols) else set()
    for i, record in enumerate(records):
        if i in skip:
            continue
        if not _is_data(record, ncols):
            p.bad.append(",".join(record)[:120])
            continue
        cells = [c.strip() for c in record]
        key = norm_key(cells[0] if by_month else None, cells[1] if by_month else cells[0])
        if key in p.rows:
            p.dups.add(key)
        p.rows[key] = tuple(int(c) for c in cells[-3:])
    return p


def _fmt(amounts) -> str:
    return ",".join(str(a) for a in amounts)


def _label(s: HiddenSet, key) -> str:
    if key in s.label:
        return s.label[key]
    return " ".join(key) if isinstance(key, tuple) else key


def row_problem(s: HiddenSet, p: Parsed, key) -> str | None:
    exp = s.expected.get(key, ZERO3)
    if key in p.dups:
        return f"{_label(s, key)} listed more than once"
    got = p.rows.get(key)
    if got is None:
        return None if exp == ZERO3 else f"{_label(s, key)} missing (expected {_fmt(exp)})"
    if got != exp:
        return f"{_label(s, key)} expected {_fmt(exp)}, got {_fmt(got)}"
    return None


def run_problem(run: Run, timeout: float) -> str | None:
    if run.error:
        return f"not run: {run.error}"
    if run.timed_out:
        return f"timed out after {timeout:g} s"
    return None


def _summary(run: Run) -> str:
    tail = " ".join(run.stderr.strip().split())[-240:]
    return f"exit {run.rc}, no CSV rows on stdout" + (f"; stderr: ...{tail}" if tail else "")


def checks_for(s: HiddenSet, run: Run, timeout: float) -> list[dict]:
    cfg = SET_CHECKS[s.profile]
    short = s.profile.removeprefix("hidden-")
    prefix = f"s{s.seed}/{short}"
    out: list[dict] = []

    def add(cid: str, ok: bool, detail: str) -> None:
        out.append({"group": s.group, "id": f"{prefix}/{cid}", "ok": bool(ok), "detail": detail or "ok"})

    failure = run_problem(run, timeout)
    p = parse_output(run.stdout, s.by_month) if failure is None else Parsed()
    if failure is None and not p.rows:
        failure = _summary(run)

    def verdict(problems: list[str]) -> tuple[bool, str]:
        if failure is not None:
            return False, failure
        return (not problems), "; ".join(problems[:4]) + (f"; ... {len(problems) - 4} more" if len(problems) > 4 else "")

    def extras(keys_filter=lambda k: True) -> list[str]:
        found = [f"unexpected row {_label(s, k)}={_fmt(v)}" for k, v in p.rows.items()
                 if k not in s.expected and v != ZERO3 and keys_filter(k)]
        found += [f"{_label(s, k)} listed more than once" for k in p.dups if k not in s.expected and keys_filter(k)]
        return found

    if cfg.get("header"):
        if failure is None:
            add("header", p.header_ok, "" if p.header_ok else
                f"expected {','.join(HEADERS[s.by_month])}, got {p.header_seen or '(nothing)'}")
        else:
            add("header", False, failure)

    style = cfg["style"]
    if style == "rows":
        for key in s.expected:
            problem = row_problem(s, p, key)
            add(f"row:{_label(s, key)}", *verdict([problem] if problem else []))
        add("no-unexpected-rows", *verdict(extras() + [f"unparseable line: {b}" for b in p.bad]))
    elif style in ("table", "malformed"):
        keys = list(s.expected) + [k for k in p.rows if k not in s.expected]
        problems = [x for x in (row_problem(s, p, k) for k in keys) if x]
        add("table" if style == "table" else "stdout-table", *verdict(problems))
        if style == "malformed":
            for name in s.malformed:
                if run_problem(run, timeout):
                    add(f"stderr-names:{name}", False, run_problem(run, timeout))
                else:
                    named = name.lower() in run.stderr.lower()
                    add(f"stderr-names:{name}", named, "" if named else f"{name} not mentioned on stderr")
    elif style == "months":
        months = sorted({k[0] for k in s.expected})
        for month in months:
            keys = [k for k in s.expected if k[0] == month] + [k for k in p.rows if k[0] == month and k not in s.expected]
            problems = [x for x in (row_problem(s, p, k) for k in keys) if x]
            add(f"month:{month}", *verdict(problems))
        if cfg.get("extra"):
            add("no-unexpected-months", *verdict(extras(lambda k: k[0] not in months)
                                                 + [f"unparseable line: {b}" for b in p.bad]))
    else:
        raise ValueError(style)
    return out


def score_of(checks: list[dict]) -> tuple[float, list[dict]]:
    groups = []
    total_score = 0.0
    for name, weight in GROUPS:
        mine = [c for c in checks if c["group"] == name]
        passed = sum(1 for c in mine if c["ok"])
        groups.append({"name": name, "weight": weight, "passed": passed, "total": len(mine)})
        if mine:
            total_score += weight * passed / len(mine)
    return round(total_score, 1), groups


# -- main -------------------------------------------------------------------------------------------------------
def grade(work: Path, seeds: list[int] | None = None, cli_timeout: float = DEFAULT_CLI_TIMEOUT,
          keep_tmp: bool = False) -> tuple[dict, bool]:
    errors: list[str] = []
    runs: list[dict] = []
    checks: list[dict] = []
    infra_failed = False
    task = json.loads((HERE / "task.json").read_text(encoding="utf-8"))
    seeds = seeds or list(task["hidden_seeds"])
    tmp = Path(tempfile.mkdtemp(prefix="lhat-t1-grade-"))
    try:
        sets, data_root = prepare_hidden(seeds, tmp, errors)
        work_copy = tmp / "work"
        copy_workspace(Path(work), work_copy, errors)
        results: dict[str, Run] = {}
        try:
            with Sandbox(work_copy, mounts={data_root: "/work/input"}) as sb:
                timeouts = 0
                for s in sets:
                    timeout = cli_timeout if timeouts < 2 else min(DEGRADED_TIMEOUT, cli_timeout)
                    run = run_set(sb, s, timeout)
                    timeouts += run.timed_out
                    results[s.sid] = run
                    runs.append({"set": s.sid, "seed": s.seed, "profile": s.profile, "mode": "by-month" if
                                 s.by_month else "summary", "rc": run.rc, "timed_out": run.timed_out,
                                 "timeout_s": timeout, "seconds": run.seconds,
                                 "stderr_head": run.stderr[:300], "error": run.error})
                    checks.extend(checks_for(s, run, timeout))
        except Exception as error:  # noqa: BLE001 - docker missing, image missing, ...
            infra_failed = True
            errors.append(f"infrastructure: {type(error).__name__}: {getattr(error, 'stderr', '') or error}")
            for s in sets:
                if s.sid not in results:
                    checks.extend(checks_for(s, Run(error="sandbox unavailable"), cli_timeout))
    except Exception as error:  # noqa: BLE001 - never crash; report
        infra_failed = True
        errors.append(f"grader error: {type(error).__name__}: {error}")
        errors.append(traceback.format_exc(limit=5))
    finally:
        if keep_tmp:
            errors.append(f"temporary files kept in {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    score, groups = score_of(checks)
    return {"task": TASK_ID, "score": score, "groups": groups, "checks": checks, "errors": errors, "runs": runs,
            "seeds": seeds, "grader_version": GRADER_VERSION}, infra_failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Hidden-test grader for T1 vat-summary-cli.")
    parser.add_argument("--work", required=True, help="a copy of the agent's /work")
    parser.add_argument("--out", required=True, help="where to write score.json")
    parser.add_argument("--seeds", help="comma-separated hidden seeds (default: task.json hidden_seeds)")
    parser.add_argument("--cli-timeout", type=float, default=DEFAULT_CLI_TIMEOUT,
                        help=f"seconds per vatsum run (default {DEFAULT_CLI_TIMEOUT:g})")
    parser.add_argument("--keep-tmp", action="store_true", help="keep the generated hidden data and workspace copy")
    args = parser.parse_args(argv)
    try:
        seeds = [int(x) for x in args.seeds.split(",")] if args.seeds else None
        result, infra_failed = grade(Path(args.work), seeds, args.cli_timeout, args.keep_tmp)
    except Exception as error:  # noqa: BLE001 - last line of defence: still write a score file
        result = {"task": TASK_ID, "score": 0.0, "groups": [{"name": n, "weight": w, "passed": 0, "total": 0}
                                                             for n, w in GROUPS],
                  "checks": [], "errors": [f"grader error: {type(error).__name__}: {error}"], "runs": [],
                  "seeds": [], "grader_version": GRADER_VERSION}
        infra_failed = True
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    passed = sum(g["passed"] for g in result["groups"])
    total = sum(g["total"] for g in result["groups"])
    print(f"{TASK_ID}: score {result['score']} ({passed}/{total} checks)"
          + (f", {len(result['errors'])} error(s)" if result["errors"] else ""))
    return 2 if infra_failed else 0


if __name__ == "__main__":
    sys.exit(main())
