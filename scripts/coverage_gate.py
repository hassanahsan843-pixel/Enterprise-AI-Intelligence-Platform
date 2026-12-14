"""Fail when test coverage drops below the agreed floors.

Reads coverage.py's JSON report (pytest --cov-branch --cov-report=json). Floors are per area,
not only overall: permission checks must be fully covered, the document pipeline and retrieval
nearly so. Usage: python scripts/coverage_gate.py backend/coverage.json
"""

import json
import sys
from fnmatch import fnmatch

# (pattern, minimum percent of lines and branches covered together)
FLOORS = [
    # Who may do what: every line and branch.
    ("app/domain/authorization.py", 100),
    ("app/domain/policy.py", 100),
    ("app/domain/principals.py", 100),
    ("app/services/permissions.py", 100),
    ("app/api/deps.py", 100),
    ("app/security/*.py", 100),
    # Document lifecycle, ingestion and retrieval.
    ("app/domain/lifecycle.py", 100),
    ("app/ingestion/*.py", 90),
    ("app/ai/retrieval/*.py", 90),
    ("app/ai/citations.py", 95),
]
TOTAL_FLOOR = 85


def percent(summary: dict[str, float]) -> float:
    covered = summary["covered_lines"] + summary.get("covered_branches", 0)
    total = summary["num_statements"] + summary.get("num_branches", 0)
    return 100.0 if total == 0 else 100.0 * covered / total


def main(path: str) -> int:
    report = json.load(open(path, encoding="utf-8"))
    failures = []
    for pattern, floor in FLOORS:
        files = {f: v for f, v in report["files"].items() if fnmatch(f, pattern)}
        if not files:
            failures.append(f"{pattern}: no files measured")
        for name, data in sorted(files.items()):
            value = percent(data["summary"])
            if value + 1e-9 < floor:
                missing = data.get("missing_lines", [])[:15]
                failures.append(f"{name}: {value:.1f}% < {floor}% (missing lines {missing})")
    total = percent(report["totals"])
    print(f"total coverage (lines + branches): {total:.1f}% (floor {TOTAL_FLOOR}%)")
    if total + 1e-9 < TOTAL_FLOOR:
        failures.append(f"total {total:.1f}% < {TOTAL_FLOOR}%")
    for failure in failures:
        print("FAIL", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "backend/coverage.json"))
