"""Redact persistent TEST settings from Django exception reports."""

import re
from typing import Any

from django.views.debug import SafeExceptionReporterFilter

from fk_cesis_mms.w2_config import W2TestConfig


class W2ExceptionReporterFilter(SafeExceptionReporterFilter):
    hidden_settings = re.compile(
        "|".join(
            (
                SafeExceptionReporterFilter.hidden_settings.pattern,
                *W2TestConfig.__required_keys__,
                "W2_TEST_CONFIG_FILE",
                "W2_TEST_MAIL_DIRECTORY",
                "LOCAL_BILLING_IBAN",
            )
        ),
        flags=re.IGNORECASE,
    )

    def is_active(self, request: Any) -> bool:
        # Keep annotated W2 locals redacted even for a dev debug response.
        return True
