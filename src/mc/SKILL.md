---
name: mc
description: Turn the open decisions and permissions in this conversation into multiple-choice questions, then act on the answers.
---

# /mc: decisions as multiple choice

The owner wants to answer by clicking, not by reading a wall of prose. Every pending decision and permission becomes one question in `AskUserQuestion`; the answers are the instructions for the next step.

## 1. Collect the ledger

Scan the conversation for everything blocked on the owner:

- **Permissions**: any write, deploy, spend, external send, credential use, or deletion you have proposed and not yet been cleared for. Name the exact target and scope (which database, which tables, how many rows, which account, what it costs, whether it can be undone).
- **Decisions**: every fork where you offered options, recommended something, or said "pending your call" or "I'd do X unless".
- **Deferred gates**: choices you parked on a result that has since arrived.

Done when every item still awaiting the owner is on the list, and nothing you can settle from code, data or a sensible default is on it. Settle those yourself and mention them in one line.

## 2. Ask

- Order: permissions first, then decisions by how much downstream work hangs on them.
- At most 4 questions per call, 2–4 options each. If there are more, ask the rest in a second call after the first is answered.
- Each question stands alone: the dialog may hide your earlier text, so name the thing being decided and the fact that makes it a question. A `header` of at most 12 characters.
- Put your recommendation first, labelled `(Recommended)`, with the reason in its description. Options are distinct, concrete actions, each saying what you will do if it is picked.
- Every permission question carries a safer middle option (dry run, local only, a smaller scope) between "approve" and "not yet".
- Use `multiSelect` for choosing which of several independent items to include.

## 3. Read the answers as instructions

- A free-text answer overrides the options. It is often a constraint across the options ("more than two but not all of them") or a new requirement. Satisfy its literal meaning, and resolve any vagueness in it from the evidence you hold, saying how you resolved it.
- An answer that opens a new question you cannot settle from evidence gets a follow-up `/mc` round, not a prose question.
- Then state the decisions in one short list (choice, plus how you read any free text) and start the work they clear. A permission covers only the scope that was named in its question.
