"""Only loaded inside the network-disabled rehearsal containers."""

from fk_cesis_mms.settings import *  # noqa: F403

Q_CLUSTER = {**Q_CLUSTER, "workers": 1, "scheduler": False, "poll": 0.2}  # noqa: F405
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
W2_PAYER_KEY = "synthetic-d9-payer-key"
NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {"fixture:fidavista": "ab" * 32}
