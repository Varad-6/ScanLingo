export type DocumentStatus =
  | "UPLOADED"
  | "PREPROCESSING"
  | "OCR_DONE"
  | "TRANSLATED"
  | "READY"
  | "FAILED";

export interface BusinessProblem {
  issue: string;
  severity: "low" | "medium" | "high";
  consequence?: string | null;
  source_quote_de: string | null;
  line_range?: string | null;
}

export interface ActionPoint {
  action: string;
  title?: string | null;
  alternatives?: string[];
  constraints?: string[];
  deadline_ref?: string | null;
  owner_hint: string | null;
  priority: "low" | "medium" | "high";
  provenance?: "from_letter" | "suggested";
  source_quote_de: string | null;
  source_line_ids?: string[];
}

export interface DeadlineItem {
  description: string;
  iso_date: string | null;
  raw_german_date: string | null;
  is_urgent: boolean;
  is_relative?: boolean;
  is_estimated?: boolean;
  is_overdue?: boolean;
  days_overdue?: number | null;
  inclusive?: boolean | null;
  role?: string | null;
  line_id?: string | null;
}

export interface LabeledPhone {
  role: string;
  label: string;
  raw: string;
  normalized: string;
  line_id?: string | null;
}

export interface VehicleDetails {
  make?: string | null;
  vehicle_type?: string | null;
  vehicle_class?: string | null;
  plate?: string | null;
}

export interface OcrCorrection {
  original: string;
  corrected: string;
  reason: string;
  confidence: number;
  line_id?: string | null;
}

export interface PortalCredential {
  url: string;
  login: string | null;
  pin_masked: string | null;
}

export interface KeywordItem {
  term_de: string;
  term_en: string;
  category: string;
}

export interface LineBBox {
  line_id: string;
  page: number;
  polygon: number[][];
  text: string;
}

export interface ConditionItem {
  if_condition: string;
  then_outcome: string;
  source_line_ids?: string[];
  source_quote_de?: string | null;
}

export interface FormFieldItem {
  label: string;
  value?: string | null;
  checked?: boolean | null;
  handwritten?: boolean;
  line_id?: string | null;
}

export interface QRPaymentItem {
  qr_type: "epc_girocode" | "url" | "other";
  raw_payload: string;
  creditor_name?: string | null;
  iban_masked?: string | null;
  bic?: string | null;
  amount_eur?: number | null;
  reference?: string | null;
  matches_ocr_iban?: boolean | null;
  matches_ocr_amount?: boolean | null;
  url?: string | null;
  unverified_link?: boolean;
}

export interface StageExecutionItem {
  stage: string;
  engine: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number;
  escalated: boolean;
  escalation_reason?: string | null;
  cached: boolean;
}

export interface ProcessingDetails {
  mode: string;
  total_tokens: number;
  total_cost_usd: number;
  budget_exceeded: boolean;
  stages: StageExecutionItem[];
}

export interface SentPayloadResponse {
  document_id: string;
  calls: Array<{
    stage: string;
    provider: string;
    model: string;
    token_categories: Record<string, string>;
    messages: Array<{ role: string; content: string }>;
    image_crops_count: number;
    schema_enforced: boolean;
  }>;
  total_tokens: number;
  total_cost_usd: number;
}

export interface CloudConnectionTestResponse {
  ok: boolean;
  provider: string;
  model: string;
  latency_ms: number;
  detail: string;
}

export interface PartyMetadata {
  sender: string | null;
  office?: string | null;
  office_address?: string | null;
  recipient: string | null;
  recipient_address?: string | null;
  contact_person?: string | null;
  opening_hours?: string | null;
  letter_date_iso: string | null;
  doc_type?: string;
  doc_label?: string;
  secondary_types?: string[];
  urgency_level?: "none" | "info" | "normal" | "soon" | "urgent" | "overdue";
  urgency_reasons?: string[];
  pipeline_level?: "L0_OCR" | "L1_DETERMINISTIC" | "L2_LLM";
  consult_hint?: string;
  reference_numbers: string[];
  payment_reference?: string | null;
  creditor_id?: string | null;
  vehicle_plates?: string[];
  vehicle_details?: VehicleDetails | null;
  monetary_amounts: string[];
  amount_due_eur?: number | null;
  refund_amount_eur?: number | null;
  money_direction?: "pay" | "receive" | "info";
  payment_breakdown?: Record<string, string>;
  bank_account_holder?: string | null;
  iban_masked: string[];
  bic_codes?: string[];
  bank_names?: string[];
  portals?: PortalCredential[];
  citations?: string[];
  phones?: string[];
  labeled_phones?: LabeledPhone[];
  emails?: string[];
  urls?: string[];
  requested_documents?: string[];
  requested_documents_by_option?: Record<string, string[]>;
  other_references?: Array<{ label: string; value: string; line_id?: string }>;
  opening_hours_incomplete?: boolean;
  opening_hours_notice?: string | null;
  enclosures_mentioned?: string[];
  your_options?: string[];
  constraints?: string[];
  rights_and_appeal?: string | null;
  things_not_in_scan?: string[];
  overdue_banner?: string | null;
  ocr_corrected_fields?: string[];
  questions_to_ask?: string[];
  next_steps?: string[];
  prompt_versions?: Record<string, string>;
  line_bboxes?: LineBBox[];
  source_language?: string;
  machine_translated_source?: boolean;
  detected_languages_per_page?: Record<string, string>;
  orientation_angle?: number;
  cutoff_edges?: string[];
  handwriting_detected?: boolean;
  evidence_photo_present?: boolean;
  no_action_required?: boolean;
  no_action_reason?: string | null;
  conditions?: ConditionItem[];
  form_fields?: FormFieldItem[];
  qr_payments?: QRPaymentItem[];
  duplicate_of_doc_id?: string | null;
  model_read_fields?: string[];
  vision_requires_confirmation?: boolean;
  vision_preview_b64?: string | null;
  processing_details?: ProcessingDetails | null;
}

export interface FieldFeedbackRequest {
  field_name: string;
  wrong_value?: string | null;
  right_value: string;
}

export interface LetterIntelligence {
  summary_context: string;
  overdue_banner?: string | null;
  business_problems: BusinessProblem[];
  action_points: ActionPoint[];
  deadlines: DeadlineItem[];
  keywords: KeywordItem[];
  parties: PartyMetadata;
  ocr_corrections?: OcrCorrection[];
  german_numbered_appendix?: string | null;
  validation_warnings: string[];
  low_confidence_summary?: string | null;
  low_confidence_line_ids?: string[];
  translation_pending?: boolean;
}

export interface ExtractionResponse {
  raw_german_text: string;
  simple_english_text: string;
  intelligence: LetterIntelligence;
  ocr_engine_used: string;
  ocr_confidence: number;
  model_used: string;
  updated_at: string;
}

export interface DocumentResponse {
  id: string;
  original_filename: string;
  mime_type: string;
  sha256_hash: string;
  file_size_bytes: number;
  status: DocumentStatus;
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
  updated_at: string;
  extraction: ExtractionResponse | null;
}

export interface DocumentListResponse {
  items: DocumentResponse[];
  next_cursor: string | NoneOrString;
  total_count: number;
}

type NoneOrString = string | null;

export interface ReadinessResponse {
  status: "ready" | "degraded";
  database: "ok" | "error";
  storage: "ok" | "error";
  runtime: {
    ocr_engine: string;
    llm_provider_mode: string;
    llm_mode?: string;
    ollama_configured: boolean;
    api_key_configured: boolean;
    worker_concurrency: number;
    llm_online?: boolean;
    llm_model_ready?: boolean;
    llm_status_detail?: string | null;
    local_status?: "online" | "offline";
    cloud_status?: "off" | "ready" | "error";
    cloud_provider?: string | null;
    cloud_model_text?: string | null;
    cloud_vision_enabled?: boolean;
    cloud_status_detail?: string | null;
  };
  timestamp: string;
}

export interface ApiErrorPayload {
  detail: string;
  code: string;
  timestamp: string;
}
