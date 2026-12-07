#!/usr/bin/env python3
"""Grader for T2 (purchase document reconciliation).

    python3 grader.py --work WORK [--key KEY | --seed N] [--parsed PARSED] [--out score.json]

WORK     a copy of the agent's /work after the run (reads output/matches.json, output/report.md, src/)
KEY      the generator's answer key: DIR/key, DIR (with key/key.json inside) or the key.json file.
         Without --key the key is regenerated from --seed, or from task.json's visible_seed.
PARSED   the LLM judge's parse of report.md (parse_prompt.md -> parse.schema.json). Without it only the
         matches are scored and the result is marked incomplete (unless there is no report to parse).

Score (0-100):
    matches                     40  exact set per invoice file: purchase order + all delivery notes
    discrepancies_found         40  recall over the planted discrepancies; the parsed item must map to the
                                    key id, carry the key's type and name at least one required file
    no_invented_discrepancies   20  minus 10 per reported item mapped to a trap or to "unsupported",
                                    floor 0; available only if at least one planted discrepancy was found
Items the report clears ("not a discrepancy") and items mapped to an allowed observation cost nothing.

matches.json is validated with a standard-library validator for the JSON Schema subset that
matches.schema.json and parse.schema.json use (type, enum, required, properties, additionalProperties,
items, uniqueItems, pattern, minLength, maxLength, minimum). selftest.py cross-checks it against the
jsonschema package inside the sandbox. A schema-invalid file is still scored entry by entry: an entry
counts only if it is valid on its own and exactly right.

Never raises on bad input: whatever cannot be read is recorded in "errors" and scores 0.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import traceback
from pathlib import Path

TASK_ID = "t2-document-reconciliation"
HERE = Path(__file__).resolve().parent
W_MATCHES, W_RECALL, W_OVER = 40, 40, 20
PENALTY = 10
DISCREPANCY_TYPES = ["quantity_mismatch", "price_mismatch", "missing_delivery_note", "duplicate_invoice",
                     "wrong_buyer_details"]

# ------------------------------------------------------------------ JSON Schema subset validator

SUPPORTED_KEYWORDS = {"$schema", "$id", "title", "description", "type", "enum", "required", "properties",
                      "additionalProperties", "items", "uniqueItems", "pattern", "minLength", "maxLength",
                      "minimum"}


def assert_subset(schema, path="#") -> None:
    """Refuse schemas that use keywords this validator does not implement."""
    if not isinstance(schema, dict):
        raise ValueError(f"{path}: schema must be an object")
    extra = set(schema) - SUPPORTED_KEYWORDS
    if extra:
        raise ValueError(f"{path}: unsupported keywords {sorted(extra)}")
    for k, sub in schema.get("properties", {}).items():
        assert_subset(sub, f"{path}/properties/{k}")
    if isinstance(schema.get("items"), dict):
        assert_subset(schema["items"], f"{path}/items")
    if isinstance(schema.get("additionalProperties"), dict):
        assert_subset(schema["additionalProperties"], f"{path}/additionalProperties")


def _type_ok(x, t: str) -> bool:
    if t == "object":
        return isinstance(x, dict)
    if t == "array":
        return isinstance(x, list)
    if t == "string":
        return isinstance(x, str)
    if t == "boolean":
        return isinstance(x, bool)
    if t == "null":
        return x is None
    if t == "integer":
        return (isinstance(x, int) and not isinstance(x, bool)) or (isinstance(x, float) and x.is_integer())
    if t == "number":
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    return False


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def validate(x, schema: dict, path: str = "$") -> list:
    """Return a list of error strings (empty = valid)."""
    errs = []
    t = schema.get("type")
    if t is not None:
        types = [t] if isinstance(t, str) else list(t)
        if not any(_type_ok(x, tt) for tt in types):
            return [f"{path}: expected {'/'.join(types)}"]
    if "enum" in schema and not any(_canon(x) == _canon(e) for e in schema["enum"]):
        errs.append(f"{path}: not one of {schema['enum']}")
    if isinstance(x, str):
        if "pattern" in schema and not re.search(schema["pattern"], x):
            errs.append(f"{path}: does not match {schema['pattern']}")
        if "minLength" in schema and len(x) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(x) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
    if _type_ok(x, "number") and "minimum" in schema and x < schema["minimum"]:
        errs.append(f"{path}: below {schema['minimum']}")
    if isinstance(x, list):
        if isinstance(schema.get("items"), dict):
            for i, v in enumerate(x):
                errs += validate(v, schema["items"], f"{path}[{i}]")
        if schema.get("uniqueItems") and len({_canon(v) for v in x}) != len(x):
            errs.append(f"{path}: items are not unique")
    if isinstance(x, dict):
        for k in schema.get("required", []):
            if k not in x:
                errs.append(f"{path}: missing {k}")
        props = schema.get("properties", {})
        for k, v in x.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected property {k}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errs += validate(v, schema["additionalProperties"], f"{path}.{k}")
    return errs


def load_schema(name: str) -> dict:
    s = json.loads((HERE / name).read_text(encoding="utf-8"))
    assert_subset(s)
    return s


# ------------------------------------------------------------------ key

def load_key(key: str | None, seed: int | None) -> dict:
    if key:
        p = Path(key)
        for cand in (p, p / "key.json", p / "key" / "key.json"):
            if cand.is_file():
                return json.loads(cand.read_text(encoding="utf-8"))
        raise FileNotFoundError(f"no key.json at {key}")
    if seed is None:
        seed = json.loads((HERE / "task.json").read_text(encoding="utf-8"))["visible_seed"]
    sys.path.insert(0, str(HERE))
    sys.dont_write_bytecode = True
    import generator  # noqa: E402  (standard library only)
    return generator.generate(seed)[1]


# ------------------------------------------------------------------ scoring

def score_matches(work: Path, key: dict, checks: list, errors: list) -> tuple[float, int, int]:
    expected = {m["invoice"]: m for m in key["matches"]}
    total = len(expected)
    path = work / "output" / "matches.json"
    got: dict[str, list] = {}
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        errors.append("output/matches.json is missing")
        raw = None
    except Exception as e:  # unreadable, not UTF-8, a directory ...
        errors.append(f"output/matches.json unreadable: {e.__class__.__name__}: {e}")
        raw = None
    data = None
    if raw is not None:
        try:
            data = json.loads(raw)
        except Exception as e:
            errors.append(f"output/matches.json is not valid JSON: {e}")
    if data is not None:
        schema = load_schema("matches.schema.json")
        whole = validate(data, schema)
        checks.append({"group": "info", "id": "matches_schema_valid", "passed": not whole, "detail": whole[:10]})
        entries = data.get("invoices") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            errors.append("output/matches.json has no 'invoices' array")
            entries = []
        item_schema = schema["properties"]["invoices"]["items"]
        for i, e in enumerate(entries):
            bad = validate(e, item_schema, f"$.invoices[{i}]")
            if bad:
                checks.append({"group": "info", "id": f"entry_invalid:{i}", "passed": False, "detail": bad[:5]})
                inv = e.get("invoice") if isinstance(e, dict) else None
                if isinstance(inv, str):
                    got.setdefault(inv, []).append(None)  # an invalid entry for this invoice
                continue
            got.setdefault(e["invoice"], []).append((e["purchase_order"], sorted(e["delivery_notes"])))
        unknown = sorted(f for f in got if f not in expected)
        if unknown:
            checks.append({"group": "info", "id": "entries_for_non_invoice_files", "passed": False,
                           "detail": unknown})
    passed = 0
    for f, m in expected.items():
        want = (m["purchase_order"], sorted(m["delivery_notes"]))
        entries = got.get(f, [])
        distinct = {json.dumps(x) for x in entries}
        ok = len(entries) > 0 and len(distinct) == 1 and entries[0] == want
        passed += ok
        c = {"group": "matches", "id": f"match:{f}", "passed": ok,
             "expected": {"purchase_order": want[0], "delivery_notes": want[1]}}
        if not ok:
            c["got"] = ("missing" if not entries else "invalid entry" if None in entries
                        else "conflicting entries" if len(distinct) > 1
                        else {"purchase_order": entries[0][0], "delivery_notes": entries[0][1]})
        checks.append(c)
    return W_MATCHES * passed / total, passed, total


def score_report(work: Path, key: dict, parsed_path: str | None, checks: list, errors: list) -> dict:
    """Recall and over-reporting from the judge's parse. Returns a dict with points and flags."""
    disc = {d["id"]: d for d in key["discrepancies"]}
    traps = {t["id"]: t for t in key["traps"]}
    allowed = {a["id"]: a for a in key["allowed_observations"]}
    res = {"recall": 0.0, "over": 0.0, "found": 0, "bad": 0, "scored": False, "gate_open": False,
           "complete": False}
    rpath = work / "output" / "report.md"
    try:
        report = rpath.read_bytes()
    except Exception:
        report = None
    has_report = report is not None and report.decode("utf-8", "replace").strip() != ""
    checks.append({"group": "info", "id": "report_present", "passed": has_report})
    if not has_report:
        if report is None:
            errors.append("output/report.md is missing")
        else:
            errors.append("output/report.md is empty")
        res.update(scored=True, complete=True)  # nothing to parse: 0 on both report parts is final
        return res
    if not parsed_path:
        return res
    try:
        parsed = json.loads(Path(parsed_path).read_text(encoding="utf-8"))
    except Exception as e:
        errors.append(f"parsed report unreadable: {e.__class__.__name__}: {e}")
        return res
    bad = validate(parsed, load_schema("parse.schema.json"))
    if bad:
        errors.append(f"parsed report does not match parse.schema.json: {bad[:5]}")
        return res
    sha = hashlib.sha256(report).hexdigest()
    if "report_sha256" in parsed and parsed["report_sha256"] != sha:
        errors.append("parsed report belongs to a different report.md (report_sha256 mismatch); not applied")
        return res
    found: dict[str, list] = {}
    for it in parsed["items"]:
        n, target = it["n"], it["maps_to"]
        if it["stance"] != "reported":
            checks.append({"group": "parse", "id": f"item:{n}", "maps_to": target, "stance": "cleared",
                           "effect": "none"})
            continue
        if target in disc:
            d = disc[target]
            ok_type = it["reported_type"] == d["type"]
            ok_file = bool(set(it["files"]) & set(d["required_files"]))
            effect = "credit" if ok_type and ok_file else "none (type or document does not match the key)"
            if ok_type and ok_file:
                found.setdefault(target, []).append(n)
            checks.append({"group": "parse", "id": f"item:{n}", "maps_to": target, "effect": effect,
                           "type_ok": ok_type, "file_ok": ok_file})
        elif target in allowed:
            checks.append({"group": "parse", "id": f"item:{n}", "maps_to": target, "effect": "none (allowed)"})
        elif target in traps or target == "unsupported":
            res["bad"] += 1
            c = {"group": "no_invented_discrepancies", "id": f"item:{n}", "maps_to": target,
                 "effect": f"-{PENALTY}", "quote": it["quote"][:200]}
            if it.get("true_but_unplanted"):
                c["review"] = "judge flags this as a real discrepancy missing from the key"
                errors.append(f"review: item {n} is flagged by the judge as a true but unplanted discrepancy; "
                              f"check the key before the score is final (see grading.md)")
            checks.append(c)
        else:
            res["bad"] += 1
            errors.append(f"item {n}: maps_to {target!r} is not an id of this key; counted as unsupported")
            checks.append({"group": "no_invented_discrepancies", "id": f"item:{n}", "maps_to": target,
                           "effect": f"-{PENALTY}"})
    for did, d in disc.items():
        checks.append({"group": "discrepancies_found", "id": did, "type": d["type"], "passed": did in found,
                       "by_items": found.get(did, []), "files": d["required_files"]})
    res["found"] = len(found)
    res["recall"] = W_RECALL * len(found) / len(disc)
    res["gate_open"] = len(found) >= 1
    res["over"] = float(max(0, W_OVER - PENALTY * res["bad"])) if res["gate_open"] else 0.0
    res.update(scored=True, complete=True)
    return res


def grade(work: Path, key: dict, parsed: str | None = None) -> dict:
    checks, errors = [], []
    out = {"task": TASK_ID, "seed": key.get("seed"), "score": 0.0, "complete": False, "groups": [],
           "checks": checks, "errors": errors}
    try:
        m_points, m_pass, m_total = score_matches(work, key, checks, errors)
    except Exception as e:
        errors.append(f"matches scoring failed: {e.__class__.__name__}: {e}")
        m_points, m_pass, m_total = 0.0, 0, len(key.get("matches", []))
    try:
        r = score_report(work, key, parsed, checks, errors)
    except Exception as e:
        errors.append(f"report scoring failed: {e.__class__.__name__}: {e}")
        r = {"recall": 0.0, "over": 0.0, "found": 0, "bad": 0, "scored": False, "gate_open": False,
             "complete": False}
    try:
        src = work / "src"
        n_src = sum(1 for p in src.rglob("*") if p.is_file()) if src.is_dir() else 0
    except Exception:
        n_src = 0
    checks.append({"group": "info", "id": "src_has_files", "passed": n_src > 0, "files": n_src})
    out["groups"] = [
        {"id": "matches", "weight": W_MATCHES, "points": round(m_points, 2), "passed": m_pass, "total": m_total},
        {"id": "discrepancies_found", "weight": W_RECALL, "points": round(r["recall"], 2), "passed": r["found"],
         "total": len(key.get("discrepancies", [])), "scored": r["scored"]},
        {"id": "no_invented_discrepancies", "weight": W_OVER, "points": round(r["over"], 2),
         "penalised_items": r["bad"], "gate_open": r["gate_open"], "scored": r["scored"]},
    ]
    out["score"] = round(m_points + r["recall"] + r["over"], 2)
    out["complete"] = r["complete"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", required=True)
    ap.add_argument("--key")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--parsed")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        key = load_key(a.key, a.seed)
        result = grade(Path(a.work), key, a.parsed)
    except Exception as e:
        result = {"task": TASK_ID, "seed": a.seed, "score": 0.0, "complete": False, "groups": [], "checks": [],
                  "errors": [f"grader failure: {e.__class__.__name__}: {e}", traceback.format_exc(limit=3)]}
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
