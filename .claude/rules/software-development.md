---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "scripts/**/*.py"
  - "evals/**/*.py"
  - "docs/*.md"
  - "pytest.ini"
  - "requirements.txt"
---

# Software development rules

- Follow existing conventions: Python 3.10+, type hints, module docstrings,
  parametrised pytest tests.
- Prefer minimal, focused changes. Do not refactor unrelated code.
- Tests must be reproducible: offline, deterministic, writing only to `tmp_path`.
- Never weaken, skip or delete an existing test to make the suite pass.
- Do not add, remove or upgrade dependencies without approval.
- A review request is read-only: report findings, change no code.
- Do not modify production configuration (`config/`, `.github/`) unless asked.
- Documentation describes what the code does, verified by reading it.
- After any code edit, `pytest` must pass before the task is done.
