import { expect, test } from "@playwright/test";

// Minimal 1x1 valid PNG bytes for upload tests
const VALID_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAIAAAACUFjqAAAAFklEQVR4nGP88OEDA27AhEeOYeRKAwBvvwLkmdChmQAAAABJRU5ErkJggg==";

test.describe("ScanLingo Phases 1-3 E2E", () => {
  test("rejects spoofed upload, uploads valid letter, persists across reload, analyzes, and downloads English", async ({
    page,
  }) => {
    await page.goto("/");

    // Topbar readiness indicator
    await expect(page.getByText(/API Ready/i)).toBeVisible({ timeout: 10_000 });

    // Phase 1 negative test: spoofed PNG rejected cleanly by backend magic-byte check
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles({
      name: "fake_letter.png",
      mimeType: "image/png",
      buffer: Buffer.from("not-a-png-payload"),
    });
    await expect(
      page.getByRole("alert").filter({ hasText: /Unsupported file type/i })
    ).toBeVisible();

    // Phase 1 positive test: upload valid PNG and verify persistence across reload
    await fileInput.setInputFiles({
      name: "finanzamt_notice.png",
      mimeType: "image/png",
      buffer: Buffer.from(VALID_PNG_BASE64, "base64"),
    });
    await expect(page.getByRole("heading", { name: "finanzamt_notice.png" })).toBeVisible();

    await page.reload();
    await expect(page.getByRole("heading", { name: "finanzamt_notice.png" })).toBeVisible();

    // Phase 2 & 3: analyze letter -> verify Simple English, download link, and extracted intelligence
    await page.getByRole("button", { name: /Analyze Letter/i }).click();

    await expect(page.getByRole("heading", { name: "Simple English Translation" })).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText(/December 31, 2026/i).first()).toBeVisible();

    // Verify English + Exact Report downloads trigger real attachment responses
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("link", { name: /Download English \(\.txt\)/i }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toContain("_english.txt");

    const exactPdfPromise = page.waitForEvent("download");
    await page.getByRole("link", { name: /Exact Report \(\.pdf\)/i }).click();
    const exactPdf = await exactPdfPromise;
    expect(exactPdf.suggestedFilename()).toContain("_exact_report.pdf");

    // Verify Phase 3 structured intelligence sections
    await expect(page.getByRole("heading", { name: /Deadlines & Key Dates/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Action Points/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Business Problems/i })).toBeVisible();
    await expect(page.getByText("2026-12-31").first()).toBeVisible();

    // Cleanup uploaded document via UI delete button
    await page.getByRole("button", { name: "Delete finanzamt_notice.png" }).click();
    await expect(page.getByText(/No German letters uploaded yet/i)).toBeVisible();
  });
});
