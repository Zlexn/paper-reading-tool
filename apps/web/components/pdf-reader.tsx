'use client';

import 'react-pdf/dist/Page/AnnotationLayer.css';
import 'react-pdf/dist/Page/TextLayer.css';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { Document, Page, pdfjs } from 'react-pdf';

pdfjs.GlobalWorkerOptions.workerSrc = 'pdf.worker.mjs';

type PdfReaderProps = {
  fileUrl: string;
  onSelection: (text: string, rect: { x: number; y: number } | null) => void;
};

const INITIAL_VISIBLE_PAGES = 4;
const PAGE_BATCH_SIZE = 3;
const MAX_PAGE_WIDTH = 960;
const PAGE_GUTTER = 44;

const PdfPage = memo(function PdfPage({ pageNumber, width }: { pageNumber: number; width: number }) {
  return (
    <div className="pdf-page-shell">
      <Page pageNumber={pageNumber} width={width} renderAnnotationLayer renderTextLayer />
    </div>
  );
});

export function PdfReader({ fileUrl, onSelection }: PdfReaderProps) {
  const [pageCount, setPageCount] = useState(0);
  const [visiblePages, setVisiblePages] = useState(INITIAL_VISIBLE_PAGES);
  const [pageWidth, setPageWidth] = useState(820);
  const readerRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    function handleSelection() {
      const selection = window.getSelection();
      const text = selection?.toString().trim() ?? '';
      if (!text || !selection || selection.rangeCount === 0) {
        return;
      }
      const rect = selection.getRangeAt(0).getBoundingClientRect();
      onSelection(text, { x: rect.left + rect.width / 2, y: rect.top });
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
    setPageCount(0);
    setVisiblePages(INITIAL_VISIBLE_PAGES);
  }, [fileUrl]);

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
        root: readerRef.current,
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

  const renderedPages = Math.min(pageCount, visiblePages);

  return (
    <div className="pdf-reader" ref={readerRef}>
      <Document file={fileUrl} onLoadSuccess={handleLoadSuccess} loading={<div className="pdf-loading">正在载入页面...</div>}>
        {Array.from({ length: renderedPages }, (_value, index) => (
          <PdfPage key={`page-${index + 1}`} pageNumber={index + 1} width={pageWidth} />
        ))}
      </Document>
      {renderedPages < pageCount ? (
        <div ref={sentinelRef} className="pdf-page-sentinel">
          正在继续载入后续页面...
        </div>
      ) : null}
    </div>
  );
}
