# A local API regression exercise

Run from the repository root after installing the checkout with `python -m pip install -e .`.

```bash
drun c examples --json
drun r examples -env-file examples/demo.env -dry-run --json -secrets mask
python examples/demo.py --report demo.html
```

The preview uses a placeholder loopback URL. The demo starts its own server on a free port and supplies that URL to the CLI in a temporary directory. It never contacts a model provider.

| File | Expected evidence | Failure to investigate |
| --- | --- | --- |
| tc_health.yaml | HTTP 200 and ready | The exercise first expects unavailable in a copy. Look at the failed step on line 5 and its check. |
| tc_workflow.yaml | Job 42 transitions from pending to done on the second read | Wrong extracted ID or a poll deadline |
| tc_stream.yaml | Nonempty text and a terminal chat event | A stream closed before the final marker |

## Try with a coding agent

Ask Codex or another local agent to perform this review in the checkout.

> Read drun-usage/SKILL.md and inspect examples/demo.py. Validate the examples, preview the plan, then run the loopback demo. Explain the failed expectation using the response served by /health. Confirm the repaired result and report the number of job reads. Keep production settings unchanged.

The script simulates the repair deterministically. It does not call an agent. For your own API, compare the actual body with the documented contract before changing a check. Preserve failures caused by application regressions.

## CI

After checking out the repository and setting up Python, add these steps to a GitHub Actions job.

```yaml
- run: python -m pip install -e ".[dev]"
- run: python -m pytest -q
- run: python examples/demo.py
```

See the [full matrix](../.github/workflows/ci.yml). The demo exits with an error on an unexpected CLI status, an incorrect pass count or a different number of polling requests.
