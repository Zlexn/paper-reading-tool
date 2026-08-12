export type Capabilities = {
  deepseek_configured: boolean;
  faster_whisper_available: boolean;
  ffmpeg_available?: boolean;
  model_size?: string;
  model_label?: string;
  models_dir?: string;
  setup_command?: string;
  download_small_model_command?: string;
  install_commands?: Record<"tiny.en" | "small" | "medium" | "large", string>;
  windows_install_commands?: Record<"tiny.en" | "small" | "medium" | "large", string>;
  message?: string;
  azure_pronunciation_enabled: boolean;
  related_papers_network_enabled?: boolean;
  scholarly_search_network_enabled?: boolean;
  unpaywall_configured?: boolean;
};

export const SPEECH_MODEL_SIZES = ["tiny.en", "small", "medium", "large"] as const;

export type SpeechModelSize = (typeof SPEECH_MODEL_SIZES)[number];

export type RuntimeSettings = {
  config_file: string;
  data_dir: string;
  paper_dir: string;
  audio_dir: string;
  cache_dir: string;
  models_dir: string;
  db_path: string;
  deepseek_configured: boolean;
  deepseek_key_masked: string;
  related_papers_enable_network: boolean;
  scholarly_search_enable_network: boolean;
  semantic_scholar_configured: boolean;
  semantic_scholar_key_masked: string;
  unpaywall_email: string;
  speech_model_size: SpeechModelSize;
  speech_model_options: Array<{ value: SpeechModelSize; label: string }>;
};

export type RuntimeSettingsUpdate = {
  deepseek_api_key?: string;
  clear_deepseek_api_key?: boolean;
  related_papers_enable_network: boolean;
  scholarly_search_enable_network: boolean;
  semantic_scholar_api_key?: string;
  clear_semantic_scholar_api_key?: boolean;
  unpaywall_email: string;
  speech_model_size: SpeechModelSize;
  data_dir?: string;
};

export type SpeechModelInstallResult = {
  installed: boolean;
  model_size: SpeechModelSize;
  models_dir: string;
  message: string;
  capabilities: Capabilities;
};

export type TranslationOverview = {
  paper_status: string;
  paragraph_total: number;
  paragraph_translated: number;
  paragraph_pending: number;
  paragraph_processing: number;
  paragraph_error: number;
};

export type PaperSummary = {
  id: string;
  title: string;
  authors: string;
  original_filename: string;
  status: string;
  translation_status: string;
  error_message: string;
  created_at: string;
  updated_at: string;
  paragraph_count: number;
  translated_paragraphs: number;
  translation_overview: TranslationOverview;
};

export type Paragraph = {
  id: string;
  paper_id: string;
  section_id: string | null;
  section_title: string;
  paragraph_index: number;
  page_number: number;
  original_text: string;
  translated_text: string;
  translation_status: string;
  translation_label: string;
  created_at: string;
  updated_at: string;
};

export type GlossaryTerm = {
  id: string;
  paper_id: string;
  term: string;
  translation: string;
  explanation: string;
  is_locked: boolean;
  is_user_edited: boolean;
  source_paragraph_ids: string[];
  created_at: string;
  updated_at: string;
};

export type GlobalGlossaryTerm = {
  id: string;
  term: string;
  translation: string;
  explanation: string;
  source_term_ids: string[];
  source_paper_ids: string[];
  created_at: string;
  updated_at: string;
};

export type UpdatedGlobalGlossaryTerm = GlobalGlossaryTerm;

export type DeletedGlobalGlossaryTermResult = {
  deleted: boolean;
  global_term_id: string;
  term: string;
  global_library_count: number;
};

export type PaperGlossaryExport = {
  paper_id: string;
  paper_title: string;
  terms: GlossaryTerm[];
};

export type GlobalGlossaryExportResult = {
  paper_id: string;
  exported_count: number;
  global_library_count: number;
};

export type ApplyGlobalGlossaryResult = {
  paper_id: string;
  force: boolean;
  imported_count: number;
  skipped_count: number;
  global_library_count: number;
  preview: ApplyGlobalGlossaryPreviewResult;
};

export type ImportGlobalGlossaryResult = {
  paper_id: string;
  global_term_id: string;
  imported: boolean;
  skipped_reason: string | null;
  term: GlossaryTerm;
};

export type ApplyGlobalGlossaryPreviewItem = {
  global_term_id: string;
  term: string;
  translation: string;
  explanation: string;
  action: "insert" | "update" | "force_update" | "skip";
  reason: string;
  existing_term: GlossaryTerm | null;
};

export type ApplyGlobalGlossaryPreviewResult = {
  paper_id: string;
  force: boolean;
  global_library_count: number;
  to_insert_count: number;
  to_update_count: number;
  to_force_update_count: number;
  skipped_count: number;
  results: ApplyGlobalGlossaryPreviewItem[];
};

export type PaperDetail = {
  id: string;
  title: string;
  authors: string;
  original_filename: string;
  stored_pdf_path: string;
  source_type: string;
  source_path: string;
  status: string;
  translation_status: string;
  error_message: string;
  created_at: string;
  updated_at: string;
  translation_overview: TranslationOverview;
  paragraphs: Paragraph[];
  glossary: GlossaryTerm[];
};

export type QaResponse = {
  answer: string;
  citations: string[];
  confidence: string;
  answer_language: string;
  llm_step: LlmStepMeta | null;
  contexts: Array<{
    id: string;
    section_title: string;
    page_number: number;
    original_text: string;
    translated_text: string;
  }>;
};

export type RelatedPaperSearchResult = {
  id: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  url: string;
  abstract: string;
  reason: string;
  source: string;
  citation_count: number | null;
  doi: string;
  open_access_pdf: string;
};

export type RelatedPaperSearchResponse = {
  ok: boolean;
  query: string;
  source: "semantic_scholar" | "arxiv" | "crossref" | "unavailable";
  papers: RelatedPaperSearchResult[];
  message: string;
  source_url: string;
  duration_seconds: number;
  cached?: boolean;
};

export type PaperReference = {
  raw: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  doi: string;
  arxiv_id: string;
  url: string;
  open_access_url: string;
  links: Array<{
    label: string;
    url: string;
    type: "doi" | "pdf" | "record" | string;
    source: string;
  }>;
  source: "parsed" | "crossref" | "arxiv" | "semantic_scholar" | "unpaywall";
  message: string;
};

export type PaperReferencesResponse = {
  paper_id: string;
  ok: boolean;
  references: PaperReference[];
  message: string;
  sources: string[];
  duration_seconds: number;
  cached?: boolean;
  source_url?: string;
};

export type PaperAssistantIntent =
  | "ordinary_grounded_qa"
  | "paper_summary"
  | "method_explanation"
  | "contributions_limitations"
  | "references_lookup"
  | "related_papers"
  | "external_scholarly_search";

export type PaperAssistantMode = "smart" | "local";

export type AssistantEvidenceItem = {
  source?: string;
  id?: string;
  title?: string;
  section_title?: string;
  page_number?: number | string;
  quote?: string;
  original_text?: string;
  translated_text?: string;
  reason?: string;
  url?: string;
};

export type AssistantLegalLink = {
  item_title: string;
  url: string;
  label: string;
  type: string;
  is_legal_pdf: boolean;
  is_access_page: boolean;
  source: string;
  note: string;
};

export type PaperAssistantResponse = {
  intent: PaperAssistantIntent;
  mode: PaperAssistantMode;
  answer: string;
  confidence: "high" | "medium" | "low";
  evidence: QaResponse["contexts"];
  paper_evidence: AssistantEvidenceItem[];
  external_evidence: AssistantEvidenceItem[];
  references: PaperReference[];
  related_papers: RelatedPaperSearchResult[];
  external_results: RelatedPaperSearchResult[];
  legal_links: AssistantLegalLink[];
  limitations: string;
  suggested_next_questions: string[];
  message: string;
  used_llm: boolean;
  llm_step: LlmStepMeta | null;
  source: string;
  duration_seconds: number | null;
  cached?: boolean;
  fallback_available?: boolean;
  context_pack?: {
    context_budget?: {
      max_paper_contexts?: number;
      max_chars_per_context?: number;
      total_context_chars?: number;
      dropped_context_count?: number;
      budget_exhausted?: boolean;
      limitation_note?: string;
    };
    paper_context_count?: number;
    reference_count?: number;
    related_paper_count?: number;
    external_result_count?: number;
    locked_glossary_count?: number;
  } | null;
};

export type TranslationReview = {
  score: number;
  dimension_scores: {
    accuracy: number;
    fluency: number;
    terminology: number;
  };
  llm_step: LlmStepMeta;
  strengths: string[];
  priority_improvements: string[];
  error_analysis: Array<{
    issue: string;
    severity?: string;
    source_fragment: string;
    user_fragment: string;
    advice: string;
  }>;
  corrected_translation: string;
  explanation: string;
};

export type SpeechPracticeReport = {
  transcript: string;
  mode: string;
  accuracy_score: number;
  wer: number;
  missing_words: string[];
  extra_words: string[];
  substitutions: Array<{
    expected: string;
    heard: string;
  }>;
  feedback: string[];
};

export type SelectedTextSpeechPracticeReport = SpeechPracticeReport;

export type UpdatedGlossaryTerm = GlossaryTerm;

export type LlmStepMeta = {
  step: string;
  cache_hit_expected: boolean;
  duration_seconds: number;
  status: string;
  error: string | null;
};

export type ParagraphTranslationResponse = {
  paragraph_id: string;
  paper_id: string;
  translation: string;
  paragraph_translation_status: string;
  paper_translation_status: string;
  translation_overview: TranslationOverview;
  glossary_terms: number | null;
  llm_step: LlmStepMeta;
};

export type PaperTranslationResponse = {
  translated: number;
  glossary_terms: number;
  translation_status: string;
  translation_overview: TranslationOverview;
};

export type GlossaryRefreshResponse = {
  paper_id: string;
  glossary_terms: number;
  llm_step: LlmStepMeta | null;
};

export type SelectedTextTranslateResponse = {
  selected_text: string;
  translation: string;
  llm_step: LlmStepMeta;
};

export type SelectedTextExplainResponse = {
  selected_text: string;
  explanation: string;
  key_points: string[];
  answer_language: string;
  llm_step: LlmStepMeta;
};

export type SelectedTextReviewResponse = TranslationReview & {
  selected_text: string;
};
