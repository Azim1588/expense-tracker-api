# REG-03.7.10.3.5 Final Reconciliation Report

## Repository baseline
- Branch: feature/03-user-management-authentication
- HEAD: 87d2ebc7b44ea69af96a21d584e6964df6a5f6d4
- Working tree verified clean.
- Upstream synchronization: 0 0.
- `python -m pip check`: No broken requirements found.
- Schema tests: 281 passed in 6.06 seconds.

## Previous evidence reuse
The corrected package remains unchanged. It contains 78 model validations: 67 accepted and 11 rejected, with zero coverage failures and zero defensive branch executions.

The corrected Unicode search did not generate email compatibility cases. Therefore, it contributed zero model validations.

The original 75-to-corrected 78 difference is reconciled as:
- EXP-05: 7 to 9 model validations (+2).
- EXP-09: 4 to 5 model validations (+1).

## COV-EXP-09B observations
[
  {
    "case": "COV-EXP-09B-1",
    "target": 253,
    "unicode_utf8_bytes": 169,
    "idna_ascii_utf8_bytes": 253,
    "domain_utf8_bytes": 199,
    "label_lengths": [
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      3
    ],
    "domain_only": true,
    "dependency": true,
    "model": true,
    "rejection": null
  },
  {
    "case": "COV-EXP-09B-2",
    "target": 254,
    "unicode_utf8_bytes": 170,
    "idna_ascii_utf8_bytes": 254,
    "domain_utf8_bytes": 199,
    "label_lengths": [
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      3
    ],
    "domain_only": true,
    "dependency": true,
    "model": true,
    "rejection": null
  },
  {
    "case": "COV-EXP-09B-3",
    "target": 255,
    "unicode_utf8_bytes": 171,
    "idna_ascii_utf8_bytes": 255,
    "domain_utf8_bytes": 199,
    "label_lengths": [
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      3
    ],
    "domain_only": true,
    "dependency": false,
    "model": false,
    "rejection": [
      {
        "type": "value_error",
        "loc": [
          "email"
        ],
        "msg": "value is not a valid email address: The email address is too long when the part after the @-sign is converted to IDNA ASCII (1 byte too many)."
      }
    ]
  },
  {
    "case": "COV-EXP-09B-4",
    "target": 256,
    "unicode_utf8_bytes": 172,
    "idna_ascii_utf8_bytes": 256,
    "domain_utf8_bytes": 199,
    "label_lengths": [
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      13,
      3
    ],
    "domain_only": true,
    "dependency": false,
    "model": false,
    "rejection": [
      {
        "type": "value_error",
        "loc": [
          "email"
        ],
        "msg": "value is not a valid email address: The email address is too long when the part after the @-sign is converted to IDNA ASCII (2 bytes too many)."
      }
    ]
  }
]

## COV-EXP-09B totals
- Model validations: 4
- Accepted: 2
- Rejected: 2
- Coverage failures: 0
- Defensive branch executions: 0

## Cumulative totals
- Model validations: 82
- Accepted: 69
- Rejected: 13
- Coverage failures: 0
- Defensive branch executions: 0

## FIND dispositions
- FIND-REG-045: complete `inspect.getsourcelines` implementations and exact source paths are preserved in complete_dependency_source_evidence.txt.
- FIND-REG-046: the 20 criteria have evidence-based statuses and verification methods in acceptance_evidence_matrix.json.
- FIND-REG-047: COV-EXP-09B records four IDNA-expanded complete-address boundary cases with separate coverage.

## Reproduction
`C:\Users\ABAIS\Expense_Tracker_Backend\.venv\Scripts\python.exe C:\Temp\REG-03.7.10-Final\supplementary_experiment_source.py`

## Limitations
The 09B search is deterministic and limited to repeated valid bücher labels plus synthetic ASCII locals. DNS deliverability was disabled. Prior experiments are reused rather than rerun.
