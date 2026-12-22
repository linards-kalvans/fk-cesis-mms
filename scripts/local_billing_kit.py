"""Build the offline local billing browser kit. No Django, DB or network needed."""

import argparse
from datetime import date, datetime
from pathlib import Path
import re
import secrets
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

from apps.billing.club import SWEDBANK_IBAN
from apps.billing.test_contract import LOCAL_SERIES_PATTERN

DOCS = Path(__file__).resolve().parents[1] / "docs" / "acceptance"


def statements(invoice: str, day: date, account: str = SWEDBANK_IBAN) -> dict[str, bytes]:
    series, _, number = invoice.rpartition("-")
    if (
        not LOCAL_SERIES_PATTERN.fullmatch(series)
        or series.split("-")[0] == "TEST"
        or not re.fullmatch(r"[0-9]{4,10}", number)
        or not int(number)
    ):
        raise ValueError("Expected a local invoice number such as FKC-0001")
    prefix = f"7{secrets.randbelow(10**14):014d}"

    def entry(index: int, amount: int, memo: str) -> str:
        return f"""<TrxSet><TypeCode>INP</TypeCode><TypeName>Maksājums</TypeName>
<RegDate>{day}</RegDate><BookDate>{day}</BookDate><ValueDate>{day}</ValueDate>
<BankRef>{prefix}{index}</BankRef><CorD>C</CorD><AccAmt>{amount}.00</AccAmt>
<PmtInfo>{memo}</PmtInfo></TrxSet>"""

    def xml(rows: str, target: str = account) -> bytes:
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<FIDAVISTA xmlns="http://www.bankasoc.lv/fidavista/fidavista0101.xsd">
<Header><From>HABALV22</From></Header>
<Statement><BankSet><LegalId>40003074764</LegalId></BankSet>
<AccountSet><AccNo>{target}</AccNo><CcyStmt><Ccy>EUR</Ccy>
{rows}</CcyStmt></AccountSet></Statement></FIDAVISTA>""".encode()

    match = entry(1, 40, invoice)
    unknown = entry(2, 17, "SYNTHETIC UNKNOWN")
    return {
        "01-wrong-account.xml": xml(match, "LV00HABA0000009999999"),
        "02-unmatched.xml": xml(unknown),
        "03-match.xml": xml(match),
        "04-overlap.xml": xml(match + unknown),
        "05-conflict.xml": xml(entry(1, 41, invoice)),
    }


def build(path: Path, invoice: str, day: date) -> None:
    files = statements(invoice, day)
    plan = (DOCS / "local-billing-browser.md").read_text(encoding="utf-8")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as output, ZipFile(output, "w", ZIP_DEFLATED) as kit:
        path.chmod(0o600)
        kit.writestr("START-HERE.md", f"**Kit target {invoice} · Riga value date {day}**\n\n" + plan)
        kit.write(DOCS / "compare-files.html", "compare-files.html")
        for name, data in files.items():
            kit.writestr(name, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--invoice", default="FKC-0001")
    args = parser.parse_args()
    build(args.output, args.invoice, datetime.now(ZoneInfo("Europe/Riga")).date())
