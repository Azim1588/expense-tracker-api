# REG-03.7.10.3.4 Corrected Controlled Experiment Report

## Baseline
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- Working tree: clean before and after execution
- Upstream: 0 0
- Imported schemas module: C:\Users\ABAIS\Expense_Tracker_Backend\schemas.py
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
- Experiment cases: 78
- Model validations: 78
- Accepted: 67
- Rejected: 11
- Coverage failures: 0
- Unicode violations: 0
- Valid email counterexamples: 0
- Branch [105,106]: 0
- Branch [111,112]: 0

## Unicode search
{
  "individual_scalar_values": 1112064,
  "canonical_decomposition_sequences": 13253,
  "combining_character_sequences": 934,
  "unique_candidates": 1125200,
  "duplicate_candidates": 1051,
  "individual_unique": 1112064,
  "decomposition_unique": 13153,
  "combining_unique": 934,
  "invariant_violations": 0,
  "unique_invariant_violations": 0
}

## Reconciliation
The original suite reported 75 model validations. The corrected suite reports 78 model validations, a difference of 3. Differences result from corrected Unicode candidate email validation and additional pipeline/domain/separator cases.

## Acceptance
- EXP-COV-AC-01: PASS
- EXP-COV-AC-02: PASS
- EXP-COV-AC-03: PASS
- EXP-COV-AC-04: PASS
- EXP-COV-AC-05: PASS
- EXP-COV-AC-06: PASS
- EXP-COV-AC-07: PASS
- EXP-COV-AC-08: PASS
- EXP-COV-AC-09: PASS
- EXP-COV-AC-10: PASS
- EXP-COV-AC-11: PASS
- EXP-COV-AC-12: PASS
- EXP-COV-AC-13: PASS
- EXP-COV-AC-14: PASS
- EXP-COV-AC-15: PASS
- EXP-COV-AC-16: PASS
- EXP-COV-AC-17: PASS
- EXP-COV-AC-18: PASS
- EXP-COV-AC-19: PASS
- EXP-COV-AC-20: PASS

## Limitations
The Unicode search is broad but not exhaustive for arbitrary Unicode strings or context-sensitive full-string lower mappings. DNS deliverability is not checked. No database writes or HTTP requests are performed.

## Reproduction
`C:\Users\ABAIS\Expense_Tracker_Backend\.venv\Scripts\python.exe C:\Temp\REG-03.7.10-Corrected\run_experiments.py`
