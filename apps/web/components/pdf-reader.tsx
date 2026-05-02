'use client';

import 'react-pdf/dist/Page/AnnotationLayer.css';
import 'react-pdf/dist/Page/TextLayer.css';

import { useEffect, useState } from 'react';
import { Document, Page, pdfjs } from 'react-pdf';

pdfjs.GlobalWorkerOptions.workerSrc = '/pdf.worker.min.mjs';

type PdfReaderProps = {
  fileUrl: string;
  onSelection: (text: string, rect: { x: number; y: number } | null) => void;
};

export function PdfReader({ fileUrl, onSelection }: PdfReaderProps) {
  const [pageCount, setPageCount] = useState(0);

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

  return (
    <div className="pdf-reader">
      <Document file={fileUrl} onLoadSuccess={({ numPages }) => setPageCount(numPages)}>
        {Array.from({ length: pageCount }, (_value, index) => (
          <div key={`page-${index + 1}`} className="pdf-page-shell">
            <Page pageNumber={index + 1} width={820} renderAnnotationLayer renderTextLayer />
          </div>
        ))}
      </Document>
    </div>
  );
}
