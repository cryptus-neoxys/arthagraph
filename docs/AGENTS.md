# docs/

Operational and security prose. Keep it short, concrete, and current.

- `RUNBOOK.md`: backfills, `upstream-drift` and `prod-incident` response, rollback, web-only
  deploys and Worker Previews, and the custom-domain cutover checklist.
- The root `SECURITY.md` covers vulnerability reporting, the read-only zero-PII posture, and
  licensed-data boundaries.

## Rules

- Every command must be copy-pasteable from the repository root.
- Name workflow files and secrets exactly as they exist.
- Do not document speculative infrastructure or paid services; runtime cost stays at zero.
- Update the runbook in the same change that renames a workflow, pointer, or guardrail.
