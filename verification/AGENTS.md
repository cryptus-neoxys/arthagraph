# verification/

Formal models for the stateful parts of the ingestion path.

## Rules

- `tradestat_session/` models the CSRF token rotation, bounded retries, and the checkpoint
  boundary in `adapters/tradestat_meidb/fetch.py`.
- Change the model and the code in the same PR. A model that stops replaying its buggy
  configuration is a regression, even if the fixed configuration still passes.
- `just verify-model` downloads the pinned TLA+ tools into `verification/.tools/` (gitignored)
  and runs the fixed configuration plus both replay configurations.
- Read a counterexample with the pstack `/statechart` skill. Do not weaken an invariant to make
  a run pass; fix the model or the code.
- `README.md` in each model directory records the code mapping, bounds, and the commit at which
  the model was last confirmed.
