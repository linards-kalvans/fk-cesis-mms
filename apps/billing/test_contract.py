"""Model-free values shared by TEST billing services and startup validation."""

import re

# Issuance requires an explicitly non-legal TEST series.
TEST_SERIES_PATTERN = re.compile(r"^TEST-[A-Z0-9][A-Z0-9-]{0,26}$")
LOCAL_SERIES_PATTERN = re.compile(r"[A-Z0-9](?:[A-Z0-9-]{0,30}[A-Z0-9])?")

ANNUAL_SERIES_PATTERN = re.compile(r"(?P<prefix>[A-Z0-9](?:[A-Z0-9-]*[A-Z0-9])?)-(?P<year>[1-9][0-9]{3})")

EVIDENCE_VERIFIED_ZERO = "verified_zero"
EVIDENCE_UNKNOWN = "unknown"
EVIDENCE_STATES = frozenset({EVIDENCE_VERIFIED_ZERO, EVIDENCE_UNKNOWN})
