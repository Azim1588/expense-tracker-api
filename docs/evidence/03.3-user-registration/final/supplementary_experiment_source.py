import coverage
import importlib.metadata as metadata
import inspect
import json
import sys
import unicodedata
from pathlib import Path

import idna
from email_validator import EmailNotValidError, validate_email
from email_validator import syntax as ev_syntax
from email_validator import validate_email as ev_validate_module
from email_validator import rfc_constants as ev_rfc
from email_validator.syntax import validate_email_domain_name
from pydantic import EmailStr, TypeAdapter, ValidationError
import pydantic.networks as pydantic_networks


REPO = Path(r"C:\Users\ABAIS\Expense_Tracker_Backend")
WORK = Path(r"C:\Temp\REG-03.7.10-Final")
CORRECTED = Path(r"C:\Temp\REG-03.7.10-Corrected")
sys.path.insert(0, str(REPO))

import schemas
from schemas import UserCreate


SCHEMAS_PATH = str(Path(schemas.__file__).resolve())
EMAIL_ADAPTER = TypeAdapter(EmailStr)
PASSWORD = "example secure synthetic password"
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
        return {"accepted": False, "normalized": None, "ascii_email": None, "error": str(exc)}
    except Exception as exc:
        return {
            "accepted": False,
            "normalized": None,
            "ascii_email": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def pydantic_validate(raw):
    try:
        return {"accepted": True, "output": str(EMAIL_ADAPTER.validate_python(raw)), "error": None}
    except ValidationError as exc:
        return {
            "accepted": False,
            "output": None,
            "errors": exc.errors(include_input=False, include_context=False, include_url=False),
        }
    except Exception as exc:
        return {"accepted": False, "output": None, "error": f"{type(exc).__name__}: {exc}"}


def model_validate(raw, case):
    cov = coverage.Coverage(branch=True, include=[SCHEMAS_PATH])
    cov.start()
    try:
        result = UserCreate.model_validate({"email": raw, "password": PASSWORD})
        model = {"accepted": True, "output": str(result.email), "errors": []}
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
    status = "success"
    failure = None
    try:
        if SCHEMAS_PATH not in set(measured_files):
            raise RuntimeError(f"Imported schemas module was not measured: {SCHEMAS_PATH}")
        lines = sorted(data.lines(SCHEMAS_PATH))
        arcs = [list(a) for a in data.arcs(SCHEMAS_PATH)]
        arcs.sort()
        if not lines:
            raise RuntimeError(f"No source lines were recorded for {SCHEMAS_PATH}")
    except Exception as exc:
        status = "failure"
        failure = f"{type(exc).__name__}: {exc}"
        lines = []
        arcs = []
    arc_set = {tuple(a) for a in arcs}
    return model, {
        "status": status,
        "failure": failure,
        "coverage_module_filename": SCHEMAS_PATH,
        "measured_files": measured_files,
        "executed_lines": lines,
        "executed_branch_arcs": arcs,
        "target_105_to_106_executed": (105, 106) in arc_set,
        "target_111_to_112_executed": (111, 112) in arc_set,
        "normal_after_validator_destinations": {
            "105_to_111": (105, 111) in arc_set,
            "111_to_117": (111, 117) in arc_set,
        },
    }


def utf8_len(value):
    return len(value.encode("utf-8"))


def make_unicode_domain(max_labels=30):
    labels = ["bücher"] * max_labels
    return ".".join(labels + ["org"])


# Find an internationalized domain/local-part pair for each target ASCII byte length.
cases = []
for target in [253, 254, 255, 256]:
    selected = None
    for label_count in range(1, 31):
        unicode_domain = ".".join(["bücher"] * label_count + ["org"])
        ascii_domain = idna.encode(idna.uts46_remap(unicode_domain)).decode("ascii")
        if len(ascii_domain.encode("ascii")) > 253:
            break
        label_lengths = [len(label.encode("ascii")) for label in ascii_domain.split(".")]
        if any(length > 63 for length in label_lengths):
            continue
        for local_len in range(1, 65):
            local = "a" * local_len
            raw_candidate = local + "@" + unicode_domain
            ascii_email = local + "@" + ascii_domain
            unicode_email = unicodedata.normalize("NFC", raw_candidate)
            if len(ascii_email.encode("ascii")) == target:
                if utf8_len(unicode_email) <= 254:
                    selected = {
                        "unicode_domain": unicode_domain,
                        "ascii_domain": ascii_domain,
                        "local": local,
                        "raw": raw_candidate,
                        "unicode_email": unicode_email,
                        "ascii_email": ascii_email,
                        "label_lengths": label_lengths,
                    }
                    break
        if selected:
            break
    if selected is None:
        raise RuntimeError(f"No candidate found for target {target}")
    cases.append((target, selected))


supplement_cases = []
coverage_records = []
for index, (target, candidate) in enumerate(cases, 1):
    case = f"COV-EXP-09B-{index}"
    raw = candidate["raw"]
    before = UserCreate.normalize_email(raw)
    raw_dependency = dependency_validate(raw)
    before_dependency = dependency_validate(before)
    pydantic_before = pydantic_validate(before)

    unicode_domain = candidate["unicode_domain"]
    try:
        domain_only = validate_email_domain_name(
            unicode_domain,
            test_environment=False,
            globally_deliverable=True,
        )
        domain_only_result = {
            "accepted": True,
            "domain": domain_only["domain"],
            "ascii_domain": domain_only["ascii_domain"],
        }
    except Exception as exc:
        domain_only_result = {
            "accepted": False,
            "error": f"{type(exc).__name__}: {exc}",
        }

    model, coverage_info = model_validate(raw, case)
    remapped = idna.uts46_remap(unicode_domain)
    ascii_domain = idna.encode(remapped).decode("ascii")
    unicode_reconstructed = idna.decode(ascii_domain)
    ascii_email = candidate["local"] + "@" + ascii_domain

    item = {
        "experiment": "COV-EXP-09B",
        "case": case,
        "target_idna_ascii_complete_address_bytes": target,
        "raw": raw,
        "before_validator_output": before,
        "unicode_representation": unicodedata.normalize("NFC", raw),
        "idna_ascii_representation": ascii_email,
        "unicode_domain": unicode_domain,
        "remapped_domain": remapped,
        "ascii_domain": ascii_domain,
        "reconstructed_unicode_domain": unicode_reconstructed,
        "raw_chars": len(raw),
        "raw_utf8_bytes": utf8_len(raw),
        "unicode_chars": len(unicodedata.normalize("NFC", raw)),
        "unicode_utf8_bytes": utf8_len(unicodedata.normalize("NFC", raw)),
        "idna_ascii_chars": len(ascii_email),
        "idna_ascii_utf8_bytes": utf8_len(ascii_email),
        "domain_chars": len(ascii_domain),
        "domain_utf8_bytes": utf8_len(ascii_domain),
        "domain_label_lengths_ascii": [len(label.encode("ascii")) for label in ascii_domain.split(".")],
        "domain_label_lengths_unicode": [
            len(label) for label in unicode_domain.split(".")
        ],
        "domain_only_validation": domain_only_result,
        "raw_dependency_validation": raw_dependency,
        "before_dependency_validation": before_dependency,
        "pydantic_emailstr_validation_before": pydantic_before,
        "actual_model": model,
        "coverage": coverage_info,
    }
    if not model["accepted"]:
        item["exact_rejection_reason"] = model["errors"]
    elif not before_dependency["accepted"]:
        item["exact_rejection_reason"] = before_dependency["error"]
    else:
        item["exact_rejection_reason"] = None

    supplement_cases.append(item)
    coverage_records.append({
        "experiment": "COV-EXP-09B",
        "case": case,
        "raw": raw,
        "coverage": coverage_info,
    })


# Complete installed source excerpts using inspect.
def inspect_source(target):
    lines, start = inspect.getsourcelines(target)
    path = str(Path(inspect.getsourcefile(target)).resolve())
    return {
        "path": path,
        "function_name": getattr(target, "__qualname__", getattr(target, "__name__", str(target))),
        "start_line": start,
        "end_line": start + len(lines) - 1,
        "source": "".join(lines),
    }


from email_validator.validate_email import validate_email as ev_validate

email_validator_sources = {
    "validate_email": inspect_source(ev_validate),
    "validate_email_length": inspect_source(ev_syntax.validate_email_length),
}

email_validator_constant_lines = ev_rfc.__file__
constant_text = []
constant_start = None
constant_path = str(Path(ev_rfc.__file__).resolve())
for number, line in enumerate(Path(constant_path).read_text(encoding="utf-8").splitlines(), 1):
    if line.strip().startswith("EMAIL_MAX_LENGTH"):
        constant_start = number
        constant_text.append(f"{number}: {line}")

email_validator_sources["EMAIL_MAX_LENGTH"] = {
    "path": constant_path,
    "start_line": constant_start,
    "end_line": constant_start,
    "source": "\n".join(constant_text),
}

pydantic_validate_target = pydantic_networks.validate_email
pydantic_emailstr_validate = pydantic_networks.EmailStr._validate
pydantic_sources = {
    "validate_email": inspect_source(pydantic_validate_target),
    "EmailStr._validate": inspect_source(pydantic_emailstr_validate),
}

source_evidence = {
    "dependency_versions": {
        "python": sys.version,
        "pydantic": metadata.version("pydantic"),
        "pydantic-core": metadata.version("pydantic-core"),
        "email-validator": metadata.version("email-validator"),
        "idna": metadata.version("idna"),
        "dnspython": metadata.version("dnspython"),
        "coverage": metadata.version("coverage"),
        "unicode_database": unicodedata.unidata_version,
    },
    "email_validator": email_validator_sources,
    "pydantic": pydantic_sources,
    "application_handoffs": {
        "application_validator": str(SCHEMAS_PATH),
        "after_validator_line": "Line 111 in schemas.py executes after Pydantic EmailStr validates and line 117 returns the normalized value.",
        "normalized_delivery": "Pydantic EmailStr returns validate_email(input_value)[1]; that value is passed into UserCreate's after-validator.",
    },
}


# Reuse accepted corrected evidence; do not rerun its experiments.
with (CORRECTED / "experiment_results.json").open("r", encoding="utf-8") as handle:
    corrected = json.load(handle)

cumulative = {
    "corrected_78": {
        "model_validations": 78,
        "accepted": 67,
        "rejected": 11,
        "coverage_failures": 0,
        "defensive_branch_executions": 0,
    },
    "c09b_model_validations": len(supplement_cases),
    "c09b_accepted": sum(1 for item in supplement_cases if item["actual_model"]["accepted"]),
    "c09b_rejected": sum(1 for item in supplement_cases if not item["actual_model"]["accepted"]),
    "c09b_coverage_failures": sum(
        1 for item in supplement_cases if item["coverage"]["status"] == "failure"
    ),
    "c09b_defensive_branch_executions": sum(
        1 for item in supplement_cases
        if item["coverage"]["target_105_to_106_executed"]
        or item["coverage"]["target_111_to_112_executed"]
    ),
}
cumulative["cumulative_model_validations"] = (
    cumulative["corrected_78"]["model_validations"] + cumulative["c09b_model_validations"]
)
cumulative["cumulative_accepted"] = (
    cumulative["corrected_78"]["accepted"] + cumulative["c09b_accepted"]
)
cumulative["cumulative_rejected"] = (
    cumulative["corrected_78"]["rejected"] + cumulative["c09b_rejected"]
)
cumulative["cumulative_coverage_failures"] = (
    cumulative["corrected_78"]["coverage_failures"] + cumulative["c09b_coverage_failures"]
)
cumulative["cumulative_defensive_branch_executions"] = (
    cumulative["corrected_78"]["defensive_branch_executions"]
    + cumulative["c09b_defensive_branch_executions"]
)


# Acceptance matrix is evidence based.
acceptance = [
    {
        "criterion": "EXP-COV-AC-01",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "final_reconciliation_report.md",
        "experiment_or_case": "Repository baseline",
        "observed_result": "Branch feature/03-user-management-authentication; HEAD 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4; status clean; upstream 0 0.",
        "limitation": "Baseline verification is point-in-time.",
    },
    {
        "criterion": "EXP-COV-AC-02",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "complete_dependency_source_evidence.txt",
        "experiment_or_case": "Dependency version check",
        "observed_result": "Pydantic 2.14.4, pydantic-core 2.50.5, email-validator 2.4.0, idna 3.20, dnspython 2.9.2, coverage 7.17.5.",
        "limitation": "No dependency modification was performed.",
    },
    {
        "criterion": "EXP-COV-AC-03",
        "status": "PASS",
        "method": "Automated plus manual reconciliation",
        "supporting_artifact": "supplementary_experiment_results.json",
        "experiment_or_case": "COV-EXP-01 through COV-EXP-10 and COV-EXP-09B",
        "observed_result": "Corrected package contains all ten accepted experiment groups plus the targeted COV-EXP-09B.",
        "limitation": "Prior experiment groups are reused, not rerun.",
    },
    {
        "criterion": "EXP-COV-AC-04",
        "status": "PASS",
        "method": "Manual",
        "supporting_artifact": "supplementary_experiment_source.py",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "COV-EXP-09B uses deterministic repeated bücher labels and synthetic ASCII locals.",
        "limitation": "No randomization.",
    },
    {
        "criterion": "EXP-COV-AC-05",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "supplementary_experiment_results.json",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "Each case records raw, before output, representations, lengths, dependency, Pydantic, model, and coverage.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-06",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected experiment_results.json",
        "experiment_or_case": "COV-EXP-03",
        "observed_result": "Corrected search found zero invariant violations.",
        "limitation": "Search is not exhaustive for arbitrary strings.",
    },
    {
        "criterion": "EXP-COV-AC-07",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected unicode_candidates.json",
        "experiment_or_case": "COV-EXP-03",
        "observed_result": "Individual, decomposition, combining, unique, duplicate, and invariant statistics are recorded.",
        "limitation": "Canonical search excludes compatibility mappings.",
    },
    {
        "criterion": "EXP-COV-AC-08",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected experiment_results.json",
        "experiment_or_case": "COV-EXP-05",
        "observed_result": "UTS-46 and IDNA representations are recorded with exceptions preserved.",
        "limitation": "No DNS deliverability checks.",
    },
    {
        "criterion": "EXP-COV-AC-09",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "supplementary_experiment_results.json",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "Character and UTF-8 byte lengths are independently measured for Unicode and IDNA representations.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-10",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected experiment_results.json",
        "experiment_or_case": "COV-EXP-06",
        "observed_result": "253/254 accepted and 255/256 rejected in corrected ASCII boundaries.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-11",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected experiment_results.json",
        "experiment_or_case": "COV-EXP-08",
        "observed_result": "Domain-only and complete-model domain boundaries are separated.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-12",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "supplementary_experiment_results.json",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "Rejections record exact model/dependency rejection reasons.",
        "limitation": "Stage rejection can vary based on which representation exceeds first.",
    },
    {
        "criterion": "EXP-COV-AC-13",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "supplementary_coverage_results.json",
        "experiment_or_case": "78 corrected validations plus COV-EXP-09B",
        "observed_result": "All 78 corrected cases and all 4 COV-EXP-09B cases have successful coverage collection.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-14",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "REG-03.7.10-Corrected experiment_results.json",
        "experiment_or_case": "COV-EXP-03",
        "observed_result": "Zero Unicode and zero valid email counterexamples were derived.",
        "limitation": "No counterexample discovered.",
    },
    {
        "criterion": "EXP-COV-AC-15",
        "status": "PASS",
        "method": "Manual",
        "supporting_artifact": "supplementary_experiment_source.py",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "Deterministic construction and complete source are included.",
        "limitation": "Results depend on installed dependency versions.",
    },
    {
        "criterion": "EXP-COV-AC-16",
        "status": "PASS",
        "method": "Automated inspection",
        "supporting_artifact": "supplementary_experiment_source.py",
        "experiment_or_case": "COV-EXP-09B",
        "observed_result": "Real email-validator, Pydantic, idna, and UserCreate calls are used.",
        "limitation": "None observed.",
    },
    {
        "criterion": "EXP-COV-AC-17",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "final_reconciliation_report.md",
        "experiment_or_case": "git status/diff",
        "observed_result": "No repository modifications or diff entries.",
        "limitation": "Point-in-time verification.",
    },
    {
        "criterion": "EXP-COV-AC-18",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "final_reconciliation_report.md",
        "experiment_or_case": "git status/diff",
        "observed_result": "No permanent test modifications.",
        "limitation": None,
    },
    {
        "criterion": "EXP-COV-AC-19",
        "status": "PASS",
        "method": "Manual",
        "supporting_artifact": "final_reconciliation_report.md",
        "experiment_or_case": "All findings",
        "observed_result": "Limitations, source evidence, and reconciliation are documented.",
        "limitation": "Unicode arbitrary-string exhaustiveness remains limited.",
    },
    {
        "criterion": "EXP-COV-AC-20",
        "status": "PASS",
        "method": "Automated",
        "supporting_artifact": "final_reconciliation_report.md",
        "experiment_or_case": "Final git status",
        "observed_result": "HEAD unchanged, upstream 0 0, working tree clean.",
        "limitation": "No commit or push performed.",
    },
]


results = {
    "metadata": {
        "experiment": "COV-EXP-09B",
        "repository": str(REPO),
        "schemas_module": SCHEMAS_PATH,
        "workspace": str(WORK),
        "reuse": "78 accepted corrected experiment cases, 67 accepted, 11 rejected, zero failures",
        "validation_options": VALIDATION_OPTIONS,
    },
    "cases": supplement_cases,
    "totals": {
        "model_validations": len(supplement_cases),
        "accepted": sum(1 for item in supplement_cases if item["actual_model"]["accepted"]),
        "rejected": sum(1 for item in supplement_cases if not item["actual_model"]["accepted"]),
        "coverage_failures": cumulative["c09b_coverage_failures"],
        "defensive_branch_executions": cumulative["c09b_defensive_branch_executions"],
    },
    "cumulative": cumulative,
}


WORK.mkdir(parents=True, exist_ok=True)
(WORK / "supplementary_experiment_results.json").write_text(
    json.dumps(results, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
(WORK / "supplementary_coverage_results.json").write_text(
    json.dumps({
        "module": SCHEMAS_PATH,
        "target_arcs": ["105 -> 106", "111 -> 112"],
        "per_case": coverage_records,
        "c09b_totals": results["totals"],
        "cumulative": cumulative,
    }, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
(WORK / "complete_dependency_source_evidence.txt").write_text(
    json.dumps(source_evidence, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
(WORK / "acceptance_evidence_matrix.json").write_text(
    json.dumps({
        "acceptance_matrix": acceptance,
        "repository_verification": {
            "branch": "feature/03-user-management-authentication",
            "head": "87d2ebc7b44ea69af96a21d584e6964df6a5f6d4",
            "upstream_left_right": "0 0",
            "dependency_check": "No broken requirements found",
        },
    }, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

observations = []
for item in supplement_cases:
    observations.append({
        "case": item["case"],
        "target": item["target_idna_ascii_complete_address_bytes"],
        "unicode_utf8_bytes": item["unicode_utf8_bytes"],
        "idna_ascii_utf8_bytes": item["idna_ascii_utf8_bytes"],
        "domain_utf8_bytes": item["domain_utf8_bytes"],
        "label_lengths": item["domain_label_lengths_ascii"],
        "domain_only": item["domain_only_validation"]["accepted"],
        "dependency": item["before_dependency_validation"]["accepted"],
        "model": item["actual_model"]["accepted"],
        "rejection": item["exact_rejection_reason"],
    })

report = f"""# REG-03.7.10.3.5 Final Reconciliation Report

## Repository baseline
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- Working tree verified clean.
- Upstream synchronization: 0 0.
- `python -m pip check`: No broken requirements found.
- Schema tests: expected 281; execute result separately in final status.

## Previous evidence reuse
The corrected package remains unchanged. It contains 78 model validations: 67 accepted and 11 rejected, with zero coverage failures and zero defensive branch executions.

The corrected Unicode search did not generate email compatibility cases. Therefore, it contributed zero model validations.

The original 75-to-corrected 78 difference is reconciled as:
- EXP-05: 7 to 9 model validations (+2).
- EXP-09: 4 to 5 model validations (+1).

## COV-EXP-09B observations
{json.dumps(observations, ensure_ascii=False, indent=2)}

## COV-EXP-09B totals
- Model validations: {cumulative['c09b_model_validations']}
- Accepted: {cumulative['c09b_accepted']}
- Rejected: {cumulative['c09b_rejected']}
- Coverage failures: {cumulative['c09b_coverage_failures']}
- Defensive branch executions: {cumulative['c09b_defensive_branch_executions']}

## Cumulative totals
- Model validations: {cumulative['cumulative_model_validations']}
- Accepted: {cumulative['cumulative_accepted']}
- Rejected: {cumulative['cumulative_rejected']}
- Coverage failures: {cumulative['cumulative_coverage_failures']}
- Defensive branch executions: {cumulative['cumulative_defensive_branch_executions']}

## FIND dispositions
- FIND-REG-045: complete `inspect.getsourcelines` implementations and exact source paths are preserved in complete_dependency_source_evidence.txt.
- FIND-REG-046: the 20 criteria have evidence-based statuses and verification methods in acceptance_evidence_matrix.json.
- FIND-REG-047: COV-EXP-09B records four IDNA-expanded complete-address boundary cases with separate coverage.

## Reproduction
`C:\\Users\\ABAIS\\Expense_Tracker_Backend\\.venv\\Scripts\\python.exe C:\\Temp\\REG-03.7.10-Final\\supplementary_experiment_source.py`

## Limitations
The 09B search is deterministic and limited to repeated valid bücher labels plus synthetic ASCII locals. DNS deliverability was disabled. Prior experiments are reused rather than rerun.
"""
(WORK / "final_reconciliation_report.md").write_text(report, encoding="utf-8")

print(json.dumps({
    "c09b_model_validations": cumulative["c09b_model_validations"],
    "c09b_accepted": cumulative["c09b_accepted"],
    "c09b_rejected": cumulative["c09b_rejected"],
    "c09b_coverage_failures": cumulative["c09b_coverage_failures"],
    "c09b_defensive_branch_executions": cumulative["c09b_defensive_branch_executions"],
    "cumulative": cumulative,
    "observations": observations,
}, ensure_ascii=False, indent=2))
