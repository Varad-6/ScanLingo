# ScanLingo — Project Agent Instructions

On **every prompt** in this project root, read and apply:

1. **GRAVITAS** (`.agents/skills/gravitas/SKILL.md`):
   - Enforce the 6 invariants, grounded edits, scoped changes, and evidence-backed verification (`VERDICT: PASS` / `VERDICT: FAIL -- [reason]`).
   - Load `.agents/skills/gravitas-python/SKILL.md` for Python/FastAPI/pytest work, `.agents/skills/gravitas-typescript/SKILL.md` for React/Next.js/TypeScript/Playwright work, and `.agents/skills/gravitas-highstakes/SKILL.md` for schema, security, config, or hard-to-reverse changes.

2. **Impeccable** (`.agents/skills/impeccable/SKILL.md`):
   - Apply Impeccable design craft, mode awareness (`Operate`, `Read`, `Persuade`, `Experience`), command playbooks in `.agents/skills/impeccable/reference/`, and read `.agents/skills/impeccable/reference/craft-floor.md` immediately before any UI edit.

3. **ScanLingo Engineering & Gatekeeper Rules** (`.agents/rules/scanlingo-senior-dev-prompt.md`):
   - Stack: Python/FastAPI backend (`backend/`) + React/Next.js/TypeScript frontend (`frontend/`), decoupled over HTTP REST.
   - Workflow: `Plan -> Approval -> Execute -> CHANGELOG.md` for non-trivial changes.
   - Testing: `pytest` + Playwright `.spec.ts` (and `tsc`/Vitest) per feature/file.
   - Hard stop: never run `git commit` or `git push` without explicit user approval in that turn.
