# dolt-bdd

A BDD scenario and step registry built for **agentic authoring**. Feature
files and JSONL metadata committed to git are the source of truth; a local,
disposable [Dolt](https://www.dolthub.com/) database is the SQL index. Claude
Code skills drive the authoring workflow so agents reuse the existing step
vocabulary instead of inventing near-duplicates.

## Why

Gherkin suites rot in a very specific way when agents (or large teams) write
them: every session re-invents steps that already exist, phrased slightly
differently — "Given the user is logged in", "Given a logged-in user", "Given
I am signed in". Each variant needs its own step definition, none of them are
discoverable, and the suite drifts into an unmaintainable pile of synonyms.

dolt-bdd attacks that drift at authoring time:

- a **canonical step registry** with normalized step IDs, so identical steps
  are recognized regardless of literal values, casing, or whitespace;
- **layered search** (`bdd find-step`: exact → fuzzy → semantic) that agents
  are required to run before writing any new Given/When/Then;
- **aliases** that redirect retired phrasings to their canonical survivor;
- a **glossary** of domain terms captured during authoring sessions;
- **lint** that flags near-duplicate clusters and pending steps whose
  near-match is already implemented.

## Architecture

```
        git (committed truth)                       local, gitignored
 ┌──────────────────────────────┐            ┌──────────────────────────┐
 │  features/**/*.feature       │            │  .bdd/dolt/  (Dolt DB)   │
 │  .bdd/meta/steps.jsonl       │  bdd sync  │   steps, aliases,        │
 │  .bdd/meta/aliases.jsonl     ├───────────▶│   features, scenarios,   │
 │  .bdd/meta/glossary.jsonl    │  (rebuild) │   scenario_steps,        │
 │  .bdd/meta/embeddings.jsonl  │            │   glossary               │
 └──────────────┬───────────────┘            └────────────┬─────────────┘
                │                                         │
                │ parse + scan impls                      │ SQL queries
                ▼                                         ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │                         bdd CLI                                      │
 │   init · sync · verify · find-step · lint · glossary · sql · stats   │
 └──────────────┬───────────────────────────────────────────────────────┘
                │ invoked by
                ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │   Claude Code skills:  bdd-author (write scenarios, reuse steps)     │
 │                        bdd-groom  (dedupe, alias, consolidate)       │
 │   + CLAUDE.md rules    + git pre-commit hook (auto-sync)             │
 └──────────────────────────────────────────────────────────────────────┘
```

## Truth model (beads-inspired)

The design follows the [beads](https://github.com/steveyegge/beads) pattern:
**append-friendly JSONL in git is canonical; the database is a disposable
local index.**

- `.feature` files are the canonical description of features and scenarios.
  Features/scenarios are *never* persisted to JSONL — they are re-derived
  from the feature files on every sync.
- `.bdd/meta/*.jsonl` is the canonical record of everything that is *not*
  expressible in Gherkin: step registry (IDs, status, implementation
  pointers), aliases, glossary, cached embeddings. One JSON object per line,
  sorted keys, lines sorted by ID, atomic writes — so diffs are minimal and
  merges are painless.
- `.bdd/dolt/` is a **gitignored** Dolt database rebuilt by `bdd sync`. Lose
  it, delete it, clone fresh — `bdd sync` regenerates it. It exists purely to
  give agents and humans a real SQL surface over the registry.

`bdd verify` is the CI gate: it recomputes the registry from the feature
files and compares against the committed JSONL, failing on drift.

## Install

```sh
uv tool install "dolt-bdd[semantic]"
```

Requires:
- Python >= 3.11
- the [`dolt` CLI](https://docs.dolthub.com/introduction/installation) on
  your PATH (the local SQL index engine)
- the `semantic` extra pulls in a small local embedding model
  ([model2vec](https://github.com/MinishLab/model2vec)) for semantic step
  matching; without it, `find-step` still does exact and fuzzy matching.

## Quickstart

```sh
cd your-repo
bdd init                       # scaffold .bdd/, hook, skills, CLAUDE.md rules

# write features/checkout.feature ... then:
bdd sync                       # parse features + scan impls -> JSONL + Dolt

bdd find-step "the user is logged in"     # search before writing a step
bdd lint                       # near-duplicates & drift report
bdd glossary add --term "settled order" \
    --definition "payment captured and stock allocated"
bdd sql "SELECT status, COUNT(*) FROM steps GROUP BY status"
bdd stats                      # registry overview
```

## The agent workflow

`bdd init` installs two Claude Code skills into `.claude/skills/` and appends
an agent-rules section to your `CLAUDE.md`:

- **bdd-author** — the authoring loop. Before writing *any* step the agent
  runs `bdd find-step`; a score ≥ 95 means reuse verbatim, 80–95 means prefer
  reuse/adapt (or create and record why it is distinct), below that a new
  step is created with status `pending`. Domain terms defined by the user are
  captured with `bdd glossary add`. After editing feature files the agent
  runs `bdd sync` then `bdd lint` and resolves findings, and reports
  new-vs-reused steps.
- **bdd-groom** — maintenance. Runs `bdd lint`, picks a survivor for each
  duplicate cluster (prefer `implemented`, then most-used via `bdd sql`),
  rewrites feature files to the survivor, records retired phrasings with
  `bdd alias add`, re-syncs, and proposes bindings for pending steps whose
  near-match is already implemented.

A pre-commit hook keeps `.bdd/meta/` in sync automatically: it runs
`bdd sync` and stages the result before every commit, and aborts the commit
if sync fails.

## JSONL file formats

All under `.bdd/meta/`, one record per line, sorted by `id`:

| File | Record | Key fields |
| --- | --- | --- |
| `steps.jsonl` | canonical step | `id`, `text`, `normalized`, `keyword_class` (context/action/outcome), `status` (pending/implemented/deprecated), `slots`, `impl` (scanner, pattern, path, line), `tags`, `notes`, `created_at` |
| `aliases.jsonl` | retired phrasing → survivor | `id`, `alias_text`, `canonical_id`, `reason`, `created_at` |
| `glossary.jsonl` | domain term | `id`, `term`, `definition`, `examples`, `related`, `source`, `created_at`, `updated_at` |
| `embeddings.jsonl` | cached vector | `id` (content+model key), `step_id`, `model`, `vector` |

Never edit these by hand — `bdd sync` and the CLI own them.

## FAQ

**Why not commit the Dolt database?**
Binary-ish database noise in git buys nothing: everything in `.bdd/dolt/` is
derived from the feature files and the JSONL, and `bdd sync` rebuilds it in
seconds. Committing only text (features + JSONL) keeps diffs reviewable and
merges trivial — the index is per-clone and disposable.

**Why Dolt at all, instead of just the JSONL?**
Because grooming and impact analysis are *queries*. "Which scenarios use this
step?", "which pending steps have an implemented near-match?", "what breaks
if we retire this phrasing?" are SQL joins across steps, scenarios, and
scenario_steps — awkward over JSONL, one-liners in `bdd sql`. And because
Dolt is a *versioned* SQL database: `dolt diff` between sync points shows
exactly how the registry changed between two states of the repo, which is a
grooming superpower plain SQLite would not give you.

**What if two branches both add steps?**
The JSONL is sorted, one record per line, with content-derived IDs — merges
usually just work, and `bdd sync` + `bdd lint` after merge flags any semantic
duplicates the textual merge could not see.

**Do I need the `semantic` extra?**
No. Exact and fuzzy (RapidFuzz) matching work without it. The extra adds a
small local embedding model so `find-step` also catches paraphrases that
share little surface text.
