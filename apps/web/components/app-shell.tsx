'use client';

import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from 'react';

import { api } from '@/lib/api';
import {
  ApplyGlobalGlossaryPreviewResult,
  Capabilities,
  GlobalGlossaryTerm,
  GlossaryTerm,
  PaperDetail,
  PaperSummary,
  QaResponse,
  SpeechPracticeReport,
  TranslationReview,
} from '@/lib/types';

function formatTime(value: string): string {
  if (!value) {
    return '-';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

function paperStatusLabel(status: string): string {
  if (status === 'ready') return '整篇翻译完成';
  if (status === 'processing') return '翻译中';
  return '部分待翻译';
}

function paragraphStatusLabel(label: string): string {
  if (label === 'translated') return '本段已翻译';
  if (label === 'translating') return '本段翻译中';
  if (label === 'error') return '本段翻译失败';
  return '本段未翻译';
}

export function AppShell() {
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [selectedPaperId, setSelectedPaperId] = useState<string>('');
  const [paperDetail, setPaperDetail] = useState<PaperDetail | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [selectedParagraphIndex, setSelectedParagraphIndex] = useState(0);
  const [registerPath, setRegisterPath] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [qaQuestion, setQaQuestion] = useState('请用中文概括这篇论文的方法部分。');
  const [qaResult, setQaResult] = useState<QaResponse | null>(null);
  const [manualTranslation, setManualTranslation] = useState('');
  const [translationReview, setTranslationReview] = useState<TranslationReview | null>(null);
  const [speechReport, setSpeechReport] = useState<SpeechPracticeReport | null>(null);
  const [speechFile, setSpeechFile] = useState<File | null>(null);
  const [isRecording, setIsRecording] = useState(false);
  const [editingGlossary, setEditingGlossary] = useState<Record<string, { translation: string; explanation: string; is_locked: boolean }>>({});
  const [globalGlossary, setGlobalGlossary] = useState<GlobalGlossaryTerm[]>([]);
  const [editingGlobalGlossary, setEditingGlobalGlossary] = useState<Record<string, { translation: string; explanation: string }>>({});
  const [applyPreview, setApplyPreview] = useState<ApplyGlobalGlossaryPreviewResult | null>(null);
  const [notice, setNotice] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);

  const selectedParagraph = paperDetail?.paragraphs[selectedParagraphIndex] ?? null;
  const recordingSupported =
    typeof window !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    typeof navigator.mediaDevices !== 'undefined' &&
    typeof navigator.mediaDevices.getUserMedia === 'function' &&
    typeof MediaRecorder !== 'undefined';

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
    if (!keepSelection) {
      return;
    }
    if (!selectedPaperId && list[0]) {
      setSelectedPaperId(list[0].id);
    }
  }

  async function loadPaperDetail(paperId: string) {
    const detail = await api.paperDetail(paperId);
    setPaperDetail(detail);
    setQaResult(null);
    setTranslationReview(null);
    setSpeechReport(null);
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
    setSelectedParagraphIndex((current) => {
      if (detail.paragraphs.length === 0) {
        return 0;
      }
      return Math.min(current, detail.paragraphs.length - 1);
    });
  }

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
    setApplyPreview(null);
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
    setManualTranslation('');
    setTranslationReview(null);
    setSpeechReport(null);
    setSpeechFile(null);
  }, [selectedParagraph?.id]);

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

  const progressText = useMemo(() => {
    if (!paperDetail) {
      return '未选择论文';
    }
    const overview = paperDetail.translation_overview;
    return `整篇状态：${paperStatusLabel(overview.paper_status)} (${overview.paragraph_translated}/${overview.paragraph_total} 段已翻译)`;
  }, [paperDetail]);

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
      setNotice(`已登记 ${registerPath.trim()}，开始解析。`);
      setRegisterPath('');
      const refreshed = await api.papers();
      setPapers(refreshed);
      setSelectedPaperId(result.paper_id);
    });
  }

  async function handleTranslatePaper(force: boolean) {
    if (!paperDetail) {
      return;
    }
    await runTask(async () => {
      const result = await api.translatePaper(paperDetail.id, force);
      setNotice(`已处理 ${result.translated} 段翻译，术语表现有 ${result.glossary_terms} 项。`);
      await loadPaperDetail(paperDetail.id);
      await loadPapers();
    });
  }

  async function handleTranslateParagraph() {
    if (!selectedParagraph) {
      return;
    }
    await runTask(async () => {
      const result = await api.translateParagraph(selectedParagraph.id);
      setNotice(
        `本段翻译完成；整篇状态：${paperStatusLabel(result.paper_translation_status)}；耗时 ${result.llm_step.duration_seconds.toFixed(1)}s${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}。`
      );
      await loadPaperDetail(selectedParagraph.paper_id);
      await loadPapers();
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
        ? `；耗时 ${result.llm_step.duration_seconds.toFixed(1)}s${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}`
        : '';
      setNotice(`术语表已刷新，当前共 ${result.glossary_terms} 项${detail}。`);
    });
  }

  async function handleAskQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!paperDetail || !qaQuestion.trim()) {
      return;
    }
    await runTask(async () => {
      const result = await api.qa(paperDetail.id, qaQuestion.trim());
      setQaResult(result);
      const detail = result.llm_step
        ? `耗时 ${result.llm_step.duration_seconds.toFixed(1)}s${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}`
        : '本地检索回答';
      setNotice(`已基于论文段落生成回答；${detail}。`);
    });
  }

  async function handleReviewTranslation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedParagraph || !manualTranslation.trim()) {
      return;
    }
    await runTask(async () => {
      const result = await api.reviewTranslation(selectedParagraph.id, manualTranslation.trim());
      setTranslationReview(result);
      setNotice(`译文点评已完成；耗时 ${result.llm_step.duration_seconds.toFixed(1)}s${result.llm_step.cache_hit_expected ? ' · 预计命中缓存' : ''}。`);
    });
  }

  async function handleSpeechPractice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedParagraph || !speechFile) {
      setError('请先选择音频文件');
      return;
    }
    await runTask(async () => {
      const formData = new FormData();
      formData.append('audio', speechFile);
      formData.append('source', 'upload');
      const result = await api.speechPractice(selectedParagraph.id, formData);
      setSpeechReport(result);
      setNotice('朗读练习报告已生成。');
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
      setError('当前浏览器不支持直接录音。');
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
        const file = new File([blob], `paragraph-practice.${extension}`, {
          type: blob.type,
        });
        setSpeechFile(file);
        setIsRecording(false);
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        recorderRef.current = null;
        setNotice('录音已完成，现在可以提交分析。');
      };
      recorder.start();
      setIsRecording(true);
      setSpeechReport(null);
      setError('');
      setNotice('正在录音，请朗读当前段落，结束后点击停止。');
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法启动录音');
    }
  }

  function stopRecording() {
    if (!recorderRef.current || recorderRef.current.state === 'inactive') {
      return;
    }
    recorderRef.current.stop();
  }

  return (
    <main className="page-shell">
      <section className="hero-card">
        <div>
          <p className="eyebrow">Round 1 MVP</p>
          <h1>Paper Reading Tool</h1>
          <p className="hero-copy">
            私有、本地优先的论文阅读工作台，支持段落阅读、术语锁定、中文问答、人工翻译点评和朗读练习。
          </p>
        </div>
        <div className="hero-status-grid">
          <div className="status-chip">
            <span>DeepSeek</span>
            <strong>{capabilities?.deepseek_configured ? '已配置' : '未配置'}</strong>
          </div>
          <div className="status-chip">
            <span>faster-whisper</span>
            <strong>{capabilities?.faster_whisper_available ? '可用' : '未安装'}</strong>
          </div>
          <div className="status-chip">
            <span>Azure adapter</span>
            <strong>{capabilities?.azure_pronunciation_enabled ? '已启用' : '已禁用'}</strong>
          </div>
        </div>
      </section>

      <section className="grid-layout">
        <aside className="panel left-rail">
          <div className="panel-header">
            <h2>Library</h2>
            <span>{papers.length} 篇</span>
          </div>

          <form className="stack-form" onSubmit={handleUpload}>
            <label className="field-label">上传 PDF</label>
            <input
              type="file"
              accept="application/pdf"
              onChange={(event: ChangeEvent<HTMLInputElement>) => setUploadFile(event.target.files?.[0] ?? null)}
            />
            <button type="submit" disabled={loading}>上传</button>
          </form>

          <form className="stack-form" onSubmit={handleRegister}>
            <label className="field-label">登记本地路径</label>
            <input
              type="text"
              value={registerPath}
              onChange={(event) => setRegisterPath(event.target.value)}
              placeholder="/absolute/path/to/paper.pdf"
            />
            <button type="submit" disabled={loading}>登记</button>
          </form>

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
                  <span>{paper.paragraph_count} 段</span>
                  <span>{paper.translation_overview.paragraph_translated} 段已翻译</span>
                  <span className="muted">{paperStatusLabel(paper.translation_overview.paper_status)}</span>
                </button>
              );
            })}
            {papers.length === 0 ? <p className="empty-hint">还没有论文。可以先上传 PDF 或登记本地文件路径。</p> : null}
          </div>
        </aside>

        <section className="panel main-panel">
          {paperDetail ? (
            <>
              <div className="panel-header spread">
                <div>
                  <h2>{paperDetail.title || paperDetail.original_filename}</h2>
                  <p className="meta-line">
                    {paperDetail.authors || '未知作者'} · {progressText} · 更新于 {formatTime(paperDetail.updated_at)}
                  </p>
                </div>
                <div className="inline-actions">
                  <button type="button" onClick={() => void handleTranslatePaper(false)} disabled={loading}>
                    翻译待处理段落
                  </button>
                  <button type="button" className="ghost" onClick={() => void handleTranslatePaper(true)} disabled={loading}>
                    重建整篇翻译
                  </button>
                </div>
              </div>

              {paperDetail.error_message ? <p className="error-banner">{paperDetail.error_message}</p> : null}

              <div className="reader-layout">
                <div className="paragraph-nav">
                  {paperDetail.paragraphs.map((paragraph, index) => (
                    <button
                      key={paragraph.id}
                      type="button"
                      className={`paragraph-pill ${index === selectedParagraphIndex ? 'active' : ''}`}
                      onClick={() => setSelectedParagraphIndex(index)}
                    >
                      <span>P{index + 1}</span>
                      <small>{paragraph.section_title}</small>
                      <small>{paragraphStatusLabel(paragraph.translation_label)}</small>
                    </button>
                  ))}
                </div>

                <div className="paragraph-reader">
                  {selectedParagraph ? (
                    <>
                      <div className="paragraph-header">
                        <div>
                          <p className="eyebrow">{selectedParagraph.section_title}</p>
                          <h3>Paragraph {selectedParagraph.paragraph_index + 1}</h3>
                          <p className="meta-line">{paragraphStatusLabel(selectedParagraph.translation_label)}；整篇状态：{paperStatusLabel(paperDetail.translation_overview.paper_status)}</p>
                        </div>
                        <div className="inline-actions">
                          <span className="page-chip">Page {selectedParagraph.page_number}</span>
                          <button type="button" className="ghost" onClick={() => void handleTranslateParagraph()} disabled={loading}>
                            只翻译本段
                          </button>
                          <button type="button" className="ghost" onClick={() => void handleRefreshGlossary()} disabled={loading || !paperDetail}>
                            单独刷新术语表
                          </button>
                        </div>
                      </div>
                      <div className="parallel-columns">
                        <article>
                          <h4>English</h4>
                          <p>{selectedParagraph.original_text}</p>
                        </article>
                        <article>
                          <h4>Chinese</h4>
                          <p>{selectedParagraph.translated_text || '当前还没有中文译文。'}</p>
                        </article>
                      </div>
                    </>
                  ) : (
                    <p className="empty-hint">这篇论文还没有可读段落。</p>
                  )}
                </div>
              </div>
            </>
          ) : (
            <div className="empty-state">
              <h2>选择一篇论文</h2>
              <p>解析完成后，段落阅读、术语锁定和练习面板都会出现在这里。</p>
            </div>
          )}
        </section>

        <aside className="panel right-rail">
          <div className="panel-header">
            <h2>Glossary</h2>
            <span>{paperDetail?.glossary.length ?? 0} 项</span>
          </div>
          <div className="inline-actions">
            <button type="button" className="ghost" onClick={() => void handleExportLockedGlossary()} disabled={loading || !paperDetail}>
              导出锁定术语
            </button>
            <button type="button" className="ghost" onClick={() => void handlePreviewApplyGlobalGlossary(false)} disabled={loading || !paperDetail || globalGlossary.length === 0}>
              预览应用结果
            </button>
            <button type="button" className="ghost" onClick={() => void handlePreviewApplyGlobalGlossary(true)} disabled={loading || !paperDetail || globalGlossary.length === 0}>
              预览强制覆盖
            </button>
            <button type="button" className="ghost" onClick={() => void handleApplyGlobalGlossary(false)} disabled={loading || !paperDetail || globalGlossary.length === 0}>
              应用全局术语库
            </button>
            <button type="button" className="ghost" onClick={() => void handleApplyGlobalGlossary(true)} disabled={loading || !paperDetail || globalGlossary.length === 0}>
              强制覆盖导入
            </button>
          </div>
          {applyPreview ? (
            <div className="result-card">
              <p className="result-score">
                预览模式：{applyPreview.force ? '强制覆盖' : '保守导入'} · 全局术语 {applyPreview.global_library_count} 项
              </p>
              <p>
                新增 {applyPreview.to_insert_count} 项 · 更新 {applyPreview.to_update_count} 项 · 强制覆盖 {applyPreview.to_force_update_count} 项 · 跳过 {applyPreview.skipped_count} 项
              </p>
              <div className="analysis-list">
                {applyPreview.results.map((item) => (
                  <article key={`${item.global_term_id}-${item.action}`} className="analysis-card">
                    <strong>{item.term} · {item.action}</strong>
                    <p>全局翻译：{item.translation || '-'}</p>
                    <p>原因：{item.reason}</p>
                    <p>当前论文术语：{item.existing_term ? `${item.existing_term.translation || '-'}${item.existing_term.is_locked ? ' · 已锁定' : ''}` : '当前论文中不存在'}</p>
                  </article>
                ))}
              </div>
            </div>
          ) : null}
          <div className="glossary-list">
            {paperDetail?.glossary.map((term) => {
              const draft = editingGlossary[term.id] ?? {
                translation: term.translation,
                explanation: term.explanation,
                is_locked: term.is_locked,
              };
              return (
                <article key={term.id} className="glossary-card">
                  <strong>{term.term}</strong>
                  <label className="field-label">中文术语</label>
                  <input
                    type="text"
                    value={draft.translation}
                    onChange={(event) => updateGlossaryDraft(term.id, { translation: event.target.value })}
                  />
                  <label className="field-label">说明</label>
                  <textarea
                    rows={3}
                    value={draft.explanation}
                    onChange={(event) => updateGlossaryDraft(term.id, { explanation: event.target.value })}
                  />
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={draft.is_locked}
                      onChange={(event) => updateGlossaryDraft(term.id, { is_locked: event.target.checked })}
                    />
                    <span>锁定该术语翻译，后续段落与问答优先使用</span>
                  </label>
                  <p className="muted">{term.is_user_edited ? '已人工编辑' : '当前为模型抽取结果'}{draft.is_locked ? ' · 已锁定' : ''}</p>
                  <button type="button" onClick={() => void saveGlossaryTerm(term)} disabled={loading || !draft.translation.trim()}>
                    保存术语
                  </button>
                </article>
              );
            })}
            {!paperDetail?.glossary.length ? <p className="empty-hint">完成部分翻译后，这里会出现术语表。</p> : null}
          </div>

          <div className="panel-header">
            <h2>Global Library</h2>
            <span>{globalGlossary.length} 项</span>
          </div>
          <div className="glossary-list">
            {globalGlossary.map((term) => {
              const draft = editingGlobalGlossary[term.id] ?? {
                translation: term.translation,
                explanation: term.explanation,
              };
              return (
                <article key={term.id} className="glossary-card">
                  <strong>{term.term}</strong>
                  <label className="field-label">全局中文术语</label>
                  <input
                    type="text"
                    value={draft.translation}
                    onChange={(event) => updateGlobalGlossaryDraft(term.id, { translation: event.target.value })}
                  />
                  <label className="field-label">全局说明</label>
                  <textarea
                    rows={3}
                    value={draft.explanation}
                    onChange={(event) => updateGlobalGlossaryDraft(term.id, { explanation: event.target.value })}
                  />
                  <p className="muted">来源论文 {term.source_paper_ids.length} 篇 · 来源术语 {term.source_term_ids.length} 项</p>
                  <div className="inline-actions">
                    <button type="button" onClick={() => void handleSaveGlobalGlossaryTerm(term)} disabled={loading || !draft.translation.trim()}>
                      保存全局术语
                    </button>
                    <button type="button" className="ghost" onClick={() => void handleImportGlobalTerm(term.id, false)} disabled={loading || !paperDetail}>
                      导入到当前论文
                    </button>
                    <button type="button" className="ghost" onClick={() => void handleImportGlobalTerm(term.id, true)} disabled={loading || !paperDetail}>
                      强制覆盖导入
                    </button>
                    <button type="button" className="ghost" onClick={() => void handleDeleteGlobalGlossaryTerm(term)} disabled={loading}>
                      删除全局术语
                    </button>
                  </div>
                </article>
              );
            })}
            {globalGlossary.length === 0 ? <p className="empty-hint">全局术语库当前为空，可先从某篇论文导出锁定术语。</p> : null}
          </div>
        </aside>
      </section>

      <section className="workspace-grid">
        <section className="panel task-panel">
          <div className="panel-header">
            <h2>中文问答</h2>
            <span>默认中文回答，FTS5 先检索</span>
          </div>
          <form className="stack-form" onSubmit={handleAskQuestion}>
            <textarea
              rows={4}
              value={qaQuestion}
              onChange={(event) => setQaQuestion(event.target.value)}
              placeholder="请用中文提问，例如：这篇论文的方法验证了什么？"
            />
            <button type="submit" disabled={loading || !paperDetail}>提交问题</button>
          </form>
          {qaResult ? (
            <div className="result-card">
              <p className="result-score">
                置信度：{qaResult.confidence} · 回答语言：{qaResult.answer_language}
                {qaResult.llm_step ? ` · ${qaResult.llm_step.duration_seconds.toFixed(1)}s` : ' · 本地检索'}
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
          ) : null}
        </section>

        <section className="panel task-panel">
          <div className="panel-header">
            <h2>人工翻译点评</h2>
            <span>更关注术语一致性与学术表达</span>
          </div>
          <form className="stack-form" onSubmit={handleReviewTranslation}>
            <textarea
              rows={6}
              value={manualTranslation}
              onChange={(event) => setManualTranslation(event.target.value)}
              placeholder="请写出你对当前段落的中文翻译。"
            />
            <button type="submit" disabled={loading || !selectedParagraph}>提交点评</button>
          </form>
          {translationReview ? (
            <div className="result-card">
              <p className="result-score">
                总分：{translationReview.score} · {translationReview.llm_step.duration_seconds.toFixed(1)}s
              </p>
              <p>准确度：{translationReview.dimension_scores.accuracy} · 流畅度：{translationReview.dimension_scores.fluency} · 术语一致性：{translationReview.dimension_scores.terminology}</p>
              <p>{translationReview.explanation}</p>
              <h4>优点</h4>
              <div className="analysis-list">
                {translationReview.strengths.map((item, index) => (
                  <article key={`${item}-${index}`} className="analysis-card">
                    <p>{item}</p>
                  </article>
                ))}
              </div>
              <h4>优先改进</h4>
              <div className="analysis-list">
                {translationReview.priority_improvements.map((item, index) => (
                  <article key={`${item}-${index}`} className="analysis-card">
                    <p>{item}</p>
                  </article>
                ))}
              </div>
              <h4>修正译文</h4>
              <p>{translationReview.corrected_translation}</p>
              <h4>错误分析</h4>
              <div className="analysis-list">
                {translationReview.error_analysis.map((item, index) => (
                  <article key={`${item.issue}-${index}`} className="analysis-card">
                    <strong>{item.issue}{item.severity ? ` · ${item.severity}` : ''}</strong>
                    <p>原文片段：{item.source_fragment || '-'}</p>
                    <p>你的表达：{item.user_fragment || '-'}</p>
                    <p>建议：{item.advice || '-'}</p>
                  </article>
                ))}
              </div>
            </div>
          ) : null}
        </section>

        <section className="panel task-panel">
          <div className="panel-header">
            <h2>朗读练习</h2>
            <span>Round 1 仍然只用本地转写</span>
          </div>
          <form className="stack-form" onSubmit={handleSpeechPractice}>
            <input
              type="file"
              accept="audio/*"
              onChange={(event: ChangeEvent<HTMLInputElement>) => setSpeechFile(event.target.files?.[0] ?? null)}
            />
            <div className="inline-actions">
              <button type="button" className="ghost" onClick={() => void startRecording()} disabled={loading || isRecording || !selectedParagraph}>
                开始录音
              </button>
              <button type="button" className="ghost" onClick={stopRecording} disabled={loading || !isRecording}>
                停止录音
              </button>
            </div>
            <button type="submit" disabled={loading || !selectedParagraph}>分析音频</button>
          </form>
          <p className="muted">
            {speechFile ? `当前音频：${speechFile.name}` : '可以上传音频，也可以直接在浏览器中录音。'}
          </p>
          <p className="muted">
            {recordingSupported
              ? '当前浏览器支持直接录音。'
              : '当前浏览器不支持直接录音，但仍可上传音频文件。'}
          </p>
          {speechReport ? (
            <div className="result-card">
              <p className="result-score">准确度：{speechReport.accuracy_score} / WER：{speechReport.wer}</p>
              <h4>转写结果</h4>
              <p>{speechReport.transcript || '没有返回可用转写文本。'}</p>
              <h4>反馈</h4>
              <div className="analysis-list">
                {speechReport.feedback.map((item, index) => (
                  <article key={`${item}-${index}`} className="analysis-card">
                    <p>{item}</p>
                  </article>
                ))}
              </div>
            </div>
          ) : null}
        </section>
      </section>

      {notice ? <div className="notice-banner">{notice}</div> : null}
      {error ? <div className="error-banner sticky">{error}</div> : null}
    </main>
  );
}
