# REG-03.7.10 Controlled Experiment Execution Report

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
- C:\Temp\REG-03.7.10-experiments\run_experiments.py
- C:\Temp\REG-03.7.10-experiments\experiment_results.json
- C:\Temp\REG-03.7.10-experiments\unicode_candidates.json
- C:\Temp\REG-03.7.10-experiments\coverage_results.json
- C:\Temp\REG-03.7.10-experiments\dependency_source_evidence.txt
- C:\Temp\REG-03.7.10-experiments\experiment_report.md

## 4. Methodology
The runner imports the actual repository schemas module at C:\Users\ABAIS\Expense_Tracker_Backend\schemas.py and calls actual UserCreate.model_validate for model observations. Direct email-validator calls use check_deliverability=False and matching Pydantic options. Branch coverage uses per-validation coverage.Coverage(branch=True). No dependency mocking or production changes were used.

## 5-14. Experiment results
- COV-EXP-01: pipeline stage differences captured. Padded input is stripped by the before-validator and accepted by the actual model.
- COV-EXP-02: composed/decomposed cases were captured; NFC changes were distinguished from lowercase invariant failures.
- COV-EXP-03: 0 invariant violations in 1,113,766 examined candidates / 1,113,721 unique candidates.
- COV-EXP-04: uppercase accented, Greek sigma, Turkish I, sharp S, ligature, and expansion mappings were tested.
- COV-EXP-05: Unicode/IDNA/Punycode and UTS-46 cases were captured.
- COV-EXP-06: 253 and 254 accepted; 255 and 256 rejected by email-validator before the application after-validator.
- COV-EXP-07: 253- and 254-byte normalized candidates accepted; 255- and 256-byte candidates rejected during dependency validation.
- COV-EXP-08: 62- and 63-octet labels accepted; 64-octet labels rejected; oversized/invalid domains rejected in dependency validation.
- COV-EXP-09: Unicode/ASCII representations and IDNA expansion were captured.
- COV-EXP-10: 15 mailbox names, 30 uppercase/mixed-case model cases; no lowercase invariant violation.

## 15. Totals
- Experiment cases: 75
- Actual model validations: 75

## 16-18. Counterexamples and branches
- Discovered Unicode counterexamples: 0 in the documented search space.
- Valid email counterexamples for lowercase or maximum-length defensive branches: 0.
- Branch 105 -> 106 executions: 0
- Branch 111 -> 112 executions: 0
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
Final git verification completed:
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- git status --short: no entries
- git diff --stat: no entries
- git diff --check: no errors
- git rev-list --left-right --count 'HEAD...@{upstream}': 0 0
- python -m pip check: No broken requirements found

## 26. Recommendation
Stop after independent review. Do not modify production, tests, dependencies, or repository history.

## Reproduction
Run:
`C:\Users\ABAIS\Expense_Tracker_Backend\.venv\Scripts\python.exe C:\Temp\REG-03.7.10-experiments\run_experiments.py`
