'use client';

import 'react-pdf/dist/Page/AnnotationLayer.css';
import 'react-pdf/dist/Page/TextLayer.css';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { Document, Page, pdfjs } from 'react-pdf';

pdfjs.GlobalWorkerOptions.workerSrc = '/pdf.worker.min.mjs';

type PdfReaderProps = {
  fileUrl: string;
  paperStatus?: string;
  onSelection: (text: string, rect: { x: number; y: number; width: number; height: number } | null) => void;
  onReaderScroll?: () => void;
};

type PdfFetchState = 'idle' | 'loading' | 'ready' | 'error';

const INITIAL_VISIBLE_PAGES = 4;
const PAGE_BATCH_SIZE = 3;
const MAX_PAGE_WIDTH = 960;
const PAGE_GUTTER = 44;

function sanitizeDiagnostic(message: string): string {
  return message
    .replace(/[A-Za-z]:\\[^\s"'<>]+/g, '[本地路径]')
    .replace(/\/mnt\/[^\s"'<>]+/g, '[本地路径]')
    .replace(/\/(?:home|Users|tmp|var)\/[^\s"'<>]+/g, '[本地路径]')
    .trim();
}

async function readPdfErrorDetail(response: Response): Promise<string> {
  const fallback = `${response.status} ${response.statusText}`.trim();
  try {
    const contentType = response.headers.get('content-type') ?? '';
    const text = await response.text();
    if (!text) {
      return sanitizeDiagnostic(fallback || '服务端没有返回 PDF 文件。');
    }
    if (contentType.includes('application/json')) {
      const parsed = JSON.parse(text) as { detail?: unknown; message?: unknown };
      const detail = parsed.detail ?? parsed.message;
      if (typeof detail === 'string' && detail.trim()) {
        return sanitizeDiagnostic(`${fallback}：${detail}`);
      }
    }
    return sanitizeDiagnostic(`${fallback}：${text.slice(0, 160)}`);
  } catch {
    return sanitizeDiagnostic(fallback || '服务端没有返回 PDF 文件。');
  }
}

async function readNonPdfPreview(response: Response): Promise<string> {
  try {
    const text = await response.clone().text();
    return sanitizeDiagnostic(text.slice(0, 160));
  } catch {
    return '';
  }
}

function isPdfLikeContentType(contentType: string): boolean {
  const normalized = contentType.toLowerCase();
  return (
    !normalized ||
    normalized.includes('application/pdf') ||
    normalized.includes('application/octet-stream') ||
    normalized.includes('binary/octet-stream')
  );
}

function statusHint(paperStatus?: string): string {
  if (paperStatus === 'processing') {
    return '论文文本仍在解析，但 PDF 文件通常可以先阅读；如果这里持续失败，请稍后重试。';
  }
  if (paperStatus === 'error') {
    return '论文文本解析失败不一定影响 PDF 阅读；如果原文件仍在本地存储中，可以继续打开。';
  }
  return '这通常不是全文翻译变慢，而是浏览器暂时没有取得可读取的 PDF 文件。';
}

function PdfStatusPanel({
  title,
  message,
  paperStatus,
  onRetry,
  openUrl,
  showTroubleshooting = false,
}: {
  title: string;
  message: string;
  paperStatus?: string;
  onRetry?: () => void;
  openUrl?: string;
  showTroubleshooting?: boolean;
}) {
  return (
    <div className="pdf-status-panel" data-ignore-pdf-selection="true">
      <strong>{title}</strong>
      <p>{message}</p>
      <p className="muted">{statusHint(paperStatus)}</p>
      {showTroubleshooting ? (
        <ul className="pdf-troubleshooting">
          <li>后端没有返回 PDF 文件</li>
          <li>PDF 文件不存在或路径不可访问</li>
          <li>PDF endpoint 返回了非 PDF 响应</li>
          <li>PDF 文件损坏或加密</li>
        </ul>
      ) : null}
      <div className="pdf-status-actions">
        {onRetry ? (
          <button type="button" className="ghost small-button" onClick={onRetry}>
            重试载入 PDF
          </button>
        ) : null}
        {openUrl ? (
          <button
            type="button"
            className="ghost small-button"
            onClick={() => window.open(openUrl, '_blank', 'noopener,noreferrer')}
          >
            新标签打开 PDF
          </button>
        ) : null}
      </div>
    </div>
  );
}

function nodeToElement(node: Node | null): Element | null {
  if (!node) {
    return null;
  }
  if (node.nodeType === Node.ELEMENT_NODE) {
    return node as Element;
  }
  return node.parentElement;
}

function isIgnoredSelectionTarget(element: Element | null): boolean {
  return Boolean(
    element?.closest('input, textarea, button, select, option, [contenteditable="true"], [data-ignore-pdf-selection="true"]')
  );
}

function isInsidePdfTextLayer(root: HTMLElement, element: Element | null): boolean {
  const textLayer = element?.closest('.react-pdf__Page__textContent, .textLayer');
  return Boolean(textLayer && root.contains(textLayer));
}

function selectionAnchorFromRange(range: Range, event: MouseEvent): { x: number; y: number; width: number; height: number } {
  const rects = Array.from(range.getClientRects()).filter((rect) => rect.width > 1 && rect.height > 1);
  const fallback = range.getBoundingClientRect();
  const candidates = rects.length > 0 ? rects : [fallback];
  const nearest = candidates.reduce((best, rect) => {
    const bestCenterX = best.left + best.width / 2;
    const bestCenterY = best.top + best.height / 2;
    const rectCenterX = rect.left + rect.width / 2;
    const rectCenterY = rect.top + rect.height / 2;
    const bestDistance = Math.hypot(bestCenterX - event.clientX, bestCenterY - event.clientY);
    const rectDistance = Math.hypot(rectCenterX - event.clientX, rectCenterY - event.clientY);
    return rectDistance < bestDistance ? rect : best;
  }, candidates[0]);
  return {
    x: Math.min(Math.max(event.clientX, nearest.left), nearest.right),
    y: nearest.top,
    width: nearest.width,
    height: nearest.height,
  };
}

function wheelDeltaPixels(event: WheelEvent, root: Element): number {
  if (event.deltaMode === 1) {
    return event.deltaY * 16;
  }
  if (event.deltaMode === 2) {
    return event.deltaY * root.clientHeight;
  }
  return event.deltaY;
}

const PdfPage = memo(function PdfPage({ pageNumber, width }: { pageNumber: number; width: number }) {
  return (
    <div className="pdf-page-shell">
      <Page pageNumber={pageNumber} width={width} renderAnnotationLayer renderTextLayer />
    </div>
  );
});

export function PdfReader({ fileUrl, paperStatus, onSelection, onReaderScroll }: PdfReaderProps) {
  const [pageCount, setPageCount] = useState(0);
  const [visiblePages, setVisiblePages] = useState(INITIAL_VISIBLE_PAGES);
  const [pageWidth, setPageWidth] = useState(820);
  const [pdfSourceUrl, setPdfSourceUrl] = useState('');
  const [fetchState, setFetchState] = useState<PdfFetchState>('idle');
  const [fetchError, setFetchError] = useState('');
  const [reloadToken, setReloadToken] = useState(0);
  const readerRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!fileUrl) {
      setPdfSourceUrl('');
      setFetchState('idle');
      setFetchError('');
      return;
    }

    const controller = new AbortController();
    let objectUrl = '';
    let cancelled = false;

    setPageCount(0);
    setVisiblePages(INITIAL_VISIBLE_PAGES);
    setPdfSourceUrl('');
    setFetchState('loading');
    setFetchError('');

    void (async () => {
      try {
        const response = await fetch(fileUrl, {
          cache: 'no-store',
          headers: {
            Accept: 'application/pdf',
          },
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new Error(await readPdfErrorDetail(response));
        }
        const contentType = response.headers.get('content-type') ?? '';
        if (!isPdfLikeContentType(contentType)) {
          const preview = await readNonPdfPreview(response);
          const detail = preview ? `：${preview}` : '';
          throw new Error(`PDF endpoint 返回了非 PDF 响应（${contentType || '未声明 Content-Type'}）${detail}`);
        }

        const blob = await response.blob();
        if (blob.size === 0) {
          throw new Error('服务端返回了空的 PDF 文件。');
        }

        objectUrl = URL.createObjectURL(blob);
        if (cancelled) {
          URL.revokeObjectURL(objectUrl);
          return;
        }
        if (!cancelled) {
          setPdfSourceUrl(objectUrl);
          setFetchState('ready');
        }
      } catch (err) {
        if (controller.signal.aborted) {
          return;
        }
        setPdfSourceUrl('');
        setFetchState('error');
        setFetchError(err instanceof Error ? err.message : '无法取得 PDF 文件。');
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [fileUrl, reloadToken]);

  useEffect(() => {
    function handleSelection(event: MouseEvent) {
      const eventTarget = event.target instanceof Element ? event.target : null;
      if (isIgnoredSelectionTarget(eventTarget)) {
        return;
      }
      const root = readerRef.current;
      const selection = window.getSelection();
      const text = selection?.toString().trim() ?? '';
      if (!root || !selection || selection.rangeCount === 0) {
        return;
      }
      const anchorElement = nodeToElement(selection.anchorNode);
      const focusElement = nodeToElement(selection.focusNode);
      const anchorInside = Boolean(anchorElement && root.contains(anchorElement));
      const focusInside = Boolean(focusElement && root.contains(focusElement));

      if (!anchorInside || !focusInside) {
        return;
      }
      if (!text) {
        return;
      }
      if (isIgnoredSelectionTarget(anchorElement) || isIgnoredSelectionTarget(focusElement)) {
        return;
      }
      if (!isInsidePdfTextLayer(root, anchorElement) || !isInsidePdfTextLayer(root, focusElement)) {
        return;
      }
      onSelection(text, selectionAnchorFromRange(selection.getRangeAt(0), event));
    }

    window.addEventListener('mouseup', handleSelection);
    return () => window.removeEventListener('mouseup', handleSelection);
  }, [onSelection]);

  useEffect(() => {
    const element = readerRef.current;
    if (!element) {
      return;
    }

    const resizeObserver = new ResizeObserver(([entry]) => {
      const nextWidth = Math.min(MAX_PAGE_WIDTH, Math.max(520, Math.floor(entry.contentRect.width - PAGE_GUTTER)));
      setPageWidth((current) => (Math.abs(current - nextWidth) > 12 ? nextWidth : current));
    });
    resizeObserver.observe(element);
    return () => resizeObserver.disconnect();
  }, []);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel || visiblePages >= pageCount) {
      return;
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setVisiblePages((current) => Math.min(pageCount, current + PAGE_BATCH_SIZE));
        }
      },
      {
        root: readerRef.current?.closest('[data-reader-scroll-root="true"]') ?? null,
        rootMargin: '900px 0px',
      }
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [pageCount, visiblePages]);

  const handleLoadSuccess = useCallback(({ numPages }: { numPages: number }) => {
    setPageCount(numPages);
    setVisiblePages(Math.min(numPages, INITIAL_VISIBLE_PAGES));
  }, []);

  const handleLoadError = useCallback((err: Error) => {
    setFetchState('error');
    setFetchError(err.message || 'PDF.js 无法解析该 PDF 文件。');
  }, []);

  useEffect(() => {
    const element = readerRef.current;
    if (!element) {
      return;
    }
    const pdfElement = element;
    function handleWheel(event: WheelEvent) {
      if (event.ctrlKey || Math.abs(event.deltaY) < Math.abs(event.deltaX)) {
        return;
      }
      const scrollRoot = pdfElement.closest('[data-reader-scroll-root="true"]') as HTMLElement | null;
      if (!scrollRoot) {
        return;
      }
      const maxScrollTop = scrollRoot.scrollHeight - scrollRoot.clientHeight;
      if (maxScrollTop <= 0) {
        return;
      }
      const currentScrollTop = scrollRoot.scrollTop;
      const deltaY = wheelDeltaPixels(event, scrollRoot);
      const nextScrollTop = Math.max(0, Math.min(maxScrollTop, currentScrollTop + deltaY));
      const canScrollInDirection = deltaY > 0 ? currentScrollTop < maxScrollTop : currentScrollTop > 0;
      if (!canScrollInDirection || nextScrollTop === currentScrollTop) {
        return;
      }
      window.requestAnimationFrame(() => {
        if (Math.abs(scrollRoot.scrollTop - currentScrollTop) > 0.5) {
          return;
        }
        scrollRoot.scrollTop = nextScrollTop;
      });
    }
    element.addEventListener('wheel', handleWheel, { capture: true, passive: true });
    return () => element.removeEventListener('wheel', handleWheel, { capture: true });
  }, []);

  useEffect(() => {
    const scrollRoot = readerRef.current?.closest('[data-reader-scroll-root="true"]');
    if (!scrollRoot || !onReaderScroll) {
      return;
    }
    scrollRoot.addEventListener('scroll', onReaderScroll, { passive: true });
    return () => scrollRoot.removeEventListener('scroll', onReaderScroll);
  }, [onReaderScroll]);

  const renderedPages = Math.min(pageCount, visiblePages);

  return (
    <div className="pdf-reader" ref={readerRef} data-pdf-selection-root="true">
      {fetchState === 'idle' ? (
        <PdfStatusPanel title="还没有可打开的 PDF" message="请选择或上传一篇 PDF。" paperStatus={paperStatus} />
      ) : null}
      {fetchState === 'loading' ? (
        <PdfStatusPanel title="正在取得 PDF 文件" message="正在从本地服务读取原始 PDF，这一步不是全文翻译处理。" paperStatus={paperStatus} />
      ) : null}
      {fetchState === 'error' ? (
        <PdfStatusPanel
          title="PDF 加载失败"
          message={fetchError || '浏览器没有取得可读取的 PDF 文件。'}
          paperStatus={paperStatus}
          onRetry={() => setReloadToken((value) => value + 1)}
          openUrl={fileUrl}
          showTroubleshooting
        />
      ) : null}
      {fetchState === 'ready' && pdfSourceUrl ? (
        <Document
          file={pdfSourceUrl}
          onLoadSuccess={handleLoadSuccess}
          onLoadError={handleLoadError}
          loading={<div className="pdf-loading">正在渲染页面...</div>}
          error={
            <PdfStatusPanel
              title="PDF 文件已取得，但渲染失败"
              message={fetchError || 'PDF.js 无法解析该 PDF 文件。'}
              paperStatus={paperStatus}
              onRetry={() => setReloadToken((value) => value + 1)}
              openUrl={fileUrl}
              showTroubleshooting
            />
          }
        >
          {Array.from({ length: renderedPages }, (_value, index) => (
            <PdfPage key={`page-${index + 1}`} pageNumber={index + 1} width={pageWidth} />
          ))}
        </Document>
      ) : null}
      {renderedPages < pageCount ? (
        <div ref={sentinelRef} className="pdf-page-sentinel">
          正在继续载入后续页面...
        </div>
      ) : null}
    </div>
  );
}
