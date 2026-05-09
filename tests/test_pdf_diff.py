"""Tests for diff_pdf_texts (pure function) + pdf_diff MCP tool."""

import pymupdf
import pytest

from pdf_mcp.extractor import diff_pdf_texts


# --- Pure function -------------------------------------------------------

class TestDiffPdfTexts:
    def test_identical_inputs(self):
        text = "line one\nline two\nline three"
        result = diff_pdf_texts(text, text)
        assert result["is_identical"] is True
        assert result["added"] == 0
        assert result["removed"] == 0
        assert result["similarity_ratio"] == 1.0
        assert result["unified_diff"] == ""

    def test_added_line(self):
        a = "line one\nline two"
        b = "line one\nline two\nline three"
        result = diff_pdf_texts(a, b)
        assert result["is_identical"] is False
        assert result["added"] == 1
        assert result["removed"] == 0
        assert result["lines_a"] == 2
        assert result["lines_b"] == 3
        assert "line three" in result["unified_diff"]

    def test_removed_line(self):
        a = "line one\nline two\nline three"
        b = "line one\nline two"
        result = diff_pdf_texts(a, b)
        assert result["added"] == 0
        assert result["removed"] == 1

    def test_modified_line(self):
        a = "line one\nold value\nline three"
        b = "line one\nnew value\nline three"
        result = diff_pdf_texts(a, b)
        assert result["added"] == 1
        assert result["removed"] == 1

    def test_label_in_header(self):
        result = diff_pdf_texts("a", "b", label_a="orig.pdf", label_b="rev.pdf")
        assert "orig.pdf" in result["unified_diff"]
        assert "rev.pdf" in result["unified_diff"]

    def test_ignore_whitespace_drops_empty_lines(self):
        a = "line one\n\n\nline two"
        b = "line one\nline two"
        # Without ignore_whitespace they differ.
        r1 = diff_pdf_texts(a, b, ignore_whitespace=False)
        assert r1["is_identical"] is False
        # With ignore_whitespace the empty lines disappear -> identical.
        r2 = diff_pdf_texts(a, b, ignore_whitespace=True)
        assert r2["is_identical"] is True

    def test_ignore_whitespace_strips_indent(self):
        a = "  hello\n  world"
        b = "hello\nworld"
        r1 = diff_pdf_texts(a, b, ignore_whitespace=False)
        assert r1["is_identical"] is False
        r2 = diff_pdf_texts(a, b, ignore_whitespace=True)
        assert r2["is_identical"] is True

    def test_similarity_ratio_zero_for_disjoint(self):
        result = diff_pdf_texts("aaaa\nbbbb", "ZZZZ\nYYYY")
        assert result["similarity_ratio"] == 0.0

    def test_similarity_ratio_high_for_close(self):
        a = "alpha\nbeta\ngamma\ndelta\nepsilon"
        b = "alpha\nbeta\ngamma\ndelta\nzeta"
        result = diff_pdf_texts(a, b)
        assert result["similarity_ratio"] >= 0.7

    def test_truncation_when_huge_diff(self, monkeypatch):
        # _max_diff_lines() floors at 100 to avoid useless caps; pick
        # 200 so we exercise the truncation path with a meaningful gap.
        monkeypatch.setenv("PDF_MCP_DIFF_MAX_LINES", "200")
        a = "\n".join(f"only_a_{i}" for i in range(500))
        b = "\n".join(f"only_b_{i}" for i in range(500))
        result = diff_pdf_texts(a, b)
        assert result["truncated"] is True
        assert len(result["unified_diff"].splitlines()) <= 200

    def test_no_truncation_for_small_diff(self):
        result = diff_pdf_texts("hello", "world")
        assert result["truncated"] is False

    def test_context_lines_param_in_result(self):
        result = diff_pdf_texts("a", "b", context_lines=7)
        assert result["context_lines"] == 7

    def test_handles_arabic_text(self):
        a = "حكم محكمة الناحية\nعدد 143 لسنة 2021"
        b = "حكم محكمة الناحية\nعدد 143 لسنة 2021\nقرار الإصلاح"
        result = diff_pdf_texts(a, b)
        assert result["added"] == 1
        assert "قرار الإصلاح" in result["unified_diff"]


# --- End-to-end via the MCP tool -----------------------------------------


@pytest.fixture
def two_distinct_pdfs(tmp_path):
    """Two minimal PDFs differing by one line."""
    a = tmp_path / "version_a.pdf"
    b = tmp_path / "version_b.pdf"

    doc_a = pymupdf.open()
    page = doc_a.new_page()
    page.insert_text((50, 50), "Original judgment text\nLine two\nLine three")
    doc_a.save(str(a))
    doc_a.close()

    doc_b = pymupdf.open()
    page = doc_b.new_page()
    page.insert_text(
        (50, 50),
        "Original judgment text\nLine two CORRECTED\nLine three",
    )
    doc_b.save(str(b))
    doc_b.close()
    return str(a), str(b)


@pytest.fixture
def identical_pdf_pair(tmp_path):
    a = tmp_path / "same_a.pdf"
    b = tmp_path / "same_b.pdf"
    for path in (a, b):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((50, 50), "Same content here\nNothing changes")
        doc.save(str(path))
        doc.close()
    return str(a), str(b)


class TestPdfDiffTool:
    def test_basic_diff(self, two_distinct_pdfs, monkeypatch):
        # Reach into server to call the underlying handler. We bypass
        # the FastMCP wrapper by calling the same logic the tool wraps.
        from pdf_mcp.server import pdf_diff

        a, b = two_distinct_pdfs
        result = pdf_diff(source_a=a, source_b=b)
        assert result["is_identical"] is False
        assert result["added"] >= 1
        assert result["removed"] >= 1
        assert "CORRECTED" in result["unified_diff"]
        assert result["source_a"].endswith("version_a.pdf")
        assert result["source_b"].endswith("version_b.pdf")

    def test_identical_pdfs(self, identical_pdf_pair):
        from pdf_mcp.server import pdf_diff

        a, b = identical_pdf_pair
        result = pdf_diff(source_a=a, source_b=b)
        assert result["is_identical"] is True
        assert result["added"] == 0
        assert result["removed"] == 0

    def test_windows_path_translated(self, two_distinct_pdfs):
        # Smoke test that Windows-form paths flow through _resolve_path.
        # We pass POSIX here (no /mnt/c), but verify the tool doesn't
        # crash on a path that goes through the same translation.
        from pdf_mcp.server import pdf_diff

        a, b = two_distinct_pdfs
        result = pdf_diff(source_a=a, source_b=b)
        assert "source_a" in result
        assert "source_b" in result

    def test_context_lines_threaded_through(self, two_distinct_pdfs):
        from pdf_mcp.server import pdf_diff

        a, b = two_distinct_pdfs
        result = pdf_diff(source_a=a, source_b=b, context_lines=5)
        assert result["context_lines"] == 5
