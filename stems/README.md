# stems/ — local only, on purpose

Acapella, instrumental, drum and bass splits are **derived** artifacts: they can
be regenerated from the full mix, they are large, and no stage of this pipeline
reads them. The planner analyses the mixed track; the human voice enters through
`splices/`, as a take with its own bar-accurate slot — not as a stem.

So this directory is a workbench, not part of the repo:

- `stems/` is gitignored (this README excepted).
- Drop splits here while you work; no code depends on their names.
- Splits never reach version control, and the master audio is never re-encoded
  from them (see `docs/ROADMAP.md`, non-goals).

If a stem ever becomes a real input rather than a convenience, promote it to
`splices/` and say so in `docs/ROADMAP.md`. Do not quietly un-ignore the folder.
