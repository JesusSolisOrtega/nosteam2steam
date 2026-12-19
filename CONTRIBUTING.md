# Contributing to NoSteam2Steam

Thank you for your interest in contributing to **NoSteam2Steam**. This project is an open-source utility built with rigorous software engineering principles, high test coverage, and strict static analysis standards.

Contributions that improve stability, add hardware/distribution support, or enhance game and save identification are welcome.

---

## Engineering Guidelines & Invariants

To maintain production stability across diverse Linux environments (SteamOS, Arch, Fedora, Debian, Ubuntu, openSUSE), all contributions must adhere to the following architectural guidelines:

1. **Canonical `src/` Layout:** All package code resides in `src/nosteam2steam/`. Imports must strictly reference `nosteam2steam.*` without relative imports that bypass package boundaries.
2. **Strict UI / Engine Decoupling:** Business logic (filesystem discovery, archive creation, binary VDF manipulation, storage auditing) must remain fully decoupled from user interface code. Graphical dialogs and prompts must be routed exclusively through `nosteam2steam.ui` or `nosteam2steam.dialogs`. All core subsystems must run in headless mode.
3. **No Hardcoded Absolute Paths:** Dynamic path resolution is required throughout (e.g., `Path.home()`, `get_steam_root()`, `get_desktop_dir()`). Never commit developer-specific paths (e.g., `/home/username`) or assume fixed drive mount letters.
4. **Data Persistence & ACID Transactions:** Any modifications to persistent state must use `UserStateDatabase` with SQLite transactions, or `nosteam2steam.atomic.atomic_write` for configuration files. Never write non-atomic intermediate state to active configuration paths.
5. **Hermetic Test Cleanliness:** Tests must use `tempfile.TemporaryDirectory()` contexts. Never use `NamedTemporaryFile(delete=False)` without cleanup or leave orphan test files in `/tmp`.
6. **Universal Internationalization (i18n):** All user-facing strings must be wrapped in `_("...")` from `nosteam2steam.i18n`. When introducing new strings, ensure they are registered across locale files without breaking key parity.

---

## Local Development Quickstart

```bash
# Clone the repository
git clone https://github.com/JesusSolisOrtega/nosteam2steam.git
cd nosteam2steam

# Setup virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install package in editable mode with development dependencies
pip install -e ".[dev]"
```

---

## Verification & Quality Gates

Before submitting a Pull Request, verify that all quality gates pass locally:

```bash
# 1. Run full test suite (Unit, Hypothesis property-based, and E2E)
pytest

# 2. Verify static linting rules
ruff check src tests

# 3. Enforce complexity invariants (Cyclomatic Complexity <= 10, Arity <= 5)
ruff check --select C901,PLR0913 src tests

# 4. Strict static type analysis
mypy src tests
pyright src tests
```

Pull Requests must achieve:
- **100% test pass rate** with 0 regressions.
- **0 errors or warnings** in `mypy` and `pyright`.
- **0 complexity violations** ($CC \le 10$, $\text{args} \le 5$).

---

## Submitting Pull Requests

- Provide a concise description detailing what problem is solved, what subsystem was modified, and which platforms or hardware you validated against (e.g., Steam Deck LCD/OLED, desktop Arch/Fedora).
- For new features, include corresponding unit or property-based tests in `tests/`.
