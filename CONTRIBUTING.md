# Contributing to Drun

Use a Python 3.10+ development environment. From the checkout, install the development dependencies and run the same checks used in CI.

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python examples/demo.py
python scripts/check_public_files.py
```

For the documentation site use Node 22 or newer and run `npm ci` followed by `npm run build` in site/.

## Propose a change

1. Describe the problem with a small synthetic example. Include the Drun and Python versions.
2. Add a regression test. Use a temporary directory and mock transport or a loopback server. Avoid dependencies on accounts and live APIs.
3. Update the README, site and drun-usage references when changing the CLI, YAML fields, reports or diagnostics. Check both exit status and JSON outcome.
4. Open a focused pull request with the commands you ran, results and migration impact. Leave publishing and version tags to the maintainer.

Do not attach private reports, authorization headers, environment files or customer data. See [SECURITY.md](SECURITY.md) for sensitive reports.
