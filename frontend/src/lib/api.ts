import type {
  ApiErrorPayload,
  CloudConnectionTestResponse,
  DocumentListResponse,
  DocumentResponse,
  FieldFeedbackRequest,
  ReadinessResponse,
  SentPayloadResponse,
} from "@/types/document";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") || "http://127.0.0.1:8000";

export class ApiClientError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(message: string, code: string, status: number) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.status = status;
  }
}

async function parseError(res: Response): Promise<ApiClientError> {
  try {
    const body = (await res.json()) as Partial<ApiErrorPayload>;
    return new ApiClientError(
      body.detail || `Request failed with status ${res.status}`,
      body.code || `HTTP_${res.status}`,
      res.status
    );
  } catch {
    return new ApiClientError(
      `Request failed with status ${res.status}`,
      `HTTP_${res.status}`,
      res.status
    );
  }
}

export async function fetchReadiness(): Promise<ReadinessResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ready`, { cache: "no-store" });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as ReadinessResponse;
}

export async function listDocuments(limit = 20, cursor?: string): Promise<DocumentListResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  const res = await fetch(`${API_BASE}/api/v1/documents?${params.toString()}`, {
    cache: "no-store",
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as DocumentListResponse;
}

export async function uploadDocument(file: File): Promise<DocumentResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/v1/documents`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as DocumentResponse;
}

export type AiModeOption =
  | "local_only"
  | "hybrid"
  | "cloud_preferred"
  | "auto"
  | "ollama"
  | "api";

export async function processDocument(
  docId: string,
  options?: {
    llm_mode?: AiModeOption;
    ocr_engine?: string;
    fast_mode?: boolean;
    cloud_vision_confirmed?: boolean;
    cloud_full_page_confirmed?: boolean;
  }
): Promise<DocumentResponse> {
  const res = await fetch(`${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/process`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: options ? JSON.stringify(options) : undefined,
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as DocumentResponse;
}

export async function retryTranslation(
  docId: string,
  options?: { llm_mode?: AiModeOption; fast_mode?: boolean }
): Promise<DocumentResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/retry-translation`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: options ? JSON.stringify(options) : undefined,
    }
  );
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as DocumentResponse;
}

export async function testCloudConnection(): Promise<CloudConnectionTestResponse> {
  const res = await fetch(`${API_BASE}/api/v1/health/llm/test`, { method: "POST" });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as CloudConnectionTestResponse;
}

export async function fetchSentPayload(docId: string): Promise<SentPayloadResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/sent-payload`,
    { cache: "no-store" }
  );
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as SentPayloadResponse;
}

export async function deleteDocument(docId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw await parseError(res);
}

export async function submitFieldFeedback(
  docId: string,
  payload: FieldFeedbackRequest
): Promise<{ recorded: boolean; document_id: string; field_name: string }> {
  const res = await fetch(`${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as { recorded: boolean; document_id: string; field_name: string };
}

export function getDocumentFileUrl(docId: string): string {
  return `${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/file`;
}

export function getDownloadUrl(
  docId: string,
  format:
    | "english_txt"
    | "english_md"
    | "english_docx"
    | "exact_report_docx"
    | "exact_report_pdf"
    | "cleaned_german_txt"
    | "cleaned_german_docx"
    | "exact_json",
  includeSensitive = false
): string {
  const sens = includeSensitive ? "&include_sensitive=true" : "";
  return `${API_BASE}/api/v1/documents/${encodeURIComponent(docId)}/download?format=${format}${sens}`;
}
