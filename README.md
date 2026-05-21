# pkg-cleaner

Interactive terminal cleaner for global package managers and custom binaries on macOS and Unix-like systems.

## Install from source

```bash
git clone <your-repo-url>
cd LibSweep
uv sync
uv run pkg-cleaner
```

If you want the command available in your current Python environment, install it in editable mode:

```bash
uv pip install -e .
pkg-cleaner
```

## Install from Homebrew

After the formula is published in a tap, install it with:

```bash
brew tap <your-org>/<your-tap>
brew install pkg-cleaner
```

If you publish directly from a GitHub release-backed tap, this is usually the final install command for users.

## Publishing to Homebrew

1. Create or update a tap repository such as `homebrew-pkg-cleaner`.
2. Add a formula at `Formula/pkg-cleaner.rb` that points at the release tarball or source archive.
3. Build a release archive with `uv build` or your preferred packaging command.
4. Upload the release artifact to GitHub Releases or another stable download location.
5. Update the formula `url` and `sha256`, then commit and push the tap change.
6. Verify locally with:

```bash
brew install --build-from-source ./Formula/pkg-cleaner.rb
brew audit --strict pkg-cleaner
brew style Formula/pkg-cleaner.rb
```

## Project layout

- `src/pkg_cleaner/cli.py` contains the CLI implementation.
- `pkg-cleaner.py` is a small compatibility wrapper for direct execution from the repository root.
- `pyproject.toml` defines the uv/setuptools project metadata and console script.
