from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from app.config import settings
from app.db import get_connection, init_db
from app.services.papers import (
    copy_registered_file,
    create_pending_paper,
    get_paper_detail,
    process_paper_ingestion,
    utc_now,
)


SAMPLE_TEXT = (
    "Paper Reading Tool Demo\n\n"
    "Abstract\n"
    "This synthetic paper exists for local smoke testing without paid APIs. "
    "It should create stable paragraphs for reading and retrieval.\n\n"
    "Method\n"
    "We validate PDF registration, local storage, SQLite ingestion, section segmentation, and grounded QA fallback.\n\n"
    "Conclusion\n"
    "The demo seed confirms that the local-first MVP remains runnable on this machine."
)


def build_pdf_bytes(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td 14 TL ({text}) Tj ET"
    content = stream.encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode("latin-1") + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode("latin-1"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


def cleanup_existing_demo() -> None:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, stored_pdf_path FROM papers WHERE original_filename = ?",
            ("demo_seed.pdf",),
        ).fetchall()
        for row in rows:
            stored_path = Path(row["stored_pdf_path"])
            if stored_path.exists():
                stored_path.unlink()
        conn.execute("DELETE FROM papers WHERE original_filename = ?", ("demo_seed.pdf",))
        conn.commit()
    sample_path = settings.data_dir / "demo_seed.pdf"
    if sample_path.exists():
        sample_path.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or rebuild a local demo paper seed")
    parser.add_argument("--reset", action="store_true", help="Delete previous demo seed before recreating it")
    args = parser.parse_args()

    init_db()
    if args.reset:
        cleanup_existing_demo()

    sample_path = settings.data_dir / "demo_seed.pdf"
    sample_path.write_bytes(build_pdf_bytes(SAMPLE_TEXT))

    paper_id = create_pending_paper(
        original_filename="demo_seed.pdf",
        source_type="registered",
        source_path=str(sample_path),
        stored_pdf_path="pending",
    )
    stored_path = copy_registered_file(sample_path, paper_id)
    with get_connection() as conn:
        conn.execute(
            "UPDATE papers SET stored_pdf_path = ?, updated_at = ? WHERE id = ?",
            (str(stored_path), utc_now(), paper_id),
        )
        conn.commit()

    process_paper_ingestion(paper_id, str(stored_path))
    detail = get_paper_detail(paper_id)
    payload = {
        "paper_id": paper_id,
        "title": detail["title"],
        "status": detail["status"],
        "translation_status": detail["translation_status"],
        "paragraph_count": len(detail["paragraphs"]),
        "stored_pdf_path": str(stored_path),
        "sample_source_path": str(sample_path),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
