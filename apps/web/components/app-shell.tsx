'use client';

import dynamic from 'next/dynamic';
import { ChangeEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api } from '@/lib/api';
import {
  ApplyGlobalGlossaryPreviewResult,
  Capabilities,
  GlobalGlossaryTerm,
  GlossaryTerm,
  PaperDetail,
  PaperSummary,
  QaResponse,
  SelectedTextExplainResponse,
  SelectedTextReviewResponse,
  SelectedTextSpeechPracticeReport,
  SelectedTextTranslateResponse,
} from '@/lib/types';

const PdfReader = dynamic(
  () => import('@/components/pdf-reader').then((module) => module.PdfReader),
  {
    ssr: false,
    loading: () => <div className="pdf-loading">正在加载 PDF 阅读器...</div>,
  }
);

type SelectionAction = 'translate' | 'explain' | 'review' | 'speech';
type SelectionMode = 'actions' | SelectionAction | null;

function formatTime(value: string): string {
  if (!value) {
    return '-';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

function formatDuration(seconds?: number): string {
  if (typeof seconds !== 'number') {
    return '';
  }
  return `${seconds.toFixed(1)}s`;
}

function paperStatusLabel(status: string): string {
  if (status === 'ready') return '整篇翻译完成';
  if (status === 'processing') return '翻译中';
  return '部分待翻译';
}

function readerStatusLabel(status: string): string {
  if (status === 'ready') return 'PDF 就绪';
  if (status === 'processing') return '解析中';
  if (status === 'error') return '解析异常';
  return status || '未知状态';
}

function actionLabel(action: SelectionAction): string {
  if (action === 'translate') return '翻译';
  if (action === 'explain') return '解释';
  if (action === 'review') return '自主翻译点评';
  return '朗读训练';
}

function selectionPoint(rect: { x: number; y: number } | null): { x: number; y: number } | null {
  if (!rect || typeof window === 'undefined') {
    return null;
  }
  return {
    x: Math.min(Math.max(rect.x, 220), window.innerWidth - 220),
    y: Math.min(Math.max(rect.y, 90), window.innerHeight - 120),
  };
}

const THEME_STORAGE_KEY = 'paper-tool-theme';

export function AppShell() {
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [selectedPaperId, setSelectedPaperId] = useState<string>('');
  const [paperDetail, setPaperDetail] = useState<PaperDetail | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [registerPath, setRegisterPath] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [qaQuestion, setQaQuestion] = useState('请用中文概括这篇论文的方法部分。');
  const [qaPreferSelection, setQaPreferSelection] = useState(false);
  const [qaResult, setQaResult] = useState<QaResponse | null>(null);
  const [selectedText, setSelectedText] = useState<string>('');
  const [selectionAnchor, setSelectionAnchor] = useState<{ x: number; y: number } | null>(null);
  const [selectionMode, setSelectionMode] = useState<SelectionMode>(null);
  const [selectionError, setSelectionError] = useState('');
  const [selectedTextExplain, setSelectedTextExplain] = useState<SelectedTextExplainResponse | null>(null);
  const [selectedTextTranslate, setSelectedTextTranslate] = useState<SelectedTextTranslateResponse | null>(null);
  const [selectedTextReview, setSelectedTextReview] = useState<SelectedTextReviewResponse | null>(null);
  const [selectedTextSpeech, setSelectedTextSpeech] = useState<SelectedTextSpeechPracticeReport | null>(null);
  const [selectionReviewDraft, setSelectionReviewDraft] = useState('');
  const [speechFile, setSpeechFile] = useState<File | null>(null);
  const [isRecording, setIsRecording] = useState(false);
  const [editingGlossary, setEditingGlossary] = useState<Record<string, { translation: string; explanation: string; is_locked: boolean }>>({});
  const [globalGlossary, setGlobalGlossary] = useState<GlobalGlossaryTerm[]>([]);
  const [editingGlobalGlossary, setEditingGlobalGlossary] = useState<Record<string, { translation: string; explanation: string }>>({});
  const [applyPreview, setApplyPreview] = useState<ApplyGlobalGlossaryPreviewResult | null>(null);
  const [termsOpen, setTermsOpen] = useState(false);
  const [globalGlossaryOpen, setGlobalGlossaryOpen] = useState(false);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const [darkMode, setDarkMode] = useState(false);
  const [themeReady, setThemeReady] = useState(false);
  const [notice, setNotice] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);

  const recordingSupported =
    typeof window !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    typeof navigator.mediaDevices !== 'undefined' &&
    typeof navigator.mediaDevices.getUserMedia === 'function' &&
    typeof MediaRecorder !== 'undefined';

  const progressText = useMemo(() => {
    if (!paperDetail) {
      return '未选择论文';
    }
    const overview = paperDetail.translation_overview;
    return `${paperStatusLabel(overview.paper_status)} · ${overview.paragraph_translated}/${overview.paragraph_total} 段`;
  }, [paperDetail]);

  const pdfFileUrl = useMemo(() => {
    return paperDetail ? api.paperPdfUrl(paperDetail.id) : '';
  }, [paperDetail]);

  const pdfStorageReady = useMemo(() => {
    return Boolean(paperDetail?.stored_pdf_path && paperDetail.stored_pdf_path !== 'pending');
  }, [paperDetail]);

  const popoverStyle = useMemo(() => {
    if (!selectionAnchor) {
      return undefined;
    }
    return {
      left: `${selectionAnchor.x}px`,
      top: `${selectionAnchor.y}px`,
    };
  }, [selectionAnchor]);

  function applyGlobalGlossaryState(glossary: GlobalGlossaryTerm[]) {
    setGlobalGlossary(glossary);
    setEditingGlobalGlossary((previous) => {
      const nextState: Record<string, { translation: string; explanation: string }> = {};
      glossary.forEach((term) => {
        nextState[term.id] = {
          translation: previous[term.id]?.translation ?? term.translation,
          explanation: previous[term.id]?.explanation ?? term.explanation,
        };
      });
      return nextState;
    });
  }

  async function loadPapers(keepSelection = true) {
    const list = await api.papers();
    setPapers(list);
    if (keepSelection && !selectedPaperId && list[0]) {
      setSelectedPaperId(list[0].id);
    }
  }

  async function loadPaperDetail(paperId: string) {
    const detail = await api.paperDetail(paperId);
    setPaperDetail(detail);
    setQaResult(null);
    setApplyPreview(null);
    setEditingGlossary((previous) => {
      const nextState: Record<string, { translation: string; explanation: string; is_locked: boolean }> = {};
      detail.glossary.forEach((term) => {
        nextState[term.id] = previous[term.id] ?? {
          translation: term.translation,
          explanation: term.explanation,
          is_locked: term.is_locked,
        };
      });
      return nextState;
    });
  }

  function resetSelectionResults() {
    setSelectedTextExplain(null);
    setSelectedTextTranslate(null);
    setSelectedTextReview(null);
    setSelectedTextSpeech(null);
    setSelectionReviewDraft('');
    setSpeechFile(null);
    setSelectionError('');
  }

  function closeSelectionUi() {
    setSelectedText('');
    setSelectionAnchor(null);
    setSelectionMode(null);
    resetSelectionResults();
  }

  const captureSelection = useCallback((text: string, rect: { x: number; y: number } | null) => {
    if (!text.trim()) {
      closeSelectionUi();
      return;
    }
    setSelectedText(text.trim());
    setSelectionAnchor(selectionPoint(rect));
    setSelectionMode('actions');
    resetSelectionResults();
  }, []);

  useEffect(() => {
    const storedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (storedTheme === 'dark' || storedTheme === 'light') {
      setDarkMode(storedTheme === 'dark');
      setThemeReady(true);
      return;
    }
    setDarkMode(window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false);
    setThemeReady(true);
  }, []);

  useEffect(() => {
    if (!themeReady) {
      return;
    }
    window.localStorage.setItem(THEME_STORAGE_KEY, darkMode ? 'dark' : 'light');
  }, [darkMode, themeReady]);

  useEffect(() => {
    void (async () => {
      try {
        const [caps, glossary] = await Promise.all([api.capabilities(), api.globalGlossary(), loadPapers()]);
        setCapabilities(caps);
        applyGlobalGlossaryState(glossary);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load the application');
      }
    })();
  }, []);

  useEffect(() => {
    if (!selectedPaperId) {
      return;
    }
    closeSelectionUi();
    void (async () => {
      try {
        setLoading(true);
        await loadPaperDetail(selectedPaperId);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load paper detail');
      } finally {
        setLoading(false);
      }
    })();
  }, [selectedPaperId]);

  useEffect(() => {
    if (!selectedPaperId || !paperDetail) {
      return;
    }
    const paperBusy =
      paperDetail.status === 'processing' ||
      paperDetail.translation_overview.paper_status === 'processing';
    if (!paperBusy) {
      return;
    }
    const timerId = window.setInterval(() => {
      void loadPaperDetail(selectedPaperId).catch(() => undefined);
      void loadPapers().catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(timerId);
  }, [paperDetail, selectedPaperId]);

  useEffect(() => {
    return () => {
      if (recorderRef.current && recorderRef.current.state !== 'inactive') {
        recorderRef.current.stop();
      }
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  async function runTask(task: () => Promise<void>) {
    try {
      setLoading(true);
      setError('');
      setNotice('');
      await task();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setLoading(false);
    }
  }

  async function runSelectionTask(task: () => Promise<void>) {
    try {
      setLoading(true);
      setError('');
      setNotice('');
      setSelectionError('');
      await task();
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unexpected error';
      setSelectionError(message);
      setError(message);
    } finally {
      setLoading(false);
    }
  }

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!uploadFile) {
      setError('请先选择 PDF 文件');
      return;
    }
    await runTask(async () => {
      const formData = new FormData();
      formData.append('file', uploadFile);
      const result = await api.uploadPaper(formData);
      setNotice(`已接收上传，论文 ${result.paper_id} 正在处理中。`);
      setUploadFile(null);
      const refreshed = await api.papers();
      setPapers(refreshed);
      setSelectedPaperId(result.paper_id);
    });
  }

  async function handleRegister(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!registerPath.trim()) {
      setError('请先填写本地 PDF 路径');
      return;
    }
    await runTask(async () => {
      const result = await api.registerPaper(registerPath.trim());
      setNotice(`已登记 ${registerPath.trim()}，后端正在复制并解析；登记路径必须是后端服务能访问的本机路径。`);
      setRegisterPath('');
      const refreshed = await api.papers();
      setPapers(refreshed);
      setSelectedPaperId(result.paper_id);
    });
  }

  async function handleRefreshGlossary() {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.refreshGlossary(paperDetail.id);
      await loadPaperDetail(paperDetail.id);
      const detail = result.llm_step
        ? `；耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}`
        : '';
      setNotice(`系统识别术语已刷新，当前共 ${result.glossary_terms} 项${detail}。`);
    });
  }

  async function handleAskQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!paperDetail || !qaQuestion.trim()) {
      return;
    }
    await runTask(async () => {
      const question =
        qaPreferSelection && selectedText
          ? `请优先围绕以下当前选中文本回答：\n${selectedText}\n\n问题：${qaQuestion.trim()}`
          : qaQuestion.trim();
      const result = await api.qa(paperDetail.id, question);
      setQaResult(result);
      const detail = result.llm_step
        ? `耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}`
        : '本地检索回答';
      setNotice(`已基于论文段落生成回答；${detail}。`);
    });
  }

  async function handleTranslateSelectedText() {
    if (!selectedText || !paperDetail) {
      return;
    }
    setSelectionMode('translate');
    await runSelectionTask(async () => {
      const result = await api.translateSelectedText({
        text: selectedText,
        paper_id: paperDetail.id,
        paper_title: paperDetail.title || paperDetail.original_filename,
      });
      setSelectedTextTranslate(result);
      setNotice(`已翻译所选文本；耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}。`);
    });
  }

  async function handleExplainSelectedText() {
    if (!selectedText || !paperDetail) {
      return;
    }
    setSelectionMode('explain');
    await runSelectionTask(async () => {
      const result = await api.explainSelectedText({
        text: selectedText,
        paper_id: paperDetail.id,
        paper_title: paperDetail.title || paperDetail.original_filename,
      });
      setSelectedTextExplain(result);
      setNotice(`已解释所选文本；耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}。`);
    });
  }

  async function handleReviewSelectedText(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedText || !paperDetail || !selectionReviewDraft.trim()) {
      return;
    }
    setSelectionMode('review');
    await runSelectionTask(async () => {
      const result = await api.reviewSelectedText({
        text: selectedText,
        paper_id: paperDetail.id,
        paper_title: paperDetail.title || paperDetail.original_filename,
        user_translation: selectionReviewDraft.trim(),
      });
      setSelectedTextReview(result);
      setNotice(`已点评所选文本译文；耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}。`);
    });
  }

  async function handleSpeechPractice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedText || !speechFile) {
      setSelectionError('请先选择音频文件或完成录音。');
      return;
    }
    setSelectionMode('speech');
    await runSelectionTask(async () => {
      const formData = new FormData();
      formData.append('audio', speechFile);
      formData.append('source', 'selection');
      const result = await api.selectedTextSpeechPractice(selectedText, formData);
      setSelectedTextSpeech(result);
      setNotice('所选文本朗读分析已生成。');
    });
  }

  async function saveGlossaryTerm(term: GlossaryTerm) {
    const draft = editingGlossary[term.id];
    if (!draft) {
      return;
    }
    await runTask(async () => {
      await api.updateGlossaryTerm(term.id, draft);
      setNotice(`术语“${term.term}”已保存并${draft.is_locked ? '锁定' : '解锁'}。`);
      if (paperDetail) {
        await loadPaperDetail(paperDetail.id);
      }
    });
  }

  function updateGlossaryDraft(termId: string, patch: Partial<{ translation: string; explanation: string; is_locked: boolean }>) {
    setEditingGlossary((previous) => ({
      ...previous,
      [termId]: {
        ...(previous[termId] ?? { translation: '', explanation: '', is_locked: false }),
        ...patch,
      },
    }));
  }

  async function refreshGlobalGlossary() {
    const glossary = await api.globalGlossary();
    applyGlobalGlossaryState(glossary);
  }

  async function handleExportLockedGlossary() {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.exportToGlobalLibrary(paperDetail.id);
      await refreshGlobalGlossary();
      setNotice(`已从当前论文导出 ${result.exported_count} 个锁定术语到全局术语库。`);
    });
  }

  async function handleImportGlobalTerm(globalTermId: string, force = false) {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.importGlobalTerm(paperDetail.id, globalTermId, force);
      await loadPaperDetail(paperDetail.id);
      setApplyPreview(null);
      const message = result.imported
        ? `已导入术语“${result.term.term}”。`
        : `跳过术语“${result.term.term}”，原因：${result.skipped_reason}`;
      setNotice(message);
    });
  }

  function updateGlobalGlossaryDraft(termId: string, patch: Partial<{ translation: string; explanation: string }>) {
    setEditingGlobalGlossary((previous) => ({
      ...previous,
      [termId]: {
        ...(previous[termId] ?? { translation: '', explanation: '' }),
        ...patch,
      },
    }));
  }

  async function handleSaveGlobalGlossaryTerm(term: GlobalGlossaryTerm) {
    const draft = editingGlobalGlossary[term.id];
    if (!draft) {
      return;
    }
    await runTask(async () => {
      await api.updateGlobalGlossaryTerm(term.id, draft);
      await refreshGlobalGlossary();
      setApplyPreview(null);
      setNotice(`全局术语“${term.term}”已更新。`);
    });
  }

  async function handleDeleteGlobalGlossaryTerm(term: GlobalGlossaryTerm) {
    await runTask(async () => {
      const result = await api.deleteGlobalGlossaryTerm(term.id);
      await refreshGlobalGlossary();
      setApplyPreview(null);
      setNotice(`已从全局术语库删除“${result.term}”。`);
    });
  }

  async function handlePreviewApplyGlobalGlossary(force = false) {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.previewApplyGlobalGlossary(paperDetail.id, force);
      setApplyPreview(result);
      setNotice(
        `预览完成：新增 ${result.to_insert_count} 项，更新 ${result.to_update_count} 项，强制覆盖 ${result.to_force_update_count} 项，跳过 ${result.skipped_count} 项。`
      );
    });
  }

  async function handleApplyGlobalGlossary(force = false) {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.applyGlobalGlossary(paperDetail.id, force);
      await loadPaperDetail(paperDetail.id);
      setApplyPreview(result.preview);
      setNotice(`已应用全局术语库：导入 ${result.imported_count} 项，跳过 ${result.skipped_count} 项。`);
    });
  }

  async function startRecording() {
    if (!recordingSupported) {
      setSelectionError('当前浏览器不支持直接录音，可以改用音频文件上传。');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      streamRef.current = stream;
      recorderRef.current = recorder;
      recordedChunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          recordedChunksRef.current.push(event.data);
        }
      };
      recorder.onstop = () => {
        const blob = new Blob(recordedChunksRef.current, {
          type: recorder.mimeType || 'audio/webm',
        });
        const extension = recorder.mimeType.includes('ogg') ? 'ogg' : 'webm';
        const file = new File([blob], `selected-text-practice.${extension}`, {
          type: blob.type,
        });
        setSpeechFile(file);
        setIsRecording(false);
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        recorderRef.current = null;
        setSelectionError('');
        setNotice('录音已完成，现在可以提交分析。');
      };
      recorder.start();
      setIsRecording(true);
      setSelectedTextSpeech(null);
      setSelectionError('');
      setNotice('正在录音，请朗读当前选中文本，结束后点击停止。');
    } catch (err) {
      setSelectionError(err instanceof Error ? err.message : '无法启动录音');
    }
  }

  function stopRecording() {
    if (!recorderRef.current || recorderRef.current.state === 'inactive') {
      return;
    }
    recorderRef.current.stop();
  }

  function renderLibraryRail() {
    return (
      <aside className={`library-rail app-region ${leftCollapsed ? 'is-collapsed' : ''}`}>
        <button
          type="button"
          className="rail-handle"
          aria-label={leftCollapsed ? '展开文库栏' : '折叠文库栏'}
          aria-expanded={!leftCollapsed}
          onClick={() => setLeftCollapsed((value) => !value)}
        >
          {leftCollapsed ? '›' : '‹'}
        </button>
        {!leftCollapsed ? (
          <div className="rail-content">
            <div className="rail-header">
              <div>
                <h2>文库</h2>
                <p>{papers.length} 篇论文</p>
              </div>
            </div>

            <form className="stack-form compact-form" onSubmit={handleUpload}>
              <label className="field-label">上传 PDF</label>
              <input
                type="file"
                accept="application/pdf"
                onChange={(event: ChangeEvent<HTMLInputElement>) => setUploadFile(event.target.files?.[0] ?? null)}
              />
              <button type="submit" disabled={loading}>上传</button>
            </form>

            <details
              className="advanced-register compact-form"
              open={registerOpen}
              onToggle={(event) => setRegisterOpen(event.currentTarget.open)}
            >
              <summary>高级：登记本地路径</summary>
              {registerOpen ? (
                <form className="stack-form" onSubmit={handleRegister}>
                  <p className="advanced-help">
                    普通使用建议直接上传 PDF。登记只适用于后端服务已经能读取的本机绝对路径；浏览器不会上传文件内容。
                    如果后端运行在 WSL 中，本地路径请使用 /mnt/c/... 格式，Windows 的 C:\... 路径可能无法被 WSL 后端读取。
                  </p>
                  <label className="field-label">后端可访问的 PDF 路径</label>
                  <input
                    type="text"
                    value={registerPath}
                    onChange={(event) => setRegisterPath(event.target.value)}
                    placeholder="/absolute/path/to/paper.pdf"
                  />
                  <button type="submit" className="ghost" disabled={loading}>登记路径</button>
                </form>
              ) : null}
            </details>

            <div className="paper-list">
              {papers.map((paper) => {
                const isActive = paper.id === selectedPaperId;
                return (
                  <button
                    key={paper.id}
                    type="button"
                    className={`paper-card ${isActive ? 'active' : ''}`}
                    onClick={() => setSelectedPaperId(paper.id)}
                  >
                    <strong>{paper.title || paper.original_filename}</strong>
                    <span>{paper.authors || '未知作者'}</span>
                    <span className="muted">
                      {readerStatusLabel(paper.status)} · {paperStatusLabel(paper.translation_overview.paper_status)}
                    </span>
                  </button>
                );
              })}
              {papers.length === 0 ? <p className="empty-hint">还没有论文。通常直接上传 PDF 即可。</p> : null}
            </div>
          </div>
        ) : (
          <span className="collapsed-label">文库</span>
        )}
      </aside>
    );
  }

  function renderQaRail() {
    return (
      <aside className={`qa-rail app-region ${rightCollapsed ? 'is-collapsed' : ''}`}>
        <button
          type="button"
          className="rail-handle right"
          aria-label={rightCollapsed ? '展开问答栏' : '折叠问答栏'}
          aria-expanded={!rightCollapsed}
          onClick={() => setRightCollapsed((value) => !value)}
        >
          {rightCollapsed ? '‹' : '›'}
        </button>
        {!rightCollapsed ? (
          <div className="rail-content">
            <div className="rail-header">
              <div>
                <h2>中文问答</h2>
                <p>围绕当前论文</p>
              </div>
            </div>

            <form className="stack-form qa-form" onSubmit={handleAskQuestion}>
              <textarea
                rows={4}
                value={qaQuestion}
                onChange={(event) => setQaQuestion(event.target.value)}
                placeholder="请围绕当前论文提问，例如：方法部分第一步在做什么？"
              />
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={qaPreferSelection}
                  onChange={(event) => setQaPreferSelection(event.target.checked)}
                  disabled={!selectedText}
                />
                <span>优先围绕当前选中文本回答</span>
              </label>
              <button type="submit" disabled={loading || !paperDetail || !qaQuestion.trim()}>提问</button>
            </form>

            {qaResult ? (
              <div className="qa-answer">
                <p className="result-score">
                  置信度：{qaResult.confidence}
                  {qaResult.llm_step ? ` · ${formatDuration(qaResult.llm_step.duration_seconds)}` : ' · 本地检索'}
                </p>
                <p>{qaResult.answer}</p>
                <div className="citation-list">
                  {qaResult.contexts.map((context) => (
                    <article key={context.id} className="citation-card">
                      <strong>{context.section_title} · p.{context.page_number}</strong>
                      <p>{context.original_text}</p>
                      {context.translated_text ? <p className="muted">{context.translated_text}</p> : null}
                    </article>
                  ))}
                </div>
              </div>
            ) : (
              <p className="empty-hint">右侧只保留中文问答。阅读操作会在 PDF 附近浮层出现。</p>
            )}
          </div>
        ) : (
          <span className="collapsed-label">问答</span>
        )}
      </aside>
    );
  }

  function renderTermsDrawer() {
    if (!paperDetail) {
      return null;
    }
    return (
      <details
        className="terms-drawer"
        open={termsOpen}
        onToggle={(event) => setTermsOpen(event.currentTarget.open)}
      >
        <summary>
          <span>系统识别术语</span>
          <span>{paperDetail.glossary.length} 项</span>
        </summary>
        {termsOpen ? (
          <div className="terms-body">
            <div className="terms-actions">
              <button type="button" className="ghost small-button" onClick={() => void handleRefreshGlossary()} disabled={loading}>
                刷新系统术语
              </button>
              <button type="button" className="ghost small-button" onClick={() => void handleExportLockedGlossary()} disabled={loading}>
                导出锁定术语
              </button>
              <button type="button" className="ghost small-button" onClick={() => void handlePreviewApplyGlobalGlossary(false)} disabled={loading || globalGlossary.length === 0}>
                预览全局术语
              </button>
              <button type="button" className="ghost small-button" onClick={() => void handleApplyGlobalGlossary(false)} disabled={loading || globalGlossary.length === 0}>
                应用全局术语
              </button>
            </div>

            {applyPreview ? (
              <p className="inline-meta">
                预览：新增 {applyPreview.to_insert_count} · 更新 {applyPreview.to_update_count} · 跳过 {applyPreview.skipped_count}
              </p>
            ) : null}

            <div className="term-grid">
              {paperDetail.glossary.map((term) => {
                const draft = editingGlossary[term.id] ?? {
                  translation: term.translation,
                  explanation: term.explanation,
                  is_locked: term.is_locked,
                };
                return (
                  <article key={term.id} className="term-row">
                    <strong>{term.term}</strong>
                    <input
                      type="text"
                      value={draft.translation}
                      onChange={(event) => updateGlossaryDraft(term.id, { translation: event.target.value })}
                    />
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={draft.is_locked}
                        onChange={(event) => updateGlossaryDraft(term.id, { is_locked: event.target.checked })}
                      />
                      <span>锁定</span>
                    </label>
                    <button type="button" className="ghost small-button" onClick={() => void saveGlossaryTerm(term)} disabled={loading || !draft.translation.trim()}>
                      保存
                    </button>
                    <textarea
                      rows={2}
                      value={draft.explanation}
                      onChange={(event) => updateGlossaryDraft(term.id, { explanation: event.target.value })}
                    />
                  </article>
                );
              })}
            </div>

            <details
              className="global-glossary-drawer"
              open={globalGlossaryOpen}
              onToggle={(event) => setGlobalGlossaryOpen(event.currentTarget.open)}
            >
              <summary>
                <span>全局术语库</span>
                <span>{globalGlossary.length} 项</span>
              </summary>
              {globalGlossaryOpen ? (
                <div className="global-term-list">
                  {globalGlossary.map((term) => {
                    const draft = editingGlobalGlossary[term.id] ?? {
                      translation: term.translation,
                      explanation: term.explanation,
                    };
                    return (
                      <article key={term.id} className="global-term-row">
                        <strong>{term.term}</strong>
                        <input
                          type="text"
                          value={draft.translation}
                          onChange={(event) => updateGlobalGlossaryDraft(term.id, { translation: event.target.value })}
                        />
                        <textarea
                          rows={2}
                          value={draft.explanation}
                          onChange={(event) => updateGlobalGlossaryDraft(term.id, { explanation: event.target.value })}
                        />
                        <div className="terms-actions">
                          <button type="button" className="ghost small-button" onClick={() => void handleSaveGlobalGlossaryTerm(term)} disabled={loading || !draft.translation.trim()}>
                            保存
                          </button>
                          <button type="button" className="ghost small-button" onClick={() => void handleImportGlobalTerm(term.id, false)} disabled={loading}>
                            导入
                          </button>
                          <button type="button" className="ghost small-button" onClick={() => void handleImportGlobalTerm(term.id, true)} disabled={loading}>
                            覆盖导入
                          </button>
                          <button type="button" className="ghost small-button danger-button" onClick={() => void handleDeleteGlobalGlossaryTerm(term)} disabled={loading}>
                            删除
                          </button>
                        </div>
                      </article>
                    );
                  })}
                  {globalGlossary.length === 0 ? <p className="empty-hint">全局术语库当前为空。</p> : null}
                </div>
              ) : null}
            </details>
          </div>
        ) : null}
      </details>
    );
  }

  function renderActionPopover() {
    if (!selectedText || selectionMode !== 'actions' || !popoverStyle) {
      return null;
    }
    return (
      <div className="selection-popover" style={popoverStyle}>
        {(['translate', 'explain', 'review', 'speech'] as SelectionAction[]).map((action) => (
          <button
            key={action}
            type="button"
            className="ghost small-button"
            onClick={() => {
              if (action === 'translate') void handleTranslateSelectedText();
              if (action === 'explain') void handleExplainSelectedText();
              if (action === 'review') setSelectionMode('review');
              if (action === 'speech') setSelectionMode('speech');
            }}
            disabled={loading}
          >
            {actionLabel(action)}
          </button>
        ))}
        <button type="button" className="icon-button" aria-label="关闭所选文本操作" onClick={closeSelectionUi}>
          ×
        </button>
      </div>
    );
  }

  function renderResultPopover() {
    if (!selectedText || !selectionMode || selectionMode === 'actions' || !popoverStyle) {
      return null;
    }
    return (
      <section className="selection-result-popover" style={popoverStyle}>
        <header className="popover-header">
          <div>
            <h2>{actionLabel(selectionMode)}</h2>
            <p>{selectedText.length} 字符</p>
          </div>
          <button type="button" className="icon-button" aria-label="关闭结果浮层" onClick={closeSelectionUi}>
            ×
          </button>
        </header>
        <p className="selected-source">{selectedText}</p>

        {selectionMode === 'translate' ? (
          <div className="popover-section">
            {selectedTextTranslate ? (
              <>
                <p className="result-score">
                  中文翻译 · {formatDuration(selectedTextTranslate.llm_step.duration_seconds)}
                  {selectedTextTranslate.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}
                </p>
                <p>{selectedTextTranslate.translation}</p>
              </>
            ) : (
              <p className="empty-hint">{loading ? '正在翻译...' : '翻译尚未返回。'}</p>
            )}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
            <button type="button" className="ghost small-button" onClick={() => void handleTranslateSelectedText()} disabled={loading}>
              重试
            </button>
          </div>
        ) : null}

        {selectionMode === 'explain' ? (
          <div className="popover-section">
            {selectedTextExplain ? (
              <>
                <p className="result-score">中文解释 · {formatDuration(selectedTextExplain.llm_step.duration_seconds)}</p>
                <p>{selectedTextExplain.explanation}</p>
                {selectedTextExplain.key_points.length > 0 ? (
                  <ul className="key-point-list">
                    {selectedTextExplain.key_points.map((item, index) => (
                      <li key={`${item}-${index}`}>{item}</li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : (
              <p className="empty-hint">{loading ? '正在解释...' : '解释尚未返回。'}</p>
            )}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
          </div>
        ) : null}

        {selectionMode === 'review' ? (
          <form className="popover-section stack-form" onSubmit={handleReviewSelectedText}>
            <label className="field-label">你的中文翻译</label>
            <textarea
              rows={4}
              value={selectionReviewDraft}
              onChange={(event) => setSelectionReviewDraft(event.target.value)}
              placeholder="输入你对所选英文的中文翻译。"
            />
            <button type="submit" disabled={loading || !selectionReviewDraft.trim()}>
              提交点评
            </button>
            {selectedTextReview ? (
              <div className="review-result">
                <p className="result-score">
                  {selectedTextReview.score} 分 · 准确度 {selectedTextReview.dimension_scores.accuracy} · 流畅度 {selectedTextReview.dimension_scores.fluency} · 术语 {selectedTextReview.dimension_scores.terminology}
                </p>
                <p>{selectedTextReview.explanation}</p>
                <p><strong>修订译文：</strong>{selectedTextReview.corrected_translation}</p>
                {selectedTextReview.error_analysis.length > 0 ? (
                  <ul className="key-point-list">
                    {selectedTextReview.error_analysis.map((item, index) => (
                      <li key={`${item.issue}-${index}`}>{item.issue}：{item.advice}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
          </form>
        ) : null}

        {selectionMode === 'speech' ? (
          <form className="popover-section stack-form" onSubmit={handleSpeechPractice}>
            <p className="empty-hint">
              {recordingSupported
                ? '可直接录音，也可上传音频文件。'
                : '当前浏览器不支持直接录音，可以上传音频文件。'}
              {capabilities?.faster_whisper_available ? ' 本地语音识别可用。' : ' 本地语音识别能力可能受限。'}
            </p>
            <input
              type="file"
              accept="audio/*"
              onChange={(event: ChangeEvent<HTMLInputElement>) => setSpeechFile(event.target.files?.[0] ?? null)}
            />
            <div className="inline-actions">
              <button type="button" className="ghost small-button" onClick={() => void startRecording()} disabled={loading || isRecording}>
                开始录音
              </button>
              <button type="button" className="ghost small-button" onClick={stopRecording} disabled={loading || !isRecording}>
                停止
              </button>
              <button type="submit" disabled={loading || !speechFile}>
                分析
              </button>
            </div>
            {selectedTextSpeech ? (
              <div className="review-result">
                <p className="result-score">准确度：{selectedTextSpeech.accuracy_score} · WER：{selectedTextSpeech.wer}</p>
                <p>{selectedTextSpeech.transcript || '没有返回可用转写文本。'}</p>
                {selectedTextSpeech.feedback.length > 0 ? (
                  <ul className="key-point-list">
                    {selectedTextSpeech.feedback.map((item, index) => (
                      <li key={`${item}-${index}`}>{item}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
          </form>
        ) : null}
      </section>
    );
  }

  return (
    <main className="page-shell" data-theme={darkMode ? 'dark' : 'light'}>
      <section className="reader-scroll-root" data-reader-scroll-root="true">
        <section className={`reader-shell ${leftCollapsed ? 'left-collapsed' : ''} ${rightCollapsed ? 'right-collapsed' : ''}`}>
          {renderLibraryRail()}

          <section className="reader-panel app-region">
            {paperDetail ? (
              <>
                <div className="reader-topbar">
                  <div className="reader-title">
                    <h1>{paperDetail.title || paperDetail.original_filename}</h1>
                    <p>
                      {paperDetail.authors || '未知作者'} · {progressText} · 更新于 {formatTime(paperDetail.updated_at)}
                    </p>
                  </div>
                  <div className="reader-top-actions">
                    <button
                      type="button"
                      className="ghost small-button theme-toggle"
                      aria-pressed={darkMode}
                      onClick={() => setDarkMode((value) => !value)}
                    >
                      {darkMode ? '日间' : '夜间'}
                    </button>
                    <span className="reader-status">{readerStatusLabel(paperDetail.status)}</span>
                  </div>
                </div>

                {paperDetail.error_message ? <p className="error-banner compact-banner">{paperDetail.error_message}</p> : null}

                {renderTermsDrawer()}

                <div className="pdf-stage">
                  {pdfStorageReady ? (
                    <PdfReader fileUrl={pdfFileUrl} paperStatus={paperDetail.status} onSelection={captureSelection} />
                  ) : (
                    <div className="pdf-status-panel">
                      <strong>PDF 文件正在准备</strong>
                      <p>后端正在把原始 PDF 写入本地存储。通常只需要几秒，这不是全文翻译或 DeepSeek 处理变慢。</p>
                      <p className="muted">如果长时间停留在这里，请确认上传是否完成，或重新选择左侧论文刷新状态。</p>
                      <button
                        type="button"
                        className="ghost small-button"
                        disabled={loading}
                        onClick={() => void loadPaperDetail(paperDetail.id)}
                      >
                        刷新状态
                      </button>
                    </div>
                  )}
                  {pdfStorageReady && !selectedText ? (
                    <p className="reader-hint">请直接在 PDF 页面上划词、划句或划段后使用操作。</p>
                  ) : null}
                </div>
              </>
            ) : (
              <div className="empty-state">
                <button
                  type="button"
                  className="ghost small-button theme-toggle"
                  aria-pressed={darkMode}
                  onClick={() => setDarkMode((value) => !value)}
                >
                  {darkMode ? '切换日间模式' : '切换夜间模式'}
                </button>
                <h2>选择一篇论文</h2>
                <p>选择左侧论文后，中心会直接进入 PDF 阅读。</p>
              </div>
            )}
          </section>

          {renderQaRail()}
        </section>
      </section>

      {renderActionPopover()}
      {renderResultPopover()}

      {notice ? <div className="notice-banner">{notice}</div> : null}
      {error ? <div className="error-banner sticky">{error}</div> : null}
    </main>
  );
}
