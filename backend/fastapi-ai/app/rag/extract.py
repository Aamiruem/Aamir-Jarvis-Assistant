"""Text out of uploaded files, for the knowledge base.

Office files (Word, PowerPoint) are zip archives of XML, so their text is read directly, without
extra packages. Rows of a table become "Column: value" lines, so a passage found by search still
says what each number means.
"""
import csv
import html
import io
import re
import zipfile

DOCUMENTS = (".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".tsv", ".html", ".htm")
PLAIN = (".txt", ".md", ".json", ".log", ".xml", ".yaml", ".yml", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".cpp", ".cs", ".go", ".rs", ".php", ".rb", ".sql", ".css", ".sh")
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
SUPPORTED = (*DOCUMENTS, *PLAIN, *IMAGES)

MAX_TEXT = 500_000  # characters kept per file
MAX_ROWS = 5_000  # table rows kept per sheet
MAX_UNZIPPED = 200 * 1024 * 1024  # a small archive that unpacks to more than this is refused


class ExtractError(ValueError):
    pass


def extension(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot >= 0 else ""


def _zip(data: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ExtractError("This file is damaged, or it isn't really an Office file.")
    if sum(i.file_size for i in archive.infolist()) > MAX_UNZIPPED:
        raise ExtractError("This file unpacks to too much data to read safely.")
    return archive


def _xml_text(xml: str, paragraph: str, piece: str) -> str:
    """The text of an Office XML part: `piece` tags joined, one line per `paragraph` tag."""
    lines = []
    for block in re.findall(rf"<{paragraph}[ >].*?</{paragraph}>", xml, re.S):
        block = re.sub(r"<w:tab/>|<w:br/>|<a:br/>", " ", block)
        line = html.unescape("".join(re.findall(rf"<{piece}(?: [^>]*)?>([^<]*)</{piece}>", block))).strip()
        if line:
            lines.append(line)
    return "\n\n".join(lines)


def _docx(data: bytes) -> str:
    archive = _zip(data)
    if "word/document.xml" not in archive.namelist():
        raise ExtractError("This Word file has no readable text.")
    return _xml_text(archive.read("word/document.xml").decode("utf-8", "ignore"), "w:p", "w:t")


def _pptx(data: bytes) -> str:
    archive = _zip(data)
    slides = sorted((n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n).group()))
    texts = [_xml_text(archive.read(n).decode("utf-8", "ignore"), "a:p", "a:t") for n in slides]
    return "\n\n".join(f"Slide {i}:\n{t}" for i, t in enumerate(texts, 1) if t)


def rows_to_text(rows, name: str = "") -> str:
    """Table rows as labelled lines, one paragraph per row. The first non-empty row is the header."""
    header, out = None, []
    for row in rows:
        cells = ["" if v is None else str(v).strip() for v in row]
        if not any(cells):
            continue
        if header is None:
            header = cells
            continue
        out.append(" | ".join(f"{header[i] if i < len(header) and header[i] else f'Column {i + 1}'}: {v}" for i, v in enumerate(cells) if v))
        if len(out) >= MAX_ROWS:
            out.append(f"(Only the first {MAX_ROWS} rows were read.)")
            break
    if header and not out:
        out = [" | ".join(c for c in header if c)]
    return (f"Sheet {name}:\n\n" if name and out else "") + "\n\n".join(out)


def _xlsx(data: bytes) -> str:
    _zip(data)
    try:
        import openpyxl
    except ImportError:
        raise ExtractError("Reading Excel files needs the openpyxl package: run \"pip install -r requirements.txt\" in backend/fastapi-ai.")
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ExtractError("This Excel file couldn't be opened. Save it again as .xlsx, without a password.")
    return "\n\n".join(t for t in (rows_to_text(s.iter_rows(values_only=True), s.title) for s in book.worksheets) if t)


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        return "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception:
        raise ExtractError("This PDF couldn't be read. It may be damaged or protected with a password.")


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "ignore")
    return data.decode("utf-8-sig", "ignore")


def extract_text(filename: str, data: bytes) -> str:
    """The text of a document (not images: those need the AI, see routers/rag.py)."""
    ext = extension(filename)
    if ext == ".pdf":
        text = _pdf(data)
    elif ext == ".docx":
        text = _docx(data)
    elif ext == ".pptx":
        text = _pptx(data)
    elif ext == ".xlsx":
        text = _xlsx(data)
    elif ext in (".csv", ".tsv"):
        raw = _decode(data)
        try:
            delimiter = "\t" if ext == ".tsv" else csv.Sniffer().sniff(raw[:5000], ",;\t|").delimiter
        except csv.Error:
            delimiter = ","
        try:
            text = rows_to_text(csv.reader(io.StringIO(raw), delimiter=delimiter))
        except csv.Error:
            raise ExtractError("This CSV file couldn't be read as a table.")
    elif ext in (".html", ".htm"):
        from app.rag.webpage import html_to_text

        text = html_to_text(_decode(data))[1]
    else:
        text = _decode(data)
    return text[:MAX_TEXT]
