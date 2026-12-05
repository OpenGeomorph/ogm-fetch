# Development

The rules for contributions (issues, branches, commits, pull requests, coding style and checks)
are the same for all OpenGeomorph repositories and are described in the
[contributing guide](https://github.com/OpenGeomorph/.github/blob/main/CONTRIBUTING.md). This page
covers what is specific to ogm-fetch.

## Setup

ogm-fetch uses [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/OpenGeomorph/ogm-fetch.git
cd ogm-fetch
uv sync --all-groups
uv run pre-commit install
```

## Code organisation

| Path | Content |
|---|---|
| `src/ogm_fetch/` | The package; the public API is what `ogm_fetch/__init__.py` exports |
| `tests/` | pytest tests, one file per module |
| `docs/source/` | This documentation |

## Checks and tests

The pre-commit hooks run ruff, mypy in strict mode, xenon, bandit, vulture and pylint. They run
before each commit and in CI. To run them on all files:

```bash
uv run pre-commit run --all-files
```

Tests, with branch coverage and a threshold of 80 %:

```bash
uv run pytest --cov
```

## Documentation

The documentation is built with warnings as errors, as in CI:

```bash
uv run sphinx-build -W --keep-going -b html docs/source docs/_build/html
```
