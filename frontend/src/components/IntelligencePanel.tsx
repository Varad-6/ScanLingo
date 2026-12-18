"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  CalendarClock,
  CheckSquare,
  FileCheck2,
  Phone,
  ShieldAlert,
  Tag,
  Users,
} from "lucide-react";
import type { LetterIntelligence } from "@/types/document";

interface IntelligencePanelProps {
  intelligence: LetterIntelligence;
  onHighlightLines?: (lineIds: string[]) => void;
  onSubmitFeedback?: (field: string, wrongValue: string, rightValue: string) => Promise<void>;
}

function expandLineRange(rangeStr?: string | null): string[] {
  if (!rangeStr) return [];
  const match = rangeStr.match(/(P?\d+-?L)(\d+)[-–](?:P?\d+-?L)?(\d+)/);
  if (!match) return [rangeStr.trim()];
  const prefix = match[1];
  const start = Number(match[2]);
  const end = Number(match[3]);
  const ids: string[] = [];
  for (let i = start; i <= Math.min(end, start + 10); i += 1) {
    ids.push(`${prefix}${String(i).padStart(3, "0")}`);
  }
  return ids;
}

export function IntelligencePanel({
  intelligence,
  onHighlightLines,
  onSubmitFeedback,
}: IntelligencePanelProps) {
  const [checkedActions, setCheckedActions] = useState<Record<number, boolean>>({});
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [fbField, setFbField] = useState("sender");
  const [fbRight, setFbRight] = useState("");
  const [fbSavedMsg, setFbSavedMsg] = useState<string | null>(null);

  const handleSaveFeedback = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!onSubmitFeedback || !fbRight.trim()) return;
    await onSubmitFeedback(fbField, "", fbRight.trim());
    setFbSavedMsg(`Saved correction for ${fbField}.`);
    setFbRight("");
    setFeedbackOpen(false);
  };

  const toggleAction = (idx: number) => {
    setCheckedActions((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };
  const docType = intelligence.parties.doc_type ?? "other";
  const isNonBusiness = ![
    "invoice",
    "collection_letter",
    "bank",
    "employer",
    "utility",
    "other",
  ].includes(docType);
  const riskHeading = isNonBusiness ? "Risks & Consequences" : "Business Problems & Risks";
  const hasPaymentDue =
    intelligence.parties.amount_due_eur != null ||
    intelligence.parties.monetary_amounts.length > 0;
  const correctedSet = new Set(intelligence.parties.ocr_corrected_fields ?? []);

  return (
    <section aria-label="Extracted letter intelligence" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {intelligence.overdue_banner && (
        <div
          role="alert"
          className="surface-card"
          style={{
            backgroundColor: "var(--status-urgent-bg)",
            borderColor: "#ef4444",
            color: "var(--status-urgent)",
            padding: "12px 16px",
            fontWeight: 600,
          }}
        >
          {intelligence.overdue_banner}
        </div>
      )}

      {(intelligence.validation_warnings.length > 0 || intelligence.low_confidence_summary) && (
        <div
          role="alert"
          className="surface-card"
          style={{
            backgroundColor: "var(--status-warning-bg)",
            borderColor: "#f59e0b",
            color: "var(--status-warning)",
            padding: "12px 16px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600, marginBottom: 4 }}>
            <AlertTriangle size={16} aria-hidden="true" />
            Verification notices
          </div>
          {intelligence.validation_warnings.length > 0 && (
            <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13.5 }}>
              {intelligence.validation_warnings.map((warn, i) => (
                <li key={`${warn}-${i}`}>{warn}</li>
              ))}
            </ul>
          )}
          {intelligence.low_confidence_summary && (
            <details style={{ marginTop: 8, fontSize: 13 }}>
              <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                {intelligence.low_confidence_summary}
              </summary>
              {intelligence.low_confidence_line_ids && intelligence.low_confidence_line_ids.length > 0 && (
                <div style={{ marginTop: 4, display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {intelligence.low_confidence_line_ids.map((lid) => (
                    <span key={lid} className="mono-tabular">
                      {lid}
                    </span>
                  ))}
                </div>
              )}
            </details>
          )}
        </div>
      )}

      <div className="surface-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
          <h3 style={{ margin: 0, fontSize: 15.5, fontWeight: 700 }}>
            Context Summary
          </h3>
          {intelligence.parties.doc_label && (
            <span className="status-badge status-uploaded">{intelligence.parties.doc_label}</span>
          )}
        </div>
        <p style={{ margin: 0, color: "var(--text-primary)", maxWidth: "75ch" }}>
          {intelligence.summary_context || "No summary generated."}
        </p>
        {intelligence.parties.urgency_reasons && intelligence.parties.urgency_reasons.length > 0 && (
          <div style={{ marginTop: 8, fontSize: 12.5, color: "var(--text-secondary)" }}>
            <strong>Urgency factors:</strong> {intelligence.parties.urgency_reasons.join(" · ")}
          </div>
        )}
        {intelligence.parties.consult_hint && (
          <div style={{ marginTop: 8, fontSize: 12.5, color: "var(--text-secondary)", fontStyle: "italic" }}>
            {intelligence.parties.consult_hint}
          </div>
        )}
        {intelligence.parties.things_not_in_scan && intelligence.parties.things_not_in_scan.length > 0 && (
          <div style={{ marginTop: 8, fontSize: 12.5, color: "var(--status-warning)" }}>
            Note: {intelligence.parties.things_not_in_scan.join(" ")}
          </div>
        )}
      </div>

      <div className="intel-grid">
        <div className="surface-card">
          <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
            <CalendarClock size={16} aria-hidden="true" />
            Deadlines & Key Dates
          </h3>
          {intelligence.deadlines.length === 0 ? (
            <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: 13.5 }}>
              No explicit deadlines detected in this letter.
            </p>
          ) : (
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 10 }}>
              {intelligence.deadlines.map((dl, idx) => (
                <li
                  key={`${dl.description}-${idx}`}
                  style={{
                    padding: "10px 12px",
                    borderRadius: 8,
                    border: "1px solid var(--border-hairline)",
                    backgroundColor: "var(--bg-canvas)",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    gap: 10,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 14 }}>{dl.description}</div>
                    {dl.raw_german_date && (
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                        German original: <span className="mono-tabular">{dl.raw_german_date}</span>
                      </div>
                    )}
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4 }}>
                    <span className="mono-tabular" style={{ fontWeight: 700, fontSize: 13 }}>
                      {dl.iso_date ?? (dl.is_relative ? "Relative window" : "Date unclear")}
                      {dl.is_estimated ? " (Est.)" : ""}
                    </span>
                    {dl.is_overdue && (
                      <span className="status-badge status-failed">
                        OVERDUE{dl.days_overdue ? ` · ${dl.days_overdue}d` : ""}
                      </span>
                    )}
                    {dl.is_urgent && !dl.is_overdue && (
                      <span className="status-badge status-failed">Urgent</span>
                    )}
                    {dl.line_id && onHighlightLines && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: "2px 8px", fontSize: 11 }}
                        onClick={() => onHighlightLines([dl.line_id as string])}
                      >
                        Locate {dl.line_id}
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="surface-card">
          <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
            <CheckSquare size={16} aria-hidden="true" />
            Action Points
          </h3>
          {intelligence.parties.no_action_required ? (
            <div
              role="status"
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                backgroundColor: "var(--bg-canvas)",
                border: "1px solid var(--border-hairline)",
                fontSize: 13.5,
              }}
            >
              <strong>No action required:</strong>{" "}
              {intelligence.parties.no_action_reason ||
                "The sender closed or discontinued this matter."}
            </div>
          ) : intelligence.action_points.length === 0 ? (
            <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: 13.5 }}>
              No required actions identified.
            </p>
          ) : (
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 10 }}>
              {intelligence.action_points.map((act, idx) => {
                const done = Boolean(checkedActions[idx]);
                return (
                  <li
                    key={`${act.action}-${idx}`}
                    style={{
                      padding: "10px 12px",
                      borderRadius: 8,
                      border: "1px solid var(--border-hairline)",
                      backgroundColor: "var(--bg-canvas)",
                    }}
                  >
                    <label style={{ display: "flex", alignItems: "flex-start", gap: 9, cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={done}
                        onChange={() => toggleAction(idx)}
                        style={{ marginTop: 3 }}
                      />
                      <span style={{ flex: 1 }}>
                        <span
                          style={{
                            fontWeight: 600,
                            fontSize: 14,
                            textDecoration: done ? "line-through" : "none",
                            color: done ? "var(--text-secondary)" : "var(--text-primary)",
                          }}
                        >
                          {act.title || act.action}
                        </span>
                        {act.alternatives && act.alternatives.length > 0 && (
                          <ul style={{ margin: "6px 0 4px", paddingLeft: 18, fontSize: 13, color: "var(--text-primary)" }}>
                            {act.alternatives.map((alt, aIdx) => (
                              <li key={`${alt}-${aIdx}`}>{alt}</li>
                            ))}
                          </ul>
                        )}
                        {act.constraints && act.constraints.length > 0 && (
                          <div style={{ marginTop: 4, fontSize: 12.5, color: "var(--status-warning)" }}>
                            Not accepted: {act.constraints.join("; ")}
                          </div>
                        )}
                        <span style={{ display: "flex", gap: 8, marginTop: 4, flexWrap: "wrap", fontSize: 12 }}>
                          <span className={`status-badge ${act.priority === "high" ? "status-failed" : "status-uploaded"}`}>
                            {act.priority} priority
                          </span>
                          {act.provenance === "suggested" && (
                            <span className="status-badge status-warning">Suggested (not in letter)</span>
                          )}
                          {act.deadline_ref && act.provenance !== "suggested" && (
                            <span className="mono-tabular" style={{ color: "var(--text-secondary)" }}>
                              By {act.deadline_ref}
                            </span>
                          )}
                          {act.owner_hint && (
                            <span style={{ color: "var(--text-secondary)" }}>Owner: {act.owner_hint}</span>
                          )}
                        </span>
                        {act.source_quote_de && (
                          <span style={{ display: "block", marginTop: 5, fontSize: 12.5, color: "var(--text-secondary)" }}>
                            Source: &ldquo;{act.source_quote_de}&rdquo;
                          </span>
                        )}
                        {act.source_line_ids && act.source_line_ids.length > 0 && onHighlightLines && (
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: "2px 8px", fontSize: 11, marginTop: 6 }}
                            onClick={() => onHighlightLines(act.source_line_ids ?? [])}
                          >
                            Highlight {act.source_line_ids.join(", ")} on scan
                          </button>
                        )}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="surface-card">
          <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
            <ShieldAlert size={16} aria-hidden="true" />
            {riskHeading}
          </h3>
          {intelligence.business_problems.length === 0 ? (
            <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: 13.5 }}>
              No risks flagged.
            </p>
          ) : (
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 10 }}>
              {intelligence.business_problems.map((prob, idx) => (
                <li
                  key={`${prob.issue}-${idx}`}
                  style={{
                    padding: "10px 12px",
                    borderRadius: 8,
                    border: "1px solid var(--border-hairline)",
                    backgroundColor: "var(--bg-canvas)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
                    <span style={{ fontWeight: 600, fontSize: 14 }}>{prob.issue}</span>
                    <span className={`status-badge ${prob.severity === "high" ? "status-failed" : "status-warning"}`}>
                      {prob.severity}
                    </span>
                  </div>
                  {prob.source_quote_de && (
                    <div style={{ marginTop: 4, fontSize: 12.5, color: "var(--text-secondary)" }}>
                      {prob.line_range ? `${prob.line_range}: ` : "Source: "}
                      &ldquo;{prob.source_quote_de}&rdquo;
                    </div>
                  )}
                  {prob.line_range && onHighlightLines && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "2px 8px", fontSize: 11, marginTop: 6 }}
                      onClick={() => onHighlightLines(expandLineRange(prob.line_range))}
                    >
                      Locate {prob.line_range} on scan
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="surface-card">
          <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
            <Tag size={16} aria-hidden="true" />
            Keywords & Parties
          </h3>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 14 }}>
            {intelligence.keywords.length === 0 ? (
              <span style={{ color: "var(--text-secondary)", fontSize: 13.5 }}>No keywords tagged.</span>
            ) : (
              intelligence.keywords.map((kw, idx) => (
                <span
                  key={`${kw.term_de}-${idx}`}
                  style={{
                    padding: "3px 10px",
                    borderRadius: 999,
                    border: "1px solid var(--border-hairline)",
                    backgroundColor: "var(--bg-subtle)",
                    fontSize: 12.5,
                  }}
                >
                  <strong>{kw.term_de}</strong> → {kw.term_en}
                </span>
              ))
            )}
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border-hairline)",
              paddingTop: 10,
              fontSize: 13.5,
              display: "grid",
              gap: 6,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600 }}>
              <Users size={14} aria-hidden="true" />
              Parties & References
            </div>
            {intelligence.parties.doc_type && intelligence.parties.doc_type !== "other" && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Letter Type: </span>
                <span className="status-badge status-uploaded">{intelligence.parties.doc_type}</span>
              </div>
            )}
            <div>
              <span style={{ color: "var(--text-secondary)" }}>Sender: </span>
              {[intelligence.parties.sender, intelligence.parties.office]
                .filter(Boolean)
                .join(" · ") || "None found in letter"}
            </div>
            <div>
              <span style={{ color: "var(--text-secondary)" }}>Recipient: </span>
              {intelligence.parties.recipient ?? "None found in letter"}
              {intelligence.parties.recipient_address ? ` (${intelligence.parties.recipient_address})` : ""}
            </div>
            {intelligence.parties.contact_person && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Contact Officer: </span>
                {intelligence.parties.contact_person}
              </div>
            )}
            {intelligence.parties.citations && intelligence.parties.citations.length > 0 && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Citations (§): </span>
                <span className="mono-tabular">{intelligence.parties.citations.join("; ")}</span>
              </div>
            )}
            {intelligence.parties.reference_numbers.length > 0 && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>References: </span>
                <span className="mono-tabular">
                  {intelligence.parties.reference_numbers.join(", ")}
                </span>
              </div>
            )}
            {hasPaymentDue && intelligence.parties.payment_reference && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Payment Ref (Verwendungszweck): </span>
                <span className="mono-tabular">{intelligence.parties.payment_reference}</span>
              </div>
            )}
            {hasPaymentDue && intelligence.parties.creditor_id && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Creditor ID: </span>
                <span className="mono-tabular">{intelligence.parties.creditor_id}</span>
              </div>
            )}
            {intelligence.parties.vehicle_details ? (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Vehicle: </span>
                <span className="mono-tabular">
                  {[
                    intelligence.parties.vehicle_details.make,
                    intelligence.parties.vehicle_details.vehicle_type,
                    intelligence.parties.vehicle_details.vehicle_class,
                    intelligence.parties.vehicle_details.plate,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </div>
            ) : (
              intelligence.parties.vehicle_plates &&
              intelligence.parties.vehicle_plates.length > 0 && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>Vehicle Plate: </span>
                  <span className="mono-tabular">
                    {intelligence.parties.vehicle_plates.join(", ")}
                  </span>
                </div>
              )
            )}
            {intelligence.parties.money_direction === "receive" &&
            intelligence.parties.refund_amount_eur != null ? (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>Refund / Credit Due to You: </span>
                <span className="mono-tabular" style={{ fontWeight: 700, color: "var(--accent-pine)" }}>
                  {intelligence.parties.refund_amount_eur.toFixed(2)} EUR (Receive)
                </span>
              </div>
            ) : (
              hasPaymentDue && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>Payment Due Amounts: </span>
                  <span className="mono-tabular">
                    {intelligence.parties.monetary_amounts.join(", ")}
                  </span>
                </div>
              )
            )}
            {intelligence.parties.iban_masked.length > 0 && (
              <div>
                <span style={{ color: "var(--text-secondary)" }}>
                  {hasPaymentDue
                    ? "Masked IBAN: "
                    : "Authority bank details (no payment requested): "}
                </span>
                <span className="mono-tabular">
                  {intelligence.parties.iban_masked
                    .map((iban, i) => {
                      const bank = intelligence.parties.bank_names?.[i];
                      const bic = intelligence.parties.bic_codes?.[i];
                      const holder = intelligence.parties.bank_account_holder;
                      const meta = [holder, bank, bic ? `BIC ${bic}` : null].filter(Boolean);
                      return meta.length > 0 ? `${iban} (${meta.join(", ")})` : iban;
                    })
                    .join("; ")}
                </span>
                {intelligence.parties.qr_payments?.some((q) => q.matches_ocr_iban) && (
                  <span className="status-badge status-ready" style={{ marginLeft: 8 }}>
                    Matches payment QR
                  </span>
                )}
                {intelligence.parties.model_read_fields?.includes("iban_model_read") && (
                  <span className="status-badge status-warning" style={{ marginLeft: 6 }}>
                    model-read
                  </span>
                )}
              </div>
            )}
            {intelligence.parties.qr_payments && intelligence.parties.qr_payments.length > 0 && (
              <div style={{ marginTop: 6, display: "grid", gap: 6 }}>
                {intelligence.parties.qr_payments.map((qr, qIdx) => (
                  <div
                    key={`${qr.qr_type}-${qIdx}`}
                    className="mono-tabular"
                    style={{
                      padding: "6px 8px",
                      borderRadius: 6,
                      backgroundColor: "var(--bg-canvas)",
                      border: "1px solid var(--border-hairline)",
                      fontSize: 12,
                    }}
                  >
                    {qr.qr_type === "epc_girocode" ? (
                      <>
                        <strong>EPC Payment QR:</strong> {qr.creditor_name || "Beneficiary"} ·{" "}
                        {qr.iban_masked} · {qr.amount_eur != null ? `${qr.amount_eur.toFixed(2)} EUR` : "Amount open"}
                        {qr.reference ? ` · Ref: ${qr.reference}` : ""}
                        {qr.matches_ocr_iban && (
                          <span className="status-badge status-ready" style={{ marginLeft: 6 }}>
                            Matches payment QR
                          </span>
                        )}
                      </>
                    ) : (
                      <>
                        <strong>QR Link:</strong> {qr.url}{" "}
                        {qr.unverified_link && (
                          <span className="status-badge status-warning">unverified link</span>
                        )}
                      </>
                    )}
                  </div>
                ))}
              </div>
            )}
            {intelligence.parties.portals && intelligence.parties.portals.length > 0 && (
              <div style={{ marginTop: 4 }}>
                <div style={{ color: "var(--text-secondary)", marginBottom: 4 }}>Response Portal:</div>
                {intelligence.parties.portals.map((portal) => (
                  <div
                    key={portal.url}
                    className="mono-tabular"
                    style={{
                      padding: "6px 8px",
                      borderRadius: 6,
                      backgroundColor: "var(--bg-canvas)",
                      border: "1px solid var(--border-hairline)",
                      fontSize: 12,
                      wordBreak: "break-all",
                    }}
                  >
                    <a
                      href={portal.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ color: "var(--accent-pine)", fontWeight: 600 }}
                    >
                      {portal.url}
                    </a>
                    {(portal.login || portal.pin_masked) && (
                      <div style={{ color: "var(--text-secondary)", marginTop: 2 }}>
                        {portal.login ? `Login: ${portal.login}` : ""}
                        {portal.login && portal.pin_masked ? " · " : ""}
                        {portal.pin_masked ? `PIN: ${portal.pin_masked}` : ""}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {(intelligence.parties.contact_person ||
          (intelligence.parties.labeled_phones && intelligence.parties.labeled_phones.length > 0) ||
          (intelligence.parties.emails && intelligence.parties.emails.length > 0) ||
          intelligence.parties.opening_hours ||
          intelligence.parties.office_address) && (
          <div className="surface-card">
            <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
              <Phone size={16} aria-hidden="true" />
              Contacts & Hours
            </h3>
            <div style={{ display: "grid", gap: 6, fontSize: 13.5 }}>
              {intelligence.parties.contact_person && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>Case Officer: </span>
                  {intelligence.parties.contact_person}
                </div>
              )}
              {intelligence.parties.labeled_phones
                ?.filter((lp) => lp.role !== "unknown")
                .map((lp) => (
                  <div key={`${lp.role}-${lp.normalized}`}>
                    <span style={{ color: "var(--text-secondary)" }}>{lp.label}: </span>
                    <span className="mono-tabular">{lp.normalized}</span>
                  </div>
                ))}
              {intelligence.parties.emails && intelligence.parties.emails.length > 0 && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>E-Mail: </span>
                  <span className="mono-tabular">
                    {intelligence.parties.emails.join(", ")}
                  </span>
                  {correctedSet.has("emails") && (
                    <span className="status-badge status-uploaded" style={{ marginLeft: 6 }}>
                      OCR-corrected
                    </span>
                  )}
                </div>
              )}
              {intelligence.parties.opening_hours && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>Opening Hours: </span>
                  {intelligence.parties.opening_hours}
                </div>
              )}
              {intelligence.parties.office_address && (
                <div>
                  <span style={{ color: "var(--text-secondary)" }}>Office Address: </span>
                  {intelligence.parties.office_address}
                </div>
              )}
            </div>
          </div>
        )}

        {((intelligence.parties.requested_documents &&
          intelligence.parties.requested_documents.length > 0) ||
          (intelligence.parties.requested_documents_by_option &&
            Object.keys(intelligence.parties.requested_documents_by_option).length > 0) ||
          (intelligence.parties.enclosures_mentioned &&
            intelligence.parties.enclosures_mentioned.length > 0)) && (
            <div className="surface-card">
              <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700, display: "flex", alignItems: "center", gap: 7 }}>
                <FileCheck2 size={16} aria-hidden="true" />
                Requested Documents & Enclosures
              </h3>
              {intelligence.parties.requested_documents_by_option &&
              Object.keys(intelligence.parties.requested_documents_by_option).some((k) => k !== "General") ? (
                <div style={{ display: "grid", gap: 8, fontSize: 13.5 }}>
                  {Object.entries(intelligence.parties.requested_documents_by_option).map(([opt, items]) => (
                    <div key={opt}>
                      <div style={{ fontWeight: 600 }}>{opt} requires:</div>
                      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                        {items.map((item) => (
                          <li key={`${opt}-${item}`}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                  {(intelligence.parties.enclosures_mentioned ?? []).map((enc) => (
                    <div key={enc}>Enclosure: {enc}</div>
                  ))}
                </div>
              ) : (
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13.5, display: "grid", gap: 6 }}>
                  {(intelligence.parties.requested_documents ?? []).map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                  {(intelligence.parties.enclosures_mentioned ?? []).map((enc) => (
                    <li key={enc}>Enclosure: {enc}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

        {intelligence.parties.conditions && intelligence.parties.conditions.length > 0 && (
          <div className="surface-card">
            <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700 }}>
              Conditional Terms &amp; Decision Table
            </h3>
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border-hairline)" }}>
                    <th style={{ padding: "6px 8px" }}>If</th>
                    <th style={{ padding: "6px 8px" }}>Then (per letter)</th>
                  </tr>
                </thead>
                <tbody>
                  {intelligence.parties.conditions.map((c, idx) => (
                    <tr key={`${c.if_condition}-${idx}`} style={{ borderBottom: "1px solid var(--border-hairline)" }}>
                      <td style={{ padding: "6px 8px" }}>{c.if_condition}</td>
                      <td style={{ padding: "6px 8px" }}>{c.then_outcome}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {intelligence.parties.form_fields && intelligence.parties.form_fields.length > 0 && (
          <div className="surface-card">
            <h3 style={{ margin: "0 0 12px", fontSize: 15, fontWeight: 700 }}>
              Form Fields &amp; Checkboxes
            </h3>
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, display: "grid", gap: 6 }}>
              {intelligence.parties.form_fields.map((ff, idx) => (
                <li key={`${ff.label}-${idx}`}>
                  {ff.checked !== null && ff.checked !== undefined
                    ? `[${ff.checked ? "Checked" : "Unchecked"}] `
                    : ""}
                  <strong>{ff.label}</strong>
                  {ff.value ? `: ${ff.value}` : ""}
                  {ff.handwritten && (
                    <span className="status-badge status-warning" style={{ marginLeft: 6 }}>
                      handwritten
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}

        {onSubmitFeedback && (
          <div className="surface-card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                Spot an incorrect field? Save a correction for review.
              </span>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ padding: "4px 10px", fontSize: 12 }}
                onClick={() => setFeedbackOpen((v) => !v)}
              >
                {feedbackOpen ? "Cancel" : "Flag / Correct Field"}
              </button>
            </div>
            {fbSavedMsg && (
              <div style={{ marginTop: 6, fontSize: 12.5, color: "var(--accent-pine)", fontWeight: 600 }}>
                {fbSavedMsg}
              </div>
            )}
            {feedbackOpen && (
              <form
                onSubmit={(e) => void handleSaveFeedback(e)}
                style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 10 }}
              >
                <select
                  aria-label="Field to correct"
                  value={fbField}
                  onChange={(e) => setFbField(e.target.value)}
                  style={{
                    padding: "6px 10px",
                    borderRadius: 8,
                    border: "1px solid var(--border-hairline)",
                    backgroundColor: "var(--bg-surface)",
                    fontSize: 13,
                  }}
                >
                  <option value="sender">Sender</option>
                  <option value="due_date">Deadline / Date</option>
                  <option value="amount_due">Amount</option>
                  <option value="reference">Reference / Aktenzeichen</option>
                  <option value="doc_type">Document Type</option>
                </select>
                <input
                  type="text"
                  value={fbRight}
                  onChange={(e) => setFbRight(e.target.value)}
                  placeholder="Enter verified value..."
                  aria-label="Corrected field value"
                  style={{
                    flex: 1,
                    minWidth: 180,
                    padding: "6px 10px",
                    borderRadius: 8,
                    border: "1px solid var(--border-hairline)",
                    fontSize: 13,
                  }}
                />
                <button type="submit" className="btn btn-primary" style={{ padding: "6px 12px", fontSize: 13 }}>
                  Save Correction
                </button>
              </form>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
