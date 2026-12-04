# 04: Expose the status endpoint

**What to build:** anyone with a submission id can read its status.

**Blocked by:** Prefactor the queue

**Status:** ready-for-agent

- [ ] `GET /submissions/<id>` returns the status
- [ ] An unknown id returns 404

## Blockers

The status vocabulary is not in the spec and three names are in use in the codebase.
Needs an owner decision before the endpoint can name one.
