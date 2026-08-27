<!-- dolt-bdd:start -->
## BDD authoring rules (dolt-bdd)

This repo uses dolt-bdd: `.feature` files plus `.bdd/meta/*.jsonl` in git are
the source of truth for BDD steps; a local Dolt database (`.bdd/dolt/`,
gitignored) is the SQL index. Follow these rules whenever you write or edit
Gherkin:

- **ALWAYS run `bdd find-step "<text>"` before writing any new Given/When/Then
  step.** If it returns a strong match, reuse the existing step verbatim or
  record an alias — do not invent a near-duplicate phrasing.
- **New steps are created by writing them in the `.feature` file and then
  running `bdd sync`.** Never register a step any other way.
- **Capture domain vocabulary.** Whenever the user defines a domain term,
  record it with `bdd glossary add --term "..." --definition "..."`.
- **Run `bdd lint` before finishing** any task that touched `.feature` files,
  and resolve its findings (duplicate clusters, pending steps with an
  implemented near-match).
- **Never edit `.bdd/meta/*.jsonl` by hand.** Those files are machine-managed
  by `bdd sync` and the `bdd` CLI; hand edits will drift or be overwritten.
<!-- dolt-bdd:end -->
