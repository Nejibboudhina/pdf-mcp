"""
pdf_mcp.edit_tools: MCP tool wrappers for PDF creation/manipulation.

These tools are registered via register_edit_tools(mcp, pdf_config) called
from server.py. Mirrors the read-side tools defined directly in server.py.
"""
from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from . import editor
from .config import PDFConfig
from .path_compat import looks_windows, to_posix, to_windows, translate_paths


def _translate_jobs_in(jobs: Any) -> tuple[Any, bool]:
    """Translate Windows-form paths to POSIX inside each job dict.

    Returns the translated jobs list (or the original if not a list)
    and a bool indicating whether any path was Windows-form (so the
    caller knows to round-trip output paths).
    """
    if not isinstance(jobs, list):
        return jobs, False
    had_windows = False
    out = []
    for job in jobs:
        if not isinstance(job, dict):
            out.append(job)
            continue
        new_job = dict(job)
        for key in ("source", "output_path"):
            v = new_job.get(key)
            if isinstance(v, str):
                if looks_windows(v):
                    had_windows = True
                new_job[key] = to_posix(v)
        out.append(new_job)
    return out, had_windows


def _translate_results_out(result: dict, keys: tuple[str, ...]) -> dict:
    """Convert /mnt/<drive>/... back to Windows form for given keys in
    each per-job result dict. Used when the caller's input was Windows-form.
    """
    if not isinstance(result, dict) or "results" not in result:
        return result
    for r in result["results"]:
        if not isinstance(r, dict):
            continue
        for key in keys:
            v = r.get(key)
            if isinstance(v, str):
                r[key] = to_windows(v)
    return result


def register_edit_tools(mcp: FastMCP, pdf_config: PDFConfig) -> None:
    """
    Register all PDF editing tools on the given FastMCP server.

    Called once from server.py after the mcp instance is created.
    """

    @mcp.tool()
    @translate_paths(inputs=["image_paths", "output_path"], outputs=["output_path"])
    def pdf_from_images(
        image_paths: list[str],
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Combine one or more images into a single PDF (one image = one page).

        Supported formats: JPEG, PNG, BMP, TIFF, WebP. Images are converted
        to RGB. Useful for assembling scanned documents (e.g. legal papers
        photographed page-by-page) into a single PDF.

        Args:
            image_paths: Ordered list of image file paths. Each becomes a
                page in the output PDF, in the order provided.
            output_path: Path where the resulting PDF will be written. Must
                end with .pdf. Parent directory must already exist.
            overwrite: If False (default), raises if output_path already
                exists. Set to True to replace.

        Returns:
            - output_path: Absolute path of the written PDF
            - page_count: Number of pages in the resulting PDF
            - input_count: Number of input images processed
            - size_bytes: File size of the output PDF
        """
        try:
            return editor.images_to_pdf(
                image_paths=image_paths,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
        ) as exc:
            return {
                "error": str(exc),
                "error_type": type(exc).__name__,
            }

    @mcp.tool()
    @translate_paths(
        inputs=["source", "destination"],
        outputs=["source", "destination"],
    )
    def pdf_rename(
        source: str,
        destination: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Rename or move a PDF file on disk.

        Args:
            source: Path to the existing PDF.
            destination: New path. Must end with .pdf. Parent directory
                must already exist.
            overwrite: If False (default), raises if destination exists.

        Returns:
            - source: Original absolute path
            - destination: New absolute path
            - size_bytes: File size after rename
        """
        try:
            return editor.rename_pdf(
                source=source,
                destination=destination,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["input_paths", "output_path"], outputs=["output_path"])
    def pdf_merge(
        input_paths: list[str],
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Merge multiple PDFs into a single PDF, in the order provided.

        Args:
            input_paths: Ordered list of PDF paths to concatenate.
            output_path: Path for the merged PDF. Must end with .pdf.
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - output_path, input_count, total_pages
            - page_counts_per_input: Pages in each input
            - size_bytes
        """
        try:
            return editor.merge_pdfs(
                input_paths=input_paths,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(
        inputs=["source", "output_dir"],
        outputs=["output_files"],
    )
    def pdf_split(
        source: str,
        output_dir: str,
        pages_per_file: int,
        prefix: str = "part",
    ) -> dict[str, Any]:
        """
        Split a PDF into chunks of N pages each.

        Output files are named {prefix}_001.pdf, {prefix}_002.pdf, etc.

        Args:
            source: Path to the source PDF.
            output_dir: Existing directory where chunks are written.
            pages_per_file: Number of pages per chunk (>=1).
            prefix: Filename prefix for chunks (default 'part').

        Returns:
            - output_files: List of paths written
            - file_count, total_pages, pages_per_file
        """
        try:
            return editor.split_pdf(
                source=source,
                output_dir=output_dir,
                pages_per_file=pages_per_file,
                pdf_config=pdf_config,
                prefix=prefix,
            )
        except (
            ValueError,
            FileNotFoundError,
            NotADirectoryError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_extract_pages(
        source: str,
        page_spec: str,
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Extract specific pages from a PDF into a new PDF.

        Args:
            source: Path to the source PDF.
            page_spec: Page specification — same syntax as pdf_read_pages
                ('1-10', '1,5,10', '1-5,10,15-20').
            output_path: Path for the extracted-pages PDF (.pdf).
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - extracted_pages: List of 1-indexed pages copied
            - page_count, output_path, size_bytes
        """
        try:
            return editor.extract_pages(
                source=source,
                page_spec=page_spec,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_remove_pages(
        source: str,
        page_spec: str,
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Remove specified pages from a PDF, write the rest to a new PDF.

        Args:
            source: Path to the source PDF.
            page_spec: Pages to remove (same syntax as pdf_read_pages).
            output_path: Path for the trimmed PDF (.pdf).
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - removed_pages, kept_pages (both 1-indexed)
            - page_count of result, output_path, size_bytes
        """
        try:
            return editor.remove_pages(
                source=source,
                page_spec=page_spec,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_rotate_pages(
        source: str,
        page_spec: str,
        angle: int,
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Rotate specified pages of a PDF by 90, 180, or 270 degrees.

        Use page_spec='all' to rotate every page.

        Args:
            source: Path to the source PDF.
            page_spec: Pages to rotate ('all', '1-3', '2,5', etc.).
            angle: 90, 180, 270 (clockwise) or negatives (counter-clockwise).
            output_path: Path for the rotated PDF.
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - rotated_pages (1-indexed), angle, output_path, size_bytes
        """
        try:
            return editor.rotate_pages(
                source=source,
                page_spec=page_spec,
                angle=angle,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_compress(
        source: str,
        output_path: str,
        quality: str = "ebook",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Compress a PDF using ghostscript.

        Quality profiles:
            screen   — 72 dpi, smallest file
            ebook    — 150 dpi, balanced (default)
            printer  — 300 dpi
            prepress — 300 dpi, color preserving
            default  — gs default

        Args:
            source: Path to the source PDF.
            output_path: Path for the compressed PDF.
            quality: One of 'screen', 'ebook', 'printer', 'prepress',
                'default'.
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - quality_profile, original_size_bytes, compressed_size_bytes
            - reduction_percent (negative if file grew)
            - output_path
        """
        try:
            return editor.compress_pdf(
                source=source,
                output_path=output_path,
                pdf_config=pdf_config,
                quality=quality,
                overwrite=overwrite,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_ocr(
        source: str,
        output_path: str,
        languages: str = "ara+fra+eng",
        force_ocr: bool = False,
        overwrite: bool = False,
        preserve_metadata: bool = True,
    ) -> dict[str, Any]:
        """
        Run OCR on a PDF using ocrmypdf.

        Default languages 'ara+fra+eng' suit Tunisian legal documents.
        Pages that already have text are skipped unless force_ocr=True.

        Args:
            source: Path to the source PDF.
            output_path: Path for the OCR'd PDF.
            languages: Tesseract language codes joined with '+'
                (e.g. 'ara+fra+eng', 'eng', 'fra').
            force_ocr: Re-OCR pages that already contain text.
            overwrite: If False (default), raises if output_path exists.
            preserve_metadata: If True (default), restore the original
                PDF's creator/producer fields after OCR. Useful for
                legal traceability when the original tool (e.g. NAPS2)
                must remain identifiable. Set False to keep ocrmypdf's
                own creator/producer stamps.

        Returns:
            - languages, force_ocr, preserve_metadata, output_path, size_bytes
            - metadata_preserved: bool — whether restore actually succeeded
            - ocrmypdf_exit_code (0 = clean, 6 = OK with warnings)
        """
        try:
            return editor.ocr_pdf(
                source=source,
                output_path=output_path,
                pdf_config=pdf_config,
                languages=languages,
                force_ocr=force_ocr,
                overwrite=overwrite,
                preserve_metadata=preserve_metadata,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_add_page_numbers(
        source: str,
        output_path: str,
        position: str = "bottom-center",
        start_at: int = 1,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Stamp page numbers onto each page of a PDF.

        Args:
            source: Path to the source PDF.
            output_path: Path for the numbered PDF.
            position: One of 'bottom-center', 'bottom-right', 'bottom-left',
                'top-center', 'top-right', 'top-left'.
            start_at: First page's number (default 1).
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - position, start_at, page_count, output_path, size_bytes
        """
        try:
            return editor.add_page_numbers(
                source=source,
                output_path=output_path,
                pdf_config=pdf_config,
                position=position,
                start_at=start_at,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(inputs=["source", "output_path"], outputs=["output_path"])
    def pdf_add_watermark(
        source: str,
        output_path: str,
        text: str,
        opacity: float = 0.3,
        font_size: int = 60,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Add a diagonal text watermark to every page of a PDF.

        Args:
            source: Path to the source PDF.
            output_path: Path for the watermarked PDF.
            text: Watermark text (e.g. 'COPIE', 'DRAFT', 'CONFIDENTIEL').
            opacity: 0.0 (invisible) to 1.0 (opaque). Default 0.3.
            font_size: Helvetica-Bold size in pt. Default 60.
            overwrite: If False (default), raises if output_path exists.

        Returns:
            - watermark_text, opacity, font_size, page_count, output_path,
              size_bytes
        """
        try:
            return editor.add_watermark(
                source=source,
                output_path=output_path,
                text=text,
                pdf_config=pdf_config,
                opacity=opacity,
                font_size=font_size,
                overwrite=overwrite,
            )
        except (ValueError, FileNotFoundError, FileExistsError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    def pdf_ocr_batch(
        jobs: list[dict[str, str]],
        languages: str = "ara+fra+eng",
        force_ocr: bool = False,
        overwrite: bool = False,
        preserve_metadata: bool = True,
        continue_on_error: bool = True,
    ) -> dict[str, Any]:
        """
        OCR a list of PDFs in one call. One appel au lieu de N — utile
        sur des dossiers volumineux (cf. retours juridiques).

        Each job dict must have ``source`` and ``output_path`` keys
        (both strings, both required). Per-job options aren't supported;
        if you need different ``languages`` for different files, split
        into multiple batches.

        Per-job errors are captured (not raised) so partial-success
        state is visible. Set continue_on_error=False to stop at the
        first failure.

        Windows-form paths (`C:\\...`) are auto-translated inside each
        job, just like single-tool calls.

        Args:
            jobs: e.g. [{"source": "C:\\X\\a.pdf",
                         "output_path": "C:\\X\\a_ocr.pdf"}, ...]
            languages: tesseract codes joined with '+'. Default
                'ara+fra+eng'. Applied to all jobs.
            force_ocr: re-OCR pages that already contain text (all jobs).
            overwrite: replace existing output files (all jobs).
            preserve_metadata: restore original creator/producer
                post-OCR (all jobs). See pdf_ocr.
            continue_on_error: keep going past failures.

        Returns:
            - total, succeeded, failed: aggregate counts.
            - results: list[per-job dict]. status='ok' carries the same
              fields as pdf_ocr; status='error' carries error +
              error_type + source + output_path.
        """
        translated_jobs, had_windows = _translate_jobs_in(jobs)
        try:
            result = editor.ocr_pdfs_batch(
                jobs=translated_jobs,
                pdf_config=pdf_config,
                languages=languages,
                force_ocr=force_ocr,
                overwrite=overwrite,
                preserve_metadata=preserve_metadata,
                continue_on_error=continue_on_error,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}
        if had_windows:
            _translate_results_out(result, keys=("source", "output_path"))
        return result

    @mcp.tool()
    def pdf_compress_batch(
        jobs: list[dict[str, str]],
        quality: str = "ebook",
        overwrite: bool = False,
        continue_on_error: bool = True,
    ) -> dict[str, Any]:
        """
        Compress a list of PDFs in one call.

        Each job dict must have ``source`` and ``output_path``. Quality
        profile applies to all jobs (same options as pdf_compress:
        screen/ebook/printer/prepress/default). Per-job errors are
        captured. Windows paths auto-translated.

        Args:
            jobs: e.g. [{"source": "a.pdf", "output_path": "a_c.pdf"}, ...]
            quality: ghostscript profile (default 'ebook').
            overwrite: replace existing outputs.
            continue_on_error: keep going past failures.

        Returns:
            - total, succeeded, failed
            - results: list[per-job dict] with the same fields as
              pdf_compress on success; error info on failure.
        """
        translated_jobs, had_windows = _translate_jobs_in(jobs)
        try:
            result = editor.compress_pdfs_batch(
                jobs=translated_jobs,
                pdf_config=pdf_config,
                quality=quality,
                overwrite=overwrite,
                continue_on_error=continue_on_error,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}
        if had_windows:
            _translate_results_out(result, keys=("source", "output_path"))
        return result

    @mcp.tool()
    @translate_paths(
        inputs=["source", "output_path"],
        outputs=["source", "output_path"],
    )
    def pdf_from_office(
        source: str,
        output_path: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Convert a Word / Excel / PowerPoint / OpenDocument / RTF / TXT
        file to PDF via LibreOffice headless.

        Use when a folder mixes PDFs with Office documents (typical
        legal-case folder). Convert first, then use the rest of pdf-mcp
        on the resulting PDF: pdf_info, pdf_search, pdf_merge, pdf_ocr
        if the source was scanned-as-image, etc.

        Supported source extensions:
          .docx, .doc, .xlsx, .xls, .pptx, .ppt,
          .odt, .ods, .odp, .rtf, .txt, .csv

        Args:
            source: existing Office file path (any supported extension).
            output_path: where to write the PDF. Must end with .pdf,
                parent directory must already exist.
            overwrite: if False (default), raises if output_path exists.

        Returns:
            - source, output_path, size_bytes
            - source_extension: input ext (e.g. ".docx")
            - libreoffice_exit_code (0 = success)
        """
        try:
            return editor.office_to_pdf(
                source=source,
                output_path=output_path,
                pdf_config=pdf_config,
                overwrite=overwrite,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    def pdf_from_office_batch(
        jobs: list[dict[str, str]],
        overwrite: bool = False,
        continue_on_error: bool = True,
    ) -> dict[str, Any]:
        """
        Convert a list of Office files to PDF in one call.

        Each job dict must have ``source`` and ``output_path``. Same
        semantics as pdf_from_office for each entry. Per-job errors
        are captured (not raised). Windows paths auto-translated.

        Args:
            jobs: e.g. [{"source": "C:\\X\\a.docx",
                         "output_path": "C:\\X\\a.pdf"}, ...]
            overwrite: replace existing outputs (all jobs).
            continue_on_error: keep going past failures.

        Returns:
            - total, succeeded, failed
            - results: list[per-job dict] (same shape as
              pdf_from_office on success; error info on failure)
        """
        translated_jobs, had_windows = _translate_jobs_in(jobs)
        try:
            result = editor.office_to_pdfs_batch(
                jobs=translated_jobs,
                pdf_config=pdf_config,
                overwrite=overwrite,
                continue_on_error=continue_on_error,
            )
        except (
            ValueError,
            FileNotFoundError,
            FileExistsError,
            RuntimeError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}
        if had_windows:
            _translate_results_out(result, keys=("source", "output_path"))
        return result
