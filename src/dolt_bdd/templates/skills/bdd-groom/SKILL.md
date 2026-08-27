---
name: bdd-groom
description: Groom and de-duplicate the dolt-bdd step registry. Use when the user asks to clean up, consolidate, dedupe, or maintain BDD steps/features, or after bdd lint reports duplicate clusters or drifting step definitions.
---

# BDD registry grooming

You are consolidating the step registry so every behavior has exactly one
canonical phrasing. Work in passes and keep the repo consistent after each.

## 1. Survey

Run `bdd lint` to get the current findings: near-duplicate step clusters and
pending steps whose near-match is already implemented. Also run `bdd stats`
for a baseline snapshot to compare against at the end.

## 2. Resolve each duplicate cluster

For each cluster reported by lint:

1. **Pick a survivor.** Prefer, in order:
   - a step with status `implemented` (it has automation code behind it),
   - otherwise the most-used step. Check usage via the Dolt index, e.g.:
     ```
     bdd sql "SELECT step_id, COUNT(*) AS uses FROM scenario_steps GROUP BY step_id ORDER BY uses DESC"
     ```
2. **Rewrite the feature files** so every scenario in the cluster uses the
   survivor's phrasing (keep literal values/parameters intact).
3. **Record the retired phrasing** as an alias so future `bdd find-step`
   calls redirect to the survivor:
   ```
   bdd alias add --alias "<retired phrasing>" --canonical "<survivor phrasing>" --reason "groomed duplicate"
   ```
4. Run `bdd sync` to re-index.

Never edit `.bdd/meta/*.jsonl` by hand — always go through feature-file edits
and the CLI.

## 3. Bind pending steps to implementations

For each `pending` step whose near-match is `implemented`:
- If the phrasings mean the same thing, reword the pending usages in the
  feature files to the implemented step (then alias + sync as above).
- If they genuinely differ, propose to the user how the pending step should
  be bound to new automation code; do not silently merge distinct behaviors.

## 4. Verify and report

Re-run `bdd lint` until clean (or all remaining findings are deliberate and
explained). Finish with a before/after summary for the user: step counts,
clusters resolved, aliases added, feature files rewritten, and anything left
that needs a human decision.
