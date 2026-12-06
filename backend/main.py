import difflib, os, re, shutil, subprocess, uuid
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

SOFFICE = r"C:\Program Files\LibreOffice\program\soffice.exe"
TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
WORK = Path(__file__).resolve().parent / "work"
WORK.mkdir(exist_ok=True)

OFFICE_EXT = {".doc", ".docx", ".odt", ".rtf", ".txt", ".html", ".htm",
              ".xls", ".xlsx", ".ods", ".csv", ".ppt", ".pptx", ".odp"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
STD_FONTS = ("Helvetica", "Times", "Courier", "Symbol", "ZapfDingbats")

app = FastAPI(title="DocConverter")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/api/health")
def health():
    return {"libreoffice": os.path.exists(SOFFICE), "tesseract": os.path.exists(TESSERACT)}


def to_pdf(src: Path, outdir: Path) -> Path:
    out = outdir / (src.stem + ".pdf")
    if src.suffix.lower() in IMAGE_EXT:
        import pymupdf
        img = pymupdf.open(str(src))
        pdf = pymupdf.open("pdf", img.convert_to_pdf())
        pdf.save(str(out))
        return out
    profile = (outdir / "lo_profile").as_uri()
    cmd = [SOFFICE, "-env:UserInstallation=" + profile, "--headless",
           "--convert-to", "pdf", "--outdir", str(outdir), str(src)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if not out.exists():
        raise HTTPException(500, "LibreOffice failed: " + (r.stderr or r.stdout)[-300:])
    return out


def pdf_to_docx(src: Path, outdir: Path) -> Path:
    from pdf2docx import Converter
    out = outdir / (src.stem + ".docx")
    cv = Converter(str(src))
    try:
        cv.convert(str(out))
    finally:
        cv.close()
    return out


FONT_MAP = {
    "SymbolMT": "Symbol",
    "TimesNewRomanPSMT": "Times New Roman", "TimesNewRomanPS": "Times New Roman",
    "TimesNewRomanPS-BoldMT": "Times New Roman", "TimesNewRomanPS-ItalicMT": "Times New Roman",
    "TimesNewRomanPS-BoldItalicMT": "Times New Roman",
    "ArialMT": "Arial", "Arial-BoldMT": "Arial", "Arial-ItalicMT": "Arial", "Arial-BoldItalicMT": "Arial",
    "ArialNarrow": "Arial Narrow", "Arial-Black": "Arial Black",
}


def fix_docx(docx_path, pdf_path):
    """Put back spaces that pdf2docx dropped, and rename PostScript font names to Windows names."""
    import pymupdf
    from docx import Document
    from docx.oxml.ns import qn
    cands = {}
    pdf = pymupdf.open(str(pdf_path))
    try:
        for page in pdf:
            for b in page.get_text("blocks"):
                if b[6] != 0:
                    continue
                lines = [l.strip() for l in b[4].split("\n") if l.strip()]
                for text in lines + [" ".join(lines)]:
                    key = re.sub(r"\s+", "", text)
                    if len(key) >= 4 and " " in text:
                        cands.setdefault(key, text)
    finally:
        pdf.close()
    doc = Document(str(docx_path))
    spaced = 0
    for p in doc.element.body.iter(qn("w:p")):
        ts = list(p.iter(qn("w:t")))
        if not ts:
            continue
        full = "".join(t.text or "" for t in ts)
        if not full or re.search(r"\s", full):
            continue
        target = cands.get(full)
        if not target:
            continue
        pos = 0
        for t in ts:
            out = []
            for ch in (t.text or ""):
                while pos < len(target) and target[pos].isspace():
                    out.append(" ")
                    pos += 1
                out.append(ch)
                pos += 1
            t.text = "".join(out)
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        spaced += 1
    renamed = 0
    for rf in doc.element.body.iter(qn("w:rFonts")):
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            v = rf.get(qn(attr))
            if v in FONT_MAP:
                rf.set(qn(attr), FONT_MAP[v])
                renamed += 1
    doc.save(str(docx_path))
    return spaced, renamed


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def ocr_words(img, zoom):
    import pytesseract
    from pytesseract import Output
    d = pytesseract.image_to_data(img, config="--psm 11", output_type=Output.DICT)
    out = []
    for i, raw in enumerate(d["text"]):
        try:
            conf = float(d["conf"][i])
        except (ValueError, TypeError):
            conf = -1
        if conf < 30:
            continue
        cx = (d["left"][i] + d["width"][i] / 2) / zoom
        cy = (d["top"][i] + d["height"][i] / 2) / zoom
        for tok in norm(raw or "").split():
            out.append((tok, cx, cy))
    return out


def find_duplicates(pdf_path, max_pages=None):
    """Find live text blocks that are also baked into the page's images (whole-page OCR)."""
    import pymupdf, pytesseract
    from PIL import Image, ImageOps
    pytesseract.pytesseract.tesseract_cmd = TESSERACT
    doc = pymupdf.open(str(pdf_path))
    try:
        total = len(doc)
        limit = total if max_pages is None else min(total, max_pages)
        dups, scanned = {}, []
        zoom = 2
        mat = pymupdf.Matrix(zoom, zoom)
        for pno in range(limit):
            page = doc[pno]
            all_blocks = [b for b in page.get_text("blocks") if b[6] == 0]
            blocks = [b for b in all_blocks if len(norm(b[4])) >= 4]
            has_images = bool(page.get_images())
            if not blocks:
                if has_images:
                    scanned.append(pno)
                continue
            if not has_images:
                continue
            if not any(s["type"] != 3 for s in page.get_texttrace()):
                continue  # invisible OCR layer on a scan: keep it
            for b in all_blocks:
                page.add_redact_annot(pymupdf.Rect(b[:4]), fill=False)
            page.apply_redactions(images=0, graphics=0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            words = ocr_words(img.convert("L"), zoom) + ocr_words(ImageOps.autocontrast(img.split()[1]), zoom)
            for b in blocks:
                r = pymupdf.Rect(b[:4])
                win = pymupdf.Rect(r.x0 - 60, r.y0 - 45, r.x1 + 60, r.y1 + 45)
                near = [w for (w, cx, cy) in words if win.x0 <= cx <= win.x1 and win.y0 <= cy <= win.y1]
                mine = [w for w in norm(b[4]).split() if len(w) >= 3]
                if not near or not mine:
                    continue
                hits = [w for w in mine if difflib.get_close_matches(w, near, n=1, cutoff=0.8)]
                if len(hits) / len(mine) >= 0.6 and (len(hits) >= 2 or any(len(w) >= 4 for w in hits)):
                    dups.setdefault(pno, []).append((r.x0 + 1, r.y0 + 1, r.x1 - 1, r.y1 - 1))
        return {"dups": dups, "scanned": scanned, "checked": limit, "total": total}
    finally:
        doc.close()


def strip_duplicates(src: Path, job: Path) -> Path:
    import pymupdf
    res = find_duplicates(src)
    if not res["dups"]:
        return src
    doc = pymupdf.open(str(src))
    try:
        for pno, rects in res["dups"].items():
            page = doc[pno]
            for r in rects:
                page.add_redact_annot(pymupdf.Rect(*r), fill=False)
            page.apply_redactions(images=0, graphics=0)
        out = job / ("cleaned_" + src.name)
        doc.save(str(out))
    finally:
        doc.close()
    return out


def analyze_pdf(src: Path):
    import pymupdf
    doc = pymupdf.open(str(src))
    try:
        if doc.needs_pass:
            return {"error": "This PDF is password protected. Password support is coming in Stage 2."}
        pages = len(doc)
        images = 0
        fonts, loose = set(), set()
        for pno in range(min(pages, 10)):
            page = doc[pno]
            images += len(page.get_images())
            for f in page.get_fonts(full=True):
                name = re.sub(r"^[A-Z]{6}\+", "", f[3] or "")
                if not name:
                    continue
                fonts.add(name)
                if f[1] == "n/a" and not name.startswith(STD_FONTS):
                    loose.add(name)
    finally:
        doc.close()
    warnings = []
    score = 100
    dup_blocks, dup_pages, scanned = 0, [], []
    try:
        res = find_duplicates(src, max_pages=3)
        dup_blocks = sum(len(v) for v in res["dups"].values())
        dup_pages = [p + 1 for p in sorted(res["dups"])]
        scanned = [p + 1 for p in res["scanned"]]
        checked = res["checked"]
    except Exception:
        checked = min(pages, 3)
        warnings.append({"level": "info", "text": "Could not check this file for overlapping text."})
    if dup_blocks:
        score -= 25
        warnings.append({"level": "warn", "text":
            "Overlapping text: " + str(dup_blocks) + " text block(s) on page " + ", ".join(map(str, dup_pages)) +
            " are also printed inside the page's background image, so Word will show them twice."})
    if scanned:
        score -= 20
        warnings.append({"level": "warn", "text":
            "Page " + ", ".join(map(str, scanned)) + " looks scanned (image only). It will convert as a picture; OCR conversion is planned for Stage 2."})
    if loose:
        score -= min(15, 5 * len(loose))
        warnings.append({"level": "info", "text":
            "Fonts not embedded in the PDF: " + ", ".join(sorted(loose)[:8]) + ". Word uses the same font if installed, otherwise a close match."})
    if not warnings:
        warnings.append({"level": "info", "text": "No conversion issues found."})
    return {"pages": pages, "checked": checked, "images": images, "fonts": sorted(fonts)[:12],
            "not_embedded": sorted(loose), "duplicate_blocks": dup_blocks, "duplicate_pages": dup_pages,
            "scanned_pages": scanned, "score": max(score, 40), "warnings": warnings}


@app.post("/api/analyze")
def analyze(file: UploadFile = File(...)):
    job = WORK / uuid.uuid4().hex
    job.mkdir()
    try:
        src = job / Path(file.filename).name
        with open(src, "wb") as f:
            shutil.copyfileobj(file.file, f)
        if src.suffix.lower() != ".pdf":
            return {"supported": False}
        try:
            return analyze_pdf(src)
        except Exception as e:
            return {"error": "Could not read this PDF (" + type(e).__name__ + ")."}
    finally:
        shutil.rmtree(job, ignore_errors=True)


@app.post("/api/convert")
def convert(file: UploadFile = File(...), target: str = Form(...), dedupe: str = Form("0")):
    job = WORK / uuid.uuid4().hex
    job.mkdir()
    src = job / Path(file.filename).name
    with open(src, "wb") as f:
        shutil.copyfileobj(file.file, f)
    ext = src.suffix.lower()
    if target == "pdf" and (ext in OFFICE_EXT or ext in IMAGE_EXT):
        out = to_pdf(src, job)
    elif target == "docx" and ext == ".pdf":
        pdf_in = strip_duplicates(src, job) if dedupe == "1" else src
        out = pdf_to_docx(pdf_in, job)
        try:
            print('docx fixes (paragraphs with spaces restored, fonts renamed):', fix_docx(out, pdf_in))
        except Exception as e:
            print('docx fix skipped:', repr(e))
    else:
        raise HTTPException(400, "Unsupported conversion: " + ext + " -> " + target)
    return FileResponse(out, filename=Path(file.filename).stem + "." + target)
