"""Fixed inputs for the offline W2 invoice example (contract revision 2).

``CLUB`` holds the club's real public requisites. Name, registration number,
address, bank, SWIFT/BIC, IBAN and e-mail are verified in
``templates/agreements/pdf/v1_2026_11.html``; web and phone are verified in the
user-supplied Invoice Ninja sample, which is not stored in this repository and
is not read at test time.

Everything outside ``CLUB`` is synthetic. No real person's name, personal ID,
contact, e-mail or other customer identifier is stored in this package; negative
controls use synthetic sentinels only.
"""

import pytest

CLUB = {
    "name": "Futbola Klubs CĒSIS",
    "legal_form": "Biedrība",
    "registration_id": "40008324940",
    "street": "Jāņa Poruka iela 8",
    "city": "Cēsis",
    "municipality": "Cēsu novads",
    "postcode": "LV-4101",
    "bank": "Swedbank",
    "swift": "HABALV22",
    "iban": "LV79HABA0551054670511",
    "email": "fkcesis@gmail.com",
    "phone": "+371 26100933",
    "web": "www.fkcesis.lv",
}

# Fictional people and the placeholder service the example is allowed to show.
SYNTHETIC = {
    "guardian_name": "Līga Parauga",
    "child_name": "Rūdis Paraugs",
    "child_personal_id": "020202-88888",
    # Accepted as input by the renderer, never rendered and never logged.
    "guardian_personal_id": "010101-99999",
    "service": "Fiktīvas futbola nodarbības",
}


@pytest.fixture
def club():
    return dict(CLUB)


@pytest.fixture
def synthetic():
    return dict(SYNTHETIC)


@pytest.fixture
def invoice_snapshot():
    """The renderer's own approved snapshot.

    Tests never invent seller or party values, so a revision-2 field-shape
    change cannot turn into a false behavioral failure: the example under test
    is always the module's single approved example.
    """
    from apps.billing.example_invoice import approved_snapshot

    return approved_snapshot()
