"""Execute the first productive PDF corpus page batch with isolated PP-OCRv6.

The script renders pages and stores OCR drafts only. It never writes a candidate
database; promotion requires image review in the active session.
"""
from __future__ import annotations

import csv, hashlib, json, pathlib, sys, time
from datetime import datetime, timezone

import numpy as np
from PIL import Image
try:
    import pymupdf
except ModuleNotFoundError:
    pymupdf = None

ROOT = pathlib.Path(r"F:\程序\database")
MAT = pathlib.Path(r"F:\程序\database-materials")
OUT = ROOT / "data" / "pdf-corpus-full-completion-01" / "execute-batch-01"
QUEUE = ROOT / "data" / "pdf-corpus-full-completion-01" / "next-productive-pages.csv"
DOCS = MAT / "bulk-pdf-full-run-01" / "document-results.csv"


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    rows = list(csv.DictReader(QUEUE.open(encoding="utf-8-sig", newline="")))
    docs = {r["source_id"]: r for r in csv.DictReader(DOCS.open(encoding="utf-8-sig", newline=""))}
    if len(rows) != 24 or len({r["source_id"] for r in rows}) != 24:
        raise SystemExit(f"expected 24 distinct pages, got {len(rows)} rows")
    OUT.mkdir(parents=True, exist_ok=True)
    render_dir, ocr_dir = OUT / "rendered", OUT / "ocr-json"
    render_dir.mkdir(exist_ok=True); ocr_dir.mkdir(exist_ok=True)
    summary = []
    ocr = None
    try:
        from paddleocr import PaddleOCR
        cache = pathlib.Path.home() / ".paddlex" / "official_models"
        ocr = PaddleOCR(
            text_detection_model_name="PP-OCRv6_medium_det",
            text_recognition_model_name="PP-OCRv6_medium_rec",
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, device="cpu", cpu_threads=2,
        )
    except Exception as exc:
        (OUT / "ocr-init-error.txt").write_text(f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
    for row in rows:
        sid, page_no = row["source_id"], int(row["page_number"])
        source = ROOT / docs[sid]["source_path"]
        item = {**row, "source_sha256": sha256(source), "source_exists": source.is_file(), "page_number": page_no}
        started = time.monotonic()
        try:
            image_path = render_dir / f"{sid}-p{page_no:04d}.png"
            if not image_path.exists():
                if pymupdf is None:
                    raise RuntimeError("rendered image missing and this environment has no PyMuPDF")
                with pymupdf.open(source) as pdf:
                    if page_no < 1 or page_no > len(pdf):
                        raise ValueError(f"page {page_no} outside 1..{len(pdf)}")
                    page = pdf[page_no - 1]
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), alpha=False)
                    pix.save(image_path)
            item["image_path"] = str(image_path)
            item["image_sha256"] = sha256(image_path)
            if ocr is None:
                raise RuntimeError("PP-OCRv6 initialization failed")
            image = np.array(Image.open(image_path).convert("RGB"))[:, :, ::-1].copy()
            result = list(ocr.predict(image))
            if len(result) != 1:
                raise RuntimeError(f"unexpected OCR result count {len(result)}")
            ocr_path = ocr_dir / f"{sid}-p{page_no:04d}.json"
            result[0].save_to_json(str(ocr_path))
            item.update({"ocr_json": str(ocr_path), "ocr_status": "SUCCESS"})
        except Exception as exc:
            item.update({"ocr_status": "FAILED", "failure": f"{type(exc).__name__}: {exc}"})
        item["elapsed_seconds"] = round(time.monotonic() - started, 3)
        summary.append(item)
        (OUT / "page-results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    report = {
        "batch": "PDF-CORPUS-EXECUTE-NOW-01-BATCH-01",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "pages_attempted": len(summary),
        "ocr_success": sum(x.get("ocr_status") == "SUCCESS" for x in summary),
        "ocr_failed": sum(x.get("ocr_status") == "FAILED" for x in summary),
        "visual_review_completed": 0,
        "reliable_candidates_written": 0,
        "review_required": len(summary),
        "database_writes": 0,
        "status": "WAITING_FOR_IMAGE_REVIEW",
        "page_results": str(OUT / "page-results.json"),
    }
    (OUT / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
