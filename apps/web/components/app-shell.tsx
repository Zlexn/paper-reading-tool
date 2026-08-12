'use client';

import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent, PointerEvent as ReactPointerEvent, ReactNode } from 'react';

import { api } from '@/lib/api';
import {
  ApplyGlobalGlossaryPreviewResult,
  Capabilities,
  GlobalGlossaryTerm,
  GlossaryTerm,
  AssistantEvidenceItem,
  PaperAssistantIntent,
  PaperAssistantMode,
  PaperAssistantResponse,
  PaperDetail,
  PaperSummary,
  RuntimeSettings,
  SelectedTextExplainResponse,
  SelectedTextReviewResponse,
  SelectedTextSpeechPracticeReport,
  SelectedTextTranslateResponse,
  SpeechModelSize,
} from '@/lib/types';
import { RuntimeSettingsPanel } from '@/components/runtime-settings-panel';

const PdfReader = dynamic(
  () => import('@/components/pdf-reader').then((module) => module.PdfReader),
  {
    ssr: false,
    loading: () => <div className="pdf-loading">正在加载 PDF 阅读器...</div>,
  }
);

type SelectionAction = 'translate' | 'explain' | 'review' | 'speech';
type SelectionMode = 'actions' | SelectionAction | null;
type DragTarget = 'actions' | 'result';
type PopoverAnchor = { x: number; y: number; width: number; height: number };
type FloatingPosition = { left: number; top: number };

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

function severityLabel(severity?: string): string {
  if (severity === 'high') return '高优先级';
  if (severity === 'medium') return '中优先级';
  if (severity === 'low') return '低优先级';
  return '需关注';
}

function assistantIntentLabel(intent: PaperAssistantIntent): string {
  if (intent === 'paper_summary') return '总结';
  if (intent === 'method_explanation') return '方法解释';
  if (intent === 'contributions_limitations') return '贡献与不足';
  if (intent === 'references_lookup') return '参考文献';
  if (intent === 'related_papers') return '相似论文';
  if (intent === 'external_scholarly_search') return '外部检索';
  return '论文问答';
}

function assistantScopeLabel(intent: PaperAssistantIntent): string {
  if (intent === 'references_lookup') return '合法全文发现';
  if (intent === 'related_papers') return '相似论文检索';
  if (intent === 'external_scholarly_search') return '外部学术搜索';
  return '论文内证据问答';
}

function assistantModeLabel(mode?: PaperAssistantMode): string {
  return mode === 'local' ? '基础检索' : '智能回答';
}

function selectionPoint(rect: PopoverAnchor | null): PopoverAnchor | null {
  if (!rect || typeof window === 'undefined') {
    return null;
  }
  const margin = 18;
  return {
    x: Math.min(Math.max(rect.x, margin), window.innerWidth - margin),
    y: Math.min(Math.max(rect.y, margin), window.innerHeight - margin),
    width: rect.width,
    height: rect.height,
  };
}

const THEME_STORAGE_KEY = 'paper-tool-theme';
const VIEWPORT_MARGIN = 8;
const SPEECH_MODEL_COPY: Record<'tiny.en' | 'small' | 'medium' | 'large', string> = {
  'tiny.en': 'tiny.en：最快，适合试用和普通电脑。',
  small: 'small：较平衡，速度和准确率都较好。',
  medium: 'medium：更准确，但 CPU 上较慢。',
  large: 'large：最慢，占空间大，不建议默认使用。',
};
const QA_QUICK_ACTIONS: Array<{ label: string; question: string; intent: PaperAssistantIntent }> = [
  { label: '总结全文', question: '总结这篇论文', intent: 'paper_summary' },
  { label: '解释方法', question: '这篇论文的方法是什么？请解释模型结构和流程。', intent: 'method_explanation' },
  { label: '贡献与不足', question: '这篇论文的贡献和不足是什么？', intent: 'contributions_limitations' },
  { label: '合法全文', question: '找到文中参考文献并提供合法下载链接', intent: 'references_lookup' },
  { label: '相似论文', question: '这个论文相似的论文还有哪些？', intent: 'related_papers' },
  { label: '搜索这个方向', question: '帮我搜一下这个领域最新论文', intent: 'external_scholarly_search' },
];

function dragPoint(event: ReactPointerEvent<HTMLElement>): { x: number; y: number } {
  return { x: event.clientX, y: event.clientY };
}

function clampNumber(value: number, min: number, max: number): number {
  if (max < min) {
    return min;
  }
  return Math.min(Math.max(value, min), max);
}

function isDragBlockedTarget(element: Element | null): boolean {
  return Boolean(element?.closest('input, textarea, button, select, a, [contenteditable="true"]'));
}

function defaultFloatingPosition(
  anchor: PopoverAnchor | null,
  preferredWidth: number,
  preferredHeight: number,
  placement: 'above' | 'below' = 'below'
): FloatingPosition | null {
  if (!anchor || typeof window === 'undefined') {
    return null;
  }
  const width = Math.min(preferredWidth, window.innerWidth - VIEWPORT_MARGIN * 2);
  const height = Math.min(preferredHeight, window.innerHeight - VIEWPORT_MARGIN * 2);
  const left = clampNumber(anchor.x - width / 2, VIEWPORT_MARGIN, window.innerWidth - width - VIEWPORT_MARGIN);
  const aboveTop = anchor.y - height - 10;
  const belowTop = anchor.y + anchor.height + 10;
  const naturalTop = placement === 'above' && aboveTop >= VIEWPORT_MARGIN ? aboveTop : belowTop;
  const top = clampNumber(naturalTop, VIEWPORT_MARGIN, window.innerHeight - height - VIEWPORT_MARGIN);
  return { left, top };
}

function clampFloatingPosition(position: FloatingPosition, size: { width: number; height: number }): FloatingPosition {
  if (typeof window === 'undefined') {
    return position;
  }
  return {
    left: clampNumber(position.left, VIEWPORT_MARGIN, window.innerWidth - size.width - VIEWPORT_MARGIN),
    top: clampNumber(position.top, VIEWPORT_MARGIN, window.innerHeight - size.height - VIEWPORT_MARGIN),
  };
}

function floatingStyle(position: FloatingPosition | null): { left: string; top: string } | undefined {
  return position ? { left: `${position.left}px`, top: `${position.top}px` } : undefined;
}

export function AppShell() {
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [selectedPaperId, setSelectedPaperId] = useState<string>('');
  const [paperDetail, setPaperDetail] = useState<PaperDetail | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [runtimeSettings, setRuntimeSettings] = useState<RuntimeSettings | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [registerPath, setRegisterPath] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [qaQuestion, setQaQuestion] = useState('请用中文概括这篇论文的方法部分。');
  const [qaPreferSelection, setQaPreferSelection] = useState(false);
  const [assistantResult, setAssistantResult] = useState<PaperAssistantResponse | null>(null);
  const [selectedText, setSelectedText] = useState<string>('');
  const [selectionAnchor, setSelectionAnchor] = useState<PopoverAnchor | null>(null);
  const [selectionPopoverPosition, setSelectionPopoverPosition] = useState<FloatingPosition | null>(null);
  const [resultPopoverPosition, setResultPopoverPosition] = useState<FloatingPosition | null>(null);
  const [dragState, setDragState] = useState<{
    target: DragTarget;
    pointerId: number;
    startPointer: { x: number; y: number };
    startPosition: FloatingPosition;
    panelSize: { width: number; height: number };
  } | null>(null);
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
  const selectionPopoverRef = useRef<HTMLDivElement | null>(null);
  const resultPopoverRef = useRef<HTMLElement | null>(null);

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

  const currentSpeechModelCopy = useMemo(() => {
    if (!runtimeSettings) {
      return '';
    }
    return SPEECH_MODEL_COPY[runtimeSettings.speech_model_size] || runtimeSettings.speech_model_size;
  }, [runtimeSettings]);

  const popoverStyle = floatingStyle(selectionPopoverPosition);
  const resultPopoverStyle = floatingStyle(resultPopoverPosition);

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
    setAssistantResult(null);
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

  async function loadRuntimeSettings() {
    const nextSettings = await api.settings();
    setRuntimeSettings(nextSettings);
  }

  async function refreshCapabilities() {
    const [caps, glossary] = await Promise.all([api.capabilities(), api.globalGlossary()]);
    setCapabilities(caps);
    applyGlobalGlossaryState(glossary);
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
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    setSelectedText('');
    setSelectionAnchor(null);
    setSelectionPopoverPosition(null);
    setResultPopoverPosition(null);
    setDragState(null);
    setSelectionMode(null);
    resetSelectionResults();
  }

  const captureSelection = useCallback((text: string, rect: PopoverAnchor | null) => {
    if (!text.trim()) {
      closeSelectionUi();
      return;
    }
    const nextAnchor = selectionPoint(rect);
    setSelectedText(text.trim());
    setSelectionAnchor(nextAnchor);
    setSelectionPopoverPosition(defaultFloatingPosition(nextAnchor, 430, 52, 'above'));
    const preferredResultHeight = typeof window === 'undefined' ? 680 : Math.min(680, window.innerHeight * 0.78);
    setResultPopoverPosition(defaultFloatingPosition(nextAnchor, 560, preferredResultHeight, 'below'));
    setDragState(null);
    setSelectionMode('actions');
    resetSelectionResults();
  }, []);

  const handleReaderScroll = useCallback(() => {
    if (selectionMode === 'actions') {
      setSelectionMode(null);
    }
    if (dragState) {
      setDragState(null);
    }
  }, [dragState, selectionMode]);

  useEffect(() => {
    function handleResize() {
      const actionsRect = selectionPopoverRef.current?.getBoundingClientRect();
      const resultRect = resultPopoverRef.current?.getBoundingClientRect();
      if (actionsRect) {
        setSelectionPopoverPosition((position) =>
          position ? clampFloatingPosition(position, { width: actionsRect.width, height: actionsRect.height }) : position
        );
      }
      if (resultRect) {
        setResultPopoverPosition((position) =>
          position ? clampFloatingPosition(position, { width: resultRect.width, height: resultRect.height }) : position
        );
      }
    }
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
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
        await loadRuntimeSettings();
        await refreshCapabilities();
        await loadPapers();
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
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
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

  function stopPanelEvent(event: ReactPointerEvent<HTMLElement>) {
    event.stopPropagation();
  }

  function startPopoverDrag(target: DragTarget, event: ReactPointerEvent<HTMLElement>) {
    if (event.button !== 0) {
      return;
    }
    const targetElement = event.target instanceof Element ? event.target : null;
    if (isDragBlockedTarget(targetElement)) {
      return;
    }
    const panel = target === 'actions' ? selectionPopoverRef.current : resultPopoverRef.current;
    const rect = panel?.getBoundingClientRect();
    if (!rect) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    panel?.setPointerCapture?.(event.pointerId);
    setDragState({
      target,
      pointerId: event.pointerId,
      startPointer: dragPoint(event),
      startPosition: { left: rect.left, top: rect.top },
      panelSize: { width: rect.width, height: rect.height },
    });
  }

  function applyPopoverDrag(pointerId: number, point: { x: number; y: number }): boolean {
    if (!dragState || dragState.pointerId !== pointerId) {
      return false;
    }
    const nextPosition = {
      left: dragState.startPosition.left + point.x - dragState.startPointer.x,
      top: dragState.startPosition.top + point.y - dragState.startPointer.y,
    };
    if (dragState.target === 'actions') {
      setSelectionPopoverPosition(clampFloatingPosition(nextPosition, dragState.panelSize));
      return true;
    }
    setResultPopoverPosition(clampFloatingPosition(nextPosition, dragState.panelSize));
    return true;
  }

  function movePopoverDrag(event: ReactPointerEvent<HTMLElement>) {
    if (!applyPopoverDrag(event.pointerId, dragPoint(event))) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  }

  function stopPopoverDrag(event: ReactPointerEvent<HTMLElement>) {
    if (!dragState || dragState.pointerId !== event.pointerId) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    setDragState(null);
  }

  useEffect(() => {
    if (!dragState) {
      return;
    }
    function handlePointerMove(event: PointerEvent) {
      if (event.pointerId !== dragState?.pointerId) {
        return;
      }
      event.preventDefault();
      applyPopoverDrag(event.pointerId, { x: event.clientX, y: event.clientY });
    }
    function handlePointerStop(event: PointerEvent) {
      if (event.pointerId === dragState?.pointerId) {
        setDragState(null);
      }
    }
    window.addEventListener('pointermove', handlePointerMove, { passive: false });
    window.addEventListener('pointerup', handlePointerStop);
    window.addEventListener('pointercancel', handlePointerStop);
    return () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerStop);
      window.removeEventListener('pointercancel', handlePointerStop);
    };
  }, [dragState]);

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

  async function submitAssistantQuestion(
    questionText: string,
    intent: PaperAssistantIntent | 'auto' = 'auto',
    mode: PaperAssistantMode = 'smart'
  ) {
    if (!paperDetail) {
      return;
    }
    const trimmedQuestion = questionText.trim();
    if (!trimmedQuestion) {
      return;
    }
    await runTask(async () => {
      const result = await api.assistant(paperDetail.id, {
        question: trimmedQuestion,
        selected_text: qaPreferSelection && selectedText ? selectedText : '',
        intent,
        mode,
        limit: 8,
      });
      setAssistantResult(result);
      const detail = result.llm_step
        ? `耗时 ${formatDuration(result.llm_step.duration_seconds)}${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}`
        : result.duration_seconds
          ? `耗时 ${formatDuration(result.duration_seconds)}`
          : '本地检索回答';
      setNotice(`${assistantModeLabel(result.mode)}已处理：${assistantIntentLabel(result.intent)}；${detail}。`);
    });
  }

  async function handleAskQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await submitAssistantQuestion(qaQuestion, 'auto', 'smart');
  }

  async function handleQuickAssistant(question: string, intent: PaperAssistantIntent) {
    setQaQuestion(question);
    await submitAssistantQuestion(question, intent, 'smart');
  }

  async function handleLocalAssistant() {
    await submitAssistantQuestion(qaQuestion, 'auto', 'local');
  }

  async function handleTranslateSelectedText() {
    if (!selectedText || !paperDetail) {
      return;
    }
    setSelectionMode('translate');
    setSelectedTextTranslate(null);
    setSelectionError('');
    setNotice('正在翻译所选文本...');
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
    setSelectedTextExplain(null);
    setSelectionError('');
    setNotice('正在解释所选文本...');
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
      setSelectionError('请先完成实时录音。');
      return;
    }
    setSelectionMode('speech');
    await runSelectionTask(async () => {
      const formData = new FormData();
      formData.append('audio', speechFile);
      formData.append('source', 'recording');
      const result = await api.selectedTextSpeechPractice(selectedText, formData);
      setSelectedTextSpeech(result);
      setSpeechFile(null);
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

  async function saveRuntimeSettings(payload: Parameters<typeof api.updateSettings>[0]) {
    await runTask(async () => {
      const nextSettings = await api.updateSettings(payload);
      setRuntimeSettings(nextSettings);
      await refreshCapabilities();
      setNotice('本地设置已保存。');
    });
  }

  async function installSpeechModel(modelSize: SpeechModelSize) {
    await runTask(async () => {
      const result = await api.installSpeechModel(modelSize);
      setCapabilities(result.capabilities);
      await loadRuntimeSettings();
      setNotice(result.message);
    });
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
      setSelectionError('当前浏览器不支持实时录音，暂时无法进行朗读训练。');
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

  function speakSelectedText() {
    if (!selectedText || typeof window === 'undefined' || !('speechSynthesis' in window)) {
      setSelectionError('当前浏览器不支持本地朗读。');
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(selectedText);
    utterance.lang = 'en-US';
    utterance.rate = 0.88;
    utterance.pitch = 1;
    window.speechSynthesis.speak(utterance);
    setSelectionError('');
    setNotice('正在朗读所选英文。');
  }

  function renderAssistantSection(title: string, detail: string, children: ReactNode, isEmpty = false) {
    return (
      <section className={`assistant-section ${isEmpty ? 'is-empty' : ''}`}>
        <header className="assistant-section-header">
          <h3>{title}</h3>
          <span>{detail}</span>
        </header>
        {children}
      </section>
    );
  }

  function renderAssistantEvidenceCards(items: AssistantEvidenceItem[]) {
    return (
      <div className="citation-list">
        {items.map((item, index) => (
          <article key={`${item.id || item.title || item.url || item.quote || index}`} className="citation-card">
            <strong>
              {[item.section_title || item.title || item.id || item.source || '证据', item.page_number ? `p.${item.page_number}` : '']
                .filter(Boolean)
                .join(' · ')}
            </strong>
            {item.quote ? <p>{item.quote}</p> : null}
            {!item.quote && item.original_text ? <p>{item.original_text}</p> : null}
            {item.translated_text ? <p className="muted">{item.translated_text}</p> : null}
            {item.reason ? <p className="muted">{item.reason}</p> : null}
            {item.url ? (
              <a href={item.url} target="_blank" rel="noreferrer" className="text-link" title={item.url}>
                打开来源
              </a>
            ) : null}
          </article>
        ))}
      </div>
    );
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
                <h2>论文助手</h2>
                <p>智能回答优先，证据和检索分开显示</p>
              </div>
            </div>

            <form className="stack-form qa-form" onSubmit={handleAskQuestion}>
              <p className="assistant-cost-note">智能回答会调用 DeepSeek API，回答质量优先，可能产生费用。</p>
              <div className="quick-action-row">
                {QA_QUICK_ACTIONS.map((action) => (
                  <button
                    key={action.intent}
                    type="button"
                    className="ghost small-button"
                    disabled={loading || !paperDetail}
                    onClick={() => void handleQuickAssistant(action.question, action.intent)}
                  >
                    {action.label}
                  </button>
                ))}
              </div>
              <textarea
                rows={4}
                value={qaQuestion}
                onChange={(event) => setQaQuestion(event.target.value)}
                placeholder="请围绕当前论文提问，例如：总结这篇论文、贡献和不足是什么、参考文献有哪些？"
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
              <div className="inline-actions">
                <button type="submit" disabled={loading || !paperDetail || !qaQuestion.trim()}>
                  {loading ? '生成中...' : '智能回答'}
                </button>
                <button
                  type="button"
                  className="ghost small-button"
                  disabled={loading || !paperDetail || !qaQuestion.trim()}
                  onClick={() => void handleLocalAssistant()}
                >
                  基础检索
                </button>
              </div>
            </form>

            {assistantResult ? (
              <div className="qa-answer">
                <div className="assistant-chip-row">
                  <p className="assistant-mode-chip">{assistantModeLabel(assistantResult.mode)}</p>
                  <p className="assistant-mode-chip">{assistantScopeLabel(assistantResult.intent)}</p>
                  <p className="assistant-mode-chip">{assistantResult.used_llm ? 'DeepSeek' : '未调用 DeepSeek'}</p>
                </div>
                <p className="result-score">
                  {assistantIntentLabel(assistantResult.intent)} · 置信度：{assistantResult.confidence}
                  {assistantResult.llm_step ? ` · ${formatDuration(assistantResult.llm_step.duration_seconds)}` : ''}
                  {assistantResult.duration_seconds ? ` · ${formatDuration(assistantResult.duration_seconds)}` : ''}
                  {assistantResult.cached ? ' · 缓存' : ''}
                </p>
                <div className="assistant-answer-text">{assistantResult.answer}</div>
                {assistantResult.message ? <p className="empty-hint">{assistantResult.message}</p> : null}
                {assistantResult.fallback_available && assistantResult.mode === 'smart' && !assistantResult.used_llm ? (
                  <div className="inline-actions">
                    <button
                      type="button"
                      className="ghost small-button"
                      disabled={loading || !paperDetail}
                      onClick={() => void handleLocalAssistant()}
                    >
                      使用基础检索回答
                    </button>
                  </div>
                ) : null}

                {assistantResult.paper_evidence.length > 0 ? (
                  renderAssistantSection(
                    '论文内证据',
                    `${assistantResult.paper_evidence.length} 条`,
                    renderAssistantEvidenceCards(assistantResult.paper_evidence)
                  )
                ) : null}

                {assistantResult.external_evidence.length > 0 ? (
                  renderAssistantSection(
                    '外部检索结果',
                    `${assistantResult.external_evidence.length} 条`,
                    renderAssistantEvidenceCards(assistantResult.external_evidence)
                  )
                ) : null}

                {assistantResult.legal_links.length > 0 ? (
                  renderAssistantSection(
                    '合法链接',
                    `${assistantResult.legal_links.length} 条`,
                    <div className="citation-list">
                      {assistantResult.legal_links.map((link) => (
                        <article key={link.url} className="citation-card related-paper-card">
                          <strong>{link.item_title || link.label}</strong>
                          <a href={link.url} target="_blank" rel="noreferrer" className="text-link" title={link.url}>
                            {link.label || (link.is_legal_pdf ? '合法 PDF' : '合法访问入口')}
                          </a>
                          <p className="muted">
                            {link.is_legal_pdf ? '合法 PDF' : '合法访问入口，不一定是 PDF 下载'} · 来源 {link.source || 'metadata'}
                          </p>
                          {link.note ? <p className="empty-hint">{link.note}</p> : null}
                        </article>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.limitations ? (
                  renderAssistantSection('不确定之处', '模型限制', <p className="empty-hint">{assistantResult.limitations}</p>)
                ) : null}

                {assistantResult.suggested_next_questions.length > 0 ? (
                  renderAssistantSection(
                    '建议继续追问',
                    `${assistantResult.suggested_next_questions.length} 个`,
                    <div className="quick-action-row">
                      {assistantResult.suggested_next_questions.map((nextQuestion) => (
                        <button
                          key={nextQuestion}
                          type="button"
                          className="ghost small-button"
                          disabled={loading || !paperDetail}
                          onClick={() => void submitAssistantQuestion(nextQuestion, 'auto', 'smart')}
                        >
                          {nextQuestion}
                        </button>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.references.length > 0 ? (
                  renderAssistantSection(
                    '合法全文发现',
                    `${assistantResult.references.length} 条参考文献`,
                    <div className="citation-list">
                      {assistantResult.references.map((reference, index) => (
                        <article key={`${reference.doi || reference.arxiv_id || reference.raw}-${index}`} className="citation-card related-paper-card">
                          <strong>{reference.title || reference.raw}</strong>
                          <p className="muted">
                            {[reference.year, reference.venue, reference.authors.slice(0, 3).join(', ')].filter(Boolean).join(' · ') || '来源信息暂缺'}
                          </p>
                          {reference.title ? <p>{reference.raw}</p> : null}
                          <div className="inline-actions link-row">
                            {reference.links.map((link, linkIndex) => (
                              <a
                                key={`${link.url}-${linkIndex}`}
                                href={link.url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-link"
                                title={link.url}
                              >
                                {link.label}
                              </a>
                            ))}
                            {reference.links.length === 0 && reference.open_access_url ? (
                              <a href={reference.open_access_url} target="_blank" rel="noreferrer" className="text-link" title={reference.open_access_url}>
                                打开合法 PDF
                              </a>
                            ) : null}
                            {reference.links.length === 0 && reference.url ? (
                              <a href={reference.url} target="_blank" rel="noreferrer" className="text-link" title={reference.url}>
                                打开论文记录
                              </a>
                            ) : null}
                            {reference.doi ? <span className="inline-meta wrap-anywhere">DOI {reference.doi}</span> : null}
                            {reference.arxiv_id ? <span className="inline-meta wrap-anywhere">arXiv {reference.arxiv_id}</span> : null}
                            <span className="inline-meta">来源 {reference.source}</span>
                          </div>
                          {!reference.open_access_url && reference.message ? <p className="empty-hint">{reference.message}</p> : null}
                        </article>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.related_papers.length > 0 ? (
                  renderAssistantSection(
                    '相似论文',
                    `${assistantResult.related_papers.length} 条外部元数据`,
                    <div className="citation-list">
                      {assistantResult.related_papers.map((paper) => (
                        <article key={paper.id || paper.url || paper.title} className="citation-card related-paper-card">
                          <strong>{paper.title}</strong>
                          <p className="muted">
                            {[paper.year, paper.venue, paper.authors.slice(0, 3).join(', ')].filter(Boolean).join(' · ') || '来源信息暂缺'}
                          </p>
                          <p>{paper.reason}</p>
                          {paper.abstract ? <p>{paper.abstract.length > 220 ? `${paper.abstract.slice(0, 220)}...` : paper.abstract}</p> : null}
                          <div className="inline-actions link-row">
                            {paper.url ? (
                              <a href={paper.url} target="_blank" rel="noreferrer" className="text-link" title={paper.url}>
                                打开论文记录
                              </a>
                            ) : null}
                            {paper.open_access_pdf ? (
                              <a href={paper.open_access_pdf} target="_blank" rel="noreferrer" className="text-link" title={paper.open_access_pdf}>
                                打开公开 PDF
                              </a>
                            ) : null}
                            {paper.doi ? <span className="inline-meta wrap-anywhere">DOI {paper.doi}</span> : null}
                            {typeof paper.citation_count === 'number' ? <span className="inline-meta">引用 {paper.citation_count}</span> : null}
                            <span className="inline-meta">来源 {paper.source}</span>
                          </div>
                        </article>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.external_results.length > 0 ? (
                  renderAssistantSection(
                    '外部学术搜索',
                    `${assistantResult.external_results.length} 条公开记录`,
                    <div className="citation-list">
                      {assistantResult.external_results.map((paper) => (
                        <article key={paper.id || paper.url || paper.title} className="citation-card related-paper-card">
                          <strong>{paper.title}</strong>
                          <p className="muted">
                            {[paper.year, paper.venue, paper.authors.slice(0, 3).join(', ')].filter(Boolean).join(' · ') || '来源信息暂缺'}
                          </p>
                          <p>{paper.reason}</p>
                          {paper.abstract ? <p>{paper.abstract.length > 220 ? `${paper.abstract.slice(0, 220)}...` : paper.abstract}</p> : null}
                          <div className="inline-actions link-row">
                            {paper.url ? (
                              <a href={paper.url} target="_blank" rel="noreferrer" className="text-link" title={paper.url}>
                                打开论文记录
                              </a>
                            ) : null}
                            {paper.open_access_pdf ? (
                              <a href={paper.open_access_pdf} target="_blank" rel="noreferrer" className="text-link" title={paper.open_access_pdf}>
                                打开公开 PDF
                              </a>
                            ) : null}
                            {paper.doi ? <span className="inline-meta wrap-anywhere">DOI {paper.doi}</span> : null}
                            {typeof paper.citation_count === 'number' ? <span className="inline-meta">引用 {paper.citation_count}</span> : null}
                            <span className="inline-meta">来源 {paper.source}</span>
                          </div>
                        </article>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.evidence.length > 0 && assistantResult.mode === 'local' ? (
                  renderAssistantSection(
                    '基础检索段落',
                    `${assistantResult.evidence.length} 段`,
                    <div className="citation-list">
                      {assistantResult.evidence.map((context) => (
                        <article key={context.id} className="citation-card">
                          <strong>{context.section_title} · p.{context.page_number || '-'}</strong>
                          <p>{context.original_text}</p>
                          {context.translated_text ? <p className="muted">{context.translated_text}</p> : null}
                        </article>
                      ))}
                    </div>
                  )
                ) : null}

                {assistantResult.context_pack ? (
                  renderAssistantSection(
                    '元数据',
                    assistantResult.source || 'assistant',
                    <p className="empty-hint">
                      论文证据 {assistantResult.context_pack.paper_context_count ?? assistantResult.evidence.length} 段
                      {' · '}参考文献 {assistantResult.context_pack.reference_count ?? assistantResult.references.length} 条
                      {' · '}外部结果 {(assistantResult.context_pack.related_paper_count ?? assistantResult.related_papers.length) + (assistantResult.context_pack.external_result_count ?? assistantResult.external_results.length)} 条
                      {assistantResult.context_pack.locked_glossary_count ? ` · 锁定术语 ${assistantResult.context_pack.locked_glossary_count} 个` : ''}
                      {assistantResult.context_pack.context_budget?.dropped_context_count ? ` · 省略上下文 ${assistantResult.context_pack.context_budget.dropped_context_count} 段` : ''}
                    </p>
                  )
                ) : null}

                {assistantResult.references.length === 0 &&
                assistantResult.related_papers.length === 0 &&
                assistantResult.external_results.length === 0 &&
                assistantResult.evidence.length === 0 ? (
                  renderAssistantSection('无可展示结果', '未命中', <p className="empty-hint">没有可展示的证据条目；系统没有补造外部论文或链接。</p>, true)
                ) : null}
              </div>
            ) : (
              <p className="empty-hint">右侧现在是论文助手；参考文献、下载链接和相似论文只显示可核查来源。</p>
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
      <div
        className="selection-popover"
        ref={selectionPopoverRef}
        data-ignore-pdf-selection="true"
        style={popoverStyle}
        onMouseDown={(event) => event.stopPropagation()}
        onMouseUp={(event) => event.stopPropagation()}
        onPointerDown={stopPanelEvent}
        onPointerMove={movePopoverDrag}
        onPointerUp={stopPopoverDrag}
        onPointerCancel={stopPopoverDrag}
      >
        <span
          className="popover-grip"
          aria-hidden="true"
          data-drag-handle="true"
          onPointerDown={(event) => startPopoverDrag('actions', event)}
        >
          ::
        </span>
        {(['translate', 'explain', 'review', 'speech'] as SelectionAction[]).map((action) => (
          <button
            key={action}
            type="button"
            className="ghost small-button"
            data-ignore-pdf-selection="true"
            onPointerDown={(event) => event.stopPropagation()}
            onClick={(event) => {
              event.stopPropagation();
              if (action === 'translate') void handleTranslateSelectedText();
              if (action === 'explain') void handleExplainSelectedText();
              if (action === 'review') setSelectionMode('review');
              if (action === 'speech') {
                setSpeechFile(null);
                setSelectedTextSpeech(null);
                setSelectionError('');
                setSelectionMode('speech');
              }
            }}
            disabled={loading}
          >
            {actionLabel(action)}
          </button>
        ))}
        <button
          type="button"
          className="icon-button"
          aria-label="关闭所选文本操作"
          data-ignore-pdf-selection="true"
          onPointerDown={(event) => event.stopPropagation()}
          onClick={closeSelectionUi}
        >
          ×
        </button>
      </div>
    );
  }

  function renderResultPopover() {
    if (!selectedText || !selectionMode || selectionMode === 'actions' || !resultPopoverStyle) {
      return null;
    }
    return (
      <section
        className="selection-result-popover"
        ref={resultPopoverRef}
        data-ignore-pdf-selection="true"
        style={resultPopoverStyle}
        onMouseDown={(event) => event.stopPropagation()}
        onMouseUp={(event) => event.stopPropagation()}
        onPointerDown={stopPanelEvent}
        onPointerMove={movePopoverDrag}
        onPointerUp={stopPopoverDrag}
        onPointerCancel={stopPopoverDrag}
      >
        <header className="popover-header drag-handle" data-drag-handle="true" onPointerDown={(event) => startPopoverDrag('result', event)}>
          <div>
            <h2>{actionLabel(selectionMode)}</h2>
            <p>{selectedText.length} 字符</p>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭结果浮层"
            data-ignore-pdf-selection="true"
            onPointerDown={(event) => event.stopPropagation()}
            onClick={closeSelectionUi}
          >
            ×
          </button>
        </header>
        <p className="selected-source" data-ignore-pdf-selection="true">{selectedText}</p>

        {selectionMode === 'translate' ? (
          <div className="popover-section">
            {selectedTextTranslate ? (
              <>
                <div className="result-title-row">
                  <p className="result-score">
                    中文翻译 · {formatDuration(selectedTextTranslate.llm_step.duration_seconds)}
                    {selectedTextTranslate.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}
                  </p>
                  <button
                    type="button"
                    className="ghost small-button"
                    data-ignore-pdf-selection="true"
                    onPointerDown={(event) => event.stopPropagation()}
                    onClick={speakSelectedText}
                  >
                    朗读英文
                  </button>
                </div>
                <p>{selectedTextTranslate.translation}</p>
              </>
            ) : (
              <p className="empty-hint">{loading ? '正在翻译...' : '翻译尚未返回。'}</p>
            )}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
            <button
              type="button"
              className="ghost small-button"
              data-ignore-pdf-selection="true"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={() => void handleTranslateSelectedText()}
              disabled={loading}
            >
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
            <button
              type="button"
              className="ghost small-button"
              data-ignore-pdf-selection="true"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={() => void handleExplainSelectedText()}
              disabled={loading}
            >
              重试
            </button>
          </div>
        ) : null}

        {selectionMode === 'review' ? (
          <form className="popover-section stack-form" data-ignore-pdf-selection="true" onSubmit={handleReviewSelectedText}>
            <label className="field-label">你的中文翻译</label>
            <textarea
              rows={4}
              value={selectionReviewDraft}
              onChange={(event) => setSelectionReviewDraft(event.target.value)}
              placeholder="输入你对所选英文的中文翻译。"
              data-ignore-pdf-selection="true"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => event.stopPropagation()}
            />
            <button
              type="submit"
              data-ignore-pdf-selection="true"
              onPointerDown={(event) => event.stopPropagation()}
              disabled={loading || !selectionReviewDraft.trim()}
            >
              提交点评
            </button>
            {selectedTextReview ? (
              <div className="review-result">
                <p className="result-score">
                  {selectedTextReview.score} 分 · 准确度 {selectedTextReview.dimension_scores.accuracy} · 流畅度 {selectedTextReview.dimension_scores.fluency} · 术语 {selectedTextReview.dimension_scores.terminology}
                </p>
                {selectedTextReview.explanation ? <p><strong>总体点评：</strong>{selectedTextReview.explanation}</p> : null}
                {selectedTextReview.strengths.length > 0 ? (
                  <div>
                    <strong>优点：</strong>
                    <ul className="key-point-list">
                      {selectedTextReview.strengths.map((item, index) => (
                        <li key={`${item}-${index}`}>{item}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {selectedTextReview.priority_improvements.length > 0 ? (
                  <div>
                    <strong>优先改进：</strong>
                    <ul className="key-point-list">
                      {selectedTextReview.priority_improvements.map((item, index) => (
                        <li key={`${item}-${index}`}>{item}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {selectedTextReview.corrected_translation ? <p><strong>修订译文：</strong>{selectedTextReview.corrected_translation}</p> : null}
                {selectedTextReview.error_analysis.length > 0 ? (
                  <div>
                    <strong>主要问题：</strong>
                    <ul className="key-point-list">
                      {selectedTextReview.error_analysis.map((item, index) => (
                        <li key={`${item.issue}-${index}`}>
                          {severityLabel(item.severity)}：{item.issue}
                          {item.source_fragment ? `；原文片段：${item.source_fragment}` : ''}
                          {item.user_fragment ? `；你的译文：${item.user_fragment}` : ''}
                          {item.advice ? `；建议：${item.advice}` : ''}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            ) : null}
            {selectionError ? <p className="error-text">{selectionError}</p> : null}
          </form>
        ) : null}

        {selectionMode === 'speech' ? (
          <form className="popover-section stack-form" data-ignore-pdf-selection="true" onSubmit={handleSpeechPractice}>
            <p className="empty-hint">
              {recordingSupported
                ? '请直接录音朗读当前选中文本，停止后提交分析。'
                : '当前浏览器不支持实时录音，因此暂时无法进行朗读训练。'}
              {capabilities?.faster_whisper_available && capabilities?.ffmpeg_available
                ? ' 本地语音评分可用。'
                : ` 当前本地语音评分模块不可用或未安装；可先进行朗读练习。请运行 ${capabilities?.setup_command || './scripts/setup_speech_local.sh --install'}。`}
              {capabilities?.faster_whisper_available && capabilities.ffmpeg_available === false
                ? ' 还需要安装或启用 ffmpeg。'
                : ''}
            </p>
            <div className="inline-actions">
              <button
                type="button"
                className="ghost small-button"
                data-ignore-pdf-selection="true"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => void startRecording()}
                disabled={loading || isRecording}
              >
                开始录音
              </button>
              <button
                type="button"
                className="ghost small-button"
                data-ignore-pdf-selection="true"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={stopRecording}
                disabled={loading || !isRecording}
              >
                停止
              </button>
              <button
                type="submit"
                data-ignore-pdf-selection="true"
                onPointerDown={(event) => event.stopPropagation()}
                disabled={loading || !speechFile}
              >
                分析
              </button>
            </div>
            {speechFile ? <p className="inline-meta">录音已就绪，可以提交分析。</p> : null}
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

                <RuntimeSettingsPanel
                  settings={runtimeSettings}
                  capabilities={capabilities}
                  open={settingsOpen}
                  loading={loading}
                  onOpenChange={setSettingsOpen}
                  onSave={saveRuntimeSettings}
                  onInstallSpeechModel={installSpeechModel}
                />

                {paperDetail.error_message ? <p className="error-banner compact-banner">{paperDetail.error_message}</p> : null}

                {renderTermsDrawer()}

                <div className="pdf-stage">
                  {pdfStorageReady ? (
                    <PdfReader
                      fileUrl={pdfFileUrl}
                      paperStatus={paperDetail.status}
                      onSelection={captureSelection}
                      onReaderScroll={handleReaderScroll}
                    />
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
                <p>选择左侧论文后，中心会直接进入 PDF 阅读；设置会在顶部单独打开。</p>
                {runtimeSettings ? (
                  <div className="empty-state-meta">
                    <p>当前语音模型：{runtimeSettings.speech_model_size}</p>
                    <p>{currentSpeechModelCopy}</p>
                    <button type="button" className="ghost small-button" onClick={() => setSettingsOpen(true)}>
                      打开设置
                    </button>
                  </div>
                ) : null}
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
