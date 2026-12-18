# ScanLingo Design System

## Surface Mode
- **Primary Workspace (`/` and `/documents/[id]`):** `Operate` — calm editorial correspondence desk optimized for reading dense bilingual text, checking deadlines, and exporting files.

## Visual World & Color Tokens
Grounded in physical correspondence paper and crisp archival ink, built for daytime office/home lighting:
- `--bg-canvas`: `#F7F6F2` (warm archival paper ground)
- `--bg-surface`: `#FFFFFF` (crisp letter sheet & reading pane)
- `--bg-subtle`: `#EFECE4` (sidebar, metadata strip, secondary controls)
- `--border-hairline`: `#E0DDD3` (1px structural separation; elevation declared once via border, no stacked shadows)
- `--text-primary`: `#141A21` (deep slate ink, >12:1 contrast on white)
- `--text-secondary`: `#47525E` (muted slate, >=7:1 contrast)
- `--accent-primary`: `#1B4D3E` (deep pine-teal for primary actions: Upload, Analyze, Download English)
- `--accent-primary-hover`: `#143B2F`
- `--status-warning`: `#B45309` (amber ink on `#FEF3C7` tint for upcoming deadlines / medium risk)
- `--status-urgent`: `#B91C1C` (crimson ink on `#FEE2E2` tint for overdue/urgent deadlines & validation errors)
- `--status-success`: `#166534` (forest green on `#DCFCE7` tint for verified extractions)

## Typography
- **UI & Bilingual Reading:** System UI / `"Plus Jakarta Sans"`, `"Segoe UI"`, sans-serif (`15px`–`16px` body, `1.6` line-height, `65ch–75ch` reading column).
- **Dates, Amounts & Reference IDs:** `"JetBrains Mono"`, ui-monospace, monospace with `font-variant-numeric: tabular-nums`.
- **Headings:** Tight tracking (`-0.02em`), clear weight contrast (`600`/`700`), more space above than below.

## Component & Layout Rules
- Top workspace bar (`56px`) with product mark, active AI engine status pill (`Local Ollama` / `API Key`), and quick upload trigger.
- Left triage rail (`280px` desktop, collapsible drawer on mobile) listing uploaded letters with status badge and deadline urgency indicator.
- Main split workspace: **Original Preview / German OCR** paired with **Simple English Translation + Download English** and **Structured Intelligence Panel** (Action Points, Deadlines, Business Problems, Keywords).
- Skeleton loading states while OCR/translation runs; never raw JSON dumps in the UI; every interactive control exposes clear hover, focus-visible ring, disabled, loading, and error states.
