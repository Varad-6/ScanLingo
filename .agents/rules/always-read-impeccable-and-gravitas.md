---
trigger: always_on
description: Mandatory always-on rule instructing the agent to read and apply both Impeccable and Gravitas skills on every prompt in ScanLingo.
---

# Always-On Skill Mandate: Gravitas + Impeccable

On **every user prompt** in this workspace (`ScanLingo`), before planning or editing:

1. **Read & Apply GRAVITAS** (`.agents/skills/gravitas/SKILL.md`):
   - Always follow the 6 invariants (`Ground before mutating`, `Stay in declared scope`, `Completion needs evidence`, `Never exact-retry a failure`, `Satisfy the contract`, `Say what you can't verify`).
   - Also load:
     - `.agents/skills/gravitas-python/SKILL.md` for Python / FastAPI / pytest / ruff / mypy tasks.
     - `.agents/skills/gravitas-typescript/SKILL.md` for React / Next.js / TypeScript / Vitest / Playwright `.spec.ts` tasks.
     - `.agents/skills/gravitas-highstakes/SKILL.md` for DB schema migrations, auth/security changes, config/env changes, or destructive/hard-to-reverse actions.
   - Report only freshly observed post-edit command outputs (`VERDICT: PASS` or `VERDICT: FAIL -- [reason]`).

2. **Read & Apply Impeccable** (`.agents/skills/impeccable/SKILL.md`):
   - Load `.agents/skills/impeccable/SKILL.md` on every prompt so UI quality and mode awareness (`Operate`, `Read`, `Persuade`, `Experience`) are in context.
   - For any frontend, React/Next.js component/page, CSS/Tailwind, SVG/visual, UX copy, or UI review task, execute the Impeccable workflow (`Setup`, command playbook in `.agents/skills/impeccable/reference/`, and `.agents/skills/impeccable/reference/craft-floor.md` immediately before any UI edit), alongside Gravitas's verification gates.

3. **Respect Project Architecture & Workflow Rules** (`.agents/rules/scanlingo-senior-dev-prompt.md`):
   - Treat `.agents/rules/scanlingo-senior-dev-prompt.md` as an equal hard constraint (e.g., Plan -> Approval -> Execute -> `CHANGELOG.md` gate, decoupled React/Next.js frontend calling FastAPI REST API only, Playwright + unit tests per feature/file, no `git commit` or `git push` without explicit approval).
