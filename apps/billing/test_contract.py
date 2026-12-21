"""Model-free values shared by TEST billing services and startup validation."""

import re

# Issuance requires an explicitly non-legal TEST series.
TEST_SERIES_PATTERN = re.compile(r"^TEST-[A-Z0-9][A-Z0-9-]{0,26}$")

EVIDENCE_VERIFIED_ZERO = "verified_zero"
EVIDENCE_UNKNOWN = "unknown"
EVIDENCE_STATES = frozenset({EVIDENCE_VERIFIED_ZERO, EVIDENCE_UNKNOWN})
