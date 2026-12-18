import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ScanLingo — German Letter OCR & Plain-English Triage",
  description:
    "Upload German business or official letters to extract German text, translate into simple English, download reports, and capture deadlines and action points.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
