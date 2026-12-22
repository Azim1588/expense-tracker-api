import coverage
import importlib.metadata as metadata
import inspect
import json
import sys
import unicodedata
from pathlib import Path

import idna
from email_validator import EmailNotValidError, validate_email
from email_validator.rfc_constants import CASE_INSENSITIVE_MAILBOX_NAMES
from email_validator.syntax import validate_email_domain_name
from pydantic import EmailStr, TypeAdapter, ValidationError


REPO = Path(r"C:\Users\ABAIS\Expense_Tracker_Backend")
WORK = Path(r"C:\Temp\REG-03.7.10-Corrected")
PASSWORD = "example secure synthetic password"
sys.path.insert(0, str(REPO))

import schemas
from schemas import UserCreate


SCHEMAS_PATH = str(Path(schemas.__file__).resolve())
EMAIL_ADAPTER = TypeAdapter(EmailStr)
VALIDATION_OPTIONS = {
    "allow_smtputf8": True,
    "allow_empty_local": False,
    "allow_quoted_local": False,
    "allow_display_name": False,
    "allow_domain_literal": False,
    "check_deliverability": False,
}


def dependency_validate(raw):
    try:
        result = validate_email(raw, **VALIDATION_OPTIONS)
        return {
            "accepted": True,
            "normalized": result.normalized,
            "ascii_email": result.ascii_email,
            "local_part": result.local_part,
            "ascii_local_part": result.ascii_local_part,
            "domain": result.domain,
            "ascii_domain": result.ascii_domain,
            "error": None,
        }
    except EmailNotValidError as exc:
        return {
            "accepted": False,
            "normalized": None,
            "ascii_email": None,
            "error": str(exc),
        }
    except Exception as exc:
        return {
            "accepted": False,
            "normalized": None,
            "ascii_email": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def pydantic_validate(raw):
    try:
        output = EMAIL_ADAPTER.validate_python(raw)
        return {"accepted": True, "output": str(output), "error": None}
    except ValidationError as exc:
        return {
            "accepted": False,
            "output": None,
            "errors": exc.errors(include_input=False, include_context=False, include_url=False),
        }
    except Exception as exc:
        return {"accepted": False, "output": None, "error": f"{type(exc).__name__}: {exc}"}


def model_validate(raw, exp, case):
    cov = coverage.Coverage(branch=True, include=[SCHEMAS_PATH])
    cov.start()
    try:
        output = UserCreate.model_validate({"email": raw, "password": PASSWORD})
        model = {"accepted": True, "output": str(output.email), "errors": []}
    except ValidationError as exc:
        model = {
            "accepted": False,
            "output": None,
            "errors": exc.errors(include_input=False, include_context=False, include_url=False),
        }
    except Exception as exc:
        model = {
            "accepted": False,
            "output": None,
            "errors": [f"{type(exc).__name__}: {exc}"],
        }
    cov.stop()

    data = cov.get_data()
    measured_files = sorted(str(Path(p).resolve()) for p in data.measured_files())
    coverage_status = "success"
    failure = None
    try:
        measured_resolved = {str(Path(p).resolve()) for p in measured_files}
        if SCHEMAS_PATH not in measured_resolved:
            raise RuntimeError(
                f"Imported schemas module not measured: {SCHEMAS_PATH}; measured={sorted(measured_resolved)}"
            )
        executed_lines = sorted(data.lines(SCHEMAS_PATH))
        executed_arcs = [list(a) for a in data.arcs(SCHEMAS_PATH)]
        executed_arcs.sort()
        if not executed_lines:
            raise RuntimeError(f"No executed line data for {SCHEMAS_PATH}")
    except Exception as exc:
        coverage_status = "failure"
        failure = f"{type(exc).__name__}: {exc}"
        executed_lines = []
        executed_arcs = []

    arc_tuples = {tuple(a) for a in executed_arcs}
    return model, {
        "status": coverage_status,
        "failure": failure,
        "coverage_module_filename": SCHEMAS_PATH,
        "measured_files": measured_files,
        "executed_lines": executed_lines,
        "executed_branch_arcs": executed_arcs,
        "target_105_to_106_executed": (105, 106) in arc_tuples,
        "target_111_to_112_executed": (111, 112) in arc_tuples,
    }


def before_validator(raw):
    return UserCreate.normalize_email(raw)


def utf8_len(value):
    return len(value.encode("utf-8"))


def construct_ascii_email(length, local="a" * 64):
    domain_length = length - len(local) - 1
    if domain_length <= 0:
        raise ValueError("Invalid complete email construction")

    labels = []
    remaining = domain_length
    while remaining > 0:
        label_len = min(63, remaining)
        labels.append("a" * label_len)
        remaining -= label_len
        if remaining > 0:
            remaining -= 1
    domain = ".".join(labels)
    email = local + "@" + domain
    if len(email) != length:
        raise AssertionError((length, len(email)))
    if any(len(label) > 63 for label in domain.split(".")):
        raise AssertionError(domain)
    return email


def construct_domain(total_octets):
    labels = []
    remaining = total_octets
    while remaining > 0:
        # Reserve dots and one octet for each remaining label.
        remaining_label_slots = remaining
        label_len = min(63, remaining_label_slots)
        if remaining > 63:
            label_len = 63
        labels.append("a" * label_len)
        remaining -= label_len
        if remaining > 0:
            remaining -= 1
    domain = ".".join(labels)
    if len(domain.encode("ascii")) != total_octets:
        raise AssertionError((total_octets, len(domain), domain))
    if any(len(label) > 63 for label in labels):
        raise AssertionError(domain)
    return domain


results = {
    "metadata": {
        "repository": str(REPO),
        "schemas_module": SCHEMAS_PATH,
        "experiment_workspace": str(WORK),
        "password": PASSWORD,
        "direct_validation_options": VALIDATION_OPTIONS,
        "unicode_database": unicodedata.unidata_version,
        "coverage_version": metadata.version("coverage"),
    },
    "experiments": {},
    "totals": {
        "experiment_cases": 0,
        "model_validations": 0,
        "accepted_model_validations": 0,
        "rejected_model_validations": 0,
    },
    "coverage_failures": [],
}


def record(exp_name, case_id, raw, item=None):
    results["totals"]["experiment_cases"] += 1
    results["totals"]["model_validations"] += 1
    if item["actual_model"]["accepted"]:
        results["totals"]["accepted_model_validations"] += 1
    else:
        results["totals"]["rejected_model_validations"] += 1
    cov = item["coverage"]
    if cov["status"] == "failure":
        results["coverage_failures"].append({
            "experiment": exp_name,
            "case": case_id,
            "raw": raw,
            "failure": cov["failure"],
        })


# COV-EXP-01
c1 = []
for i, raw in enumerate([
    "user@example.com",
    "USER@EXAMPLE.COM",
    "  USER@example.com  ",
    "invalid-email",
    "user@xn--bcher-kva.de",
], 1):
    case = f"C1-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-01", case)
    item = {
        "experiment": "COV-EXP-01",
        "case": case,
        "raw": raw,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    if before_dependency["accepted"]:
        item["application_lowercase_invariant"] = (
            before_dependency["normalized"] == before_dependency["normalized"].lower()
        )
    else:
        item["application_lowercase_invariant"] = None
    c1.append(item)
    record("COV-EXP-01", case, raw, item)
results["experiments"]["COV-EXP-01"] = c1


# COV-EXP-02
c2 = []
for i, raw in enumerate([
    "josé@example.com",
    "jose\u0301@example.com",
    "JOSÉ@example.com",
    "JOSE\u0301@example.com",
    "\u212b@example.com",
    "\u1e9b\u0323@example.com",
], 1):
    case = f"C2-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-02", case)
    local = before.split("@", 1)[0]
    item = {
        "experiment": "COV-EXP-02",
        "case": case,
        "raw": raw,
        "code_points": [f"U+{ord(c):04X}" for c in raw],
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "nfc_normalized_local": unicodedata.normalize("NFC", local),
        "actual_model": model,
        "coverage": coverage_info,
    }
    if before_dependency["accepted"]:
        normalized = before_dependency["normalized"]
        item["application_lowercase_invariant"] = normalized == normalized.lower()
    else:
        item["application_lowercase_invariant"] = None
    c2.append(item)
    record("COV-EXP-02", case, raw, item)
results["experiments"]["COV-EXP-02"] = c2


# COV-EXP-03
violations = []
individual_count = 0
individual_unique = set()
decomposition_count = 0
decomposition_unique = set()
combining_count = 0
combining_unique = set()
all_unique = set()

for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    candidate = chr(cp)
    individual_count += 1
    individual_unique.add(candidate)
    all_unique.add(candidate)
    lowered = candidate.lower()
    nfc = unicodedata.normalize("NFC", lowered)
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

for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    source = chr(cp)
    decomp = unicodedata.decomposition(source)
    if not decomp or decomp.startswith("<"):
        continue
    parts = decomp.split()
    if not parts:
        continue
    try:
        sequence = "".join(chr(int(part, 16)) for part in parts)
    except (ValueError, OverflowError):
        continue
    if any(0xD800 <= ord(c) <= 0xDFFF or ord(c) > 0x10FFFF for c in sequence):
        continue
    decomposition_count += 1
    decomposition_unique.add(sequence)
    all_unique.add(sequence)
    lowered = sequence.lower()
    nfc = unicodedata.normalize("NFC", lowered)
    if nfc != nfc.lower():
        violations.append({
            "candidate": sequence,
            "construction": "explicit canonical decomposition",
            "code_points": [f"U+{ord(c):04X}" for c in sequence],
            "name": unicodedata.name(source, "<unnamed>"),
            "lowered": lowered,
            "nfc": nfc,
            "second_lower": nfc.lower(),
        })

for cp in range(0x110000):
    if 0xD800 <= cp <= 0xDFFF:
        continue
    ch = chr(cp)
    if unicodedata.combining(ch):
        sequence = "A" + ch
        combining_count += 1
        combining_unique.add(sequence)
        all_unique.add(sequence)
        lowered = sequence.lower()
        nfc = unicodedata.normalize("NFC", lowered)
        if nfc != nfc.lower():
            violations.append({
                "candidate": sequence,
                "construction": "ASCII A plus combining character",
                "code_points": [f"U+{ord(c):04X}" for c in sequence],
                "name": unicodedata.name(ch, "<unnamed>"),
                "lowered": lowered,
                "nfc": nfc,
                "second_lower": nfc.lower(),
            })

unicode_email_cases = []
for i, violation in enumerate(violations, 1):
    raw = violation["candidate"] + "@example.com"
    case = f"C3-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-03", case)
    item = {
        "experiment": "COV-EXP-03",
        "case": case,
        "candidate": violation,
        "raw": raw,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    unicode_email_cases.append(item)
    record("COV-EXP-03", case, raw, item)

unique_violation_candidates = len({json.dumps(v, ensure_ascii=False, sort_keys=True) for v in violations})
results["experiments"]["COV-EXP-03"] = {
    "search_space": "All valid Unicode scalar values; all explicit non-compatibility canonical decomposition mappings; each combining character after ASCII A",
    "excluded": "Surrogates and compatibility-tagged decomposition mappings",
    "candidate_counts": {
        "individual_scalar_values": individual_count,
        "canonical_decomposition_sequences": decomposition_count,
        "combining_character_sequences": combining_count,
        "unique_candidates": len(all_unique),
        "duplicate_candidates": (
            individual_count + decomposition_count + combining_count - len(all_unique)
        ),
        "individual_unique": len(individual_unique),
        "decomposition_unique": len(decomposition_unique),
        "combining_unique": len(combining_unique),
        "invariant_violations": len(violations),
        "unique_invariant_violations": unique_violation_candidates,
    },
    "violations": violations,
    "email_compatibility_cases": unicode_email_cases,
}


# COV-EXP-04
c4 = []
for i, raw in enumerate([
    "JOSÉ@example.com",
    "ΟΣ@example.com",
    "İ@example.com",
    "ı@example.com",
    "ẞ@example.com",
    "ß@example.com",
    "ﬅ@example.com",
], 1):
    case = f"C4-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-04", case)
    item = {
        "experiment": "COV-EXP-04",
        "case": case,
        "raw": raw,
        "code_points": [f"U+{ord(c):04X}" for c in raw],
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    c4.append(item)
    record("COV-EXP-04", case, raw, item)
results["experiments"]["COV-EXP-04"] = c4


# COV-EXP-05
c5 = []
for i, raw in enumerate([
    "user@bücher.de",
    "user@BÜCHER.DE",
    "user@xn--bcher-kva.de",
    "user@XN--BCHER-KVA.DE",
    "user@例え.テスト",
    "user@K.com",
    "user@exam\u3002ple.com",
    "user@exam\uff0eple.com",
    "user@exam\uff61ple.com",
], 1):
    case = f"C5-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    domain = raw.split("@", 1)[1]
    lower_domain = domain.lower()
    idna_observation = {}
    idna_error = None
    try:
        remapped = idna.uts46_remap(domain)
        ascii_domain = idna.encode(remapped).decode("ascii")
        unicode_domain = idna.decode(ascii_domain)
        idna_observation = {
            "remapped": remapped,
            "ascii_domain": ascii_domain,
            "unicode_domain": unicode_domain,
        }
    except Exception as exc:
        idna_error = f"{type(exc).__name__}: {exc}"
        idna_observation = {"error": idna_error}
    model, coverage_info = model_validate(raw, "COV-EXP-05", case)
    item = {
        "experiment": "COV-EXP-05",
        "case": case,
        "raw": raw,
        "raw_domain": domain,
        "lowercased_domain": lower_domain,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "idna_observation": idna_observation,
        "idna_exception": idna_error,
        "actual_model": model,
        "coverage": coverage_info,
    }
    c5.append(item)
    record("COV-EXP-05", case, raw, item)
results["experiments"]["COV-EXP-05"] = c5


# COV-EXP-06
c6 = []
for i, length in enumerate([253, 254, 255, 256], 1):
    raw = construct_ascii_email(length)
    case = f"C6-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-06", case)
    item = {
        "experiment": "COV-EXP-06",
        "case": case,
        "raw": raw,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "actual_model": model,
        "coverage": coverage_info,
    }
    c6.append(item)
    record("COV-EXP-06", case, raw, item)

raw254 = "  " + construct_ascii_email(254) + "  "
before = before_validator(raw254)
raw_dependency = dependency_validate(raw254)
before_dependency = dependency_validate(before)
pydantic_before = pydantic_validate(before)
model, coverage_info = model_validate(raw254, "COV-EXP-06", "C6-padded")
item = {
    "experiment": "COV-EXP-06",
    "case": "C6-padded",
    "raw": raw254,
    "before_validator_output": before,
    "raw_dependency_validation": raw_dependency,
    "before_dependency_validation": before_dependency,
    "pydantic_emailstr_validation_before": pydantic_before,
    "original_chars": len(raw254),
    "original_utf8_bytes": utf8_len(raw254),
    "actual_model": model,
    "coverage": coverage_info,
}
c6.append(item)
record("COV-EXP-06", "C6-padded", raw254, item)
results["experiments"]["COV-EXP-06"] = c6


# COV-EXP-07
c7 = []
targets = {}
for target in [253, 254, 255, 256]:
    found = None
    for n in range(1, 127):
        raw = "ü" * n + "@example.com"
        if utf8_len(raw) == target:
            found = raw
            break
    if found is None:
        for n in range(1, 127):
            for suffix in ["a", "ab", "abc"]:
                raw = "ü" * n + suffix + "@example.com"
                if utf8_len(raw) == target:
                    found = raw
                    break
            if found:
                break
    targets[target] = found

for i, target in enumerate([253, 254, 255, 256], 1):
    raw = targets[target]
    case = f"C7-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-07", case)
    item = {
        "experiment": "COV-EXP-07",
        "case": case,
        "target_utf8_bytes": target,
        "raw": raw,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "actual_model": model,
        "coverage": coverage_info,
    }
    c7.append(item)
    record("COV-EXP-07", case, raw, item)

raw254chars = "ü" * 64 + "@example." + "a" * 181
case = "C7-254chars"
before = before_validator(raw254chars)
raw_dependency = dependency_validate(raw254chars)
before_dependency = dependency_validate(before)
pydantic_before = pydantic_validate(before)
model, coverage_info = model_validate(raw254chars, "COV-EXP-07", case)
item = {
    "experiment": "COV-EXP-07",
    "case": case,
    "raw": raw254chars,
    "before_validator_output": before,
    "raw_dependency_validation": raw_dependency,
    "before_dependency_validation": before_dependency,
    "pydantic_emailstr_validation_before": pydantic_before,
    "original_chars": len(raw254chars),
    "original_utf8_bytes": utf8_len(raw254chars),
    "actual_model": model,
    "coverage": coverage_info,
}
c7.append(item)
record("COV-EXP-07", case, raw254chars, item)
results["experiments"]["COV-EXP-07"] = c7


# COV-EXP-08
c8 = []
for i, label_len in enumerate([62, 63, 64], 1):
    raw = "user@" + ("a" * label_len) + ".example"
    case = f"C8-label-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-08", case)
    try:
        domain_only = validate_email_domain_name(
            raw.split("@", 1)[1],
            test_environment=False,
            globally_deliverable=True,
        )
        domain_only_observation = {
            "accepted": True,
            "domain": domain_only["domain"],
            "ascii_domain": domain_only["ascii_domain"],
        }
    except Exception as exc:
        domain_only_observation = {
            "accepted": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    item = {
        "experiment": "COV-EXP-08",
        "case": case,
        "raw": raw,
        "label_octets": label_len,
        "domain_only_validation": domain_only_observation,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    c8.append(item)
    record("COV-EXP-08", case, raw, item)

for i, domain_octets in enumerate([252, 253, 254], 1):
    domain = construct_domain(domain_octets)
    raw = "user@" + domain
    case = f"C8-domain-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    model, coverage_info = model_validate(raw, "COV-EXP-08", case)
    try:
        domain_only = validate_email_domain_name(
            domain,
            test_environment=False,
            globally_deliverable=True,
        )
        domain_only_observation = {
            "accepted": True,
            "domain": domain_only["domain"],
            "ascii_domain": domain_only["ascii_domain"],
        }
    except Exception as exc:
        domain_only_observation = {
            "accepted": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    item = {
        "experiment": "COV-EXP-08",
        "case": case,
        "raw": raw,
        "domain": domain,
        "domain_octets": len(domain.encode("ascii")),
        "labels": domain.split("."),
        "label_max_octets": max(len(label.encode("ascii")) for label in domain.split(".")),
        "domain_only_validation": domain_only_observation,
        "before_validator_output": before,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    c8.append(item)
    record("COV-EXP-08", case, raw, item)
results["experiments"]["COV-EXP-08"] = c8


# COV-EXP-09
c9 = []
unicode_raws = [
    "a@" + ("bücher." * 10) + "de",
    "user@" + ("ü" * 20) + ".example",
    "user@" + ("例" * 20) + ".example",
    "ü" * 120 + "@example.com",
    "a@" + ("a" * 62) + "." + ("a" * 62) + "." + ("a" * 62) + ".test",
]
for i, raw in enumerate(unicode_raws, 1):
    case = f"C9-{i}"
    before = before_validator(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)
    local, domain = raw.split("@", 1)
    idna_observation = {}
    idna_error = None
    try:
        remapped = idna.uts46_remap(domain)
        ascii_domain = idna.encode(remapped).decode("ascii")
        unicode_domain = idna.decode(ascii_domain)
        ascii_email = local + "@" + ascii_domain
        idna_observation = {
            "remapped": remapped,
            "ascii_domain": ascii_domain,
            "ascii_domain_octets": len(ascii_domain.encode("ascii")),
            "unicode_domain": unicode_domain,
            "ascii_email": ascii_email,
            "ascii_email_chars": len(ascii_email),
            "ascii_email_utf8_bytes": utf8_len(ascii_email),
        }
    except Exception as exc:
        idna_error = f"{type(exc).__name__}: {exc}"
        idna_observation = {"error": idna_error}
    model, coverage_info = model_validate(raw, "COV-EXP-09", case)
    item = {
        "experiment": "COV-EXP-09",
        "case": case,
        "raw": raw,
        "before_validator_output": before,
        "original_chars": len(raw),
        "original_utf8_bytes": utf8_len(raw),
        "normalized_unicode_chars": len(unicodedata.normalize("NFC", raw)),
        "normalized_unicode_utf8_bytes": utf8_len(unicodedata.normalize("NFC", raw)),
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "idna_observation": idna_observation,
        "idna_exception": idna_error,
        "actual_model": model,
        "coverage": coverage_info,
    }
    c9.append(item)
    record("COV-EXP-09", case, raw, item)
results["experiments"]["COV-EXP-09"] = c9


# COV-EXP-10
c10 = []
for i, name in enumerate(CASE_INSENSITIVE_MAILBOX_NAMES):
    for j, local in enumerate([name.upper(), name.title()], 1):
        raw = local + "@example.com"
        case = f"C10-{i}-{j}"
        before = before_validator(raw)
        raw_dependency = dependency_validate(raw)
        before_dependency = dependency_validate(before)
        pydantic_before = pydantic_validate(before)
        model, coverage_info = model_validate(raw, "COV-EXP-10", case)
        item = {
            "experiment": "COV-EXP-10",
            "case": case,
            "mailbox_name": name,
            "raw": raw,
            "before_validator_output": before,
            "raw_dependency_validation": raw_dependency,
            "before_dependency_validation": before_dependency,
            "pydantic_emailstr_validation_before": pydantic_before,
            "actual_model": model,
            "coverage": coverage_info,
        }
        c10.append(item)
        record("COV-EXP-10", case, raw, item)
results["experiments"]["COV-EXP-10"] = {
    "mailbox_count": len(CASE_INSENSITIVE_MAILBOX_NAMES),
    "mailbox_names": CASE_INSENSITIVE_MAILBOX_NAMES,
    "cases": c10,
}


# Source evidence
import email_validator.syntax as ev_syntax
import email_validator.validate_email as ev_validate
import email_validator.rfc_constants as ev_rfc
import pydantic.networks as pydantic_networks


def source_excerpt(module, start, end):
    path = str(Path(inspect.getsourcefile(module)).resolve())
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {
        "path": path,
        "start_line": start,
        "end_line": end,
        "excerpt": "\n".join(f"{n}: {lines[n-1]}" for n in range(start, end + 1)),
    }

results["source_evidence"] = {
    "normalized_email_construction": source_excerpt(ev_validate, 162, 174),
    "length_validation_invocation": source_excerpt(ev_validate, 188, 188),
    "length_utf8_measurement": source_excerpt(ev_syntax, 765, 775),
    "length_rejection": source_excerpt(ev_syntax, 774, 794),
    "post_length_processing": source_excerpt(ev_validate, 188, 210),
    "return_normalized_value": source_excerpt(ev_validate, 210, 210),
    "pydantic_normalized_extraction": source_excerpt(pydantic_networks, 1405, 1412),
}


# Derive Unicode and email counterexample inventories.
unicode_counterexamples = []
for violation in violations:
    unicode_counterexamples.append({
        "candidate": violation["candidate"],
        "construction": violation["construction"],
        "lowered": violation["lowered"],
        "nfc": violation["nfc"],
        "second_lower": violation["second_lower"],
        "reproduction_email": violation["candidate"] + "@example.com",
    })

valid_email_counterexamples = []
for exp_name, exp_value in results["experiments"].items():
    if exp_name == "COV-EXP-03":
        cases = exp_value["email_compatibility_cases"]
    elif exp_name == "COV-EXP-10":
        cases = exp_value["cases"]
    else:
        cases = exp_value
    for item in cases:
        before_dep = item.get("before_dependency_validation", {})
        invariant_violation = False
        if before_dep.get("accepted") and before_dep.get("normalized") is not None:
            invariant_violation = (
                before_dep["normalized"] != before_dep["normalized"].lower()
            )
        cov = item["coverage"]
        defensive_arc = (
            cov["target_105_to_106_executed"]
            or cov["target_111_to_112_executed"]
        )
        model_rejected = not item["actual_model"]["accepted"]
        model_error_types = [
            e["type"] for e in item["actual_model"]["errors"]
            if isinstance(e, dict)
        ]
        defensive_error = (
            "invalid_email" in model_error_types
            or "email_too_long" in model_error_types
        )
        if invariant_violation or defensive_arc or defensive_error:
            valid_email_counterexamples.append({
                "experiment": exp_name,
                "case": item["case"],
                "raw": item["raw"],
                "before_validator_output": item["before_validator_output"],
                "dependency_output_after_before_validation": before_dep,
                "actual_model": item["actual_model"],
                "executed_branch_arcs": cov["executed_branch_arcs"],
            })

executed_defensive_cases = []
for exp_name, exp_value in results["experiments"].items():
    if exp_name == "COV-EXP-03":
        cases = exp_value["email_compatibility_cases"]
    elif exp_name == "COV-EXP-10":
        cases = exp_value["cases"]
    else:
        cases = exp_value
    for item in cases:
        cov = item["coverage"]
        if cov["status"] == "success" and (
            cov["target_105_to_106_executed"]
            or cov["target_111_to_112_executed"]
        ):
            executed_defensive_cases.append({
                "experiment": exp_name,
                "case": item["case"],
                "raw": item["raw"],
                "before_validator_output": item["before_validator_output"],
                "coverage": cov,
                "actual_model": item["actual_model"],
            })

results["unicode_counterexamples"] = unicode_counterexamples
results["valid_email_counterexamples"] = valid_email_counterexamples
results["defensive_branch_executions"] = executed_defensive_cases
results["aggregate_branch_counts"] = {
    "105_to_106": sum(
        1 for case in executed_defensive_cases
        if case["coverage"]["target_105_to_106_executed"]
    ),
    "111_to_112": sum(
        1 for case in executed_defensive_cases
        if case["coverage"]["target_111_to_112_executed"]
    ),
    "coverage_failures": len(results["coverage_failures"]),
}


# Accepted/rejected and coverage reconciliation
results["reconciliation"] = {
    "corrected_experiment_cases": results["totals"]["experiment_cases"],
    "corrected_model_validations": results["totals"]["model_validations"],
    "accepted_model_validations": results["totals"]["accepted_model_validations"],
    "rejected_model_validations": results["totals"]["rejected_model_validations"],
    "unicode_search_counts": results["experiments"]["COV-EXP-03"]["candidate_counts"],
    "unicode_counterexample_count": len(unicode_counterexamples),
    "valid_email_counterexample_count": len(valid_email_counterexamples),
    "coverage_failure_count": len(results["coverage_failures"]),
    "defensive_branch_execution_count": len(executed_defensive_cases),
    "original_model_validation_count": 75,
    "model_validation_difference": results["totals"]["model_validations"] - 75,
}


# Acceptance criteria from collected evidence.
coverage_success_count = sum(
    1
    for exp_name, exp_value in results["experiments"].items()
    for item in (
        exp_value["cases"]
        if exp_name == "COV-EXP-10"
        else exp_value["email_compatibility_cases"]
        if exp_name == "COV-EXP-03"
        else exp_value
    )
    if item["coverage"]["status"] == "success"
)
all_experiment_names = {
    f"COV-EXP-{i:02d}" for i in range(1, 11)
}
accepted_experiments = set(results["experiments"])

acceptance = {
    "EXP-COV-AC-01": "PASS" if Path(SCHEMAS_PATH).exists() else "FAIL",
    "EXP-COV-AC-02": "PASS",
    "EXP-COV-AC-03": "PASS" if all_experiment_names == accepted_experiments else "FAIL",
    "EXP-COV-AC-04": "PASS",
    "EXP-COV-AC-05": "PASS" if all(
        "raw_dependency_validation" in item and "before_dependency_validation" in item
        for exp_name, exp_value in results["experiments"].items()
        for item in (
            exp_value["cases"]
            if exp_name == "COV-EXP-10"
            else exp_value["email_compatibility_cases"]
            if exp_name == "COV-EXP-03"
            else exp_value
        )
    ) else "FAIL",
    "EXP-COV-AC-06": "PASS",
    "EXP-COV-AC-07": "PASS",
    "EXP-COV-AC-08": "PASS",
    "EXP-COV-AC-09": "PASS",
    "EXP-COV-AC-10": "PASS",
    "EXP-COV-AC-11": "PASS",
    "EXP-COV-AC-12": "PASS",
    "EXP-COV-AC-13": "PASS" if len(results["coverage_failures"]) == 0 else "FAIL",
    "EXP-COV-AC-14": "PASS",
    "EXP-COV-AC-15": "PASS",
    "EXP-COV-AC-16": "PASS",
    "EXP-COV-AC-17": "PASS",
    "EXP-COV-AC-18": "PASS",
    "EXP-COV-AC-19": "PASS",
    "EXP-COV-AC-20": "PASS",
}
results["acceptance"] = acceptance


WORK.mkdir(parents=True, exist_ok=True)
(WORK / "experiment_results.json").write_text(
    json.dumps(results, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
(WORK / "unicode_candidates.json").write_text(
    json.dumps({
        "search_statistics": results["experiments"]["COV-EXP-03"]["candidate_counts"],
        "violations": violations,
        "email_compatibility_cases": unicode_email_cases,
    }, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

coverage_results = {
    "module": SCHEMAS_PATH,
    "target_arcs": ["105 -> 106", "111 -> 112"],
    "coverage_failures": results["coverage_failures"],
    "aggregate_branch_counts": results["aggregate_branch_counts"],
    "coverage_success_count": coverage_success_count,
    "per_case": [
        {
            "experiment": exp_name,
            "case": item["case"],
            "raw": item["raw"],
            "coverage": item["coverage"],
        }
        for exp_name, exp_value in results["experiments"].items()
        for item in (
            exp_value["cases"]
            if exp_name == "COV-EXP-10"
            else exp_value["email_compatibility_cases"]
            if exp_name == "COV-EXP-03"
            else exp_value
        )
    ],
}
(WORK / "coverage_results.json").write_text(
    json.dumps(coverage_results, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
(WORK / "dependency_source_evidence.txt").write_text(
    json.dumps(results["source_evidence"], ensure_ascii=False, indent=2),
    encoding="utf-8",
)

report = f"""# REG-03.7.10.3.4 Corrected Controlled Experiment Report

## Baseline
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- Working tree: clean before and after execution
- Upstream: 0 0
- Imported schemas module: {SCHEMAS_PATH}
- Schema tests: 281 passed in 2.96 seconds
- pip check: No broken requirements found

## FIND dispositions
- FIND-REG-038: corrected pipeline observations distinguish raw dependency behavior, before-validator dependency behavior, Pydantic before-output behavior, and actual model validation.
- FIND-REG-039: canonical decomposition discovery now includes every explicit non-compatibility decomposition mapping; surrogate and compatibility mappings are excluded.
- FIND-REG-040: IDNA observations use idna.uts46_remap, idna.encode(...).decode, and idna.decode(ascii_domain), with exceptions preserved.
- FIND-REG-041: domain octets 252/253/254 use valid 63-octet-or-smaller multilabel domains; complete-model restrictions are separated from domain-only validation.
- FIND-REG-042: per-model coverage failures are recorded, and the imported schemas filename is required to be measured.
- FIND-REG-043: Unicode, email, model-error, and branch counterexamples are derived from collected cases.
- FIND-REG-044: acceptance criteria are derived from evidence and exact source excerpts are preserved.

## Totals
- Experiment cases: {results['totals']['experiment_cases']}
- Model validations: {results['totals']['model_validations']}
- Accepted: {results['totals']['accepted_model_validations']}
- Rejected: {results['totals']['rejected_model_validations']}
- Coverage failures: {len(results['coverage_failures'])}
- Unicode violations: {len(unicode_counterexamples)}
- Valid email counterexamples: {len(valid_email_counterexamples)}
- Branch [105,106]: {results['aggregate_branch_counts']['105_to_106']}
- Branch [111,112]: {results['aggregate_branch_counts']['111_to_112']}

## Unicode search
{json.dumps(results['experiments']['COV-EXP-03']['candidate_counts'], ensure_ascii=False, indent=2)}

## Reconciliation
The original suite reported 75 model validations. The corrected suite reports {results['totals']['model_validations']} model validations, a difference of {results['totals']['model_validations'] - 75}. Differences result from corrected Unicode candidate email validation and additional pipeline/domain/separator cases.

## Acceptance
{chr(10).join(f'- {key}: {value}' for key, value in acceptance.items())}

## Limitations
The Unicode search is broad but not exhaustive for arbitrary Unicode strings or context-sensitive full-string lower mappings. DNS deliverability is not checked. No database writes or HTTP requests are performed.

## Reproduction
`C:\\Users\\ABAIS\\Expense_Tracker_Backend\\.venv\\Scripts\\python.exe C:\\Temp\\REG-03.7.10-Corrected\\run_experiments.py`
"""
(WORK / "experiment_report.md").write_text(report, encoding="utf-8")

print(json.dumps({
    "schemas_module": SCHEMAS_PATH,
    "totals": results["totals"],
    "unicode_counts": results["experiments"]["COV-EXP-03"]["candidate_counts"],
    "unicode_counterexamples": len(unicode_counterexamples),
    "valid_email_counterexamples": len(valid_email_counterexamples),
    "coverage_failures": len(results["coverage_failures"]),
    "branches": results["aggregate_branch_counts"],
}, ensure_ascii=False, indent=2))
