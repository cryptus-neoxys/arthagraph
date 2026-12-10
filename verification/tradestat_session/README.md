# TradeStat session model

The portal rotates its Laravel session after every `POST`. The adapter must
adopt the token from the response, clear the cache when no token arrives, and
never checkpoint a 200 page that is actually a geo-block. This model checks
those rules over every order of two tasks and two retries.

## Code under test

`adapters/tradestat_meidb/fetch.py`:

| Model action | Code |
| --- | --- |
| `Mint` | `_fetch_csrf_token` |
| `PostDataWithToken` / `PostDataWithoutToken` | `_download_task` success, then `_remember_csrf_token` |
| `PostGeoBlock` | `_download_task` body-level geo-block check |
| `PostStale` | `_download_task` with the cached token after rotation |
| `Retry` / `Fail` | the CSRF branch's cache clear, backoff, and final raise |
| `Checkpoint` | the fetch loop after `_parse_portal_stamp` and `_check_availability` |
| `CheckpointGeo` | the pre-726a662 behaviour that trusted every 200 page |

## What is checked

- `NoStaleTokenReuse`: the adapter never sends a token the portal already rotated.
- `CheckpointOnlyData`: every checkpointed task came from a real data page.
- `BoundedRetries`: the retry counter never goes below zero.

Bounds: two tasks, two retries, one token epoch per task. The model checks
safety only. It does not model HTTP transport, backoff timing, HTML parsing, or
liveness.

## Run

```bash
just verify-model
```

The script downloads the pinned TLA+ tools (`v1.8.0`, SHA-256 checked), runs
`Fixed.cfg`, and then requires both replay configurations to fail:

- `BuggyToken.cfg` must violate `NoStaleTokenReuse` (f65c37b).
- `BuggyGeo.cfg` must violate `CheckpointOnlyData` (726a662).

Read a counterexample with the pstack `/statechart` skill. Each TLA+ action maps
to the code in the table above, so the shortest trace is the bug in code terms.

## Sync

Last confirmed against `840b8d6` on 2026-12-10. Move that commit forward only
after re-running the model and confirming these actions still describe the code.
