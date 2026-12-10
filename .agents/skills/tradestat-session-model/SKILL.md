---
name: tradestat-session-model
description: Use before changing the TradeStat CSRF/session, retry, or checkpoint code in adapters/tradestat_meidb/fetch.py. Runs the TLA+ model and replays both past bugs.
---

# TradeStat session model

The TradeStat portal rotates the Laravel session after every POST. The adapter
adopts the response token, clears the cache when the response has none, and
raises on a 200 body-level geo-block page instead of checkpointing it.

## Use this when

Any change to `adapters/tradestat_meidb/fetch.py` that touches:

- `_fetch_csrf_token`, `_remember_csrf_token`, or `_download_task`
- the retry, backoff, or `_request` branches
- `_parse_portal_stamp`, `_check_availability`, or the checkpoint write
- the `fetch` loop that decides what counts as a completed page

## Run

```bash
just verify-model
```

The script downloads the pinned TLA+ tools (`v1.8.0`, SHA-256 checked) and runs
three configurations:

- `Fixed.cfg` must find no error.
- `BuggyToken.cfg` must violate `NoStaleTokenReuse` (f65c37b).
- `BuggyGeo.cfg` must violate `CheckpointOnlyData` (726a662).

A buggy configuration that passes means the model stopped describing the bug.
Fix the model before trusting the pass.

## Read the result

Use the pstack `/statechart` skill on a TLA+ counterexample. It renders the
shortest path in plain words. The action table and code mapping live in
`verification/tradestat_session/README.md`.

## Scope

Verified under two tasks, two retries, and finite token epochs. Safety only:
no stale token reuse, no checkpoint without a data page, bounded retries. Not
covered: HTTP transport, backoff timing, HTML parsing, and liveness.

## Keep it in step

Coverage: `adapters/tradestat_meidb/fetch.py` functions named above.

Last confirmed against commit `840b8d6` on 2026-12-10. Move that commit forward
only after running the model and confirming the actions still describe the code.
