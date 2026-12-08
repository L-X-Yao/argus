# Review packets

A review packet freezes one candidate and binds a verdict to its exact diff.
The pre-push hook refuses a push to `main` that contains a `fix:` commit or an
FC-coupled change unless a PASS verdict exists for the pushed commit. Docs, CI,
test and chore commits, Dependabot included, stay free.

This is the cross-project review-packet spec v1.0 (`review-packet/2`, frozen
2026-12-08) on argus terms. The tool is `scripts/review_packet.py`; the hook is
`.githooks/pre-push`; the review rule sits in `CONTRIBUTING.md` under Review.

## When a packet is needed

A push to `main` that contains either

- a commit whose subject starts with `fix:` or `fix(...):`, or
- a change under `backend/commands/`, `backend/mavlink_handlers.py`,
  `backend/mavlink_dispatch.py`, `backend/mavlink_frame.py`,
  `backend/param_manager.py`, `backend/drone_link.py`,
  `backend/firmware_flash.py`, `src/lib/fc/` or `src/lib/mavlink/`.

Every other push needs no verdict; `check-push` prints which rule applied.

## Flow

1. The writer commits on `collab/<topic>` and runs the local gates.
2. The integrator merges the branch into `main` locally (`--no-ff`) without
   pushing. The reviewer reads the merged result, not the branch diff alone.
3. The integrator creates the packet for the merge commit:

   ```bash
   python scripts/review_packet.py packet \
     --task-id argus-YYYY-MM-DD-slug --base origin/main \
     --brief <task brief> [--test-command ... --test-log ... --evidence-level ...]
   ```

4. The reviewer writes the verdict against that packet. The writer's
   conclusions stay out of the packet; the packet records `blind` when the
   reviewer saw only the diff and the brief.

   ```bash
   python scripts/review_packet.py verdict --packet <packet.json> \
     --verdict PASS --model step-5 --session argus-step --findings <findings.json>
   ```

5. The integrator verifies, then pushes:

   ```bash
   python scripts/review_packet.py verify --repo . --base origin/main --head HEAD
   ```

The packet is bound to `head_sha`, `base_tree` and `diff_sha256`. A new commit,
a rebase or a different merge base makes it stale; create a new packet.

## What a verdict contains

A verdict carries `task_id`, `packet_hash`, `diff_sha256`, `base_tree`,
`head_sha`, `model`, `session`, `review_kind`, the findings, `false_positives`,
`rework`, the verdict value and `signed_at`.

A finding needs `file` and `line`, or an exact reproduction or commit, plus
`tier` (blocker, must_fix, suggestion), `severity` (high, medium, low) and
`status` (open, fixed, declined). A `fixed` finding needs a `fail_first_commit`
that exists in the repository, or equivalent `fixed_evidence`. A PASS with an
open blocker or must_fix is refused. `NO_DATA` and `STALE` are never PASS.

The packet embeds `packet_hash`, the SHA-256 of its canonical JSON without that
field; a verdict binds to it. `verify --packet <packet> --verdict <verdict>`
checks that pair without a repository or the ledger, and is the interface the
cross-project conformance suite uses.

## Ledger and files

Everything is local, under `$(git rev-parse --git-common-dir)`; nothing is
committed:

| Path | Content |
| --- | --- |
| `review-ledger.jsonl` | append-only, mode 0600, one JSON object per verdict |
| `review/packets/<task_id>.json` | the frozen packet |
| `review/verdicts/<task_id>/<model>__<session>.json` | the verdict |

The ledger index is the packet's `head_sha`, `base_tree` and `diff_sha256`, plus
the model and session. The same diff from another model is a new cross verdict;
a different diff needs a new packet.

## Exemptions and bypass

- Docs, CI, test and chore commits, Dependabot included, need no verdict.
- An emergency push needs the maintainer's approval. Only then use
  `git push --no-verify`, and record it immediately:

  ```bash
  python scripts/review_packet.py bypass --task-id <id> --head <sha> \
    --reason "<why>" --approved-by <who>
  ```

  A bypass is not a PASS and does not satisfy `verify`; the next batch reviews
  the change. An FC or safety emergency still needs both reviews or a written
  waiver from the maintainer.

## Limits of this version

- Hunk-level inheritance is not implemented; a changed diff needs a new packet.
- Superseding a frozen packet (`--supersede`) is not implemented; close the
  review and open a new packet.
- Automatic gate expiry and the 7-day gate window are not implemented. A gate
  expires only when a packet carries `gate.result=PASS` and an `expires_at`.
- `verify_head` does not check the packet schema yet (finding L4); the
  file-level verify does. It takes a tampered packet plus a recomputed ledger
  entry to matter. The fix rides the next code batch.
- GitHub-side squash merges, Dependabot included, do not run the local hook and
  are exempt by class. Code changes go through the local packet flow, not a
  GitHub merge.
- The ledger is per clone and is not a release record; git history is.
