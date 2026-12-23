"""Fixed clock and two-process confirmation barrier for isolated Gunicorn."""

import os
import time
from pathlib import Path

from tests.acceptance.w2_native.test_native_issuance import frozen
from fk_cesis_mms.wsgi import application as django_application

frozen("2026-05-09T12:00:00").start()


def application(environ, start_response):
    if environ.get("HTTP_X_D9_RACE") == "confirm":
        Path(f"/tmp/confirm-{os.getpid()}").touch()
        for _ in range(250):
            if len(list(Path("/tmp").glob("confirm-*"))) == 2:
                break
            time.sleep(0.02)
        else:
            raise TimeoutError("Expected two independent Gunicorn workers")
    return django_application(environ, start_response)
