---
name: code-review
description: Forwards to compound-engineering:ce-code-review.
---

# code-review: forward to Compound's review

This skill holds the `code-review` name so that a step written as "call the Skill tool with
`code-review`" (the closing step of `/implement` and `/implement-spec`) reaches
`compound-engineering:ce-code-review`, the stack's one review owner. It has no review logic of
its own.

1. Call the Skill tool with `compound-engineering:ce-code-review`.
   - If you were given a target (a PR number or URL, a branch, a commit range, or paths) or a
     base, pass it through unchanged as the arguments.
   - Otherwise pass `base:<base>` for the current branch, where `<base>` is the branch it was
     cut from (the upstream default branch when nothing more specific is recorded), so the
     review covers the current branch against its base.
2. Follow that skill to its end. Its result, findings and receipt, is this skill's result.
   Return it as it is.

Do not review the code yourself, and do not start a second reviewer beside it.
