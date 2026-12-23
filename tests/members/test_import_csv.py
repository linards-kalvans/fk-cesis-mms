import pytest

from apps.members.import_csv import CsvImportError, parse_import_csv


def test_import_csv_excel_and_personal_code_normalization():
    rows = parse_import_csv(
        "\ufeffmember_name;member_personal_id;guardian_name;guardian_email;guardian_phone;training_group\r\n"
        'Ārija Ozola;01010012341;Inese Ozola; INESE@EXAMPLE.INVALID ;+37120000001;"U10; A"\r\n'.encode()
    )
    row = rows[0]
    assert row.row_number == 2
    assert row.member_personal_id == "010100-12341"
    assert row.member_name == "Ārija Ozola"
    assert row.guardian_email == "inese@example.invalid"
    assert row.guardian_phone == "+37120000001"
    assert row.training_group == "U10; A"


@pytest.mark.parametrize(
    "bad_rows",
    [
        b"Child,010100-12341,Guardian,a@example.invalid,unexpected",
        b"Child,1,Guardian,a@example.invalid",
        b"Child,010100-12341,Guardian,invalid",
        b"Child,010100-12341,Guardian,a@example.invalid\x00",
        b'Child,010100-12341,Guardian,"a@example.invalid',
        b"\xff",
        b"",
    ],
)
def test_invalid_csv_rows_raise_with_no_personal_data(bad_rows):
    header = b"member_name,member_personal_id,guardian_name,guardian_email\n"
    with pytest.raises(CsvImportError) as error:
        parse_import_csv(header + bad_rows)
    assert "010100" not in str(error.value)
    assert "example.invalid" not in str(error.value)


def test_refuse_too_many_rows():
    header = b"member_name,member_personal_id,guardian_name,guardian_email\n"
    with pytest.raises(CsvImportError, match="500"):
        parse_import_csv(header + b"Child,010100-12341,Guardian,a@example.invalid\n" * 501)
