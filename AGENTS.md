# Repository Guidelines


### Start here

IMPORTANT: before you plan, build or change anything in the product, or answer questions about it, read each of these files in full:

1. docs/CODE_STANDARDS.md`: how to write the code

## Project Structure

Django settings and root URLs live in `framesurfer/framesurfer/`. The application lives in `framesurfer/surfer/`. Keep HTTP handling in `views.py`, input validation in `forms.py`, and database changes in `models.py` and `migrations/`. Templates and CSS live under `templates/` and `static/`.

The web app queues transfers. The worker in `management/commands/run_worker.py` runs `transfers.py`, which uses `commons.py` for image retrieval and processing and `api_utils.py` for Samsung TV connections. Keep network calls outside database transactions.

## Build and Run

Run these commands from the repository root with Docker Compose v2.

- `docker compose build web` builds the shared Python 3.12 image. Rebuild after source changes.
- `docker compose up -d --no-build --wait` runs migrations and starts the web app, worker, and HTTPS proxy.
- `docker compose exec web python manage.py createsuperuser` creates the first administrator.
- `docker compose logs --tail 100 worker` shows recent worker output.

The default URL is `https://localhost:8443`. Follow `README.md` for certificate trust and LAN configuration. Keep secrets and pairing tokens out of Git.

## Coding Style

Use four-space Python indentation, `snake_case` for modules and functions, and `PascalCase` for classes. Follow surrounding Django conventions. No formatter or linter is configured. Update `poetry.lock` alongside dependency changes in `pyproject.toml`. Use google doc strings and type hints for every function and class.

## Testing

Write Django tests in `framesurfer/surfer/test_*.py` with `test_*` methods. Mock TV interactions and cover failure paths, especially interrupted uploads and duplicate submissions.

Run `docker compose exec web python manage.py test surfer.test_transfers` for focused checks. Run `python3 tests/compose_smoke.py` for the isolated CI suite, including legacy migration, HTTPS login, and persistence. Add new test modules to its explicit test list.

## Commits and Pull Requests

History uses short, plain-language summaries without a required prefix. Keep commits focused. In pull requests, describe the behavior change, link relevant issues, report tests run, and flag migration or configuration changes. Include screenshots for UI changes and distinguish simulated results from physical TV checks.
