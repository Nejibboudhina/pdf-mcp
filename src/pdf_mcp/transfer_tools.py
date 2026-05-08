"""
pdf_mcp.transfer_tools: MCP tool wrappers for sandbox-to-server transfer.

Registered via register_transfer_tools(mcp), called from server.py.
Mirrors the structure of edit_tools.py.
"""
from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from . import transfer


def register_transfer_tools(mcp: FastMCP) -> None:
    """Register pdf_upload and pdf_download on the given FastMCP server."""

    @mcp.tool()
    def pdf_upload(
        content_b64: str,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """
        Upload a file to the pdf-mcp server's inbox.

        Use this when your environment has no shared filesystem with the
        server and no public URL for the file. Encode the bytes in
        standard base64 (RFC 4648) and call this tool. The returned
        `path` is the server-side path you then pass to any other
        pdf-mcp tool (`pdf_info`, `pdf_ocr`, `pdf_merge`,
        `pdf_from_images`, etc.).

        Files older than 24 hours are cleaned up on each server start.
        Override the inbox location via `PDF_MCP_INBOX`, max size via
        `PDF_MCP_MAX_UPLOAD_MB` (default 50 MB).

        Accepts any binary blob — content type is validated by the
        consuming tool, not here. Use this for PDFs and for source
        images (JPEG/PNG/TIFF) that you'll feed to pdf_from_images.

        Args:
            content_b64: Standard base64 of the file bytes.
            filename: Optional original filename for traceability.
                Path components are stripped; unsafe chars replaced.

        Returns:
            - path: Absolute server-side path. Pass this to any other tool.
            - size_bytes: Decoded byte count.
            - sha256: SHA-256 of the bytes (verifies upload integrity).
            - filename: Sanitized filename used on disk.
        """
        try:
            return transfer.upload_file(
                content_b64=content_b64,
                filename=filename,
            )
        except (ValueError, OSError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    def pdf_download(path: str) -> dict[str, Any]:
        """
        Download a file from the pdf-mcp server as base64.

        Use this when you need the bytes of a server-side file in a
        sandbox that can't read the filesystem (e.g. to retrieve a PDF
        produced by pdf_merge / pdf_ocr / pdf_from_images and write it
        somewhere on your side).

        Windows-form paths (`C:\\...`) are auto-translated.

        Args:
            path: Server-side path to a regular file.

        Returns:
            - content_b64: Standard base64 of the file bytes.
            - size_bytes: Byte count.
            - sha256: SHA-256 of the bytes.
            - filename: Basename of the path.
        """
        try:
            return transfer.download_file(path=path)
        except (FileNotFoundError, ValueError, OSError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}
