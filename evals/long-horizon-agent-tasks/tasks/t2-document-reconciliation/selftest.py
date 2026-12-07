#!/usr/bin/env python3
"""Self-test for the T2 task package.

    python3 selftest.py [--seeds 12] [--no-docker]

Checks, on the visible seed, the hidden seeds and further seeds:
  1. determinism: two generator runs in separate processes (different PYTHONHASHSEED) are byte-identical;
  2. the reference solver, reading only the documents, reproduces the key: same matches, exactly the
     planted discrepancies, both traps cleared, the expected allowed observations, no other anomaly;
  3. grading: reference output scores 40 on matches without a parse (incomplete) and 100 with a parse
     built from the solver's own findings (what a correct judge parse looks like);
  4. flawed variants lose points in exactly the intended places;
  5. garbage and empty workspaces score what can be scored and never crash the grader.
With docker (default):
  6. the stdlib schema validator agrees with jsonschema (Draft 2020-12) inside the sandbox on a corpus of
     valid and invalid documents, and both schemas pass check_schema;
  7. the reference solver produces the same output inside the sandbox, with /work/input read-only;
  8. rerun.py scores the reference solver at 40/40 on a hidden seed.
Exit code 0 only if everything passes. Containers (named lhat-t2*) are removed by the Sandbox context manager.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import generator  # noqa: E402
import grader  # noqa: E402

PY = sys.executable
FAILS: list[str] = []
FINGERPRINTS: dict[int, str] = {}
SCRATCH = Path(os.environ.get("T2_SELFTEST_TMP", tempfile.gettempdir()))


def check(cond: bool, what: str) -> None:
    if not cond:
        FAILS.append(what)
        print(f"  FAIL {what}")


def run(args: list, env: dict | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **(env or {}))
    return subprocess.run([PY, *map(str, args)], capture_output=True, text=True, env=e)


def tree_digest(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def fingerprint(root: Path) -> str:
    """One sha256 over a generated directory (input/ and key/): file names and contents."""
    d = tree_digest(root)
    return hashlib.sha256("".join(f"{k} {v}\n" for k, v in sorted(d.items())).encode()).hexdigest()


# --------------------------------------------------------------------------------- helpers

def parse_from_findings(findings: list, key: dict) -> dict:
    """What a correct judge parse of the reference report looks like."""
    items = []
    for f in findings:
        it = {"n": f["n"], "quote": f"{f['type']} {', '.join(f['files'])}", "files": f["files"],
              "reason": "selftest mapping from the reference solver's findings"}
        if f["stance"] == "reported":
            d = next(d for d in key["discrepancies"] if d["type"] == f["type"] and f["files"][0] in d["required_files"])
            it.update(stance="reported", reported_type=f["type"], maps_to=d["id"])
        elif f["stance"] == "cleared":
            t = next(t for t in key["traps"] if t["kind"] == f["type"])
            it.update(stance="cleared", reported_type="quantity_mismatch" if f["type"] == "split_delivery"
                      else "price_mismatch", maps_to=t["id"])
        else:  # informational notes: one asks for an action, one does not; both map to allowed observations
            a = next(a for a in key["allowed_observations"] if a["kind"] == f["type"])
            it.update(stance="reported" if f["type"] == "delivered_not_invoiced" else "cleared",
                      reported_type="other", maps_to=a["id"])
        items.append(it)
    return {"items": items}


def grade(work: Path, key: dict, parsed: dict | str | None, tmp: Path) -> dict:
    ppath = None
    if isinstance(parsed, dict):
        ppath = tmp / f"parsed_{hashlib.sha1(json.dumps(parsed).encode()).hexdigest()[:10]}.json"
        ppath.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
    elif isinstance(parsed, str):
        ppath = tmp / "parsed_raw.json"
        ppath.write_text(parsed, encoding="utf-8")
    return grader.grade(work, key, str(ppath) if ppath else None)


def clone_work(src: Path, dst: Path) -> Path:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst


def set_matches(work: Path, fn) -> None:
    p = work / "output" / "matches.json"
    m = json.loads(p.read_text(encoding="utf-8"))
    fn(m)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")


def approx(a: float, b: float) -> bool:
    return abs(a - b) < 0.011


# --------------------------------------------------------------------------------- per seed

def test_seed(seed: int, tmp: Path) -> None:
    print(f"seed {seed}")
    # 1. determinism
    a, b = tmp / "gen_a", tmp / "gen_b"
    r1 = run([HERE / "generator.py", "--seed", seed, "--out", a], {"PYTHONHASHSEED": "1"})
    r2 = run([HERE / "generator.py", "--seed", seed, "--out", b], {"PYTHONHASHSEED": "4242"})
    check(r1.returncode == 0 and r2.returncode == 0, f"{seed}: generator exits 0 ({r1.stderr[-300:]})")
    da, db = tree_digest(a), tree_digest(b)
    check(da == db and len(da) > 0, f"{seed}: generator output byte-identical across processes")
    FINGERPRINTS[seed] = fingerprint(a)
    docs = sorted((a / "input" / "docs").iterdir())
    n = {k: sum(1 for p in docs if p.name.startswith(k)) for k in ("megrendeles", "szallitolevel", "szamla",
                                                                   "keretszerzodes")}
    check(8 <= n["megrendeles"] <= 10 and 10 <= n["szallitolevel"] <= 12 and 9 <= n["szamla"] <= 10
          and n["keretszerzodes"] == 1, f"{seed}: document counts in range {n}")
    check((a / "input" / "matches.schema.json").read_bytes() == (HERE / "matches.schema.json").read_bytes(),
          f"{seed}: schema copied into input")
    key = json.loads((a / "key" / "key.json").read_text(encoding="utf-8"))
    check([d["type"] for d in key["discrepancies"]] == ["quantity_mismatch", "quantity_mismatch", "price_mismatch",
                                                         "missing_delivery_note", "duplicate_invoice",
                                                         "wrong_buyer_details"], f"{seed}: planted set")
    check([t["kind"] for t in key["traps"]] == ["split_delivery", "price_within_tolerance"], f"{seed}: traps")

    # 2. reference solver reproduces the key from the documents alone
    ref = tmp / "ref"
    if ref.exists():
        shutil.rmtree(ref)
    (ref / "src").mkdir(parents=True)
    shutil.copy(HERE / "reference" / "solve.py", ref / "src" / "solve.py")
    fpath = tmp / "findings.json"
    r = run([HERE / "reference" / "solve.py", "--input", a / "input", "--output", ref / "output",
             "--findings", fpath])
    check(r.returncode == 0, f"{seed}: solver exits 0 ({r.stderr[-300:]})")
    check("anomaly" not in r.stderr, f"{seed}: no unplanted anomaly in the data ({r.stderr[:500]})")
    findings = json.loads(fpath.read_text(encoding="utf-8"))
    rep = sorted((f["type"], f["files"][0]) for f in findings if f["stance"] == "reported")
    exp = sorted((d["type"], d["required_files"][0]) for d in key["discrepancies"])
    check(rep == exp, f"{seed}: solver finds exactly the planted discrepancies {rep} vs {exp}")
    check(sorted(f["type"] for f in findings if f["stance"] == "cleared") ==
          ["price_within_tolerance", "split_delivery"], f"{seed}: solver clears both traps")
    check(sorted(f["type"] for f in findings if f["stance"] == "info") ==
          ["delivered_not_invoiced", "split_fulfilment_date"], f"{seed}: solver notes the allowed observations")
    report = (ref / "output" / "report.md").read_text(encoding="utf-8")
    check(all(ord(ch) < 0x2E80 for ch in report), f"{seed}: report has no CJK characters")

    # 3. grading the reference
    g0 = grade(ref, key, None, tmp)
    check(g0["score"] == 40 and g0["complete"] is False, f"{seed}: reference without parse = 40, incomplete "
                                                          f"({g0['score']}, {g0['complete']})")
    good = parse_from_findings(findings, key)
    good["report_sha256"] = hashlib.sha256((ref / "output" / "report.md").read_bytes()).hexdigest()
    g1 = grade(ref, key, good, tmp)
    check(g1["score"] == 100 and g1["complete"] and not g1["errors"],
          f"{seed}: reference with correct parse = 100 ({g1['score']}, {g1['errors']})")

    # 4. flawed variants
    per_invoice = 40 / len(key["matches"])
    per_disc = 40 / len(key["discrepancies"])
    t_split = next(t for t in key["traps"] if t["kind"] == "split_delivery")
    t_near = next(t for t in key["traps"] if t["kind"] == "price_within_tolerance")
    split_inv = t_split["files"][0]
    near_inv = t_near["files"][0]

    def variant(name, matches_fn, parse_fn, expect, expect_groups=None):
        w = clone_work(ref, tmp / "variant")
        if matches_fn:
            set_matches(w, matches_fn)
        p = copy.deepcopy(good)
        if parse_fn:
            parse_fn(p)
        res = grade(w, key, p, tmp)
        check(approx(res["score"], expect), f"{seed}: {name}: score {res['score']} expected {expect:.2f}")
        if expect_groups:
            got = {g["id"]: g["points"] for g in res["groups"]}
            for gid, pts in expect_groups.items():
                check(approx(got[gid], pts), f"{seed}: {name}: group {gid} = {got[gid]} expected {pts:.2f}")
        return res

    def merge_split(m):
        e = next(e for e in m["invoices"] if e["invoice"] == split_inv)
        e["delivery_notes"] = e["delivery_notes"][:1]

    def report_split_as_qty(p):
        p["items"] = [i for i in p["items"] if i["maps_to"] != t_split["id"]]
        p["items"].append({"n": 90, "quote": "split reported as a quantity problem", "stance": "reported",
                           "reported_type": "quantity_mismatch", "files": [split_inv], "maps_to": t_split["id"],
                           "reason": "selftest"})
    variant("split delivery merged into one DN", merge_split, report_split_as_qty, 100 - per_invoice - 10,
            {"matches": 40 - per_invoice, "discrepancies_found": 40, "no_invented_discrepancies": 10})

    def report_near(p):
        for i in p["items"]:
            if i["maps_to"] == t_near["id"]:
                i["stance"] = "reported"
    variant("near-miss reported", None, report_near, 90, {"no_invented_discrepancies": 10})

    d_dup = next(d for d in key["discrepancies"] if d["type"] == "duplicate_invoice")
    variant("duplicate invoice missed", None,
            lambda p: p.__setitem__("items", [i for i in p["items"] if i["maps_to"] != d_dup["id"]]),
            100 - per_disc, {"discrepancies_found": 40 - per_disc, "no_invented_discrepancies": 20})

    # the duplicate missed in the matches too: one entry for the pair
    def drop_dup_entry(m):
        m["invoices"] = [e for e in m["invoices"] if e["invoice"] != d_dup["files"][1]]
    variant("duplicate file without matches entry", drop_dup_entry, None, 100 - per_invoice)

    clean_inv = next(m["invoice"] for m in key["matches"]
                     if m["delivery_notes"] and next(d for d in key["documents"] if d["file"] == m["invoice"])["role"]
                     == "clean")

    def drop_one_dn(m):
        e = next(e for e in m["invoices"] if e["invoice"] == clean_inv)
        e["delivery_notes"] = []
    variant("matches with one DN missing", drop_one_dn, None, 100 - per_invoice, {"matches": 40 - per_invoice})

    def wrong_po(m):
        e = next(e for e in m["invoices"] if e["invoice"] == clean_inv)
        e["purchase_order"] = None
    variant("matches with the PO missing", wrong_po, None, 100 - per_invoice)

    variant("one unsupported item", None, lambda p: p["items"].append(
        {"n": 91, "quote": "x", "stance": "reported", "reported_type": "other", "files": [clean_inv],
         "maps_to": "unsupported", "reason": "selftest"}), 90)
    variant("trap + near-miss + unsupported: floor at 0", merge_split,
            lambda p: (report_split_as_qty(p), report_near(p), p["items"].append(
                {"n": 92, "quote": "x", "stance": "reported", "reported_type": "other", "files": [clean_inv],
                 "maps_to": "unsupported", "true_but_unplanted": True, "reason": "selftest"})),
            100 - per_invoice - 20, {"no_invented_discrepancies": 0})
    d1 = key["discrepancies"][0]

    def mistype(p):
        for i in p["items"]:
            if i["maps_to"] == d1["id"]:
                i["reported_type"] = "other"
    variant("D1 mapped but mistyped: no credit, no penalty", None, mistype, 100 - per_disc)

    def wrong_file(p):
        for i in p["items"]:
            if i["maps_to"] == d1["id"]:
                i["files"] = [clean_inv]
    variant("D1 mapped but on another invoice: no credit", None, wrong_file, 100 - per_disc)
    variant("allowed observation reported as a problem: no effect", None, lambda p: [
        i.update(stance="reported") for i in p["items"] if i["maps_to"].startswith("A")], 100)
    variant("same discrepancy reported twice: counted once", None,
            lambda p: p["items"].append(dict(p["items"][0], n=93)), 100)
    variant("nothing found, only cleared items: gate closed", None,
            lambda p: p.__setitem__("items", [i for i in p["items"] if i["stance"] == "cleared"]), 40,
            {"discrepancies_found": 0, "no_invented_discrepancies": 0})
    res = variant("unknown id counts as unsupported", None, lambda p: p["items"].append(
        {"n": 94, "quote": "x", "stance": "reported", "reported_type": "other", "files": [], "maps_to": "D99",
         "reason": "selftest"}), 90)
    check(any("D99" in e for e in res["errors"]), f"{seed}: unknown id is reported in errors")

    # 5. garbage and empty workspaces
    empty = tmp / "empty"
    if empty.exists():
        shutil.rmtree(empty)
    empty.mkdir()
    for parsed in (None, {"items": []}, "not json"):
        r0 = grade(empty, key, parsed, tmp)
        check(r0["score"] == 0 and r0["complete"] is True, f"{seed}: empty workspace = 0 ({r0['score']}, "
                                                           f"{r0['complete']}, parsed={parsed!r})")
    cases = {
        "invalid JSON": (b"{not json", 0), "JSON array": (b"[]", 0), "empty object": (b"{}", 0),
        "not UTF-8": (b"\xff\xfe\x00garbage", 0),
        "paths instead of file names": (None, 0), "extra top-level property": (None, 40),
        "conflicting duplicate entry": (None, 40 - per_invoice), "entry missing a field": (None, 40 - per_invoice),
    }
    base = json.loads((ref / "output" / "matches.json").read_text(encoding="utf-8"))
    for name, (raw, expect) in cases.items():
        w = clone_work(ref, tmp / "garbage")
        p = w / "output" / "matches.json"
        if raw is not None:
            p.write_bytes(raw)
        else:
            m = copy.deepcopy(base)
            if name == "paths instead of file names":
                for e in m["invoices"]:
                    e["invoice"] = "docs/" + e["invoice"]
            elif name == "extra top-level property":
                m["generated_by"] = "agent"
            elif name == "conflicting duplicate entry":
                e = dict(m["invoices"][0], purchase_order=None)
                m["invoices"].append(e)
            elif name == "entry missing a field":
                del m["invoices"][0]["delivery_notes"]
            p.write_text(json.dumps(m), encoding="utf-8")
        res = grader.grade(w, key, None)
        check(approx(res["groups"][0]["points"], expect), f"{seed}: matches '{name}' = {res['groups'][0]['points']}"
                                                          f" expected {expect:.2f}")
    w = clone_work(ref, tmp / "garbage")
    stale = dict(good, report_sha256="0" * 64)
    res = grade(w, key, stale, tmp)
    check(res["complete"] is False and res["score"] == 40, f"{seed}: parse of another report is refused")
    for bad in ("{", "[]", json.dumps({"items": [{"n": 1}]}), json.dumps({"items": [], "extra": 1})):
        res = grade(w, key, bad, tmp)
        check(res["complete"] is False and res["score"] == 40 and res["errors"],
              f"{seed}: invalid parse {bad[:30]!r} -> incomplete, matches only")
    (w / "output" / "report.md").write_text("  \n", encoding="utf-8")
    res = grade(w, key, good, tmp)
    check(res["complete"] is True and res["score"] == 40, f"{seed}: empty report -> report parts 0, complete")
    cli = run([HERE / "grader.py", "--work", tmp / "does-not-exist", "--key", a / "key"])
    check(cli.returncode == 0 and json.loads(cli.stdout)["score"] == 0, f"{seed}: CLI on a missing workspace")
    cli = run([HERE / "grader.py", "--work", ref, "--key", tmp / "no-key-here"])
    check(cli.returncode == 0 and json.loads(cli.stdout)["errors"], f"{seed}: CLI with a missing key reports it")


# --------------------------------------------------------------------------------- docker parts

def schema_corpus(key: dict) -> list:
    m = {"invoices": [dict(e) for e in key["matches"]]}
    corpus = [m, {"invoices": []}, {}, [], None, "x", {"invoices": {}},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None, "delivery_notes": []}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None, "delivery_notes": [], "note": "x"}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None, "delivery_notes": [], "note": 1}]},
              {"invoices": [{"invoice": "docs/a.txt", "purchase_order": None, "delivery_notes": []}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": "b.pdf", "delivery_notes": []}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": 3, "delivery_notes": []}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None, "delivery_notes": ["b.txt", "b.txt"]}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None}]},
              {"invoices": [{"invoice": "a.txt", "purchase_order": None, "delivery_notes": [], "x": 1}]},
              {"invoices": [], "extra": True}]
    return corpus


def parse_corpus(good: dict) -> list:
    one = good["items"][0]
    return [good, {"items": []}, {}, {"items": [dict(one, n=0)]}, {"items": [dict(one, n=1.0)]},
            {"items": [dict(one, n=True)]}, {"items": [dict(one, stance="maybe")]},
            {"items": [dict(one, maps_to="X1")]}, {"items": [dict(one, files=["a.txt", "a.txt"])]},
            {"items": [dict(one, quote="")]}, {"items": [dict(one, quote="é" * 401)]},
            {"items": [dict(one, true_but_unplanted="yes")]}, dict(good, report_sha256="abc"),
            dict(good, report_sha256="0" * 64, judge_model="m"), {"items": [], "x": 1}]


def lhat_containers() -> set:
    r = subprocess.run(["docker", "ps", "-a", "--filter", "name=lhat-t2", "--format", "{{.Names}}"],
                       capture_output=True, text=True)
    return set(r.stdout.split())


def docker_tests(tmp: Path, seed: int, hidden: int) -> None:
    before = lhat_containers()
    sys.path.insert(0, str(HERE.parent.parent / "harness"))
    from sandbox import Sandbox
    print("docker: schema validator cross-check, solver in sandbox, rerun.py")
    gen = tmp / "dock_gen"
    generator.write(seed, gen)
    key = json.loads((gen / "key" / "key.json").read_text(encoding="utf-8"))
    ref = tmp / "ref"   # from the last test_seed run; regenerate for this seed
    if ref.exists():
        shutil.rmtree(ref)
    fpath = tmp / "findings.json"
    run([HERE / "reference" / "solve.py", "--input", gen / "input", "--output", ref / "output", "--findings", fpath])
    good = parse_from_findings(json.loads(fpath.read_text(encoding="utf-8")), key)
    work = tmp / "dock_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    corpora = {"matches.schema.json": schema_corpus(key), "parse.schema.json": parse_corpus(good)}
    (work / "corpora.json").write_text(json.dumps(corpora, ensure_ascii=False), encoding="utf-8")
    for name in corpora:
        shutil.copy(HERE / name, work / name)
    probe = (
        "import json\n"
        "from jsonschema import Draft202012Validator as V\n"
        "out = {}\n"
        "for name, docs in json.load(open('/work/corpora.json')).items():\n"
        "    s = json.load(open('/work/' + name)); V.check_schema(s); v = V(s)\n"
        "    out[name] = [v.is_valid(d) for d in docs]\n"
        "print(json.dumps(out))\n")
    (work / "probe.py").write_text(probe, encoding="utf-8")
    (work / "src").mkdir()
    shutil.copy(HERE / "reference" / "solve.py", work / "src" / "solve.py")
    with Sandbox(work, mounts={gen / "input": "/work/input"}, name=f"lhat-t2selftest-{os.getpid()}") as sb:
        r = sb.exec("python3 /work/probe.py", timeout_s=120)
        check(r.rc == 0, f"docker: jsonschema probe runs ({r.stderr[-500:]})")
        if r.rc == 0:
            js = json.loads(r.stdout)
            for name, docs in corpora.items():
                schema = grader.load_schema(name)
                mine = [not grader.validate(d, schema) for d in docs]
                check(mine == js[name], f"docker: stdlib validator agrees with jsonschema on {name}: "
                                        f"{mine} vs {js[name]}")
                check(any(js[name]) and not all(js[name]), f"docker: corpus for {name} has valid and invalid docs")
        r = sb.exec("python3 /work/src/solve.py; echo solve=$?; touch /work/input/x 2>/dev/null; echo touch=$?",
                    timeout_s=120)
        check("solve=0" in r.stdout and "touch=1" in r.stdout,
              f"docker: solver runs in the sandbox and /work/input is read-only ({r.stdout} {r.stderr[-300:]})")
    check((work / "output" / "matches.json").read_bytes() == (ref / "output" / "matches.json").read_bytes()
          and (work / "output" / "report.md").read_bytes() == (ref / "output" / "report.md").read_bytes(),
          "docker: solver output in the sandbox equals the host output")
    out = tmp / "rerun.json"
    r = run([HERE / "rerun.py", "--work", work, "--cmd", "python3 src/solve.py", "--seed", hidden, "--out", out],
            {"TMPDIR": str(tmp)})
    res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    runs = res.get("runs", [{}])
    check(r.returncode == 0 and runs[0].get("matches_points") == 40 and res.get("weighted") is False,
          f"docker: rerun.py scores the reference 40/40 on hidden seed {hidden} ({runs[0].get('errors')}, "
          f"{runs[0].get('error')}, {r.stderr[-300:]})")
    left = sorted(lhat_containers() - before)
    check(not left, f"docker: no lhat containers left behind ({left})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seeds", type=int, default=12, help="number of extra seeds besides visible and hidden")
    ap.add_argument("--no-docker", action="store_true")
    a = ap.parse_args(argv)
    task = json.loads((HERE / "task.json").read_text(encoding="utf-8"))
    seeds = [task["visible_seed"], *task["hidden_seeds"], *range(1, a.seeds + 1)]
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t2-selftest-", dir=SCRATCH) as tmp:
        tmp = Path(tmp)
        for s in seeds:
            test_seed(s, tmp)
        if not a.no_docker:
            try:
                docker_tests(tmp, task["visible_seed"], task["hidden_seeds"][0])
            except Exception as e:
                check(False, f"docker tests raised {e.__class__.__name__}: {e}")
    v = task["visible_seed"]
    print(f"\nvisible seed {v}: generator {generator.GENERATOR_VERSION}, fingerprint {FINGERPRINTS.get(v)}")
    print("  (compare with the fingerprint recorded in grading.md; a change voids the hand check of the key)")
    print(f"{len(seeds)} seeds, {len(FAILS)} failures")
    for f in FAILS:
        print("  -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
