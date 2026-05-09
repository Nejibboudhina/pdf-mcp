"""Tests for pdf_mcp.transfer module."""
import base64
import os
import time

import pytest

from pdf_mcp import transfer


# Minimal valid 1-page PDF: just enough bytes to start with %PDF-.
MINI_PDF_BYTES = (
    b"%PDF-1.4\n"
    b"1 0 obj <<>> endobj\n"
    b"trailer <<>>\n"
    b"%%EOF\n"
)
MINI_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    + b"\x00" * 64
)


@pytest.fixture
def isolated_inbox(tmp_path, monkeypatch):
    """Point PDF_MCP_INBOX at a fresh tmp dir for the duration of a test."""
    inbox = tmp_path / "inbox"
    monkeypatch.setenv("PDF_MCP_INBOX", str(inbox))
    yield inbox


class TestUploadFile:
    def test_basic_pdf_upload(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        result = transfer.upload_file(content_b64=b64, filename="x.pdf")
        assert result["size_bytes"] == len(MINI_PDF_BYTES)
        assert result["filename"] == "x.pdf"
        assert os.path.isfile(result["path"])
        assert open(result["path"], "rb").read() == MINI_PDF_BYTES

    def test_path_under_inbox(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        result = transfer.upload_file(content_b64=b64, filename="x.pdf")
        assert result["path"].startswith(str(isolated_inbox))

    def test_image_upload_works(self, isolated_inbox):
        # Generic — not PDF-only.
        b64 = base64.b64encode(MINI_PNG_BYTES).decode("ascii")
        result = transfer.upload_file(content_b64=b64, filename="img.png")
        assert result["size_bytes"] == len(MINI_PNG_BYTES)
        assert result["filename"] == "img.png"

    def test_sha256_matches(self, isolated_inbox):
        import hashlib
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        result = transfer.upload_file(content_b64=b64, filename="x.pdf")
        assert result["sha256"] == hashlib.sha256(MINI_PDF_BYTES).hexdigest()

    def test_empty_content_rejected(self, isolated_inbox):
        with pytest.raises(ValueError, match="must not be empty"):
            transfer.upload_file(content_b64="")

    def test_invalid_base64_rejected(self, isolated_inbox):
        with pytest.raises(ValueError, match="not valid base64"):
            transfer.upload_file(content_b64="!!!not base64!!!")

    def test_size_limit_enforced(self, isolated_inbox, monkeypatch):
        monkeypatch.setenv("PDF_MCP_MAX_UPLOAD_MB", "0")  # 0 MB
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        with pytest.raises(ValueError, match="exceeds limit"):
            transfer.upload_file(content_b64=b64)

    def test_directory_traversal_stripped(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        result = transfer.upload_file(
            content_b64=b64, filename="../../../etc/passwd"
        )
        # Path component dropped; only the basename "passwd" survives.
        assert result["filename"] == "passwd"
        assert result["path"].startswith(str(isolated_inbox))
        assert "../" not in result["path"]

    def test_filename_with_unsafe_chars_sanitized(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        # Spaces and Arabic chars get replaced with _.
        result = transfer.upload_file(
            content_b64=b64, filename="my file شكاية.pdf"
        )
        assert " " not in result["filename"]
        assert "شكاية" not in result["filename"]
        assert result["filename"].endswith(".pdf")

    def test_no_filename_uses_default(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        result = transfer.upload_file(content_b64=b64)
        assert result["filename"] == "upload.bin"

    def test_dedup_prefix_in_path(self, isolated_inbox):
        b64 = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        r1 = transfer.upload_file(content_b64=b64, filename="a.pdf")
        r2 = transfer.upload_file(content_b64=b64, filename="b.pdf")
        # Same content -> same sha8 prefix -> path begins identically.
        sha8_1 = os.path.basename(r1["path"]).split("_")[0]
        sha8_2 = os.path.basename(r2["path"]).split("_")[0]
        assert sha8_1 == sha8_2


class TestDownloadFile:
    def test_round_trip(self, isolated_inbox, tmp_path):
        target = tmp_path / "src.pdf"
        target.write_bytes(MINI_PDF_BYTES)
        result = transfer.download_file(path=str(target))
        assert result["filename"] == "src.pdf"
        assert result["size_bytes"] == len(MINI_PDF_BYTES)
        assert (
            base64.b64decode(result["content_b64"]) == MINI_PDF_BYTES
        )

    def test_sha256_matches(self, isolated_inbox, tmp_path):
        import hashlib
        target = tmp_path / "src.pdf"
        target.write_bytes(MINI_PDF_BYTES)
        result = transfer.download_file(path=str(target))
        assert result["sha256"] == hashlib.sha256(MINI_PDF_BYTES).hexdigest()

    def test_missing_file_raises_with_hint(self, isolated_inbox, tmp_path):
        with pytest.raises(FileNotFoundError, match="File not found"):
            transfer.download_file(path=str(tmp_path / "nope.pdf"))

    def test_error_message_includes_escape_hatches(
        self, isolated_inbox, tmp_path
    ):
        try:
            transfer.download_file(path=str(tmp_path / "nope.pdf"))
        except FileNotFoundError as exc:
            assert "Windows path" in str(exc)
            assert "HTTPS URL" in str(exc)

    def test_directory_rejected(self, isolated_inbox, tmp_path):
        with pytest.raises(ValueError, match="not a regular file"):
            transfer.download_file(path=str(tmp_path))

    def test_windows_path_translated(self, isolated_inbox, tmp_path):
        # Place file under /tmp/<X>, then pass a Windows-form path that
        # to_posix would convert. Fake it: we don't have /mnt/c access in
        # tests, so just verify that to_posix is in the chain by passing
        # an impossible-looking but well-formed Windows path -> we expect
        # FileNotFoundError, not a path-resolution crash.
        try:
            transfer.download_file(path="C:\\nope\\nope.pdf")
        except FileNotFoundError as exc:
            # Both forms should appear in the error: original and resolved.
            msg = str(exc)
            assert "C:\\nope\\nope.pdf" in msg
            assert "/mnt/c/nope/nope.pdf" in msg


class TestCleanupInbox:
    def test_removes_old_files(self, isolated_inbox):
        # Place 2 old files and 1 fresh.
        isolated_inbox.mkdir(parents=True, exist_ok=True)
        old1 = isolated_inbox / "old1.pdf"
        old2 = isolated_inbox / "old2.pdf"
        new = isolated_inbox / "new.pdf"
        old1.write_bytes(b"old data")
        old2.write_bytes(b"old data 2")
        new.write_bytes(b"new")

        ancient = time.time() - (48 * 3600)
        os.utime(old1, (ancient, ancient))
        os.utime(old2, (ancient, ancient))

        result = transfer.cleanup_inbox(ttl_seconds=24 * 3600)
        assert result["removed_count"] == 2
        assert result["kept_count"] == 1
        assert result["freed_bytes"] >= 8 + 10
        assert not old1.exists()
        assert not old2.exists()
        assert new.exists()

    def test_idempotent(self, isolated_inbox):
        isolated_inbox.mkdir(parents=True, exist_ok=True)
        # Empty dir — repeated calls do nothing.
        r1 = transfer.cleanup_inbox()
        r2 = transfer.cleanup_inbox()
        assert r1 == r2 == {
            "removed_count": 0,
            "kept_count": 0,
            "freed_bytes": 0,
        }

    def test_creates_inbox_if_missing(self, isolated_inbox):
        # No mkdir call beforehand; cleanup should create it via inbox_dir().
        assert not isolated_inbox.exists()
        result = transfer.cleanup_inbox()
        assert isolated_inbox.exists()
        assert result["removed_count"] == 0


class TestEnvOverrides:
    def test_inbox_env_var(self, tmp_path, monkeypatch):
        custom = tmp_path / "custom_inbox"
        monkeypatch.setenv("PDF_MCP_INBOX", str(custom))
        d = transfer.inbox_dir()
        assert d == custom
        assert custom.is_dir()

    def test_max_upload_default(self, monkeypatch):
        monkeypatch.delenv("PDF_MCP_MAX_UPLOAD_MB", raising=False)
        assert transfer.max_upload_bytes() == 50 * 1024 * 1024

    def test_max_upload_override(self, monkeypatch):
        monkeypatch.setenv("PDF_MCP_MAX_UPLOAD_MB", "100")
        assert transfer.max_upload_bytes() == 100 * 1024 * 1024


class TestSanitizeFilename:
    def test_basic(self):
        assert transfer._sanitize_filename("file.pdf") == "file.pdf"

    def test_strips_directory_components(self):
        assert transfer._sanitize_filename("/etc/passwd") == "passwd"
        assert transfer._sanitize_filename("..\\..\\foo.pdf") == "foo.pdf"

    def test_replaces_spaces(self):
        assert transfer._sanitize_filename("a b c.pdf") == "a_b_c.pdf"

    def test_replaces_arabic(self):
        out = transfer._sanitize_filename("شكاية.pdf")
        assert "شكاية" not in out
        assert out.endswith(".pdf")

    def test_keeps_safe_chars(self):
        assert transfer._sanitize_filename("a.b-c_d.pdf") == "a.b-c_d.pdf"

    def test_empty_after_basename(self):
        # If basename is empty (e.g. "/"), we fall back to default.
        assert transfer._sanitize_filename("/") == "upload.bin"


class TestRoundTripUploadDownload:
    def test_upload_then_download_yields_same_bytes(self, isolated_inbox):
        b64_in = base64.b64encode(MINI_PDF_BYTES).decode("ascii")
        up = transfer.upload_file(content_b64=b64_in, filename="x.pdf")
        down = transfer.download_file(path=up["path"])
        assert base64.b64decode(down["content_b64"]) == MINI_PDF_BYTES
        assert down["sha256"] == up["sha256"]


class TestMoveFile:
    def test_basic_rename(self, tmp_path):
        src = tmp_path / "old.docx"
        dst = tmp_path / "new.docx"
        src.write_bytes(b"hello world")
        result = transfer.move_file(str(src), str(dst))
        assert not src.exists()
        assert dst.exists()
        assert dst.read_bytes() == b"hello world"
        assert result["size_bytes"] == 11

    def test_move_across_directories(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        src = tmp_path / "file.doc"
        dst = sub / "file.doc"
        src.write_bytes(b"x" * 100)
        result = transfer.move_file(str(src), str(dst))
        assert not src.exists()
        assert dst.exists()
        assert result["size_bytes"] == 100

    def test_works_with_any_extension(self, tmp_path):
        # Explicitly verify non-PDF extensions: this is the use case
        # that motivated the tool (organize legal folders with mixed
        # file types).
        for ext in (".docx", ".doc", ".jpg", ".tiff", ".xlsx", ".eml", ""):
            src = tmp_path / f"file{ext}"
            dst = tmp_path / f"renamed{ext}"
            src.write_bytes(b"x")
            transfer.move_file(str(src), str(dst))
            assert dst.exists()
            assert not src.exists()
            dst.unlink()

    def test_source_not_found_raises_with_hint(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="File not found"):
            transfer.move_file(
                str(tmp_path / "nope.docx"),
                str(tmp_path / "wherever.docx"),
            )

    def test_source_must_be_regular_file(self, tmp_path):
        with pytest.raises(ValueError, match="not a regular file"):
            transfer.move_file(
                str(tmp_path),  # directory, not file
                str(tmp_path / "out.docx"),
            )

    def test_destination_parent_must_exist(self, tmp_path):
        src = tmp_path / "a.docx"
        src.write_bytes(b"x")
        with pytest.raises(FileNotFoundError, match="Parent directory"):
            transfer.move_file(str(src), str(tmp_path / "missing" / "b.docx"))

    def test_overwrite_false_protects_existing(self, tmp_path):
        src = tmp_path / "a.docx"
        dst = tmp_path / "b.docx"
        src.write_bytes(b"new")
        dst.write_bytes(b"old")
        with pytest.raises(FileExistsError, match="already exists"):
            transfer.move_file(str(src), str(dst))
        # Both files still exist, source untouched.
        assert src.read_bytes() == b"new"
        assert dst.read_bytes() == b"old"

    def test_overwrite_true_replaces(self, tmp_path):
        src = tmp_path / "a.docx"
        dst = tmp_path / "b.docx"
        src.write_bytes(b"new")
        dst.write_bytes(b"old")
        transfer.move_file(str(src), str(dst), overwrite=True)
        assert not src.exists()
        assert dst.read_bytes() == b"new"

    def test_arabic_path_works(self, tmp_path):
        # The motivating use case has paths like "تقارير المصفي/...".
        sub = tmp_path / "تقارير المصفي"
        sub.mkdir()
        src = sub / "عريضة دعوى.docx"
        dst = sub / "2021-09-30_143_عريضة-دعوى.docx"
        src.write_bytes(b"legal content")
        result = transfer.move_file(str(src), str(dst))
        assert dst.exists()
        # Returned paths should preserve the Arabic glyphs.
        assert "عريضة" in result["destination"]

    def test_returned_paths_are_absolute(self, tmp_path):
        src = tmp_path / "rel.txt"
        dst = tmp_path / "renamed.txt"
        src.write_bytes(b"x")
        result = transfer.move_file(str(src), str(dst))
        assert result["source"].startswith("/")
        assert result["destination"].startswith("/")
