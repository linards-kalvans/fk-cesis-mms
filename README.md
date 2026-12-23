# Club MMS · FK Cēsis

MMS manages youth sports club membership. FK Cēsis uses the Latvian workflows as the reference for a proposed managed service for other clubs. The current application serves one club per installation.

[Documentation](docs/README.md) · [Product](docs/product.md) · [Staff guide](docs/guides/staff-operations.md) · [Roadmap](docs/roadmap.md) · [Delivery history](docs/changelog.md)

Guardians register children and access invoices. Staff review applications, import existing members, manage groups and agreements, issue invoices and reconcile payments. Staff-run native billing is implemented. See [local billing](docs/local-billing.md) and [operational readiness](docs/w2-readiness.md) before enabling anything.

## Run locally

Use Python 3.14+, uv and the Django version in `uv.lock`. Start in a fresh checkout with synthetic data. Settings load the project `.env` automatically. Check inherited environment variables too. Use local storage, stub providers and console mail. Never point a development worker at a shared database or queue.

Install the native libraries and fonts for WeasyPrint before running Django checks or migrations. Django loads the invoice renderer when checking URLs. On Debian Trixie, see the [runtime package list](Dockerfile#L60-L64) for Pango, HarfBuzz and DejaVu fonts. Use equivalent packages on other systems.

```bash
uv sync --frozen
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver 127.0.0.1:8000
```

In a second terminal with matching settings, run `uv run python manage.py qcluster` for background work including OCR. For OCR configure a private Fernet key in `OCR_ENCRYPTION_KEY` for both processes. Keep it out of Git and logs. Set `SITE_URL=http://127.0.0.1:8000` for matching local links.

Start at [parent registration](http://127.0.0.1:8000/register/), the [staff Hub](http://127.0.0.1:8000/hub/) or [Django admin](http://127.0.0.1:8000/admin/). SQLite is the fallback. Use disposable PostgreSQL 18 for CI parity and locking tests.

## Development and releases

Read [project instructions](AGENTS.md), [architecture](docs/architecture.md) and [testing](docs/testing.md). Work on `dev`. Run `uv run pytest -q`, `uv run ruff check .` and `uv run mypy .` in an isolated environment.

This repository builds and publishes the application image. The [fk-cesis infrastructure repository](https://github.com/linards-kalvans/fk-cesis) owns deployment. See the [runtime contract](docs/runtime-contract.md) and [local Docker smoke tests](docs/local-docker-smoke.md).

[GNU Affero General Public License v3.0 or later](LICENSE)
