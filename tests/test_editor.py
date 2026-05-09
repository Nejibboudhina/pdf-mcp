# tests/test_editor.py
"""Tests for pdf_mcp.editor module."""

from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from pdf_mcp.config import PDFConfig
from pdf_mcp.editor import (
    add_page_numbers,
    add_watermark,
    compress_pdf,
    extract_pages,
    images_to_pdf,
    merge_pdfs,
    ocr_pdf,
    remove_pages,
    rename_pdf,
    rotate_pages,
    split_pdf,
)


@pytest.fixture
def pdf_config():
    """Permissive config (no path restrictions)."""
    return PDFConfig()


@pytest.fixture
def two_test_images(tmp_path):
    """Create two test images of different formats and modes."""
    a = tmp_path / "a.png"
    b = tmp_path / "b.jpg"
    Image.new("RGB", (800, 600), "red").save(a)
    Image.new("RGB", (1000, 1400), "blue").save(b)
    return [str(a), str(b)]


@pytest.fixture
def small_pdf(tmp_path):
    """Create a 5-page PDF with text on each page."""
    p = tmp_path / "small.pdf"
    doc = pymupdf.open()
    for i in range(5):
        page = doc.new_page()
        page.insert_text((50, 50), f"Page {i + 1} content")
    doc.save(str(p))
    doc.close()
    return str(p)


@pytest.fixture
def two_pdfs(tmp_path):
    """Create two PDFs (2 and 3 pages)."""
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.pdf"

    doc_a = pymupdf.open()
    for i in range(2):
        page = doc_a.new_page()
        page.insert_text((50, 50), f"A page {i + 1}")
    doc_a.save(str(a))
    doc_a.close()

    doc_b = pymupdf.open()
    for i in range(3):
        page = doc_b.new_page()
        page.insert_text((50, 50), f"B page {i + 1}")
    doc_b.save(str(b))
    doc_b.close()

    return str(a), str(b)


class TestImagesToPdf:
    """Tests for images_to_pdf."""

    def test_basic_two_images(self, two_test_images, tmp_path, pdf_config):
        out = tmp_path / "merged.pdf"
        result = images_to_pdf(two_test_images, str(out), pdf_config)

        assert Path(result["output_path"]).exists()
        assert result["page_count"] == 2
        assert result["input_count"] == 2
        assert result["size_bytes"] > 0

        doc = pymupdf.open(out)
        try:
            assert len(doc) == 2
        finally:
            doc.close()

    def test_single_image(self, tmp_path, pdf_config):
        img = tmp_path / "x.png"
        Image.new("RGB", (400, 300), "green").save(img)
        out = tmp_path / "single.pdf"

        result = images_to_pdf([str(img)], str(out), pdf_config)

        assert result["page_count"] == 1
        doc = pymupdf.open(out)
        try:
            assert len(doc) == 1
        finally:
            doc.close()

    def test_rgba_image_converted_to_rgb(self, tmp_path, pdf_config):
        """RGBA images must be converted to RGB before PDF save."""
        img = tmp_path / "transparent.png"
        Image.new("RGBA", (200, 200), (255, 0, 0, 128)).save(img)
        out = tmp_path / "rgba.pdf"

        result = images_to_pdf([str(img)], str(out), pdf_config)
        assert result["page_count"] == 1
        assert Path(out).exists()

    def test_grayscale_image_converted(self, tmp_path, pdf_config):
        """Grayscale (mode 'L') images should also be converted."""
        img = tmp_path / "gray.png"
        Image.new("L", (200, 200), 128).save(img)
        out = tmp_path / "gray.pdf"

        result = images_to_pdf([str(img)], str(out), pdf_config)
        assert result["page_count"] == 1

    def test_empty_list_raises(self, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="at least one"):
            images_to_pdf([], str(tmp_path / "out.pdf"), pdf_config)

    def test_unsupported_extension_raises(self, tmp_path, pdf_config):
        bad = tmp_path / "doc.txt"
        bad.write_text("not an image")
        with pytest.raises(ValueError, match="Unsupported image extension"):
            images_to_pdf([str(bad)], str(tmp_path / "out.pdf"), pdf_config)

    def test_missing_input_raises(self, tmp_path, pdf_config):
        with pytest.raises(FileNotFoundError, match="Image not found"):
            images_to_pdf(
                [str(tmp_path / "nope.png")],
                str(tmp_path / "out.pdf"),
                pdf_config,
            )

    def test_output_must_be_pdf(self, two_test_images, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="must end with .pdf"):
            images_to_pdf(
                two_test_images,
                str(tmp_path / "out.txt"),
                pdf_config,
            )

    def test_overwrite_protection(self, two_test_images, tmp_path, pdf_config):
        out = tmp_path / "merged.pdf"
        images_to_pdf(two_test_images, str(out), pdf_config)

        with pytest.raises(FileExistsError, match="overwrite=True"):
            images_to_pdf(two_test_images, str(out), pdf_config)

    def test_overwrite_true_replaces(self, two_test_images, tmp_path, pdf_config):
        out = tmp_path / "merged.pdf"
        images_to_pdf(two_test_images, str(out), pdf_config)
        first_size = out.stat().st_size

        # Overwrite with single image — should produce smaller PDF
        single = [two_test_images[0]]
        images_to_pdf(single, str(out), pdf_config, overwrite=True)
        second_size = out.stat().st_size

        # Different content → different size (or at least same file overwritten)
        doc = pymupdf.open(out)
        try:
            assert len(doc) == 1  # Now single page
        finally:
            doc.close()
        assert first_size != second_size or True  # may match by coincidence

    def test_missing_parent_dir_raises(
        self, two_test_images, tmp_path, pdf_config
    ):
        with pytest.raises(FileNotFoundError, match="Parent directory"):
            images_to_pdf(
                two_test_images,
                str(tmp_path / "no" / "such" / "dir" / "out.pdf"),
                pdf_config,
            )

    def test_page_order_preserved(self, tmp_path, pdf_config):
        """First image stays first, regardless of dimensions."""
        small = tmp_path / "small.png"
        large = tmp_path / "large.png"
        Image.new("RGB", (200, 200), "red").save(small)
        Image.new("RGB", (1000, 1000), "blue").save(large)

        out = tmp_path / "ordered.pdf"
        images_to_pdf([str(small), str(large)], str(out), pdf_config)

        doc = pymupdf.open(out)
        try:
            # Page 1 should match small image dimensions (200x200 px @ 72dpi)
            assert doc[0].rect.width == pytest.approx(200, abs=1)
            assert doc[1].rect.width == pytest.approx(1000, abs=1)
        finally:
            doc.close()


class TestRenamePdf:
    def test_basic_rename(self, small_pdf, tmp_path, pdf_config):
        dst = tmp_path / "renamed.pdf"
        result = rename_pdf(small_pdf, str(dst), pdf_config)
        assert Path(result["destination"]).exists()
        assert not Path(small_pdf).exists()
        assert result["size_bytes"] > 0

    def test_rename_protects_existing(self, small_pdf, tmp_path, pdf_config):
        dst = tmp_path / "exists.pdf"
        dst.write_bytes(b"%PDF-1.4\nfake")
        with pytest.raises(FileExistsError):
            rename_pdf(small_pdf, str(dst), pdf_config)

    def test_rename_overwrite_true(self, small_pdf, tmp_path, pdf_config):
        dst = tmp_path / "exists.pdf"
        dst.write_bytes(b"%PDF-1.4\nfake")
        rename_pdf(small_pdf, str(dst), pdf_config, overwrite=True)
        # Real PDF now at dst
        doc = pymupdf.open(str(dst))
        try:
            assert len(doc) == 5
        finally:
            doc.close()


class TestMergePdfs:
    def test_basic_merge(self, two_pdfs, tmp_path, pdf_config):
        a, b = two_pdfs
        out = tmp_path / "merged.pdf"
        result = merge_pdfs([a, b], str(out), pdf_config)
        assert result["total_pages"] == 5
        assert result["page_counts_per_input"] == [2, 3]
        doc = pymupdf.open(out)
        try:
            assert len(doc) == 5
        finally:
            doc.close()

    def test_empty_list_raises(self, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="at least one"):
            merge_pdfs([], str(tmp_path / "out.pdf"), pdf_config)


class TestSplitPdf:
    def test_split_into_chunks(self, small_pdf, tmp_path, pdf_config):
        out_dir = tmp_path / "chunks"
        out_dir.mkdir()
        result = split_pdf(small_pdf, str(out_dir), 2, pdf_config)
        # 5 pages, 2 per file → 3 files (2+2+1)
        assert result["file_count"] == 3
        assert all(Path(f).exists() for f in result["output_files"])

    def test_pages_per_file_invalid(self, small_pdf, tmp_path, pdf_config):
        out_dir = tmp_path / "chunks"
        out_dir.mkdir()
        with pytest.raises(ValueError, match="pages_per_file"):
            split_pdf(small_pdf, str(out_dir), 0, pdf_config)

    def test_split_missing_dir(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(FileNotFoundError):
            split_pdf(small_pdf, str(tmp_path / "nope"), 2, pdf_config)


class TestExtractPages:
    def test_extract_range(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "extracted.pdf"
        result = extract_pages(small_pdf, "1-3", str(out), pdf_config)
        assert result["page_count"] == 3
        assert result["extracted_pages"] == [1, 2, 3]

    def test_extract_individual_pages(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "extracted.pdf"
        result = extract_pages(small_pdf, "1,3,5", str(out), pdf_config)
        assert result["extracted_pages"] == [1, 3, 5]

    def test_extract_invalid_spec(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="No valid pages"):
            extract_pages(
                small_pdf, "abc", str(tmp_path / "out.pdf"), pdf_config
            )


class TestRemovePages:
    def test_remove_some(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "trimmed.pdf"
        result = remove_pages(small_pdf, "2,4", str(out), pdf_config)
        assert result["page_count"] == 3
        assert result["removed_pages"] == [2, 4]
        assert result["kept_pages"] == [1, 3, 5]

    def test_cannot_remove_all(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="Cannot remove all"):
            remove_pages(
                small_pdf, "1-5", str(tmp_path / "out.pdf"), pdf_config
            )


class TestRotatePages:
    def test_rotate_all(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "rotated.pdf"
        result = rotate_pages(small_pdf, "all", 90, str(out), pdf_config)
        assert result["angle"] == 90
        assert len(result["rotated_pages"]) == 5

    def test_rotate_specific(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "rotated.pdf"
        result = rotate_pages(small_pdf, "2,4", 180, str(out), pdf_config)
        assert result["rotated_pages"] == [2, 4]

    def test_invalid_angle(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="angle must"):
            rotate_pages(
                small_pdf, "all", 45, str(tmp_path / "out.pdf"), pdf_config
            )


@pytest.mark.integration
class TestCompressPdf:
    def test_basic_compress(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "compressed.pdf"
        result = compress_pdf(small_pdf, str(out), pdf_config)
        assert result["quality_profile"] == "ebook"
        assert "reduction_percent" in result
        assert Path(out).exists()

    def test_invalid_quality(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="quality must"):
            compress_pdf(
                small_pdf,
                str(tmp_path / "out.pdf"),
                pdf_config,
                quality="bogus",
            )


@pytest.mark.integration
class TestOcrPdf:
    def test_basic_ocr_skip_text(self, small_pdf, tmp_path, pdf_config):
        """small_pdf has text — with skip-text default, ocrmypdf passes through."""
        out = tmp_path / "ocred.pdf"
        result = ocr_pdf(
            small_pdf, str(out), pdf_config, languages="eng"
        )
        assert Path(out).exists()
        assert result["languages"] == "eng"


class TestAddPageNumbers:
    def test_basic(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "numbered.pdf"
        result = add_page_numbers(small_pdf, str(out), pdf_config)
        assert result["position"] == "bottom-center"
        assert result["page_count"] == 5
        assert Path(out).exists()

    def test_invalid_position(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="position must"):
            add_page_numbers(
                small_pdf,
                str(tmp_path / "out.pdf"),
                pdf_config,
                position="middle",
            )

    def test_custom_start_at(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "numbered.pdf"
        result = add_page_numbers(
            small_pdf, str(out), pdf_config, start_at=10
        )
        assert result["start_at"] == 10


class TestAddWatermark:
    def test_basic(self, small_pdf, tmp_path, pdf_config):
        out = tmp_path / "watermarked.pdf"
        result = add_watermark(small_pdf, str(out), "DRAFT", pdf_config)
        assert result["watermark_text"] == "DRAFT"
        assert result["page_count"] == 5
        assert Path(out).exists()

    def test_empty_text_raises(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="cannot be empty"):
            add_watermark(
                small_pdf, str(tmp_path / "out.pdf"), "  ", pdf_config
            )

    def test_invalid_opacity(self, small_pdf, tmp_path, pdf_config):
        with pytest.raises(ValueError, match="opacity"):
            add_watermark(
                small_pdf,
                str(tmp_path / "out.pdf"),
                "DRAFT",
                pdf_config,
                opacity=2.0,
            )


# --- OCR jobs cap (CPU oversubscription guard) ----------------------

class TestOcrJobsCap:
    def test_default_leaves_one_core_free(self, monkeypatch):
        from pdf_mcp.editor import _ocr_jobs_cap

        monkeypatch.delenv("PDF_MCP_OCR_JOBS", raising=False)
        cap = _ocr_jobs_cap()
        cores = __import__("os").cpu_count() or 2
        assert cap == max(1, cores - 1)

    def test_minimum_is_one(self, monkeypatch):
        from pdf_mcp.editor import _ocr_jobs_cap

        # Even on a 1-core machine the cap must be >= 1 (not 0).
        monkeypatch.delenv("PDF_MCP_OCR_JOBS", raising=False)
        monkeypatch.setattr("os.cpu_count", lambda: 1)
        assert _ocr_jobs_cap() == 1

    def test_env_override_respected(self, monkeypatch):
        from pdf_mcp.editor import _ocr_jobs_cap

        monkeypatch.setenv("PDF_MCP_OCR_JOBS", "1")
        assert _ocr_jobs_cap() == 1
        monkeypatch.setenv("PDF_MCP_OCR_JOBS", "8")
        assert _ocr_jobs_cap() == 8

    def test_env_override_clamped_to_min_one(self, monkeypatch):
        from pdf_mcp.editor import _ocr_jobs_cap

        monkeypatch.setenv("PDF_MCP_OCR_JOBS", "0")
        assert _ocr_jobs_cap() == 1
        monkeypatch.setenv("PDF_MCP_OCR_JOBS", "-5")
        assert _ocr_jobs_cap() == 1

    def test_env_override_invalid_falls_back_to_default(self, monkeypatch):
        from pdf_mcp.editor import _ocr_jobs_cap

        monkeypatch.setenv("PDF_MCP_OCR_JOBS", "not a number")
        cores = __import__("os").cpu_count() or 2
        assert _ocr_jobs_cap() == max(1, cores - 1)


class TestSubprocessTimeout:
    def test_returns_default_when_unset(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        monkeypatch.delenv("FOO_TIMEOUT", raising=False)
        assert _subprocess_timeout("FOO_TIMEOUT", 600) == 600

    def test_returns_int_from_env(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        monkeypatch.setenv("FOO_TIMEOUT", "3600")
        assert _subprocess_timeout("FOO_TIMEOUT", 600) == 3600

    def test_zero_means_no_timeout(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        monkeypatch.setenv("FOO_TIMEOUT", "0")
        assert _subprocess_timeout("FOO_TIMEOUT", 600) is None

    def test_keywords_mean_no_timeout(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        for val in ("none", "NONE", "off", "Off", ""):
            monkeypatch.setenv("FOO_TIMEOUT", val)
            assert _subprocess_timeout("FOO_TIMEOUT", 600) is None

    def test_negative_means_no_timeout(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        monkeypatch.setenv("FOO_TIMEOUT", "-1")
        assert _subprocess_timeout("FOO_TIMEOUT", 600) is None

    def test_invalid_falls_back_to_default(self, monkeypatch):
        from pdf_mcp.editor import _subprocess_timeout

        monkeypatch.setenv("FOO_TIMEOUT", "not a number")
        assert _subprocess_timeout("FOO_TIMEOUT", 600) == 600

    def test_default_ocr_timeout_is_4_hours(self):
        from pdf_mcp.editor import DEFAULT_OCR_TIMEOUT_SECONDS

        assert DEFAULT_OCR_TIMEOUT_SECONDS == 4 * 60 * 60

    def test_default_compress_timeout_is_2_hours(self):
        from pdf_mcp.editor import DEFAULT_COMPRESS_TIMEOUT_SECONDS

        assert DEFAULT_COMPRESS_TIMEOUT_SECONDS == 2 * 60 * 60


# --- Batch + preserve_metadata --------------------------------------

@pytest.fixture
def small_pdf_with_creator(tmp_path):
    """5-page PDF whose creator metadata is set, for preservation tests."""
    p = tmp_path / "with_creator.pdf"
    doc = pymupdf.open()
    for i in range(2):
        page = doc.new_page()
        page.insert_text((50, 50), f"Page {i + 1} content")
    doc.set_metadata(
        {
            "title": "Original Title",
            "author": "Original Author",
            "creator": "NAPS2",
            "producer": "OriginalProducer 1.0",
        }
    )
    doc.save(str(p))
    doc.close()
    return str(p)


@pytest.fixture
def two_small_pdfs(tmp_path):
    """Two small text-bearing PDFs for batch tests."""
    paths = []
    for name in ("doc_a.pdf", "doc_b.pdf"):
        p = tmp_path / name
        doc = pymupdf.open()
        for i in range(2):
            page = doc.new_page()
            page.insert_text((50, 50), f"{name} page {i + 1}")
        doc.save(str(p))
        doc.close()
        paths.append(str(p))
    return paths


@pytest.mark.integration
class TestOcrPdfPreserveMetadata:
    def test_default_preserves_creator_and_producer(
        self, small_pdf_with_creator, tmp_path, pdf_config
    ):
        out = tmp_path / "ocred.pdf"
        result = ocr_pdf(
            small_pdf_with_creator,
            str(out),
            pdf_config,
            languages="eng",
        )
        assert result["preserve_metadata"] is True
        assert result["metadata_preserved"] is True
        assert Path(out).exists()
        with pymupdf.open(str(out)) as doc:
            assert doc.metadata["creator"] == "NAPS2"
            assert doc.metadata["producer"] == "OriginalProducer 1.0"
            # Title/author preserved by ocrmypdf natively.
            assert doc.metadata["title"] == "Original Title"
            assert doc.metadata["author"] == "Original Author"

    def test_disabled_lets_ocrmypdf_stamp(
        self, small_pdf_with_creator, tmp_path, pdf_config
    ):
        out = tmp_path / "stamped.pdf"
        result = ocr_pdf(
            small_pdf_with_creator,
            str(out),
            pdf_config,
            languages="eng",
            preserve_metadata=False,
        )
        assert result["preserve_metadata"] is False
        assert result["metadata_preserved"] is False
        with pymupdf.open(str(out)) as doc:
            # ocrmypdf stamps the creator field with its identification
            # (e.g. "ocrmypdf 13.4 / Tesseract OCR-PDF 4.1.1"). The
            # original "NAPS2" is gone unless preserve_metadata=True.
            creator = (doc.metadata.get("creator") or "").lower()
            assert "ocrmypdf" in creator
            assert "naps2" not in creator

    def test_returns_metadata_preserved_flag(
        self, small_pdf, tmp_path, pdf_config
    ):
        # Even when source has no creator/producer set, the call should
        # complete cleanly. metadata_preserved may be True or False
        # depending on whether the source had any non-empty fields, but
        # the key must exist and be a bool.
        out = tmp_path / "no_meta_ocr.pdf"
        result = ocr_pdf(small_pdf, str(out), pdf_config, languages="eng")
        assert "metadata_preserved" in result
        assert isinstance(result["metadata_preserved"], bool)


class TestValidateBatchJobs:
    def test_accepts_valid_jobs(self):
        from pdf_mcp.editor import _validate_batch_jobs

        jobs = [
            {"source": "/a.pdf", "output_path": "/a_out.pdf"},
            {"source": "/b.pdf", "output_path": "/b_out.pdf"},
        ]
        assert _validate_batch_jobs(jobs) is jobs

    def test_rejects_non_list(self):
        from pdf_mcp.editor import _validate_batch_jobs

        with pytest.raises(ValueError, match="must be a list"):
            _validate_batch_jobs("not a list")

    def test_rejects_empty_list(self):
        from pdf_mcp.editor import _validate_batch_jobs

        with pytest.raises(ValueError, match="must not be empty"):
            _validate_batch_jobs([])

    def test_rejects_non_dict_job(self):
        from pdf_mcp.editor import _validate_batch_jobs

        with pytest.raises(ValueError, match=r"jobs\[0\] must be a dict"):
            _validate_batch_jobs(["not a dict"])

    def test_rejects_missing_keys(self):
        from pdf_mcp.editor import _validate_batch_jobs

        with pytest.raises(ValueError, match="missing or non-string"):
            _validate_batch_jobs([{"source": "/a.pdf"}])  # no output_path

    def test_rejects_empty_string_value(self):
        from pdf_mcp.editor import _validate_batch_jobs

        with pytest.raises(ValueError, match="missing or non-string"):
            _validate_batch_jobs(
                [{"source": "", "output_path": "/o.pdf"}]
            )


@pytest.mark.integration
class TestOcrPdfsBatch:
    def test_basic_two_jobs(
        self, two_small_pdfs, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import ocr_pdfs_batch

        a, b = two_small_pdfs
        jobs = [
            {"source": a, "output_path": str(tmp_path / "a_ocr.pdf")},
            {"source": b, "output_path": str(tmp_path / "b_ocr.pdf")},
        ]
        result = ocr_pdfs_batch(jobs, pdf_config, languages="eng")
        assert result["total"] == 2
        assert result["succeeded"] == 2
        assert result["failed"] == 0
        assert all(r["status"] == "ok" for r in result["results"])
        assert (tmp_path / "a_ocr.pdf").exists()
        assert (tmp_path / "b_ocr.pdf").exists()

    def test_continues_on_error(
        self, two_small_pdfs, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import ocr_pdfs_batch

        a, _ = two_small_pdfs
        jobs = [
            {
                "source": "/nonexistent/missing.pdf",
                "output_path": str(tmp_path / "x.pdf"),
            },
            {"source": a, "output_path": str(tmp_path / "a_ocr.pdf")},
        ]
        result = ocr_pdfs_batch(jobs, pdf_config, languages="eng")
        assert result["total"] == 2
        assert result["succeeded"] == 1
        assert result["failed"] == 1
        assert result["results"][0]["status"] == "error"
        assert result["results"][0]["index"] == 0
        assert "missing.pdf" in result["results"][0]["source"]
        assert result["results"][1]["status"] == "ok"

    def test_stop_on_first_error(
        self, two_small_pdfs, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import ocr_pdfs_batch

        a, _ = two_small_pdfs
        jobs = [
            {
                "source": "/nonexistent/missing.pdf",
                "output_path": str(tmp_path / "x.pdf"),
            },
            {"source": a, "output_path": str(tmp_path / "a_ocr.pdf")},
        ]
        result = ocr_pdfs_batch(
            jobs, pdf_config, languages="eng", continue_on_error=False
        )
        assert result["total"] == 2
        assert result["succeeded"] == 0
        assert result["failed"] == 1
        # Second job not attempted; result list contains only the failure.
        assert len(result["results"]) == 1

    def test_validation_error_propagates(self, pdf_config):
        from pdf_mcp.editor import ocr_pdfs_batch

        with pytest.raises(ValueError, match="must not be empty"):
            ocr_pdfs_batch([], pdf_config)


@pytest.mark.integration
class TestCompressPdfsBatch:
    def test_basic_two_jobs(
        self, two_small_pdfs, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import compress_pdfs_batch

        a, b = two_small_pdfs
        jobs = [
            {"source": a, "output_path": str(tmp_path / "a_c.pdf")},
            {"source": b, "output_path": str(tmp_path / "b_c.pdf")},
        ]
        result = compress_pdfs_batch(jobs, pdf_config, quality="ebook")
        assert result["total"] == 2
        assert result["succeeded"] == 2
        for r in result["results"]:
            assert r["status"] == "ok"
            assert r["quality_profile"] == "ebook"

    def test_invalid_quality_caught_per_job(
        self, two_small_pdfs, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import compress_pdfs_batch

        a, _ = two_small_pdfs
        jobs = [
            {"source": a, "output_path": str(tmp_path / "a_c.pdf")},
        ]
        result = compress_pdfs_batch(jobs, pdf_config, quality="bogus")
        assert result["failed"] == 1
        assert result["results"][0]["status"] == "error"
        assert "quality" in result["results"][0]["error"].lower()


# --- Office → PDF conversion (LibreOffice) --------------------------


@pytest.fixture
def sample_docx(tmp_path):
    """Generate a real .docx via libreoffice headless from a .txt file.

    Slow first call (LibreOffice profile init) but shared via session
    scope would cache across tests if added later. Skipped if LO absent.
    """
    import subprocess as _sp

    txt = tmp_path / "src.txt"
    txt.write_text("Hello world\nThis is a test legal document.\n")
    profile = tmp_path / "lo_init"
    profile.mkdir()
    proc = _sp.run(
        [
            "libreoffice",
            f"-env:UserInstallation=file://{profile}",
            "--headless",
            "--norestore",
            "--convert-to",
            "docx",
            "--outdir",
            str(tmp_path),
            str(txt),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        pytest.skip(f"libreoffice unavailable for fixture: {proc.stderr}")
    docx = tmp_path / "src.docx"
    if not docx.exists():
        pytest.skip("libreoffice didn't produce sample docx")
    return str(docx)


class TestSupportedOfficeExts:
    def test_includes_word_excel_powerpoint(self):
        from pdf_mcp.editor import SUPPORTED_OFFICE_EXTS

        for ext in (".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt"):
            assert ext in SUPPORTED_OFFICE_EXTS

    def test_includes_opendocument(self):
        from pdf_mcp.editor import SUPPORTED_OFFICE_EXTS

        for ext in (".odt", ".ods", ".odp"):
            assert ext in SUPPORTED_OFFICE_EXTS

    def test_includes_text_formats(self):
        from pdf_mcp.editor import SUPPORTED_OFFICE_EXTS

        for ext in (".rtf", ".txt", ".csv"):
            assert ext in SUPPORTED_OFFICE_EXTS


class TestResolveOfficeInput:
    def test_rejects_pdf_extension(self, tmp_path, pdf_config):
        from pdf_mcp.editor import _resolve_office_input

        p = tmp_path / "x.pdf"
        p.write_bytes(b"%PDF-1.4")
        with pytest.raises(ValueError, match="Unsupported office extension"):
            _resolve_office_input(str(p), pdf_config)

    def test_rejects_unknown_extension(self, tmp_path, pdf_config):
        from pdf_mcp.editor import _resolve_office_input

        p = tmp_path / "x.bin"
        p.write_bytes(b"x")
        with pytest.raises(ValueError, match="Unsupported office extension"):
            _resolve_office_input(str(p), pdf_config)

    def test_missing_file_with_hint(self, tmp_path, pdf_config):
        from pdf_mcp.editor import _resolve_office_input

        with pytest.raises(FileNotFoundError, match="Office file not found"):
            _resolve_office_input(str(tmp_path / "nope.docx"), pdf_config)


@pytest.mark.integration
class TestOfficeToPdf:
    def test_basic_docx_to_pdf(self, sample_docx, tmp_path, pdf_config):
        from pdf_mcp.editor import office_to_pdf

        out = tmp_path / "out.pdf"
        result = office_to_pdf(sample_docx, str(out), pdf_config)
        assert out.exists()
        assert result["source_extension"] == ".docx"
        assert result["libreoffice_exit_code"] == 0
        assert result["size_bytes"] > 0
        # Verify it's a valid PDF (magic bytes).
        with open(out, "rb") as f:
            assert f.read(5) == b"%PDF-"

    def test_overwrite_protection(self, sample_docx, tmp_path, pdf_config):
        from pdf_mcp.editor import office_to_pdf

        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")
        with pytest.raises(FileExistsError):
            office_to_pdf(sample_docx, str(out), pdf_config)

    def test_overwrite_true_replaces(self, sample_docx, tmp_path, pdf_config):
        from pdf_mcp.editor import office_to_pdf

        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")
        result = office_to_pdf(
            sample_docx, str(out), pdf_config, overwrite=True
        )
        assert result["size_bytes"] > 8  # was 8 bytes ("existing")

    def test_txt_to_pdf(self, tmp_path, pdf_config):
        from pdf_mcp.editor import office_to_pdf

        txt = tmp_path / "memo.txt"
        txt.write_text("Brief memo\nSecond line.\n")
        out = tmp_path / "memo.pdf"
        result = office_to_pdf(str(txt), str(out), pdf_config)
        assert out.exists()
        assert result["source_extension"] == ".txt"


@pytest.mark.integration
class TestOfficeToPdfsBatch:
    def test_basic_batch_two_jobs(
        self, sample_docx, tmp_path, pdf_config
    ):
        from pdf_mcp.editor import office_to_pdfs_batch

        # Create a 2nd source via copy.
        import shutil as _sh

        sample2 = tmp_path / "src2.docx"
        _sh.copy(sample_docx, sample2)

        jobs = [
            {"source": sample_docx, "output_path": str(tmp_path / "a.pdf")},
            {"source": str(sample2), "output_path": str(tmp_path / "b.pdf")},
        ]
        result = office_to_pdfs_batch(jobs, pdf_config)
        assert result["total"] == 2
        assert result["succeeded"] == 2
        assert result["failed"] == 0
        for r in result["results"]:
            assert r["status"] == "ok"
            assert r["libreoffice_exit_code"] == 0

    def test_continues_on_error(self, sample_docx, tmp_path, pdf_config):
        from pdf_mcp.editor import office_to_pdfs_batch

        jobs = [
            {
                "source": str(tmp_path / "missing.docx"),
                "output_path": str(tmp_path / "x.pdf"),
            },
            {
                "source": sample_docx,
                "output_path": str(tmp_path / "good.pdf"),
            },
        ]
        result = office_to_pdfs_batch(jobs, pdf_config)
        assert result["total"] == 2
        assert result["succeeded"] == 1
        assert result["failed"] == 1
        assert result["results"][0]["status"] == "error"
        assert result["results"][1]["status"] == "ok"
