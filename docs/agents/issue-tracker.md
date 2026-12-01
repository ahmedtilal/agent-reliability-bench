# Issue tracker

Issues and specs live in `.scratch/` as Markdown files.

- Use one directory per feature at `.scratch/<feature-slug>/`.
- Publish the feature spec as `spec.md` in that directory.
- Create each implementation issue as a separate `issues/<NN>-<slug>.md` file, starting at `01`.
- Record the triage state on a `Status:` line near the top of the spec or issue. Use the vocabulary in `triage-labels.md`.
- Append discussion under `## Comments` at the bottom of the file.

When fetching a ticket, read the referenced path or locate the numbered issue in the feature directory.

## Wayfinding

- Keep the effort map at `.scratch/<effort>/map.md` and create one issue file per child ticket.
- Record each child's `Type:` as `research`, `prototype`, `grilling`, or `task`. Track work on that child with `Status: claimed` or `Status: resolved`.
- List prerequisites on a `Blocked by:` line using issue numbers. A child is unblocked once its prerequisites are resolved. Take the first unblocked, unclaimed child by number.
- Save `Status: claimed` before starting. When finished, append `## Answer`, save `Status: resolved`, and link the answer from the map's Decisions-so-far section.
