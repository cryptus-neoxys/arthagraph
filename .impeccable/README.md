# Impeccable project configuration

`web/DESIGN.md` deliberately sets 10 px uppercase labels, 11 px mono tables, and
a dense financial-telemetry rhythm. Impeccable's generic 11 px functional-text
and 12 px body-text floors conflict with that design authority, so
`undersized-ui-text` and `tiny-text` are ignored project-wide. Contrast,
padding, hierarchy, and structural rules remain enforced by `just slop`.

Do not use this file to hide contrast failures or layout defects. Fix those in
the component, or add a scoped inline `impeccable-disable` with a reason.
