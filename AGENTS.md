# Agents

## Project Context

- Project name: `pkg-cleaner`
- Source layout: `src/pkg_cleaner/`
- Entry point: `pkg_cleaner.cli:main`
- Local compatibility wrapper: `pkg-cleaner.py`

## Working Rules

- Keep the CLI behavior stable unless the task explicitly asks for a UX change.
- Prefer changes in `src/pkg_cleaner/cli.py` for behavior and `pyproject.toml` for packaging.
- Preserve the interactive package-manager scanning and uninstall flows.
- When adding dependencies, update `pyproject.toml` only.

## Common Commands

```bash
uv sync
uv run pkg-cleaner
uv build
python -m py_compile src/pkg_cleaner/cli.py
```

## Release Notes

- Homebrew installation should be documented in `README.md`.
- Homebrew publication should point to a stable release archive and a formula in a tap repository.
