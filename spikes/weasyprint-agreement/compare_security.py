"""Compare completed repository scanner reports using the same vulnerability DB."""

import argparse
import json
from collections import Counter
from pathlib import Path


def compare(baseline: Path, candidate: Path, output: Path) -> dict:
    digests = [(path / "database-sha256.txt").read_text().split()[0]
               for path in (baseline, candidate)]
    if digests[0] != digests[1]:
        raise ValueError("Cannot compare reports from different vulnerability databases")
    baseline_rows = json.loads((baseline / "high-critical.json").read_text())
    candidate_rows = json.loads((candidate / "high-critical.json").read_text())

    def key(row):
        return row["type"], row["id"], row["package"]

    old = {key(row) for row in baseline_rows}
    new = {key(row) for row in candidate_rows}
    result = {
        "database_sha256": digests[0],
        "baseline_image": (baseline / "image.txt").read_text().strip(),
        "candidate_image": (candidate / "image.txt").read_text().strip(),
        "baseline_high_critical": dict(Counter(row["severity"] for row in baseline_rows)),
        "candidate_high_critical": dict(Counter(row["severity"] for row in candidate_rows)),
        "baseline_fixable_high_critical": sum(bool(row["fixed"]) for row in baseline_rows),
        "candidate_fixable_high_critical": sum(bool(row["fixed"]) for row in candidate_rows),
        "introduced_high_critical": [row for row in candidate_rows if key(row) not in old],
        "removed_high_critical": [row for row in baseline_rows if key(row) not in new],
    }
    output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    compare(args.baseline, args.candidate, args.output)
