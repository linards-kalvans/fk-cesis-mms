"""Generate fictional families and CSV challenges offline for browser acceptance."""

import argparse
import csv
from io import StringIO
from pathlib import Path
import secrets
from zipfile import ZIP_DEFLATED, ZipFile

GUIDE = Path(__file__).resolve().parents[1] / "docs/acceptance/member-import-browser.md"
COLUMNS = (
    "member_name", "member_personal_id", "guardian_name", "guardian_email",
    "guardian_phone", "training_group",
)


def dataset(run: str) -> dict[str, bytes]:
    def child(index: int, family: str) -> list[str]:
        # Impossible day/month prefix. Keep the final four digits distinct.
        code = f"991399-{index:05d}"
        return [
            f"Tests {family}{index} Ābols", code, f"Tests {family} Vecāks",
            f"mms-{run}-{family.lower()}@example.org", "", "",
        ]

    def encode(*rows: list[str]) -> bytes:
        stream = StringIO(newline="")
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
        return stream.getvalue().encode("utf-8-sig")

    a1, a2, b1 = child(1, "A"), child(2, "A"), child(3, "B")
    a2[1] = a2[1].replace("-", "")
    duplicate = child(4, "B")
    duplicate[1] = a1[1].replace("-", "")
    invalid = child(5, "B")
    invalid[3] = "malformed"
    changed = child(6, "B")
    conflict = child(7, "B")
    conflict[3] = a1[3]
    return {
        "01-invalid.csv": encode(a1, invalid),
        "02-duplicate.csv": encode(a1, duplicate),
        "03-import.csv": encode(a1, a2, b1),
        "04-changed.csv": encode(a1, a2, changed),
        "05-conflict.csv": encode(conflict),
        "06-sibling.csv": encode(child(8, "A")),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP path, never overwritten")
    args = parser.parse_args()
    run = secrets.token_hex(4)
    files = dataset(run)
    with ZipFile(args.output, "x", compression=ZIP_DEFLATED) as archive:
        archive.write(GUIDE, "START-HERE.md")
        for name, content in files.items():
            archive.writestr(name, content)
    print(f"Created {args.output} for run {run}")


if __name__ == "__main__":
    main()
