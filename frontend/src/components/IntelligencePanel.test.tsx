import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { IntelligencePanel } from "./IntelligencePanel";
import type { LetterIntelligence } from "@/types/document";

const sampleIntel: LetterIntelligence = {
  summary_context: "Tax office reminder regarding missing 2025 VAT receipts.",
  business_problems: [
    {
      issue: "Late-filing surcharge of 250 EUR if deadline is missed.",
      severity: "high",
      source_quote_de: "Verspätungszuschlag von 250,00 EUR",
    },
  ],
  action_points: [
    {
      action: "Upload missing VAT receipts to tax portal.",
      owner_hint: "accounting",
      priority: "high",
      source_quote_de: "Bitte reichen Sie die fehlenden Belege bis zum 31.12.2026 ein.",
    },
  ],
  deadlines: [
    {
      description: "Submit VAT receipts",
      iso_date: "2026-12-31",
      raw_german_date: "31.12.2026",
      is_urgent: true,
    },
  ],
  keywords: [{ term_de: "Umsatzsteuer", term_en: "VAT", category: "tax" }],
  parties: {
    sender: "Finanzamt Berlin",
    recipient: "Muster GmbH",
    letter_date_iso: "2026-12-15",
    reference_numbers: ["12/345/67890"],
    monetary_amounts: ["250,00 EUR"],
    iban_masked: ["DE89 **** **** 3000"],
  },
  validation_warnings: ["Verification notice: confirm amount."],
};

describe("IntelligencePanel", () => {
  it("renders summary, deadlines, action checklist, business problems, and keywords", () => {
    render(<IntelligencePanel intelligence={sampleIntel} />);

    expect(screen.getByText(/Tax office reminder/i)).toBeInTheDocument();
    expect(screen.getByText("2026-12-31")).toBeInTheDocument();
    expect(screen.getByText("Urgent")).toBeInTheDocument();
    expect(screen.getByText(/Upload missing VAT receipts/i)).toBeInTheDocument();
    expect(screen.getByText(/Late-filing surcharge/i)).toBeInTheDocument();
    expect(screen.getByText("Finanzamt Berlin")).toBeInTheDocument();
    expect(screen.getByText("12/345/67890")).toBeInTheDocument();

    const checkbox = screen.getByRole("checkbox");
    expect(checkbox).not.toBeChecked();
    fireEvent.click(checkbox);
    expect(checkbox).toBeChecked();
  });

  it("handles bbox locate callbacks, refund direction display, consult hints, and field feedback", async () => {
    const onHighlight = vi.fn();
    const onFeedback = vi.fn().mockResolvedValue(undefined);
    const refundIntel: LetterIntelligence = {
      ...sampleIntel,
      deadlines: [
        {
          description: "Refund payout",
          iso_date: "2026-12-31",
          raw_german_date: "31.12.2026",
          is_urgent: false,
          line_id: "L005",
        },
      ],
      parties: {
        ...sampleIntel.parties,
        doc_label: "Annual Utility Settlement",
        urgency_level: "info",
        urgency_reasons: ["Credit/refund due to customer."],
        consult_hint: "Informational summary only (not legal advice).",
        money_direction: "receive",
        refund_amount_eur: 184.5,
      },
    };

    render(
      <IntelligencePanel
        intelligence={refundIntel}
        onHighlightLines={onHighlight}
        onSubmitFeedback={onFeedback}
      />
    );

    expect(screen.getByText(/184\.50 EUR \(Receive\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Informational summary only/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Locate L005/i }));
    expect(onHighlight).toHaveBeenCalledWith(["L005"]);

    fireEvent.click(screen.getByRole("button", { name: /Flag \/ Correct Field/i }));
    fireEvent.change(screen.getByLabelText(/Corrected field value/i), {
      target: { value: "Stadtwerke Süd" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Correction/i }));
    expect(onFeedback).toHaveBeenCalledWith("sender", "", "Stadtwerke Süd");
  });

  it("renders grouped low-confidence notices, suggested action provenance, option-grouped docs, and hides unknown phones", () => {
    const round3Intel: LetterIntelligence = {
      ...sampleIntel,
      low_confidence_summary: "Low OCR confidence detected on 3 line(s): L002, L004, L009.",
      low_confidence_line_ids: ["L002", "L004", "L009"],
      action_points: [
        {
          action: "Contact the case officer as soon as possible (suggested, not in the letter).",
          owner_hint: "Recipient",
          priority: "high",
          provenance: "suggested",
          deadline_ref: "2026-10-23",
          source_quote_de: null,
        },
      ],
      parties: {
        ...sampleIntel.parties,
        labeled_phones: [
          { role: "contact_phone", label: "Contact Phone", raw: "030 1234", normalized: "+49 30 1234" },
          { role: "unknown", label: "Unlabelled Number", raw: "030 9999", normalized: "+49 30 9999" },
        ],
        requested_documents_by_option: {
          "Option A": ["Insurance confirmation"],
          "Option B": ["Vehicle registration papers"],
        },
      },
    };

    render(<IntelligencePanel intelligence={round3Intel} />);

    expect(screen.getByText(/Low OCR confidence detected on 3 line/i)).toBeInTheDocument();
    expect(screen.getByText(/Suggested \(not in letter\)/i)).toBeInTheDocument();
    expect(screen.queryByText(/By 2026-10-23/i)).not.toBeInTheDocument();
    expect(screen.getByText("+49 30 1234")).toBeInTheDocument();
    expect(screen.queryByText("+49 30 9999")).not.toBeInTheDocument();
    expect(screen.getByText(/Option A requires:/i)).toBeInTheDocument();
    expect(screen.getByText(/Option B requires:/i)).toBeInTheDocument();
  });
});
