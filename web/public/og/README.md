# OG card snapshot

These 1200x630 PNGs, including the top-level `default.png`, and `manifest.json` are generated from
`contracts/fixtures/api/v1` by `just og`. They are checked in so the README
preview works on GitHub and a plain local `pnpm --filter web build` serves social
cards without an extra generation step.

CI regenerates the cards from the live release before every deployment. Do not
hand-edit the PNGs or `manifest.json`; rerun `just og` instead. The render cache
and generated release notes are intentionally ignored.
