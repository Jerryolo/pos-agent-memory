# Contributing

Thanks for your interest.

1. Create a virtual environment and install: `python -m pip install -e ".[dev]"`.
2. Run `python -m pytest -q` and `ruff check .` before opening a pull request.
3. Keep the fail-closed behaviour: uncertain states must block or wait, never retry automatically.
4. Do not add the private Proof-of-Silence engine, keys, tokens or personal data.
5. Keep wording factual; describe limits instead of promising protection.

By contributing you agree that your contribution is licensed under Apache-2.0.
