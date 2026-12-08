"""Contract tests for the analytics privacy claims in `docs/analytics.md`.

The documentation must not be stricter than the shipped behaviour. Two claims
were corrected on 2026-12-08 and are pinned here:

- the "no model primary keys" rule applies to event properties only; the page
  URL still carries the application identifier on `/applications/<id>/`;
- the always-available consent control is rendered by
  `templates/parent_ui/base_parent_page.html`, not by the legacy
  `templates/base.html` account pages.

Plain pathlib reads and string assertions, mirroring
`tests/deployment/test_test_lanes_contract.py`.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "analytics.md"


def test_docs_scope_the_primary_key_rule_to_event_properties():
    text = DOCS.read_text(encoding="utf-8")

    assert "Analytics **event properties** must never include" in text
    assert "Analytics payloads must never include" not in text


def test_docs_state_the_application_identifier_travels_in_the_page_url():
    text = DOCS.read_text(encoding="utf-8")

    assert "`/applications/<id>/`" in text
    assert "`RegistrationApplication` primary key does leave the app" in text
    assert "event properties only" in text


def test_docs_scope_the_footer_control_to_parent_shell_pages():
    text = DOCS.read_text(encoding="utf-8")

    assert "templates/parent_ui/base_parent_page.html" in text
    assert "templates/base.html" in text
    assert "every parent page" not in text
