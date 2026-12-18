import { expect, test } from "@playwright/test";

const VALID_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAIAAAACUFjqAAAAFklEQVR4nGP88OEDA27AhEeOYeRKAwBvvwLkmdChmQAAAABJRU5ErkJggg==";

test.describe("ScanLingo Cloud Privacy & P5-P8 UI E2E", () => {
  test("verifies LLM badges, rejects spoofed PNG, shows consent modal, renders P5-P8 cards and What Was Sent", async ({
    page,
  }) => {
    await page.goto("/");

    await expect(page.getByText(/API Ready/i)).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText(/Local:/i).first()).toBeVisible();
    await expect(page.getByText(/Cloud:/i).first()).toBeVisible();

    // Negative test against live FastAPI magic-bytes check
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles({
      name: "spoofed_test.png",
      mimeType: "image/png",
      buffer: Buffer.from("not-really-a-png"),
    });
    await expect(
      page.getByRole("alert").filter({ hasText: /Unsupported file type/i })
    ).toBeVisible();

    // Intercept process & sent-payload matching DocumentResponse + SentPayloadResponse contracts
    await page.route("**/api/v1/documents/*/process*", async (route) => {
      const url = new URL(route.request().url());
      const parts = url.pathname.split("/");
      const docId = parts[parts.length - 2] ?? "doc-e2e";
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: docId,
          original_filename: "e2e_closure_notice.png",
          mime_type: "image/png",
          sha256_hash: "deadbeef1234567890abcdef",
          file_size_bytes: 79,
          status: "READY",
          error_code: null,
          error_detail: null,
          created_at: "2026-12-18T10:00:00Z",
          updated_at: "2026-12-18T10:00:02Z",
          extraction: {
            ocr_engine_used: "paddleocr",
            ocr_confidence: 0.96,
            model_used: "gpt-4o-mini",
            updated_at: "2026-12-18T10:00:02Z",
            raw_german_text: "Verfahren wird eingestellt.",
            simple_english_text: "The fine proceeding is discontinued. No payment is required.",
            intelligence: {
              summary_context: "Proceeding has been closed cleanly.",
              business_problems: [],
              action_points: [],
              deadlines: [],
              keywords: [{ term_de: "Einstellung", term_en: "Discontinuance", category: "legal" }],
              parties: {
                sender: "City Regulatory Office",
                recipient: "Musterperson",
                letter_date_iso: "2026-12-15",
                reference_numbers: ["AZ-2026-001"],
                monetary_amounts: [],
                iban_masked: [],
                doc_type: "fine_closure",
                doc_label: "Fine Closure Notice",
                urgency_level: "none",
                no_action_required: true,
                no_action_reason: "Proceeding discontinued; no payment or reply needed.",
                conditions: [
                  {
                    if_condition: "If warning fine paid within 7 days",
                    then_outcome: "Matter closes without further fees.",
                    source_line_ids: ["L004"],
                  },
                ],
                qr_payments: [
                  {
                    qr_type: "epc_girocode",
                    raw_payload: "BCD\n002\n1\nSCT",
                    creditor_name: "City Treasury Office",
                    iban_masked: "DE89 **** **** 3000",
                    amount_eur: 55.0,
                    reference: "REF-E2E-55",
                    matches_ocr_iban: true,
                    matches_ocr_amount: true,
                  },
                ],
                processing_details: {
                  mode: "hybrid",
                  total_tokens: 410,
                  total_cost_usd: 0.0012,
                  budget_exceeded: false,
                  stages: [
                    {
                      stage: "analysis",
                      engine: "cloud_openai",
                      model: "gpt-4o-mini",
                      prompt_tokens: 300,
                      completion_tokens: 110,
                      total_tokens: 410,
                      cost_usd: 0.0012,
                      latency_ms: 900,
                      escalated: true,
                      escalation_reason: "test_escalation",
                      cached: false,
                    },
                  ],
                },
              },
              validation_warnings: [],
            },
          },
        }),
      });
    });

    await page.route("**/api/v1/documents/*/sent-payload", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          document_id: "doc-e2e",
          calls: [
            {
              stage: "analysis",
              provider: "openai",
              model: "gpt-4o-mini",
              token_categories: { PERSON_1: "PERSON", ADDR_1: "ADDR", REF_1: "REF" },
              messages: [
                {
                  role: "user",
                  content: "Analyze letter for [PERSON_1] at [ADDR_1] ref [REF_1].",
                },
              ],
              image_crops_count: 0,
              schema_enforced: true,
            },
          ],
          total_tokens: 410,
          total_cost_usd: 0.0012,
        }),
      });
    });

    await fileInput.setInputFiles({
      name: "e2e_closure_notice.png",
      mimeType: "image/png",
      buffer: Buffer.from(VALID_PNG_BASE64, "base64"),
    });
    await expect(page.getByRole("heading", { name: "e2e_closure_notice.png" })).toBeVisible();

    // Test Cloud Privacy Consent modal flow
    const aiModeSelect = page.getByLabel("LLM processing mode");
    await aiModeSelect.selectOption("cloud_preferred");
    const consentDialog = page.getByRole("dialog", {
      name: "Cloud privacy notice and confirmation",
    });
    await expect(consentDialog).toBeVisible();
    await consentDialog.getByRole("button", { name: /Accept & Enable/i }).click();
    await expect(consentDialog).toBeHidden();

    // Trigger mocked analysis
    await page.getByRole("button", { name: /Analyze Letter/i }).click();
    await expect(page.getByRole("heading", { name: "Simple English Translation" })).toBeVisible();
    await expect(page.getByText(/The fine proceeding is discontinued/i)).toBeVisible();
    await expect(page.getByText(/No Action Required/i).first()).toBeVisible();
    await expect(page.getByText(/If warning fine paid within 7 days/i)).toBeVisible();
    await expect(page.getByText(/Processing Details/i).first()).toBeVisible();

    // Open What Was Sent viewer
    const sentBtn = page.getByRole("button", { name: /What Was Sent/i });
    await sentBtn.first().click();
    await expect(page.getByText(/\[PERSON_1\]/)).toBeVisible();

    // Cleanup uploaded test document(s) cleanly
    const delButtons = page.getByRole("button", { name: "Delete e2e_closure_notice.png" });
    while ((await delButtons.count()) > 0) {
      await delButtons.first().click();
      await page.waitForTimeout(200);
    }
  });
});
