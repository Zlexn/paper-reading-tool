import {
  ApplyGlobalGlossaryPreviewResult,
  ApplyGlobalGlossaryResult,
  Capabilities,
  DeletedGlobalGlossaryTermResult,
  GlossaryRefreshResponse,
  GlobalGlossaryExportResult,
  GlobalGlossaryTerm,
  ImportGlobalGlossaryResult,
  PaperDetail,
  PaperAssistantIntent,
  PaperAssistantMode,
  PaperAssistantResponse,
  PaperReferencesResponse,
  PaperGlossaryExport,
  PaperSummary,
  PaperTranslationResponse,
  ParagraphTranslationResponse,
  QaResponse,
  RelatedPaperSearchResponse,
  RuntimeSettings,
  RuntimeSettingsUpdate,
  SelectedTextExplainResponse,
  SelectedTextSpeechPracticeReport,
  SelectedTextReviewResponse,
  SelectedTextTranslateResponse,
  SpeechModelInstallResult,
  SpeechPracticeReport,
  TranslationReview,
  UpdatedGlobalGlossaryTerm,
  UpdatedGlossaryTerm,
} from "@/lib/types";

function apiBaseUrl(): string {
  if (typeof window !== "undefined") {
    const runtimeApiBaseUrl = window.__PAPER_TOOL_API_BASE_URL__;
    if (runtimeApiBaseUrl) {
      return runtimeApiBaseUrl;
    }
    const desktopApiBaseUrl = window.localStorage.getItem("paper-tool-api-base-url");
    if (desktopApiBaseUrl) {
      return desktopApiBaseUrl;
    }
  }
  return process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiBaseUrl()}${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...init?.headers,
    },
  });

  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      message = payload.detail || message;
    } catch {
      // Keep the default message.
    }
    throw new Error(message);
  }

  return (await response.json()) as T;
}

export const api = {
  capabilities: () => request<Capabilities>("/capabilities"),
  settings: () => request<RuntimeSettings>("/settings"),
  updateSettings: (payload: RuntimeSettingsUpdate) =>
    request<RuntimeSettings>("/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  installSpeechModel: (modelSize: string) =>
    request<SpeechModelInstallResult>("/speech/model/install", {
      method: "POST",
      body: JSON.stringify({ model_size: modelSize }),
    }),
  papers: () => request<PaperSummary[]>("/papers"),
  paperDetail: (paperId: string) => request<PaperDetail>(`/papers/${paperId}`),
  paperPdfUrl: (paperId: string) => `${apiBaseUrl()}/papers/${paperId}/pdf`,
  globalGlossary: () => request<GlobalGlossaryTerm[]>("/global-glossary"),
  updateGlobalGlossaryTerm: (globalTermId: string, payload: { translation: string; explanation: string }) =>
    request<UpdatedGlobalGlossaryTerm>(`/global-glossary/${globalTermId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteGlobalGlossaryTerm: (globalTermId: string) =>
    request<DeletedGlobalGlossaryTermResult>(`/global-glossary/${globalTermId}`, {
      method: "DELETE",
    }),
  exportPaperGlossary: (paperId: string) => request<PaperGlossaryExport>(`/papers/${paperId}/glossary/export`),
  exportToGlobalLibrary: (paperId: string) =>
    request<GlobalGlossaryExportResult>(`/papers/${paperId}/glossary/export-to-library`, {
      method: "POST",
    }),
  importGlobalTerm: (paperId: string, globalTermId: string, force = false) =>
    request<ImportGlobalGlossaryResult>(`/papers/${paperId}/glossary/import/${globalTermId}`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  applyGlobalGlossary: (paperId: string, force = false) =>
    request<ApplyGlobalGlossaryResult>(`/papers/${paperId}/glossary/apply-library`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  previewApplyGlobalGlossary: (paperId: string, force = false) =>
    request<ApplyGlobalGlossaryPreviewResult>(`/papers/${paperId}/glossary/apply-library/preview`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  uploadPaper: (formData: FormData) =>
    request<{ paper_id: string; status: string }>("/papers/upload", {
      method: "POST",
      body: formData,
    }),
  registerPaper: (path: string) =>
    request<{ paper_id: string; status: string }>("/papers/register", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  translatePaper: (paperId: string, force = false) =>
    request<PaperTranslationResponse>(`/papers/${paperId}/translate`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  refreshGlossary: (paperId: string) =>
    request<GlossaryRefreshResponse>(`/papers/${paperId}/refresh-glossary`, {
      method: "POST",
    }),
  translateSelectedText: (payload: { text: string; paper_id?: string; paper_title?: string }) =>
    request<SelectedTextTranslateResponse>("/selected-text/translate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  explainSelectedText: (payload: { text: string; paper_id?: string; paper_title?: string }) =>
    request<SelectedTextExplainResponse>("/selected-text/explain", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reviewSelectedText: (payload: { text: string; paper_id?: string; paper_title?: string; user_translation: string }) =>
    request<SelectedTextReviewResponse>("/selected-text/review-translation", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  selectedTextSpeechPractice: (text: string, formData: FormData) => {
    formData.append('text', text);
    return request<SelectedTextSpeechPracticeReport>('/selected-text/speech-practice', {
      method: 'POST',
      body: formData,
    });
  },
  qa: (paperId: string, question: string) =>
    request<QaResponse>(`/papers/${paperId}/qa`, {
      method: "POST",
      body: JSON.stringify({ question, top_k: 6 }),
    }),
  paperReferences: (paperId: string) => request<PaperReferencesResponse>(`/papers/${paperId}/references`),
  assistant: (paperId: string, payload: { question: string; selected_text?: string; intent?: PaperAssistantIntent | "auto"; mode?: PaperAssistantMode; limit?: number }) =>
    request<PaperAssistantResponse>(`/papers/${paperId}/assistant`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  relatedPapers: (paperId: string, payload: { query?: string; limit?: number }) =>
    request<RelatedPaperSearchResponse>(`/papers/${paperId}/related-papers`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateGlossaryTerm: (glossaryTermId: string, payload: { translation: string; explanation: string; is_locked: boolean }) =>
    request<UpdatedGlossaryTerm>(`/glossary/${glossaryTermId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  translateParagraph: (paragraphId: string) =>
    request<ParagraphTranslationResponse>(`/paragraphs/${paragraphId}/translate`, {
      method: "POST",
    }),
  reviewTranslation: (paragraphId: string, userTranslation: string) =>
    request<TranslationReview>(`/paragraphs/${paragraphId}/review-translation`, {
      method: "POST",
      body: JSON.stringify({ user_translation: userTranslation }),
    }),
  speechPractice: (paragraphId: string, formData: FormData) =>
    request<SpeechPracticeReport>(`/paragraphs/${paragraphId}/speech-practice`, {
      method: "POST",
      body: formData,
    }),
};
