# ScanLingo Phase 4 — Exact-Format Correspondence Report Specification

- **Status:** Active (`German (de) -> English (en)` single-language scope)
- **Formats Generated:** `exact_report_docx` (`.docx`) and `exact_report_pdf` (`.pdf`)
- **Persistence:** Stored via `StorageBackend` (`tenants/default/generated/{doc_id}/...`) and tracked in `generated_files` (`template_version="v1"`).

## Reference German Letter Classes Supported

Derived directly from verified real-world German official correspondence:

1. **Municipal / Vehicle Compliance Notices** (e.g., *Rhein-Neckar-Kreis Straßenverkehrsamt — Achtung - Fehlender Versicherungsschutz*)
   - Explicit dates (`DD.MM.YYYY`), vehicle make/model/plate (`Aktenzeichen`, `Kennzeichen`), compulsory action consequence, officer/hotline, and bank details.
2. **Tax Office Payment Reminders** (e.g., *Finanzamt Heidelberg — Mahnung*)
   - Tax number (`Steuernummer`), split **`EUR | Ct`** table columns normalized into decimal Euro amounts (`940 | 50` -> `940,50 EUR`), surcharge totals (`Säumniszuschlag`, `Gesamtbetrag`), relative deadlines (`"innerhalb einer Woche"`), payment purpose code (`Verwendungszweck`), `Gläubiger-ID`, and IBAN/BIC pairs.
3. **Traffic / Administrative Hearing Letters** (e.g., *Rhein-Neckar-Kreis Rechtsamt — Anhörung im Bußgeldverfahren*)
   - Case ID (`Aktenzeichen`), online response portal URL (`https://owiportal...`), `Login` + `PIN`, statutory offense details (`OWiG` / `StVO`), and relative deadlines (`"innerhalb einer Woche ab Zugang"`).

## Fixed Section Layout (Exact Correspondence Report)

Every generated `exact_report_docx` and `exact_report_pdf` follows this locked layout order:

1. **Document Banner & Verification Status** — Source filename, document ID, OCR engine/confidence, LLM model used, and active validation notices (if any).
2. **Letter Metadata & Reference Summary Table** — Sender, Recipient, Letter Date, Reference Numbers (`Aktenzeichen` / `Steuernummer`), Payment Reference (`Verwendungszweck`), Legal Basis (`§` citations), and Normalized Amounts (`EUR`).
3. **Executive Context & Risk Assessment** — Concise plain-English summary plus severity-tagged Business Problems & Legal Consequences (`source_quote_de` anchored).
4. **Actionable Checklist & Deadlines** — Combined Explicit ISO Dates (`DD.MM.YYYY` -> `YYYY-MM-DD`) and Relative Deadlines (`"innerhalb einer Woche"`), plus prioritized Action Points.
5. **Payment & Online Portal Credentials** — Masked IBANs/BICs and extracted Response Portals (`URL`, `Login`, `PIN` indicator).
6. **Key Vocabulary (German -> English)** — Domain-tagged term pairs (`term_de -> term_en`).
7. **Complete Plain-English Translation** — Full readable English letter body.
8. **Original Verified German OCR Appendix** — Full German text captured from the scan for audit comparison.
