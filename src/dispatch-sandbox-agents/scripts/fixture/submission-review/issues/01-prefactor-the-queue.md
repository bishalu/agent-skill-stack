# 01: Prefactor the queue

**What to build:** the queue takes a typed job record instead of a dict, so every later
ticket can add a field without touching call sites.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `enqueue` accepts a `Job` and rejects a dict
- [x] Existing callers pass a `Job`

## Implementation notes

Done in one commit. 14 tests, `pytest -q` green.
