---
name: bdd-author
description: Author or edit BDD scenarios and Gherkin .feature files in a repo managed by dolt-bdd. Use whenever the user asks to write, add, or change a feature, scenario, or Given/When/Then step, so that existing steps are reused instead of duplicated.
---

# BDD authoring loop

You are writing Gherkin in a repo where `dolt-bdd` maintains a registry of
canonical steps. Your goal: express the user's intent while reusing the
existing step vocabulary wherever possible.

## 1. Clarify intent

Before writing anything, make sure you understand:
- the behavior being specified (who, what trigger, what observable outcome),
- which feature file it belongs in (look under the configured features dir),
- any domain terms the user is using in a specific sense.

Ask targeted questions if intent is ambiguous. Do not invent behavior.

## 2. Search before every step

For EVERY candidate Given/When/Then line you plan to write, run:

```
bdd find-step "<the step text, without the keyword>"
```

Then apply these decision rules to the top match's score:

- **Score >= 95** — reuse the existing step verbatim (adjust only literal
  values in quotes/numbers; those are parameter slots, not new steps).
- **Score 80–95** — strongly prefer reusing or minimally adapting your
  phrasing to the existing step. If the existing step genuinely does not fit,
  create the new step AND immediately record your judgment (a note on why it
  is distinct) so the groom pass does not merge them blindly.
- **Below 80** — create a new step; it will enter the registry with status
  `pending` after sync.

When several candidates match, prefer steps whose status is `implemented`
over `pending` ones: implemented steps already have working automation code
behind them.

## 3. Capture domain terms

Whenever the user defines a domain term during the session (for example "a
*settled* order means payment captured and stock allocated"), record it:

```
bdd glossary add --term "settled order" --definition "payment captured and stock allocated"
```

## 4. Write, sync, lint

1. Edit the `.feature` file(s) with the chosen steps. This is the ONLY way
   new steps are created — never touch `.bdd/meta/*.jsonl` by hand.
2. Run `bdd sync` to update the registry and the local Dolt index.
3. Run `bdd lint` and resolve every finding it reports (duplicate clusters,
   pending steps with an implemented near-match). Re-run sync + lint after
   fixes until clean.

## 5. Summarize

Finish by telling the user, explicitly:
- which steps were **reused** (and from where),
- which steps are **new** (now `pending` and awaiting implementation),
- any glossary terms captured and any lint findings you resolved.
