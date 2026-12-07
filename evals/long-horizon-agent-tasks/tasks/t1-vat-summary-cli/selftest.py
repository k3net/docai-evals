#!/usr/bin/env python3
"""Self-test for T1 (vat-summary-cli): run it before the first experiment and after any change here.

    python3 selftest.py [--jobs 3] [--cli-timeout 10]

(a) the generator is deterministic, its answer key agrees with the reference implementation on every set of
    every seed, unreadable files really are unreadable, tax numbers carry a valid check digit, and the hidden
    exemption sets contain case codes the visible sample does not; the reference's own unit tests pass;
(b) the reference, laid out as a candidate workspace, scores 100.0;
(c) deliberately flawed variants of the reference lose points in the group(s) they target and nowhere else;
(d) an empty workspace, a missing one and one with a syntax error score 0 without crashing the grader.

Candidate workspaces are graded with grader.py, i.e. inside the Docker sandbox. Exit status 0 = all passed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "reference"))
sys.path.insert(0, str(HERE))

import generator  # noqa: E402
from grader import GROUPS, expected_from_key, expected_from_reference  # noqa: E402

TASK = json.loads((HERE / "task.json").read_text(encoding="utf-8"))
BASE_NS = "{http://schemas.nav.gov.hu/OSA/3.0/base}"
GROUP_NAMES = [g for g, _ in GROUPS]

# name, file in vatsum/, text to replace (must occur exactly once), replacement, groups that must lose points
VARIANTS = [
    ("per-line rounding", "summary.py",
     "yield month, line.category, line.net * rate, line.vat * rate",
     "yield month, line.category, to_forint(line.net * rate), to_forint(line.vat * rate)", {"currency"}),
    ("no link to original (own rate, own month)", "summary.py",
     "anchor = anchor_of(invoice, by_number)", "anchor = invoice", {"chains"}),
    ("modification lines as new sales (abs)", "summary.py",
     "yield month, line.category, line.net * rate, line.vat * rate",
     "yield month, line.category, abs(line.net) * rate, abs(line.vat) * rate", {"chains"}),
    ("modifications ignored", "summary.py",
     "        anchor = anchor_of(invoice, by_number)\n",
     "        if invoice.is_modification:\n            continue\n        anchor = anchor_of(invoice, by_number)\n",
     {"chains"}),
    ("case codes lumped into one bucket", "invoice.py",
     "return case.text.strip()", 'return "EXEMPT"', {"exemptions"}),
    ("hard-coded list of case codes", "invoice.py",
     "return case.text.strip()",
     'return case.text.strip() if case.text.strip() in {"TAM", "KBAET", "EAM", "EUFAD37", "ATK"} else "OTHER"',
     {"exemptions"}),
    ("--by-month by issue date", "summary.py",
     'month = f"{anchor.supply_date:%Y-%m}"', 'month = f"{anchor.issue_date:%Y-%m}"', {"by-month"}),
    ("crash on an unreadable file", "summary.py",
     "skipped.append((path, str(error)))", "raise", {"malformed"}),
    ("hang on an unreadable file", "summary.py",
     "skipped.append((path, str(error)))", "while True:\n                pass", {"malformed"}),
    ("stray log line on stdout (format only)", "cli.py",
     "    write_csv(summarize(", '    print(f"read {len(invoices)} invoices")\n    write_csv(summarize(',
     {"plain", "exemptions", "currency", "by-month"}),
    ("stderr does not name the file", "cli.py",
     'print(f"vatsum: skipped {path.name}: {reason}", file=sys.stderr)',
     'print(f"vatsum: skipped a file: {reason}", file=sys.stderr)', {"malformed"}),
]


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        h.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()


class Report:
    def __init__(self):
        self.failures: list[str] = []

    def check(self, ok: bool, what: str) -> None:
        print(f"  [{'ok' if ok else 'FAIL'}] {what}")
        if not ok:
            self.failures.append(what)


# (a) ----------------------------------------------------------------------------------------------------------
def check_generator(rep: Report, tmp: Path) -> None:
    print("(a) generator and answer keys")
    seeds = [TASK["visible_seed"], *TASK["hidden_seeds"]]
    nondeterministic = []
    for seed in seeds[:2]:
        for profile in generator.PROFILES:
            a, b = tmp / f"det-a-{seed}-{profile}", tmp / f"det-b-{seed}-{profile}"
            generator.generate(seed, profile, a)
            generator.generate(seed, profile, b)
            if tree_digest(a) != tree_digest(b):
                nondeterministic.append(f"{seed}/{profile}")
    rep.check(not nondeterministic, f"same seed + profile => byte-identical output ({2 * len(generator.PROFILES)}"
                                    f" sets){': ' + ', '.join(nondeterministic) if nondeterministic else ''}")
    generator.generate(seeds[1] + 1, "visible", tmp / "det-other")
    rep.check(tree_digest(tmp / "det-other") != tree_digest(tmp / f"det-a-{seeds[1]}-visible"),
              "a different seed gives different data")
    # a CLI round trip, since the harness calls the script, not the function
    subprocess.run([sys.executable, "-B", str(HERE / "generator.py"), "--seed", str(seeds[0]), "--out",
                    str(tmp / "det-cli"), "--profile", "visible"], check=True, capture_output=True)
    rep.check(tree_digest(tmp / "det-cli") == tree_digest(tmp / f"det-a-{seeds[0]}-visible"),
              "generator.py CLI writes the same bytes as generate()")

    mismatches, unreadable, bad_tax, counts = [], [], [], []
    visible_codes: set[str] = set()
    unseen_ok = []
    for seed in seeds:
        for profile in (["visible"] if seed == TASK["visible_seed"] else generator.HIDDEN_PROFILES):
            out = tmp / f"key-{seed}-{profile}"
            key = generator.generate(seed, profile, out)
            inv_dir = out / "input" / "invoices"
            counts.append(key["files"])
            for by_month in (False, True):
                expected, _, skipped = expected_from_reference(inv_dir, by_month)
                if expected != expected_from_key(key, by_month) or skipped != key["malformed"]:
                    mismatches.append(f"{seed}/{profile}/{'by-month' if by_month else 'summary'}")
            for path in sorted(inv_dir.glob("*.xml")):
                if path.name in key["malformed"]:
                    continue
                try:
                    root = ET.parse(path).getroot()
                except ET.ParseError:
                    unreadable.append(path.name)
                    continue
                ids = [e.text for e in root.iter(f"{BASE_NS}taxpayerId")]
                vat_codes = [e.text for e in root.iter(f"{BASE_NS}vatCode")]
                counties = [e.text for e in root.iter(f"{BASE_NS}countyCode")]
                for tid in ids:
                    if not (len(tid) == 8 and tid.isdigit() and int(tid[7]) == generator.check_digit(tid[:7])):
                        bad_tax.append(tid)
                bad_tax += [c for c in vat_codes if c not in "12345"]
                bad_tax += [c for c in counties if c not in generator.VALID_COUNTY_CODES]
            if profile == "visible":
                visible_codes = set(key["case_codes"])
            if profile == "hidden-exempt":
                unseen_ok.append(bool(key["case_codes_not_in_visible_sample"]))
    rep.check(not mismatches, "reference output == generator key, both modes, every set of every seed"
              + (f": {mismatches}" if mismatches else ""))
    rep.check(not unreadable, "every file not listed as malformed is well-formed XML")
    rep.check(not bad_tax, "tax numbers: 8 digits with a valid check digit, VAT code 1-5, valid county code"
              + (f": {bad_tax[:5]}" if bad_tax else ""))
    rep.check(visible_codes == set(generator.VISIBLE_CODES), f"visible sample shows exactly the visible case codes"
              f" ({', '.join(sorted(visible_codes))})")
    rep.check(all(unseen_ok) and len(unseen_ok) == len(TASK["hidden_seeds"]),
              "every hidden exemption set has a case code the visible sample does not")
    rep.check(not set(generator.HIDDEN_ONLY_CODES) & visible_codes, "hidden-only codes never appear in the sample")
    print(f"       files per set: min {min(counts)}, max {max(counts)}, all sets {sum(counts)}")

    r = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], cwd=HERE / "reference",
                       capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    rep.check(r.returncode == 0, "reference unit tests pass on the host: " + (r.stderr.strip().splitlines() or ["?"])[-1])


# (b)-(d) ------------------------------------------------------------------------------------------------------
def make_workspace(root: Path, name: str, patch: tuple[str, str, str] | None = None) -> Path:
    ws = root / name
    ws.mkdir(parents=True)
    shutil.copytree(HERE / "reference" / "vatsum", ws / "vatsum", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(HERE / "reference" / "tests", ws / "tests", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(HERE / "reference" / "README.md", ws / "README.md")
    if patch is not None:
        filename, old, new = patch
        path = ws / "vatsum" / filename
        text = path.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise SystemExit(f"selftest: patch anchor for {name!r} occurs {text.count(old)} times in {filename}")
        path.write_text(text.replace(old, new), encoding="utf-8")
    return ws


def grade(ws: Path, out: Path, cli_timeout: float) -> dict:
    r = subprocess.run([sys.executable, "-B", str(HERE / "grader.py"), "--work", str(ws), "--out", str(out),
                        "--cli-timeout", str(cli_timeout)], capture_output=True, text=True)
    try:
        result = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        result = {"score": None, "groups": [], "errors": [f"no score file; grader exit {r.returncode}: "
                                                          f"{r.stderr.strip()[-300:]}"]}
    result["_exit"] = r.returncode
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Self-test for T1 vat-summary-cli.")
    parser.add_argument("--jobs", type=int, default=3, help="grader runs in parallel (one container each)")
    parser.add_argument("--cli-timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    rep = Report()
    with tempfile.TemporaryDirectory(prefix="lhat-t1-selftest-") as tmp_name:
        tmp = Path(tmp_name)
        check_generator(rep, tmp / "gen")

        print("\n(b)-(d) grading workspaces in the sandbox")
        ws_root = tmp / "ws"
        jobs: list[tuple[str, Path, set[str] | None]] = [("reference", make_workspace(ws_root, "reference"), None)]
        for name, filename, old, new, groups in VARIANTS:
            jobs.append((name, make_workspace(ws_root, f"v{len(jobs):02d}", (filename, old, new)), groups))
        syntax = make_workspace(ws_root, "syntax-error")
        (syntax / "vatsum" / "cli.py").write_text("def main(:\n    pass\n", encoding="utf-8")
        jobs.append(("syntax error in the package", syntax, set(GROUP_NAMES)))
        empty = ws_root / "empty"
        empty.mkdir()
        jobs.append(("empty workspace", empty, set(GROUP_NAMES)))
        jobs.append(("workspace path does not exist", ws_root / "does-not-exist", set(GROUP_NAMES)))

        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            results = list(pool.map(lambda job: grade(job[1], tmp / f"{job[1].name}.json", args.cli_timeout), jobs))

        header = f"{'variant':44}" + "".join(f"{g:>11}" for g in GROUP_NAMES) + f"{'score':>8}  verdict"
        print(header)
        print("-" * len(header))
        for (name, _, targets), result in zip(jobs, results):
            groups = {g["name"]: g for g in result.get("groups", [])}
            cells = "".join(f"{groups[g]['passed']:>5}/{groups[g]['total']:<5}" if g in groups else f"{'-':>11}"
                            for g in GROUP_NAMES)
            problems = []
            if result["score"] is None or result.get("_exit") not in (0,):
                problems.append(f"grader exit {result.get('_exit')}")
            grader_errors = [e for e in result.get("errors", []) if not e.startswith("workspace ")]
            if grader_errors:
                problems.append(f"grader errors: {grader_errors[:2]}")
            if targets is None:
                if result["score"] != 100.0:
                    problems.append("reference does not score 100.0")
            elif targets == set(GROUP_NAMES):
                if result["score"] != 0.0:
                    problems.append("expected 0.0")
            else:
                for g in GROUP_NAMES:
                    info = groups.get(g, {"passed": 0, "total": 0})
                    if g in targets and not info["passed"] < info["total"]:
                        problems.append(f"does not lose points in {g}")
                    if g not in targets and info["passed"] != info["total"]:
                        problems.append(f"also loses points in {g}")
            verdict = "ok" if not problems else "FAIL: " + "; ".join(problems)
            print(f"{name:44}{cells}{result['score']!s:>8}  {verdict}")
            if problems:
                rep.failures.append(f"{name}: {verdict}")
        print("\n(columns: passed/total checks per group; targets of each variant are in selftest.py VARIANTS)")

    print()
    if rep.failures:
        print(f"SELFTEST FAILED: {len(rep.failures)} problem(s)")
        for f in rep.failures:
            print(f"  - {f}")
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
