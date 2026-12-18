"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Download,
  Eye,
  FileText,
  Languages,
  Play,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  type AiModeOption,
  ApiClientError,
  deleteDocument,
  fetchReadiness,
  fetchSentPayload,
  getDocumentFileUrl,
  getDownloadUrl,
  listDocuments,
  processDocument,
  retryTranslation,
  submitFieldFeedback,
  testCloudConnection,
  uploadDocument,
} from "@/lib/api";
import type {
  DocumentResponse,
  LineBBox,
  ReadinessResponse,
  SentPayloadResponse,
} from "@/types/document";
import { IntelligencePanel } from "./IntelligencePanel";
import { UploadZone } from "./UploadZone";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function statusClass(status: DocumentResponse["status"]): string {
  if (status === "READY") return "status-badge status-ready";
  if (status === "FAILED") return "status-badge status-failed";
  if (status === "UPLOADED") return "status-badge status-uploaded";
  return "status-badge status-warning";
}

export function Workspace() {
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [documents, setDocuments] = useState<DocumentResponse[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [llmMode, setLlmMode] = useState<AiModeOption>("hybrid");
  const [fastMode, setFastMode] = useState<boolean>(false);
  const [includeSensitiveExport, setIncludeSensitiveExport] = useState<boolean>(false);
  const [visionConfirmed, setVisionConfirmed] = useState<boolean>(false);
  const [cloudConsentOpen, setCloudConsentOpen] = useState<boolean>(false);
  const [pendingAiMode, setPendingAiMode] = useState<AiModeOption | null>(null);
  const [cloudTestMsg, setCloudTestMsg] = useState<string | null>(null);
  const [sentAuditOpen, setSentAuditOpen] = useState<boolean>(false);
  const [sentPayload, setSentPayload] = useState<SentPayloadResponse | null>(null);
  const [leftTab, setLeftTab] = useState<"german" | "preview">("german");
  const [highlightedLines, setHighlightedLines] = useState<string[]>([]);
  const [imgNaturalSize, setImgNaturalSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [isLoadingList, setIsLoadingList] = useState(true);
  const [isUploading, setIsUploading] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const selectedDoc = documents.find((d) => d.id === selectedId) ?? documents[0] ?? null;

  const refreshData = useCallback(async () => {
    try {
      setErrorBanner(null);
      const [readyData, listData] = await Promise.all([
        fetchReadiness(),
        listDocuments(20),
      ]);
      setReadiness(readyData);
      setDocuments(listData.items);
      setSelectedId((prev) => {
        if (prev && listData.items.some((item) => item.id === prev)) return prev;
        return listData.items[0]?.id ?? null;
      });
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Could not reach ScanLingo API.";
      setErrorBanner(msg);
    } finally {
      setIsLoadingList(false);
    }
  }, []);

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  const handleUpload = async (file: File) => {
    setIsUploading(true);
    setErrorBanner(null);
    try {
      const created = await uploadDocument(file);
      setDocuments((prev) => [created, ...prev]);
      setSelectedId(created.id);
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Upload failed.";
      setErrorBanner(msg);
    } finally {
      setIsUploading(false);
    }
  };

  const handleProcess = async (docId: string) => {
    setIsProcessing(true);
    setErrorBanner(null);
    try {
      const readyNow = await fetchReadiness().catch(() => null);
      if (readyNow) setReadiness(readyNow);
      const updated = await processDocument(docId, {
        llm_mode: llmMode,
        fast_mode: fastMode,
        cloud_vision_confirmed: visionConfirmed,
      });
      setDocuments((prev) => prev.map((d) => (d.id === docId ? updated : d)));
    } catch (err) {
      const msg =
        err instanceof ApiClientError
          ? err.message
          : "Processing timed out or lost connection to the API. Retry or inspect API logs.";
      setErrorBanner(msg);
      try {
        const listData = await listDocuments(20);
        setDocuments(listData.items);
      } catch {
        // Keep primary error banner visible if list refresh also fails.
      }
    } finally {
      setIsProcessing(false);
    }
  };

  const handleRetryTranslation = async (docId: string) => {
    setIsProcessing(true);
    setErrorBanner(null);
    try {
      const readyNow = await fetchReadiness().catch(() => null);
      if (readyNow) setReadiness(readyNow);
      const updated = await retryTranslation(docId, { llm_mode: llmMode, fast_mode: fastMode });
      setDocuments((prev) => prev.map((d) => (d.id === docId ? updated : d)));
    } catch (err) {
      const msg =
        err instanceof ApiClientError ? err.message : "Could not retry translation.";
      setErrorBanner(msg);
    } finally {
      setIsProcessing(false);
    }
  };

  const handleDelete = async (docId: string) => {
    setErrorBanner(null);
    try {
      await deleteDocument(docId);
      setDocuments((prev) => {
        const remaining = prev.filter((d) => d.id !== docId);
        if (selectedId === docId) {
          setSelectedId(remaining[0]?.id ?? null);
        }
        return remaining;
      });
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Failed to delete document.";
      setErrorBanner(msg);
    }
  };

  const handleHighlightLines = (lineIds: string[]) => {
    if (!lineIds.length) return;
    setHighlightedLines(lineIds);
    setLeftTab("preview");
  };

  const handleFieldFeedback = async (
    fieldName: string,
    wrongValue: string,
    rightValue: string
  ) => {
    if (!selectedDoc) return;
    await submitFieldFeedback(selectedDoc.id, {
      field_name: fieldName,
      wrong_value: wrongValue || null,
      right_value: rightValue,
    });
  };

  const handleAiModeSelect = (nextMode: AiModeOption) => {
    if (nextMode === "local_only" || nextMode === "ollama") {
      setLlmMode(nextMode);
      return;
    }
    const alreadyConsented =
      typeof window !== "undefined" &&
      window.localStorage.getItem("scanlingo_cloud_consent") === "accepted";
    if (!alreadyConsented) {
      setPendingAiMode(nextMode);
      setCloudConsentOpen(true);
      return;
    }
    setLlmMode(nextMode);
  };

  const handleTestCloud = async () => {
    try {
      const res = await testCloudConnection();
      setCloudTestMsg(`${res.ok ? "Cloud OK" : "Cloud Error"}: ${res.detail}`);
    } catch (err) {
      setCloudTestMsg(err instanceof ApiClientError ? err.message : "Cloud test failed.");
    }
  };

  const handleLoadSentPayload = async (docId: string) => {
    try {
      const payload = await fetchSentPayload(docId);
      setSentPayload(payload);
      setSentAuditOpen((prev) => !prev);
    } catch (err) {
      setErrorBanner(err instanceof ApiClientError ? err.message : "Could not load sent audit.");
    }
  };

  const activeBBoxes: LineBBox[] =
    selectedDoc?.extraction?.intelligence.parties.line_bboxes?.filter((box) =>
      highlightedLines.includes(box.line_id)
    ) ?? [];

  const localOnline =
    readiness?.runtime.local_status === "online" || Boolean(readiness?.runtime.llm_model_ready);
  const cloudStatus = readiness?.runtime.cloud_status ?? (readiness?.runtime.api_key_configured ? "ready" : "off");

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-mark">
          <span className="brand-icon">
            <Languages size={17} aria-hidden="true" />
          </span>
          <span>ScanLingo</span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span
            className={`status-badge ${localOnline ? "status-ready" : "status-warning"}`}
            title={readiness?.runtime.llm_status_detail ?? "Checking local Ollama availability"}
          >
            Local: {localOnline ? "Online" : "Offline"}
          </span>
          <span
            className={`status-badge ${
              cloudStatus === "ready"
                ? "status-ready"
                : cloudStatus === "error"
                  ? "status-failed"
                  : "status-uploaded"
            }`}
            title={readiness?.runtime.cloud_status_detail ?? "Cloud escalation status"}
          >
            Cloud: {cloudStatus === "ready" ? "Ready" : cloudStatus === "error" ? "Error" : "Off"}
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            style={{ padding: "4px 10px", fontSize: 12 }}
            onClick={() => void handleTestCloud()}
          >
            <ShieldCheck size={13} aria-hidden="true" />
            Test Cloud
          </button>
          <span className="runtime-pill">
            <Server size={13} aria-hidden="true" />
            {readiness
              ? `${readiness.status === "ready" ? "API Ready" : "Degraded"} · ${readiness.runtime.ocr_engine} · ${readiness.runtime.llm_mode || readiness.runtime.llm_provider_mode}`
              : "Checking API..."}
          </span>
        </div>
      </header>
      {cloudTestMsg && (
        <div
          role="status"
          style={{
            padding: "8px 18px",
            fontSize: 12.5,
            backgroundColor: "var(--bg-surface)",
            borderBottom: "1px solid var(--border-hairline)",
            color: "var(--text-secondary)",
          }}
        >
          {cloudTestMsg}
        </div>
      )}
      {cloudConsentOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Cloud privacy notice and confirmation"
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(15, 23, 42, 0.45)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 50,
            padding: 16,
          }}
        >
          <div className="surface-card" style={{ maxWidth: 480, padding: 20 }}>
            <h2 style={{ margin: "0 0 8px", fontSize: 17, fontWeight: 700 }}>
              Enable Hybrid / Cloud Escalation?
            </h2>
            <p style={{ margin: "0 0 12px", fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.5 }}>
              Personal identifiers (names, street addresses, IBAN/BIC, phones, emails, case references,
              dates of birth, and portal logins/PINs) are stripped and replaced with placeholders before any
              text leaves your machine. Raw images never upload unless Vision Crop confirmation is enabled.
            </p>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setCloudConsentOpen(false);
                  setPendingAiMode(null);
                }}
              >
                Stay Local Only
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  if (typeof window !== "undefined") {
                    window.localStorage.setItem("scanlingo_cloud_consent", "accepted");
                  }
                  if (pendingAiMode) setLlmMode(pendingAiMode);
                  setCloudConsentOpen(false);
                  setPendingAiMode(null);
                }}
              >
                Accept &amp; Enable
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="workspace-grid">
        <aside className="rail" aria-label="Uploaded German letters">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2 style={{ margin: 0, fontSize: 13.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.04em", color: "var(--text-secondary)" }}>
              Letters ({documents.length})
            </h2>
          </div>

          {isLoadingList ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="skeleton-line" style={{ height: 58 }} />
              <div className="skeleton-line" style={{ height: 58 }} />
            </div>
          ) : documents.length === 0 ? (
            <div className="surface-card" style={{ padding: 14, fontSize: 13.5, color: "var(--text-secondary)" }}>
              No German letters uploaded yet. Select or drop a letter photo to begin.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {documents.map((doc) => {
                const isSelected = selectedDoc?.id === doc.id;
                return (
                  <div
                    key={doc.id}
                    className={`doc-item ${isSelected ? "doc-item-selected" : ""}`}
                    style={{ position: "relative" }}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedId(doc.id)}
                      style={{
                        background: "none",
                        border: "none",
                        padding: 0,
                        textAlign: "left",
                        cursor: "pointer",
                        width: "100%",
                        paddingRight: 28,
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13.5, color: "var(--text-primary)", wordBreak: "break-word" }}>
                        {doc.original_filename}
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 5 }}>
                        <span className={statusClass(doc.status)}>{doc.status}</span>
                        <span className="mono-tabular" style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                          {formatBytes(doc.file_size_bytes)}
                        </span>
                      </div>
                    </button>
                    <button
                      type="button"
                      className="btn-danger-ghost"
                      aria-label={`Delete ${doc.original_filename}`}
                      onClick={() => void handleDelete(doc.id)}
                      style={{ position: "absolute", top: 8, right: 8 }}
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </aside>

        <main className="main-pane">
          <UploadZone isUploading={isUploading} onUploadFile={handleUpload} />

          {errorBanner && (
            <div
              role="alert"
              className="surface-card"
              style={{
                backgroundColor: "var(--status-urgent-bg)",
                borderColor: "#ef4444",
                color: "var(--status-urgent)",
                display: "flex",
                alignItems: "center",
                gap: 8,
                padding: "12px 16px",
              }}
            >
              <XCircle size={17} aria-hidden="true" />
              <span>{errorBanner}</span>
            </div>
          )}

          {!selectedDoc ? (
            <section className="surface-card" style={{ padding: "28px 24px" }}>
              <h1 style={{ margin: "0 0 8px", fontSize: 20, fontWeight: 700, letterSpacing: "-0.02em" }}>
                German Letter Triage & Plain-English Translation
              </h1>
              <p style={{ margin: 0, color: "var(--text-secondary)", maxWidth: "68ch" }}>
                Upload a photo or PDF of a German letter above. ScanLingo extracts the German text,
                translates it into simple English with downloadable reports, and highlights deadlines,
                action points, keywords, and business risks.
              </p>
            </section>
          ) : (
            <>
              <section
                className="surface-card"
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 12,
                }}
              >
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700, letterSpacing: "-0.02em" }}>
                      {selectedDoc.original_filename}
                    </h1>
                    <span className={statusClass(selectedDoc.status)}>
                      {selectedDoc.status === "READY" && <CheckCircle2 size={12} aria-hidden="true" />}
                      {selectedDoc.status}
                    </span>
                    {selectedDoc.extraction?.intelligence.parties.urgency_level && (
                      <span
                        className={`status-badge ${
                          selectedDoc.extraction.intelligence.parties.urgency_level === "overdue" ||
                          selectedDoc.extraction.intelligence.parties.urgency_level === "urgent"
                            ? "status-failed"
                            : selectedDoc.extraction.intelligence.parties.urgency_level === "soon"
                              ? "status-warning"
                              : "status-uploaded"
                        }`}
                      >
                        Urgency: {selectedDoc.extraction.intelligence.parties.urgency_level.toUpperCase()}
                      </span>
                    )}
                    {selectedDoc.extraction?.intelligence.parties.pipeline_level && (
                      <span className="status-badge status-uploaded">
                        {selectedDoc.extraction.intelligence.parties.pipeline_level}
                      </span>
                    )}
                    {selectedDoc.extraction?.intelligence.parties.source_language && (
                      <span className="status-badge status-uploaded">
                        {selectedDoc.extraction.intelligence.parties.machine_translated_source
                          ? "EN · Machine-Translated Source"
                          : `Lang: ${selectedDoc.extraction.intelligence.parties.source_language.toUpperCase()}`}
                      </span>
                    )}
                    {selectedDoc.extraction?.intelligence.parties.evidence_photo_present && (
                      <span className="status-badge status-warning">Evidence photo masked</span>
                    )}
                  </div>
                  {selectedDoc.extraction?.intelligence.parties.duplicate_of_doc_id && (
                    <div
                      role="status"
                      style={{
                        marginTop: 6,
                        padding: "6px 10px",
                        borderRadius: 6,
                        fontSize: 12.5,
                        backgroundColor: "var(--status-warning-bg)",
                        color: "var(--status-warning)",
                      }}
                    >
                      Duplicate notice: this letter matches an earlier document (
                      {selectedDoc.extraction.intelligence.parties.duplicate_of_doc_id}).
                    </div>
                  )}
                  <div className="mono-tabular" style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 4 }}>
                    {selectedDoc.mime_type} · {formatBytes(selectedDoc.file_size_bytes)} · SHA256{" "}
                    {selectedDoc.sha256_hash.slice(0, 12)}
                  </div>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
                  <label style={{ fontSize: 13, color: "var(--text-secondary)", display: "flex", alignItems: "center", gap: 6 }}>
                    AI Mode:
                    <select
                      aria-label="LLM processing mode"
                      value={llmMode}
                      onChange={(e) => handleAiModeSelect(e.target.value as AiModeOption)}
                      style={{
                        padding: "6px 10px",
                        borderRadius: 8,
                        border: "1px solid var(--border-hairline)",
                        backgroundColor: "var(--bg-surface)",
                        fontSize: 13,
                      }}
                    >
                      <option value="hybrid">Hybrid (Local first, Cloud gate)</option>
                      <option value="local_only">Local Only (Offline)</option>
                      <option value="cloud_preferred">Cloud Preferred (PII Masked)</option>
                    </select>
                  </label>

                  <label style={{ fontSize: 13, color: "var(--text-secondary)", display: "flex", alignItems: "center", gap: 5, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={fastMode}
                      onChange={(e) => setFastMode(e.target.checked)}
                    />
                    Fast Mode
                  </label>
                  <label style={{ fontSize: 12.5, color: "var(--text-secondary)", display: "flex", alignItems: "center", gap: 5, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={visionConfirmed}
                      onChange={(e) => setVisionConfirmed(e.target.checked)}
                    />
                    Confirm Masked Vision Crops
                  </label>
                  {selectedDoc.extraction && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "5px 10px", fontSize: 12.5 }}
                      onClick={() => void handleLoadSentPayload(selectedDoc.id)}
                    >
                      <Eye size={13} aria-hidden="true" />
                      {sentAuditOpen ? "Hide Sent Audit" : "What Was Sent"}
                    </button>
                  )}

                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={isProcessing}
                    onClick={() => void handleProcess(selectedDoc.id)}
                  >
                    <Play size={14} aria-hidden="true" />
                    {isProcessing ? "Analyzing Letter..." : selectedDoc.extraction ? "Re-Analyze" : "Analyze Letter"}
                  </button>

                  {selectedDoc.extraction && (
                    <>
                      <label
                        style={{
                          fontSize: 12.5,
                          color: "var(--text-secondary)",
                          display: "flex",
                          alignItems: "center",
                          gap: 5,
                          cursor: "pointer",
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={includeSensitiveExport}
                          onChange={(e) => setIncludeSensitiveExport(e.target.checked)}
                        />
                        Include unmasked IDs in export
                      </label>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(selectedDoc.id, "english_txt", includeSensitiveExport)}
                        download
                      >
                        <Download size={14} aria-hidden="true" />
                        Download English (.txt)
                      </a>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(selectedDoc.id, "english_docx", includeSensitiveExport)}
                        download
                      >
                        <FileText size={14} aria-hidden="true" />
                        Download English (.docx)
                      </a>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(
                          selectedDoc.id,
                          "exact_report_docx",
                          includeSensitiveExport
                        )}
                        download
                      >
                        <FileText size={14} aria-hidden="true" />
                        Exact Report (.docx)
                      </a>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(
                          selectedDoc.id,
                          "exact_report_pdf",
                          includeSensitiveExport
                        )}
                        download
                      >
                        <Download size={14} aria-hidden="true" />
                        Exact Report (.pdf)
                      </a>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(
                          selectedDoc.id,
                          "cleaned_german_docx",
                          includeSensitiveExport
                        )}
                        download
                      >
                        <FileText size={14} aria-hidden="true" />
                        Clean German (.docx)
                      </a>
                      <a
                        className="btn btn-secondary"
                        href={getDownloadUrl(selectedDoc.id, "exact_json", includeSensitiveExport)}
                        download
                      >
                        <Download size={14} aria-hidden="true" />
                        Export JSON
                      </a>
                    </>
                  )}
                </div>
              </section>

              {isProcessing ? (
                <section className="surface-card" aria-busy="true">
                  <div style={{ fontWeight: 600, marginBottom: 12 }}>
                    Running German OCR, Simple English translation, and deadline extraction...
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    <div className="skeleton-line" style={{ width: "85%" }} />
                    <div className="skeleton-line" style={{ width: "92%" }} />
                    <div className="skeleton-line" style={{ width: "70%" }} />
                  </div>
                </section>
              ) : selectedDoc.extraction ? (
                <>
                  <section className="surface-card">
                    <div className="split-reading">
                      <div>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 700 }}>
                            German text (OCR, cleaned)
                          </h2>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button
                              type="button"
                              className={`btn ${leftTab === "german" ? "btn-primary" : "btn-secondary"}`}
                              style={{ padding: "4px 10px", fontSize: 12 }}
                              onClick={() => setLeftTab("german")}
                            >
                              OCR Text
                            </button>
                            <button
                              type="button"
                              className={`btn ${leftTab === "preview" ? "btn-primary" : "btn-secondary"}`}
                              style={{ padding: "4px 10px", fontSize: 12 }}
                              onClick={() => setLeftTab("preview")}
                            >
                              Original Scan
                            </button>
                          </div>
                        </div>

                        {leftTab === "german" ? (
                          <div className="reading-box">
                            {selectedDoc.extraction.raw_german_text || "No German text detected."}
                          </div>
                        ) : (
                          <div className="reading-box" style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 8 }}>
                            {highlightedLines.length > 0 && (
                              <div style={{ display: "flex", justifyContent: "space-between", width: "100%", fontSize: 12 }}>
                                <span style={{ color: "var(--accent-pine)", fontWeight: 600 }}>
                                  Highlighting scan line(s): {highlightedLines.join(", ")}
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-secondary"
                                  style={{ padding: "2px 8px", fontSize: 11.5 }}
                                  onClick={() => setHighlightedLines([])}
                                >
                                  Clear
                                </button>
                              </div>
                            )}
                            {selectedDoc.mime_type === "application/pdf" ? (
                              <iframe
                                title="Original PDF letter"
                                src={getDocumentFileUrl(selectedDoc.id)}
                                style={{ width: "100%", height: 380, border: "none" }}
                              />
                            ) : (
                              <div style={{ position: "relative", display: "inline-block", maxWidth: "100%" }}>
                                {/* eslint-disable-next-line @next/next/no-img-element */}
                                <img
                                  src={getDocumentFileUrl(selectedDoc.id)}
                                  alt={selectedDoc.original_filename}
                                  onLoad={(e) =>
                                    setImgNaturalSize({
                                      w: e.currentTarget.naturalWidth,
                                      h: e.currentTarget.naturalHeight,
                                    })
                                  }
                                  style={{ maxWidth: "100%", maxHeight: 380, objectFit: "contain", display: "block" }}
                                />
                                {activeBBoxes.length > 0 && imgNaturalSize.w > 0 && (
                                  <svg
                                    aria-label="OCR bounding box highlights"
                                    viewBox={`0 0 ${imgNaturalSize.w} ${imgNaturalSize.h}`}
                                    style={{
                                      position: "absolute",
                                      inset: 0,
                                      width: "100%",
                                      height: "100%",
                                      pointerEvents: "none",
                                    }}
                                  >
                                    {activeBBoxes.map((box) => {
                                      const xs = box.polygon.map((p) => p[0] ?? 0);
                                      const ys = box.polygon.map((p) => p[1] ?? 0);
                                      const x = Math.min(...xs);
                                      const y = Math.min(...ys);
                                      const w = Math.max(4, Math.max(...xs) - x);
                                      const h = Math.max(4, Math.max(...ys) - y);
                                      return (
                                        <rect
                                          key={box.line_id}
                                          x={x}
                                          y={y}
                                          width={w}
                                          height={h}
                                          fill="rgba(27, 77, 62, 0.22)"
                                          stroke="#1b4d3e"
                                          strokeWidth={Math.max(3, imgNaturalSize.w * 0.004)}
                                          rx={4}
                                        />
                                      );
                                    })}
                                  </svg>
                                )}
                              </div>
                            )}
                          </div>
                        )}
                      </div>

                      <div>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, gap: 8, flexWrap: "wrap" }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <h2 style={{ margin: 0, fontSize: 15, fontWeight: 700 }}>
                              Simple English Translation
                            </h2>
                            {(selectedDoc.extraction.intelligence.translation_pending ||
                              selectedDoc.extraction.simple_english_text.includes("[translation unavailable]")) && (
                              <span className="status-badge status-warning">Pending</span>
                            )}
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            {(selectedDoc.extraction.intelligence.translation_pending ||
                              selectedDoc.extraction.simple_english_text.includes("[translation unavailable]")) && (
                              <button
                                type="button"
                                className="btn btn-secondary"
                                style={{ padding: "4px 10px", fontSize: 12 }}
                                disabled={isProcessing}
                                onClick={() => void handleRetryTranslation(selectedDoc.id)}
                              >
                                <RefreshCw size={12} aria-hidden="true" />
                                Retry translation
                              </button>
                            )}
                            <span className="mono-tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                              {selectedDoc.extraction.ocr_engine_used} · {Math.round(selectedDoc.extraction.ocr_confidence * 100)}% OCR
                            </span>
                          </div>
                        </div>
                        <div className="reading-box">
                          {selectedDoc.extraction.simple_english_text || "Translation pending (start Ollama or run setup_models to enable opus-mt)."}
                        </div>
                      </div>
                    </div>
                  </section>

                  {sentAuditOpen && sentPayload && (
                    <section className="surface-card" aria-label="Masked outbound cloud audit viewer">
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                        <h3 style={{ margin: 0, fontSize: 14.5, fontWeight: 700 }}>
                          What Was Sent to Cloud (PII Masked)
                        </h3>
                        <span className="mono-tabular" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          {sentPayload.calls.length} call(s) · {sentPayload.total_tokens} tokens · $
                          {sentPayload.total_cost_usd.toFixed(4)}
                        </span>
                      </div>
                      {sentPayload.calls.length === 0 ? (
                        <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
                          Zero outbound cloud calls were made for this letter (processed locally).
                        </p>
                      ) : (
                        <div style={{ display: "grid", gap: 8 }}>
                          {sentPayload.calls.map((c, idx) => (
                            <div
                              key={`${c.stage}-${idx}`}
                              style={{
                                padding: 10,
                                borderRadius: 8,
                                backgroundColor: "var(--bg-canvas)",
                                border: "1px solid var(--border-hairline)",
                                fontSize: 12.5,
                              }}
                            >
                              <div style={{ fontWeight: 600 }}>
                                Stage: {c.stage} · {c.provider} ({c.model}) · Crops: {c.image_crops_count}
                              </div>
                              <pre style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", fontSize: 12, maxHeight: 160, overflow: "auto" }}>
                                {c.messages.map((m) => `[${m.role}] ${m.content}`).join("\n---\n")}
                              </pre>
                            </div>
                          ))}
                        </div>
                      )}
                    </section>
                  )}

                  {selectedDoc.extraction.intelligence.parties.processing_details && (
                    <details className="surface-card" style={{ padding: "10px 16px" }}>
                      <summary style={{ cursor: "pointer", fontWeight: 600, fontSize: 13.5 }}>
                        Processing Details ({selectedDoc.extraction.intelligence.parties.processing_details.mode} ·{" "}
                        {selectedDoc.extraction.intelligence.parties.processing_details.total_tokens} tok · $
                        {selectedDoc.extraction.intelligence.parties.processing_details.total_cost_usd.toFixed(4)})
                      </summary>
                      <div style={{ marginTop: 10, display: "grid", gap: 6, fontSize: 12.5 }}>
                        {selectedDoc.extraction.intelligence.parties.processing_details.stages.map((st, idx) => (
                          <div key={`${st.stage}-${idx}`} className="mono-tabular">
                            {st.stage}: {st.engine} ({st.model}) · {st.total_tokens} tok · ${st.cost_usd.toFixed(4)} · {st.latency_ms}ms
                            {st.escalated ? ` [Escalated: ${st.escalation_reason}]` : ""}
                            {st.cached ? " [Cached]" : ""}
                          </div>
                        ))}
                      </div>
                    </details>
                  )}

                  <IntelligencePanel
                    intelligence={selectedDoc.extraction.intelligence}
                    onHighlightLines={handleHighlightLines}
                    onSubmitFeedback={handleFieldFeedback}
                  />
                </>
              ) : (
                <section className="surface-card">
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>Ready to analyze</div>
                  <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: 14 }}>
                    Click <strong>Analyze Letter</strong> above to extract German OCR text, translate it into simple English, and identify deadlines and action points.
                  </p>
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
