"""Parse the existing-member CSV without reporting source values in errors."""

import csv
import re
from dataclasses import dataclass
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

REQUIRED_COLUMNS = ("member_name", "member_personal_id", "guardian_name", "guardian_email")
OPTIONAL_COLUMNS = ("guardian_phone", "training_group")
COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
MAX_ROWS = 500
MAX_CSV_BYTES = 512 * 1024
_PERSONAL_ID = re.compile(r"([0-9]{6})-?([0-9]{5})")


@dataclass(frozen=True)
class ImportRow:
    row_number: int
    member_name: str
    member_personal_id: str
    guardian_name: str
    guardian_email: str
    guardian_phone: str = ""
    training_group: str = ""


class CsvImportError(ValueError):
    """An error that can be shown without echoing untrusted CSV data."""


def parse_import_csv(raw: bytes) -> list[ImportRow]:
    if len(raw) > MAX_CSV_BYTES:
        raise CsvImportError("CSV faila lielums nedrīkst pārsniegt 512 KiB.")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvImportError("Saglabājiet CSV failu UTF-8 kodējumā.") from None
    if any(ord(char) < 32 and char not in "\r\n\t" for char in content):
        raise CsvImportError("CSV failā ir neatļautas vadības rakstzīmes.")

    first_line = content.partition("\n")[0]
    delimiter = ";" if ";" in first_line else ","
    reader = csv.reader(StringIO(content, newline=""), delimiter=delimiter, strict=True)
    try:
        header = [name.strip() for name in next(reader, [])]
        if (
            not set(REQUIRED_COLUMNS).issubset(header)
            or not set(header).issubset(COLUMNS)
            or len(header) != len(set(header))
        ):
            raise CsvImportError("CSV virsraksts neatbilst veidnei.")
        rows: list[ImportRow] = []
        while True:
            row_number = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not any(field.strip() for field in fields):
                continue
            if len(rows) == MAX_ROWS:
                raise CsvImportError(f"Vienā failā drīkst būt līdz {MAX_ROWS} dalībniekiem.")
            rows.append(_parse_row(row_number, header, fields))
    except csv.Error:
        raise CsvImportError(f"Nederīga CSV rinda pie faila {reader.line_num}. rindas.") from None
    if not rows:
        raise CsvImportError("CSV failā nav dalībnieku.")
    return rows


def _parse_row(row_number: int, header: list[str], fields: list[str]) -> ImportRow:
    def invalid(message: str) -> CsvImportError:
        return CsvImportError(f"{row_number}. rinda. {message}")

    if len(fields) != len(header):
        raise invalid("Kolonnu skaits neatbilst virsrakstam.")
    data = dict(zip(header, (value.strip() for value in fields), strict=True))
    if not all(data[key] for key in REQUIRED_COLUMNS):
        raise invalid("Norādiet visas obligātās vērtības.")
    if any(len(value) > 255 or any(ord(char) < 32 for char in value) for value in data.values()):
        raise invalid("Vērtība ir par garu vai satur neatļautas rakstzīmes.")
    personal_id = _PERSONAL_ID.fullmatch(data["member_personal_id"])
    if personal_id is None:
        raise invalid("Norādiet personas kodu formātā DDDDDD-DDDDD.")
    data["member_personal_id"] = "-".join(personal_id.groups())
    data["guardian_email"] = data["guardian_email"].lower()
    try:
        validate_email(data["guardian_email"])
    except ValidationError:
        raise invalid("Norādiet derīgu e-pasta adresi.") from None
    if len(data.get("guardian_phone", "")) > 20:
        raise invalid("Tālruņa numurs ir par garu.")
    if len(data["guardian_email"]) > 254:
        raise invalid("E-pasta adrese ir par garu.")
    return ImportRow(row_number=row_number, **data)
