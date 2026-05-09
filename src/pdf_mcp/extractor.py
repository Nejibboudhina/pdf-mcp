"""
PDF extraction utilities using PyMuPDF.
"""

import difflib
import logging
import os
import re
import sys
import typing
import unicodedata
import warnings
from pathlib import Path
from typing import Any

# Suppress PyMuPDF/SWIG DeprecationWarnings (upstream issue, not actionable).
# Python-level filter handles import-time warnings.
warnings.filterwarnings(
    "ignore",
    category=DeprecationWarning,
    message="builtin type.*[Ss]wig.*has no __module__ attribute",
)


# C-level SWIG warnings emitted during interpreter shutdown bypass Python's
# warning filters and write directly to stderr. Wrap stderr to catch those.
class _StderrSwigFilter:
    __slots__ = ("_stream",)

    def __init__(self, stream: typing.TextIO) -> None:
        self._stream = stream

    def write(self, msg: str) -> int:
        if "DeprecationWarning" in msg and "swig" in msg.lower():
            return len(msg)
        return self._stream.write(msg)

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


sys.stderr = _StderrSwigFilter(sys.stderr)  # type: ignore[assignment]

import pymupdf  # noqa: E402

logger = logging.getLogger(__name__)


def parse_page_range(pages: str | list[int] | None, total_pages: int) -> list[int]:
    """
    Parse page specification into list of 0-indexed page numbers.

    Args:
        pages: Page specification:
            - None: all pages
            - list[int]: explicit page numbers (1-indexed)
            - str: range like "1-5,10,15-20" (1-indexed)
        total_pages: Total number of pages in document

    Returns:
        List of 0-indexed page numbers

    Examples:
        >>> parse_page_range(None, 10)
        [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
        >>> parse_page_range([1, 5, 10], 10)
        [0, 4, 9]
        >>> parse_page_range("1-3,5,8-10", 10)
        [0, 1, 2, 4, 7, 8, 9]
    """
    if pages is None:
        return list(range(total_pages))

    if isinstance(pages, list):
        # Convert 1-indexed to 0-indexed
        return [p - 1 for p in pages if 1 <= p <= total_pages]

    # Parse string format like "1-5,10,15-20"
    result = []
    parts = re.split(r"[,\s]+", pages.strip())

    for part in parts:
        part = part.strip()
        if not part:
            continue

        if "-" in part:
            # Range: "1-5" or "10-20"
            match = re.match(r"(\d+)\s*-\s*(\d+)", part)
            if match:
                start, end = int(match.group(1)), int(match.group(2))
                # Convert to 0-indexed and clamp to valid range
                for p in range(start - 1, end):
                    if 0 <= p < total_pages:
                        result.append(p)
        else:
            # Single page: "5"
            try:
                p = int(part) - 1  # Convert to 0-indexed
                if 0 <= p < total_pages:
                    result.append(p)
            except ValueError:
                continue

    # Remove duplicates while preserving order
    seen = set()
    unique_result = []
    for p in result:
        if p not in seen:
            seen.add(p)
            unique_result.append(p)

    return unique_result


def extract_text_from_page(page: Any, sort_by_position: bool = True) -> str:
    """
    Extract text from a PDF page.

    Args:
        page: PyMuPDF page object
        sort_by_position: If True, sort text blocks by Y-coordinate for reading order

    Returns:
        Extracted text content
    """
    if sort_by_position:
        # Get text with position information
        blocks = page.get_text("blocks", sort=True)

        # blocks format: (x0, y0, x1, y1, "text", block_no, block_type)
        # block_type: 0 = text, 1 = image
        text_blocks = [block[4] for block in blocks if block[6] == 0]

        return "\n\n".join(text_blocks)
    else:
        return str(page.get_text())


def extract_text_with_coordinates(page: Any) -> list[dict[str, Any]]:
    """
    Extract text with Y-coordinate information for content ordering.

    Args:
        page: PyMuPDF page object

    Returns:
        List of content blocks with type, text, and position
    """
    blocks = page.get_text("dict")["blocks"]

    content = []
    for block in blocks:
        if block["type"] == 0:  # Text block
            # Extract text from spans
            text_parts = []
            for line in block["lines"]:
                line_text = ""
                for span in line["spans"]:
                    line_text += span["text"]
                text_parts.append(line_text)

            text = "\n".join(text_parts)
            if text.strip():
                content.append(
                    {
                        "type": "text",
                        "text": text,
                        "y": block["bbox"][1],  # Top Y coordinate
                        "bbox": block["bbox"],
                    }
                )
        elif block["type"] == 1:  # Image block
            content.append(
                {
                    "type": "image_placeholder",
                    "y": block["bbox"][1],
                    "bbox": block["bbox"],
                }
            )

    # Sort by Y coordinate for natural reading order
    content.sort(key=lambda x: x["y"])

    return content


def extract_images_from_page(
    doc: pymupdf.Document,
    page_num: int,
    output_dir: Path | None = None,
    pdf_hash: str = "",
) -> list[dict[str, Any]]:
    """
    Extract images from a PDF page as PNG files saved to disk.

    Args:
        doc: PyMuPDF document object
        page_num: Page number (0-indexed)
        output_dir: Directory to save PNG files
        pdf_hash: Hash prefix for deterministic filenames

    Returns:
        List of image dicts with width, height, format, path, size_bytes
    """
    page = doc[page_num]
    images = []

    image_list = page.get_images(full=True)

    for img_index, img_info in enumerate(image_list):
        xref = img_info[0]

        try:
            # Extract image as Pixmap
            pix = pymupdf.Pixmap(doc, xref)

            # Handle CMYK images
            if pix.n - pix.alpha > 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)

            # Determine color format
            if pix.n == 1:
                color_format = "grayscale"
            elif pix.n == 3:
                color_format = "rgb"
            elif pix.n == 4:
                color_format = "rgba"
            else:
                color_format = "unknown"

            # Save to disk
            assert output_dir is not None
            file_name = f"{pdf_hash}_p{page_num}_i{img_index}.png"
            file_path = output_dir / file_name
            try:
                pix.save(str(file_path))
                os.chmod(str(file_path), 0o600)
            except Exception as e:
                try:
                    file_path.unlink(missing_ok=True)
                except Exception:
                    pass
                logger.warning(
                    "Failed to save image %d from page %d: %s",
                    img_index,
                    page_num,
                    e,
                )
                continue

            images.append(
                {
                    "page": page_num + 1,  # 1-indexed for output
                    "index": img_index,
                    "width": pix.width,
                    "height": pix.height,
                    "format": color_format,
                    "path": str(file_path),
                    "size_bytes": file_path.stat().st_size,
                }
            )

        except (ValueError, RuntimeError, KeyError) as e:
            # Skip problematic images but log the issue
            logger.warning(
                "Failed to extract image %d from page %d: %s", img_index, page_num, e
            )
            continue

    return images


def render_page_as_png(
    doc: pymupdf.Document,
    page_num: int,
    output_dir: Path,
    pdf_hash: str,
    dpi: int = 200,
) -> dict[str, Any]:
    """
    Render a PDF page as a PNG file.

    Args:
        doc: PyMuPDF document object
        page_num: Page number (0-indexed)
        output_dir: Directory to save the PNG
        pdf_hash: Hash prefix for deterministic filenames
        dpi: Render resolution (default 200)

    Returns:
        Dict with file_path_on_disk, size_bytes, width, height
    """
    page = doc[page_num]
    pix = page.get_pixmap(dpi=dpi)

    file_name = f"{pdf_hash}_p{page_num}_render_{dpi}dpi.png"
    file_path = output_dir / file_name
    try:
        pix.save(str(file_path))
        os.chmod(str(file_path), 0o600)
    except Exception as e:
        try:
            file_path.unlink(missing_ok=True)
        except Exception:
            pass
        logger.warning("Failed to save render for page %d: %s", page_num, e)
        raise

    return {
        "file_path_on_disk": str(file_path),
        "size_bytes": file_path.stat().st_size,
        "width": pix.width,
        "height": pix.height,
    }


def check_tesseract_available() -> None:
    """
    Verify Tesseract binary is on PATH.

    Raises:
        RuntimeError: If tesseract binary is not found or returns non-zero.
    """
    import subprocess

    try:
        subprocess.run(
            ["tesseract", "--version"],
            capture_output=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise RuntimeError(
            "Tesseract not found. Install with: "
            "brew install tesseract (macOS) / "
            "apt install tesseract-ocr (Linux). "
            "See https://tesseract-ocr.github.io/tessdoc/Installation.html. "
            "If OCR returns empty for a page with visible text, also verify "
            "the language pack: tesseract --list-langs"
        ) from exc


def ocr_page(
    doc: pymupdf.Document,
    page_num: int,
    lang: str = "eng",
    dpi: int = 300,
) -> str:
    """
    OCR a PDF page using PyMuPDF's built-in Tesseract binding.

    Args:
        doc: PyMuPDF document object
        page_num: Page number (0-indexed)
        lang: Tesseract language code (default 'eng')
        dpi: Internal render DPI for OCR (fixed at 300 for v1; not user-configurable
             to keep the surface minimal — expose as parameter in a future release
             if user feedback demands finer control)

    Returns:
        Extracted text string (empty string if OCR produces nothing)
    """
    page = doc[page_num]
    textpage = page.get_textpage_ocr(language=lang, dpi=dpi)
    return str(page.get_text(textpage=textpage))


def extract_tables_from_page(page: Any) -> list[dict[str, Any]]:
    """
    Extract tables from a PDF page using PyMuPDF's table finder.

    Requires visible line borders to detect table structure.
    Pages without detectable tables return an empty list.

    Args:
        page: PyMuPDF page object

    Returns:
        List of table dicts, each with:
        - index: 0-based table index on this page
        - bbox: [x0, y0, x1, y1] bounding box
        - row_count: total rows including header (equals 1 + len(rows))
        - col_count: number of columns
        - header: list of header cell strings (first row)
        - rows: list of data rows (excludes header); each row is a list of cell strings
    """
    tables = []
    try:
        found = page.find_tables()
        for i, table in enumerate(found.tables):
            extracted = table.extract()
            if not extracted:
                continue
            header = [str(cell) if cell is not None else "" for cell in extracted[0]]
            rows = [
                [str(cell) if cell is not None else "" for cell in row]
                for row in extracted[1:]
            ]
            tables.append(
                {
                    "index": i,
                    "bbox": list(table.bbox),
                    "row_count": len(extracted),
                    "col_count": len(extracted[0]),
                    "header": header,
                    "rows": rows,
                }
            )
    except Exception as e:
        logger.warning("Failed to extract tables from page: %s", e)
    return tables


def extract_metadata(doc: pymupdf.Document) -> dict[str, Any]:
    """
    Extract metadata from PDF document.

    Args:
        doc: PyMuPDF document object

    Returns:
        Metadata dict with author, title, subject, etc.
    """
    meta = doc.metadata or {}

    return {
        "title": meta.get("title", ""),
        "author": meta.get("author", ""),
        "subject": meta.get("subject", ""),
        "keywords": meta.get("keywords", ""),
        "creator": meta.get("creator", ""),
        "producer": meta.get("producer", ""),
        "creation_date": meta.get("creationDate", ""),
        "modification_date": meta.get("modDate", ""),
        "format": meta.get("format", ""),
        "encryption": meta.get("encryption", ""),
    }


def extract_toc(doc: pymupdf.Document) -> list[dict[str, Any]]:
    """
    Extract table of contents from PDF document.

    Args:
        doc: PyMuPDF document object

    Returns:
        List of TOC entries with level, title, page
    """
    toc = doc.get_toc()

    return [
        {
            "level": entry[0],
            "title": entry[1],
            "page": entry[2],
        }
        for entry in toc
    ]


def estimate_tokens(text: str) -> int:
    """
    Estimate token count for text (rough approximation).

    Uses ~4 characters per token as rough estimate.

    Args:
        text: Input text

    Returns:
        Estimated token count
    """
    return len(text) // 4


def chunk_text(
    text: str, max_tokens: int = 4000, overlap_tokens: int = 200
) -> list[dict[str, Any]]:
    """
    Split text into chunks with overlap.

    Args:
        text: Input text
        max_tokens: Maximum tokens per chunk
        overlap_tokens: Overlap tokens between chunks

    Returns:
        List of chunk dicts with text, start_char, end_char, estimated_tokens
    """
    max_chars = max_tokens * 4
    overlap_chars = overlap_tokens * 4

    chunks = []
    start = 0
    chunk_index = 0

    while start < len(text):
        end = min(start + max_chars, len(text))

        # Try to break at sentence boundary
        if end < len(text):
            # Look for sentence end (.!?) followed by space or newline
            search_start = max(start + max_chars - 500, start)
            last_sentence = -1

            for i in range(end - 1, search_start, -1):
                if text[i] in ".!?" and (i + 1 >= len(text) or text[i + 1] in " \n\t"):
                    last_sentence = i + 1
                    break

            if last_sentence > start:
                end = last_sentence

        chunk_text = text[start:end]

        chunks.append(
            {
                "chunk_index": chunk_index,
                "text": chunk_text,
                "start_char": start,
                "end_char": end,
                "estimated_tokens": estimate_tokens(chunk_text),
            }
        )

        chunk_index += 1
        start = end - overlap_chars if end < len(text) else end

    return chunks


# --- Arabic normalization helpers ----------------------------------------

# Letter-to-letter substitutions that preserve string length. Used by
# both _normalize_arabic_with_map and direct callers. Doesn't touch
# combining marks (those are handled separately, since they're dropped).
_ARABIC_LETTER_MAP = {
    # Alef variants -> plain alef
    "أ": "ا",  # أ
    "إ": "ا",  # إ
    "آ": "ا",  # آ
    "ٱ": "ا",  # ٱ
    "ٲ": "ا",  # ٲ
    "ٳ": "ا",  # ٳ
    # Alef maksura -> yaa (matches typical OCR variants of word endings)
    "ى": "ي",  # ى -> ي
    # Persian / Urdu yaa -> Arabic yaa
    "ی": "ي",  # ی -> ي
    # Persian kaf -> Arabic kaf
    "ک": "ك",  # ک -> ك
}


def _normalize_arabic_with_map(text: str) -> tuple[str, list[int]]:
    """
    Apply Arabic-aware text normalization that survives OCR variability.

    Operations:
      1. Drop combining marks (tashkeel / harakat: ُ ِ َ ّ ْ ٌ ٍ ً etc.)
      2. Drop tatweel (ـ, the elongation character)
      3. Map alef variants (أ إ آ ٱ ٲ ٳ) -> ا
      4. Map alef maksura (ى) and Persian yaa (ی) -> arabic yaa (ي)
      5. Map Persian kaf (ک) -> Arabic kaf (ك)

    Non-Arabic characters pass through unchanged. Latin/Cyrillic/CJK
    queries are unaffected.

    Returns (normalized_text, position_map) where position_map[i] is
    the index in the *original* text of the character at index i in
    the normalized text. This lets a search that matches in normalized
    space recover the correct excerpt slice from the original text.
    """
    out: list[str] = []
    positions: list[int] = []
    for i, c in enumerate(text):
        if unicodedata.category(c) == "Mn":
            # Combining mark (diacritic / harakat) — drop entirely.
            continue
        if c == "ـ":
            # Tatweel — drop entirely.
            continue
        out.append(_ARABIC_LETTER_MAP.get(c, c))
        positions.append(i)
    return "".join(out), positions


def normalize_arabic_text(text: str) -> str:
    """Convenience wrapper returning only the normalized text."""
    return _normalize_arabic_with_map(text)[0]


def has_arabic_text(text: str) -> bool:
    """
    True if `text` contains any character in the Arabic Unicode block
    (U+0600..U+06FF) or its supplement / extended ranges.

    Used to opt into Arabic-aware keyword search automatically — Latin
    queries don't pay the normalization cost and continue to use FTS5.
    """
    if not isinstance(text, str):
        return False
    for c in text:
        cp = ord(c)
        # Arabic + Arabic Supplement + Arabic Extended-A + Presentation Forms
        if (
            0x0600 <= cp <= 0x06FF
            or 0x0750 <= cp <= 0x077F
            or 0x08A0 <= cp <= 0x08FF
            or 0xFB50 <= cp <= 0xFDFF
            or 0xFE70 <= cp <= 0xFEFF
        ):
            return True
    return False


# Cap unified_diff output size so a fully-different 1000-page pair
# doesn't blow the MCP response budget. Override via PDF_MCP_DIFF_MAX_LINES.
DEFAULT_MAX_DIFF_LINES = 10000


def _max_diff_lines() -> int:
    val = os.environ.get("PDF_MCP_DIFF_MAX_LINES")
    if val:
        try:
            return max(100, int(val))
        except ValueError:
            pass
    return DEFAULT_MAX_DIFF_LINES


def diff_pdf_texts(
    text_a: str,
    text_b: str,
    label_a: str = "a",
    label_b: str = "b",
    context_lines: int = 3,
    ignore_whitespace: bool = False,
) -> dict[str, Any]:
    """
    Compute a unified text diff between two PDF text extracts.

    Pure function — no I/O, no path resolution. Used by the pdf_diff MCP
    tool which handles file reading.

    Args:
        text_a, text_b: extracted text content of each PDF.
        label_a, label_b: header labels (typically the basename of each
            PDF) shown in the unified-diff "---" / "+++" lines.
        context_lines: lines of context shown around each hunk (passed
            to difflib.unified_diff `n=`).
        ignore_whitespace: if True, both inputs are stripped of leading/
            trailing whitespace per line and empty lines are dropped
            before diffing. Useful when comparing two PDFs where the
            only differences are layout-driven (extra blank lines,
            indentation tweaks).

    Returns:
        lines_a, lines_b: line counts of each input after preprocessing.
        added, removed: count of "+" and "-" lines in the diff (header
            "+++" / "---" excluded).
        similarity_ratio: difflib.SequenceMatcher ratio in [0.0, 1.0].
            1.0 = identical, 0.0 = no overlap.
        is_identical: bool, true iff both `added` and `removed` are 0.
        unified_diff: the diff text, capped at `PDF_MCP_DIFF_MAX_LINES`
            (default 10000) lines.
        truncated: true iff the diff was capped.
    """
    if ignore_whitespace:
        text_a = "\n".join(
            line.strip() for line in text_a.splitlines() if line.strip()
        )
        text_b = "\n".join(
            line.strip() for line in text_b.splitlines() if line.strip()
        )

    a_lines = text_a.splitlines()
    b_lines = text_b.splitlines()

    cap = _max_diff_lines()
    diff_lines: list[str] = []
    truncated = False
    diff_iter = difflib.unified_diff(
        a_lines,
        b_lines,
        fromfile=label_a,
        tofile=label_b,
        n=context_lines,
        lineterm="",
    )
    for i, line in enumerate(diff_iter):
        if i >= cap:
            truncated = True
            break
        diff_lines.append(line)

    added = sum(
        1 for l in diff_lines if l.startswith("+") and not l.startswith("+++")
    )
    removed = sum(
        1 for l in diff_lines if l.startswith("-") and not l.startswith("---")
    )
    similarity = difflib.SequenceMatcher(None, a_lines, b_lines).ratio()

    return {
        "lines_a": len(a_lines),
        "lines_b": len(b_lines),
        "added": added,
        "removed": removed,
        "similarity_ratio": round(similarity, 4),
        "is_identical": added == 0 and removed == 0,
        "unified_diff": "\n".join(diff_lines),
        "truncated": truncated,
        "context_lines": context_lines,
        "ignore_whitespace": ignore_whitespace,
    }
