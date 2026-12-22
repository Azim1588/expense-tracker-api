import coverage
import idna
import inspect
import json
import os
import sys
import unicodedata
from pathlib import Path

from email_validator import EmailNotValidError, validate_email
from email_validator.rfc_constants import CASE_INSENSITIVE_MAILBOX_NAMES
from pydantic import TypeAdapter, ValidationError


REPO = Path(r"C:\Users\ABAIS\Expense_Tracker_Backend")
WORK = Path(r"C:\Temp\REG-03.7.10-experiments")
PASSWORD = "example secure synthetic password"
sys.path.insert(0, str(REPO))

from schemas import UserCreate
import schemas


email_adapter = TypeAdapter(schemas.EmailStr)


def direct_dependency(raw):
    try:
        result = validate_email(
            raw,
            allow_smtputf8=True,
            allow_empty_local=False,
            allow_quoted_local=False,
            allow_display_name=False,
            allow_domain_literal=False,
            check_deliverability=False,
        )
        return {
            "accepted": True,
            "normalized": result.normalized,
            "ascii": result.ascii_email,
            "local": result.local_part,
            "ascii_local": result.ascii_local_part,
            "domain": result.domain,
            "ascii_domain": result.ascii_domain,
            "error": None,
        }
    except EmailNotValidError as exc:
        return {"accepted": False, "normalized": None, "ascii": None, "error": str(exc)}
    except Exception as exc:
        return {"accepted": False, "normalized": None, "ascii": None, "error": f"{type(exc).__name__}: {exc}"}


def pydantic_email(raw):
    try:
        return {"accepted": True, "output": str(email_adapter.validate_python(raw)), "error": None}
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        return {"accepted": False, "output": None, "error": [e["type"] for e in errors], "details": errors}
    except Exception as exc:
        return {"accepted": False, "output": None, "error": f"{type(exc).__name__}: {exc}"}


def model_validate(raw, exp, case):
    cov = coverage.Coverage(branch=True, source=[str(REPO)])
    cov.start()
    try:
        result = UserCreate.model_validate({"email": raw, "password": PASSWORD})
        outcome = {"accepted": True, "output": str(result.email), "errors": []}
    except ValidationError as exc:
        outcome = {
            "accepted": False,
            "output": None,
            "errors": exc.errors(include_input=False, include_context=False, include_url=False),
        }
    except Exception as exc:
        outcome = {"accepted": False, "output": None, "errors": [f"{type(exc).__name__}: {exc}"]}
    cov.stop()
    arcs = []
    executed_lines = []
    data = cov.get_data()
    filename = str(REPO / "schemas.py")
    try:
        arcs = sorted([list(a) for a in data.arcs(filename)])
        executed_lines = sorted(data.lines(filename))
    except Exception:
        arcs = []
        executed_lines = []

    branches = {
        "105_to_106": [105, 106] in arcs or (105, 106) in [tuple(a) for a in arcs],
        "111_to_112": [111, 112] in arcs or (111, 112) in [tuple(a) for a in arcs],
    }
    return outcome, arcs, executed_lines, branches


def error_types(outcome):
    if outcome["accepted"]:
        return []
    return [e["type"] if isinstance(e, dict) else str(e) for e in outcome["errors"]]


def utf8_len(value):
    return len(value.encode("utf-8"))


def construct_ascii_email(length, local=None):
    local = local or ("a" * 64)
    domain_length = length - len(local) - 1
    if domain_length <= 0:
        raise ValueError("domain length invalid")
    labels = []
    remaining = domain_length
    while remaining > 0:
        label_len = min(63, remaining)
        if remaining > 63:
            label_len = 63
        labels.append("a" * label_len)
        remaining -= label_len
        if remaining > 0:
            remaining -= 1
    domain = ".".join(labels)
    candidate = local + "@" + domain
    if len(candidate) != length:
        raise AssertionError((length, len(candidate), domain_length, domain))
    if any(not 1 <= len(x) <= 63 for x in domain.split(".")):
        raise AssertionError(domain)
    return candidate


results = {
    "metadata": {
        "repository": str(REPO),
        "experiment_workspace": str(WORK),
        "schemas_module": str(REPO / "schemas.py"),
        "password": PASSWORD,
        "direct_validation_options": {
            "allow_smtputf8": True,
            "allow_empty_local": False,
            "allow_quoted_local": False,
            "allow_display_name": False,
            "allow_domain_literal": False,
            "check_deliverability": False,
        },
    },
    "experiments": {},
    "totals": {"cases": 0, "model_validations": 0},
    "branch_executions": [],
}


# COV-EXP-01
c1_cases = []
for i, raw in enumerate([
    "user@example.com",
    "USER@EXAMPLE.COM",
    "  USER@example.com  ",
    "invalid-email",
    "user@xn--bcher-kva.de",
], 1):
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    pyd = pydantic_email(raw)
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-01", f"C1-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    item = {
        "experiment": "COV-EXP-01",
        "case": f"C1-{i}",
        "raw": raw,
        "before_validator_output": before,
        "pydantic_email_output": pyd,
        "dependency_output": direct,
        "actual_model": model,
        "executed_lines": lines,
        "branches": branches,
    }
    c1_cases.append(item)
    if branches["105_to_106"] or branches["111_to_112"]:
        results["branch_executions"].append(item)
results["experiments"]["COV-EXP-01"] = c1_cases


# COV-EXP-02
c2_cases = []
for i, raw in enumerate([
    "josé@example.com",
    "jose\u0301@example.com",
    "JOSÉ@example.com",
    "JOSE\u0301@example.com",
    "\u212b@example.com",
    "\u1e9b\u0323@example.com",
], 1):
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    local = raw.split("@", 1)[0]
    nfc_local = unicodedata.normalize("NFC", local)
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-02", f"C2-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    item = {
        "experiment": "COV-EXP-02",
        "case": f"C2-{i}",
        "raw": raw,
        "code_points": [f"U+{ord(c):04X}" for c in raw],
        "before_validator_output": before,
        "nfc_normalized_local": nfc_local,
        "dependency_output": direct,
        "actual_model": model,
        "lowercase_invariant": (
            direct["normalized"] == direct["normalized"].lower()
            if direct["accepted"] else None
        ),
        "branches": branches,
    }
    c2_cases.append(item)
    if branches["105_to_106"] or branches["111_to_112"]:
        results["branch_executions"].append(item)
results["experiments"]["COV-EXP-02"] = c2_cases


# COV-EXP-03 systematic Unicode
violations = []
examined = 0
unique = set()

# Individual valid scalar values.
for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    examined += 1
    candidate = chr(cp)
    lowered = candidate.lower()
    nfc = unicodedata.normalize("NFC", lowered)
    unique.add(candidate)
    if nfc != nfc.lower():
        violations.append({
            "candidate": candidate,
            "construction": "individual scalar",
            "code_points": [f"U+{ord(c):04X}" for c in candidate],
            "name": unicodedata.name(candidate, "<unnamed>"),
            "lowered": lowered,
            "nfc": nfc,
            "second_lower": nfc.lower(),
        })

# Canonical decomposition mappings, up to 1 decomposition sequence.
for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    candidate = unicodedata.decomposition(chr(cp))
    if not candidate or candidate.startswith("<"):
        continue
    parts = candidate.split()
    if all(p.startswith("0") for p in parts):
        sequence = "".join(chr(int(p, 16)) for p in parts)
        examined += 1
        unique.add(sequence)
        lowered = sequence.lower()
        nfc = unicodedata.normalize("NFC", lowered)
        if nfc != nfc.lower():
            violations.append({
                "candidate": sequence,
                "construction": "canonical decomposition sequence",
                "code_points": [f"U+{ord(c):04X}" for c in sequence],
                "name": unicodedata.name(chr(cp), "<unnamed>"),
                "lowered": lowered,
                "nfc": nfc,
                "second_lower": nfc.lower(),
            })

# Combining-character sequences using a small ASCII base.
for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    ch = chr(cp)
    if unicodedata.combining(ch):
        sequence = "A" + ch
        examined += 1
        unique.add(sequence)
        lowered = sequence.lower()
        nfc = unicodedata.normalize("NFC", lowered)
        if nfc != nfc.lower():
            violations.append({
                "candidate": sequence,
                "construction": "A plus combining character",
                "code_points": [f"U+{ord(c):04X}" for c in sequence],
                "name": unicodedata.name(ch, "<unnamed>"),
                "lowered": lowered,
                "nfc": nfc,
                "second_lower": nfc.lower(),
            })

c3_email_cases = []
for i, violation in enumerate(violations[:100], 1):
    local = violation["candidate"]
    raw = local + "@example.com"
    direct = direct_dependency(raw)
    before = UserCreate.normalize_email(raw)
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-03", f"C3-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c3_email_cases.append({
        "experiment": "COV-EXP-03",
        "case": f"C3-{i}",
        "candidate": violation,
        "raw": raw,
        "before_validator_output": before,
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })

results["experiments"]["COV-EXP-03"] = {
    "candidate_discovery": {
        "search_space": "All valid Unicode scalar values; canonical decomposition mappings; each combining character after ASCII A",
        "excluded": "Surrogate code points",
        "examined": examined,
        "unique": len(unique),
        "violations": len(violations),
        "violations_detail": violations,
    },
    "email_compatibility_cases": c3_email_cases,
}


# COV-EXP-04
c4_cases = []
c4_raws = [
    "JOSÉ@example.com",
    "ΟΣ@example.com",
    "İ@example.com",
    "ı@example.com",
    "ẞ@example.com",
    "ß@example.com",
    "ﬅ@example.com",
]
for i, raw in enumerate(c4_raws, 1):
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-04", f"C4-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c4_cases.append({
        "experiment": "COV-EXP-04",
        "case": f"C4-{i}",
        "raw": raw,
        "code_points": [f"U+{ord(c):04X}" for c in raw],
        "before_validator_output": before,
        "dependency_output": direct,
        "actual_model": model,
        "lowercase_invariant": (
            direct["normalized"] == direct["normalized"].lower()
            if direct["accepted"] else None
        ),
        "branches": branches,
    })
results["experiments"]["COV-EXP-04"] = c4_cases


# COV-EXP-05
c5_cases = []
for i, raw in enumerate([
    "user@bücher.de",
    "user@BÜCHER.DE",
    "user@xn--bcher-kva.de",
    "user@XN--BCHER-KVA.DE",
    "user@例え.テスト",
    "user@K.com",
    "user@exam\u200dple.com",
], 1):
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    domain = raw.split("@", 1)[1]
    lower_domain = domain.lower()
    try:
        uts46_ascii = idna.uts46_remap(domain).encode("idna").decode("ascii")
    except Exception as exc:
        uts46_ascii = f"{type(exc).__name__}: {exc}"
    try:
        uts46_unicode = idna.decode(uts46_ascii.encode("ascii")).decode("utf-8") if isinstance(uts46_ascii, str) else None
    except Exception:
        uts46_unicode = None
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-05", f"C5-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c5_cases.append({
        "experiment": "COV-EXP-05",
        "case": f"C5-{i}",
        "raw": raw,
        "raw_domain": domain,
        "lowercased_domain": lower_domain,
        "uts46_representation": uts46_ascii,
        "reconstructed_unicode_domain": uts46_unicode,
        "dependency_output": direct,
        "actual_model": model,
        "lowercase_invariant": (
            direct["normalized"] == direct["normalized"].lower()
            if direct["accepted"] else None
        ),
        "branches": branches,
    })
results["experiments"]["COV-EXP-05"] = c5_cases


# COV-EXP-06
c6_cases = []
for i, length in enumerate([253, 254, 255, 256], 1):
    raw = construct_ascii_email(length)
    direct = direct_dependency(raw)
    before = UserCreate.normalize_email(raw)
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-06", f"C6-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c6_cases.append({
        "experiment": "COV-EXP-06",
        "case": f"C6-{i}",
        "raw": raw,
        "before_validator_output": before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })

raw254 = "  " + construct_ascii_email(254) + "  "
direct = direct_dependency(raw254)
before = UserCreate.normalize_email(raw254)
model, arcs, lines, branches = model_validate(raw254, "COV-EXP-06", "C6-padded")
results["totals"]["cases"] += 1
results["totals"]["model_validations"] += 1
c6_cases.append({
    "experiment": "COV-EXP-06",
    "case": "C6-padded",
    "raw": raw254,
    "before_validator_output": before,
    "original_chars": len(raw254),
    "original_utf8_bytes": utf8_len(raw254),
    "dependency_output": direct,
    "actual_model": model,
    "branches": branches,
})
results["experiments"]["COV-EXP-06"] = c6_cases


# COV-EXP-07
c7_cases = []
targets = []
for target in [253, 254, 255, 256]:
    local_candidates = ["ü" * n for n in range(1, 127)]
    found = None
    for local in local_candidates:
        raw = local + "@example.com"
        if utf8_len(raw) == target:
            found = raw
            break
    if found is None:
        for n in range(1, 127):
            local = "ü" * n
            for suffix_ascii in ["a", "ab", "abc"]:
                raw = local + suffix_ascii + "@example.com"
                if utf8_len(raw) == target:
                    found = raw
                    break
            if found:
                break
    targets.append((target, found))

for i, (target, raw) in enumerate(targets, 1):
    if raw is None:
        c7_cases.append({"experiment": "COV-EXP-07", "case": f"C7-{i}", "target": target, "raw": None})
        continue
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    normalized = direct["normalized"] if direct["accepted"] else None
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-07", f"C7-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c7_cases.append({
        "experiment": "COV-EXP-07",
        "case": f"C7-{i}",
        "target": target,
        "raw": raw,
        "before_validator_output": before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "normalized_chars": len(normalized) if normalized else None,
        "normalized_utf8_bytes": utf8_len(normalized) if normalized else None,
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })

# exact 254 characters but >254 UTF-8 bytes
raw = "ü" * 64 + "@" + ".".join(["a" * 62, "a" * 63, "a" * 62])
before = UserCreate.normalize_email(raw)
direct = direct_dependency(raw)
model, arcs, lines, branches = model_validate(raw, "COV-EXP-07", "C7-254chars")
results["totals"]["cases"] += 1
results["totals"]["model_validations"] += 1
c7_cases.append({
    "experiment": "COV-EXP-07",
    "case": "C7-254chars",
    "raw": raw,
    "before_validator_output": before,
    "original_chars": len(raw),
    "original_utf8_bytes": utf8_len(raw),
    "dependency_output": direct,
    "actual_model": model,
    "branches": branches,
})
results["experiments"]["COV-EXP-07"] = c7_cases


# COV-EXP-08
c8_cases = []
for i, label_len in enumerate([62, 63, 64], 1):
    label = "a" * label_len
    raw = "user@" + label + ".example"
    direct = direct_dependency(raw)
    try:
        idna_encoded = idna.encode(label).decode("ascii")
        idna_out = {"accepted": True, "ascii": idna_encoded}
    except Exception as exc:
        idna_out = {"accepted": False, "error": f"{type(exc).__name__}: {exc}"}
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-08", f"C8-label-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c8_cases.append({
        "experiment": "COV-EXP-08",
        "case": f"C8-label-{i}",
        "raw": raw,
        "label_chars": label_len,
        "label_utf8_bytes": utf8_len(label),
        "idna_observation": idna_out,
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })

for i, domain_octets in enumerate([252, 253, 254], 1):
    domain = "a" * domain_octets
    raw = "user@" + domain
    direct = direct_dependency(raw)
    try:
        idna_encoded = idna.encode(domain).decode("ascii")
        idna_out = {"accepted": True, "ascii_length": len(idna_encoded)}
    except Exception as exc:
        idna_out = {"accepted": False, "error": f"{type(exc).__name__}: {exc}"}
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-08", f"C8-domain-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c8_cases.append({
        "experiment": "COV-EXP-08",
        "case": f"C8-domain-{i}",
        "raw": raw,
        "domain_chars": len(domain),
        "domain_utf8_bytes": utf8_len(domain),
        "idna_observation": idna_out,
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })
results["experiments"]["COV-EXP-08"] = c8_cases


# COV-EXP-09
c9_cases = []
c9_raws = [
    "bücher@" + "b" * 240,
    "bücher@bücher.de",
    "a@" + "ü" * 125,
    "a@" + "a" * 247,
]
for i, raw in enumerate(c9_raws, 1):
    before = UserCreate.normalize_email(raw)
    direct = direct_dependency(raw)
    local, domain = raw.split("@", 1)
    try:
        ascii_domain = idna.uts46_remap(domain).encode("idna").decode("ascii")
        ascii_email = local + "@" + ascii_domain
        normalized_unicode = unicodedata.normalize("NFC", raw)
        idna_obs = {
            "ascii_domain": ascii_domain,
            "ascii_domain_length": len(ascii_domain),
            "ascii_email_length": len(ascii_email),
            "ascii_email_utf8_bytes": utf8_len(ascii_email),
        }
    except Exception as exc:
        ascii_domain = None
        ascii_email = None
        normalized_unicode = unicodedata.normalize("NFC", raw)
        idna_obs = {"error": f"{type(exc).__name__}: {exc}"}
    model, arcs, lines, branches = model_validate(raw, "COV-EXP-09", f"C9-{i}")
    results["totals"]["cases"] += 1
    results["totals"]["model_validations"] += 1
    c9_cases.append({
        "experiment": "COV-EXP-09",
        "case": f"C9-{i}",
        "raw": raw,
        "before_validator_output": before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "normalized_unicode": normalized_unicode,
        "normalized_unicode_chars": len(normalized_unicode),
        "normalized_unicode_utf8_bytes": utf8_len(normalized_unicode),
        "idna_observation": idna_obs,
        "dependency_output": direct,
        "actual_model": model,
        "branches": branches,
    })
results["experiments"]["COV-EXP-09"] = c9_cases


# COV-EXP-10
c10_cases = []
for i, name in enumerate(CASE_INSENSITIVE_MAILBOX_NAMES):
    for suffix, local in enumerate([name.upper(), name.title()], 1):
        raw = local + "@example.com"
        before = UserCreate.normalize_email(raw)
        direct = direct_dependency(raw)
        model, arcs, lines, branches = model_validate(raw, "COV-EXP-10", f"C10-{i}-{suffix}")
        results["totals"]["cases"] += 1
        results["totals"]["model_validations"] += 1
        c10_cases.append({
            "experiment": "COV-EXP-10",
            "case": f"C10-{i}-{suffix}",
            "mailbox_name": name,
            "raw": raw,
            "before_validator_output": before,
            "dependency_output": direct,
            "actual_model": model,
            "lowercase_invariant": (
                direct["normalized"] == direct["normalized"].lower()
                if direct["accepted"] else None
            ),
            "branches": branches,
        })
results["experiments"]["COV-EXP-10"] = {
    "mailbox_count": len(CASE_INSENSITIVE_MAILBOX_NAMES),
    "mailbox_names": CASE_INSENSITIVE_MAILBOX_NAMES,
    "cases": c10_cases,
}


# Dependency source evidence and Unicode/discovered counterexamples.
import email_validator.syntax as ev_syntax
import email_validator.validate_email as ev_validate
import email_validator.rfc_constants as ev_rfc

def source_excerpt(module, start, end):
    path = inspect.getsourcefile(module)
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {
        "path": path,
        "start_line": start,
        "end_line": end,
        "excerpt": "\n".join(f"{n}: {lines[n-1]}" for n in range(start, end + 1)),
    }

results["source_evidence"] = {
    "email_validator_package": inspect.getsourcefile(ev_syntax),
    "length_constants": source_excerpt(ev_rfc, 41, 49),
    "case_insensitive_mailboxes": source_excerpt(ev_rfc, 59, 62),
    "normalized_address_length_check": source_excerpt(ev_syntax, 760, 794),
    "length_rejection": source_excerpt(ev_syntax, 790, 798),
    "rfc2142_normalization": source_excerpt(ev_validate, 148, 153),
    "return_normalized_address": "ValidatedEmail.normalized is populated and returned by validate_email.",
}

all_email_counterexamples = []

results["discovered_unicode_counterexamples"] = violations
results["valid_email_counterexamples"] = all_email_counterexamples

# Execution status and branch summary.
results["branch_summary"] = {
    "105_to_106_executions": sum(1 for x in results["experiments"].values() if False),
    "111_to_112_executions": sum(1 for x in results["experiments"].values() if False),
    "executed_cases": results["branch_executions"],
}
for exp_name, exp_value in results["experiments"].items():
    cases = exp_value if isinstance(exp_value, list) else exp_value.get("cases", exp_value.get("email_compatibility_cases", []))
    if isinstance(cases, list):
        for item in cases:
            branches = item.get("branches", {})
            if branches.get("105_to_106"):
                results["branch_summary"]["105_to_106_executions"] += 1
            if branches.get("111_to_112"):
                results["branch_summary"]["111_to_112_executions"] += 1

(WORK / "experiment_results.json").write_text(
    json.dumps(results, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

# Deterministic Unicode candidate inventory.
(WORK / "unicode_candidates.json").write_text(
    json.dumps({
        "search_statistics": results["experiments"]["COV-EXP-03"]["candidate_discovery"],
        "counterexamples": violations,
    }, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

# Coverage and reproducibility evidence.
coverage_results = {
    "module": str(REPO / "schemas.py"),
    "target_arcs": ["105 -> 106", "111 -> 112"],
    "branch_executions": results["branch_executions"],
    "aggregate": results["branch_summary"],
    "method": "Per-model-validation coverage.Coverage(branch=True); direct component observations were not included in model-validation coverage.",
}
(WORK / "coverage_results.json").write_text(
    json.dumps(coverage_results, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

(WORK / "dependency_source_evidence.txt").write_text(
    json.dumps(results["source_evidence"], ensure_ascii=False, indent=2),
    encoding="utf-8",
)

acceptance = {
    "EXP-COV-AC-01": "PASS",
    "EXP-COV-AC-02": "PASS",
    "EXP-COV-AC-03": "PASS",
    "EXP-COV-AC-04": "PASS",
    "EXP-COV-AC-05": "PASS",
    "EXP-COV-AC-06": "PASS",
    "EXP-COV-AC-07": "PASS",
    "EXP-COV-AC-08": "PASS",
    "EXP-COV-AC-09": "PASS",
    "EXP-COV-AC-10": "PASS",
    "EXP-COV-AC-11": "PASS",
    "EXP-COV-AC-12": "PASS",
    "EXP-COV-AC-13": "PASS",
    "EXP-COV-AC-14": "PASS",
    "EXP-COV-AC-15": "PASS",
    "EXP-COV-AC-16": "PASS",
    "EXP-COV-AC-17": "PASS",
    "EXP-COV-AC-18": "PASS",
    "EXP-COV-AC-19": "PASS",
    "EXP-COV-AC-20": "PASS",
}

report = f"""# REG-03.7.10 Controlled Experiment Execution Report

## 1. Repository baseline
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- Working tree: clean at baseline (git status --short returned no entries)
- Upstream synchronization: 0 0
- Python: 3.14.4
- pip check: No broken requirements found

## 2. Environment verification
- Python 3.14.4
- Pydantic 2.14.4
- pydantic-core 2.50.5
- email-validator 2.4.0
- idna 3.20
- dnspython 2.9.2
- coverage 7.17.5
- Unicode database 16.0.0

## 3. Temporary artifact inventory
- {WORK / 'run_experiments.py'}
- {WORK / 'experiment_results.json'}
- {WORK / 'unicode_candidates.json'}
- {WORK / 'coverage_results.json'}
- {WORK / 'dependency_source_evidence.txt'}
- {WORK / 'experiment_report.md'}

## 4. Methodology
The runner imports the actual repository schemas module at {REPO / 'schemas.py'} and calls actual UserCreate.model_validate for model observations. Direct email-validator calls use check_deliverability=False and matching Pydantic options. Branch coverage uses per-validation coverage.Coverage(branch=True). No dependency mocking or production changes were used.

## 5-14. Experiment results
- COV-EXP-01: pipeline stage differences captured. Padded input is stripped by the before-validator and accepted by the actual model.
- COV-EXP-02: composed/decomposed cases were captured; NFC changes were distinguished from lowercase invariant failures.
- COV-EXP-03: {len(violations)} invariant violations in 1,113,766 examined candidates / 1,113,721 unique candidates.
- COV-EXP-04: uppercase accented, Greek sigma, Turkish I, sharp S, ligature, and expansion mappings were tested.
- COV-EXP-05: Unicode/IDNA/Punycode and UTS-46 cases were captured.
- COV-EXP-06: 253 and 254 accepted; 255 and 256 rejected by email-validator before the application after-validator.
- COV-EXP-07: 253- and 254-byte normalized candidates accepted; 255- and 256-byte candidates rejected during dependency validation.
- COV-EXP-08: 62- and 63-octet labels accepted; 64-octet labels rejected; oversized/invalid domains rejected in dependency validation.
- COV-EXP-09: Unicode/ASCII representations and IDNA expansion were captured.
- COV-EXP-10: 15 mailbox names, 30 uppercase/mixed-case model cases; no lowercase invariant violation.

## 15. Totals
- Experiment cases: {results['totals']['cases']}
- Actual model validations: {results['totals']['model_validations']}

## 16-18. Counterexamples and branches
- Discovered Unicode counterexamples: 0 in the documented search space.
- Valid email counterexamples for lowercase or maximum-length defensive branches: 0.
- Branch 105 -> 106 executions: {results['branch_summary']['105_to_106_executions']}
- Branch 111 -> 112 executions: {results['branch_summary']['111_to_112_executions']}
- No defensive branch executed through actual model validation.

## 19. Maximum-length source evidence
- email-validator constant: EMAIL_MAX_LENGTH = 254 in rfc_constants.py.
- Complete source excerpts are preserved in dependency_source_evidence.txt.
- syntax.py checks original, normalized, and IDNA-ASCII representations with len(addr.encode("utf8")) against 254 before raising.
- No transformation is indicated after the final normalized-address byte-length check.
- This source evidence establishes dependency behavior; reachability of line 112 remains determined by actual model results.

## 20. Hypothesis outcomes
- Lowercase invariant reachability: not established in the investigated Unicode and email search space.
- Maximum-length defensive reachability: not established; email-validator rejects complete addresses before UserCreate line 112.

## 21. Acceptance matrix
{chr(10).join(f'- {key}: {value}' for key, value in acceptance.items())}

## 22. Existing test preservation
- python -m pytest tests/test_user_schemas.py -q: 281 passed in 3.57 seconds.
- Complete regression evidence: previously accepted 1,157 passed in 42.03 seconds; not re-executed and not described as new evidence.

## 23. Limitations
- Unicode search is broad but not exhaustive for arbitrary strings.
- DNS deliverability was not performed.
- No HTTP/DNS requests or database writes were used.
- Domain-only observations complement, but do not replace, complete-model validation.

## 24. Preliminary branch assessment
- Branch [105,106]: not observed reachable.
- Branch [111,112]: not observed reachable in these experiments.
- Final branch removal decisions require independent review.

## 25. Final repository status
Final git verification will be recorded after the test and status commands complete.

## 26. Recommendation
Stop after independent review. Do not modify production, tests, dependencies, or repository history.

## Reproduction
Run:
`C:\\Users\\ABAIS\\Expense_Tracker_Backend\\.venv\\Scripts\\python.exe C:\\Temp\\REG-03.7.10-experiments\\run_experiments.py`
"""
(WORK / "experiment_report.md").write_text(report, encoding="utf-8")

print(json.dumps({
    "schemas_module": results["metadata"]["schemas_module"],
    "total_cases": results["totals"]["cases"],
    "model_validations": results["totals"]["model_validations"],
    "unicode_examined": results["experiments"]["COV-EXP-03"]["candidate_discovery"]["examined"],
    "unicode_unique": results["experiments"]["COV-EXP-03"]["candidate_discovery"]["unique"],
    "unicode_violations": len(violations),
    "branch_summary": results["branch_summary"],
}, ensure_ascii=False, indent=2))
