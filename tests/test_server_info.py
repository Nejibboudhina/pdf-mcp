"""Tests for pdf_mcp.server_info module."""

import os

from pdf_mcp import server_info


class TestGetVersion:
    def test_returns_string(self):
        v = server_info.get_version()
        assert isinstance(v, str)
        assert v  # non-empty

    def test_format_looks_like_version(self):
        v = server_info.get_version()
        # Either a real version or "unknown".
        assert v == "unknown" or v[0].isdigit()


class TestDetectWsl:
    def test_returns_required_keys(self):
        info = server_info.detect_wsl()
        assert "running_in_wsl" in info
        assert "wsl_distro" in info
        assert isinstance(info["running_in_wsl"], bool)

    def test_distro_from_env(self, monkeypatch):
        monkeypatch.setenv("WSL_DISTRO_NAME", "test-distro")
        info = server_info.detect_wsl()
        assert info["wsl_distro"] == "test-distro"
        assert info["running_in_wsl"] is True

    def test_no_distro_env(self, monkeypatch):
        monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
        info = server_info.detect_wsl()
        # On a real WSL the /proc/version detection may still set True;
        # we only assert the keys exist and types are right.
        assert isinstance(info["running_in_wsl"], bool)


class TestGetUser:
    def test_returns_non_empty_string(self):
        u = server_info.get_user()
        assert isinstance(u, str)
        assert u  # non-empty


class TestDetectTesseract:
    def test_returns_required_keys(self):
        info = server_info.detect_tesseract()
        assert "available" in info
        assert "languages" in info
        assert isinstance(info["available"], bool)
        assert isinstance(info["languages"], list)

    def test_languages_when_available(self):
        # On the dev box tesseract is installed; assert real langs back.
        info = server_info.detect_tesseract()
        if info["available"]:
            for lang in info["languages"]:
                assert isinstance(lang, str)
                assert " " not in lang  # header line filtered out
                assert lang.lower() == lang  # tesseract codes are lowercase


class TestDetectOcrmypdfVersion:
    def test_returns_string_or_none(self):
        v = server_info.detect_ocrmypdf_version()
        assert v is None or isinstance(v, str)


class TestDetectLibreoffice:
    def test_returns_required_keys(self):
        info = server_info.detect_libreoffice()
        assert "available" in info
        assert "version" in info
        assert isinstance(info["available"], bool)

    def test_version_string_when_available(self):
        info = server_info.detect_libreoffice()
        if info["available"]:
            assert isinstance(info["version"], str)
            assert "libreoffice" in info["version"].lower()


class TestBuildServerInfo:
    def test_returns_required_top_level_keys(self):
        info = server_info.build_server_info()
        for key in (
            "version",
            "server_filesystem",
            "path_translation",
            "ocr",
            "search",
            "transfer",
            "async_jobs",
            "office_conversion",
            "hints",
        ):
            assert key in info, f"missing top-level key: {key}"

    def test_search_subkeys(self):
        info = server_info.build_server_info()
        s = info["search"]
        assert s["arabic_normalization"] is True
        assert s["arabic_normalization_auto_triggered"] is True
        assert isinstance(s["arabic_handles"], list)
        assert any("alef" in h.lower() for h in s["arabic_handles"])

    def test_office_conversion_subkeys(self):
        info = server_info.build_server_info()
        oc = info["office_conversion"]
        for key in (
            "available",
            "engine",
            "libreoffice_version",
            "convert_tool",
            "batch_tool",
            "supported_extensions",
        ):
            assert key in oc
        assert oc["convert_tool"] == "pdf_from_office"
        assert oc["batch_tool"] == "pdf_from_office_batch"
        assert ".docx" in oc["supported_extensions"]
        assert ".xlsx" in oc["supported_extensions"]
        assert ".odt" in oc["supported_extensions"]

    def test_async_jobs_subkeys(self):
        info = server_info.build_server_info()
        aj = info["async_jobs"]
        assert aj["available"] is True
        assert aj["submit_tool"] == "pdf_job_submit"
        assert aj["status_tool"] == "pdf_job_status"
        assert "ocr_pdf" in aj["supported_operations"]
        assert "ocr_pdfs_batch" in aj["supported_operations"]
        assert isinstance(aj["max_concurrent"], int)
        assert aj["max_concurrent"] >= 1

    def test_filesystem_subkeys(self):
        info = server_info.build_server_info()
        fs = info["server_filesystem"]
        assert "visible_roots" in fs
        assert "user" in fs
        assert "running_in_wsl" in fs
        assert "wsl_distro" in fs
        assert isinstance(fs["visible_roots"], list)

    def test_path_translation_subkeys(self):
        info = server_info.build_server_info()
        pt = info["path_translation"]
        assert pt["windows_paths"] is True
        assert pt["wsl_unc_paths"] is True
        assert pt["urls"] is True
        assert "examples" in pt
        # Sanity: example shows C:\X mapping to /mnt/c/X.
        ex = pt["examples"]
        assert any("/mnt/c" in v for v in ex.values())

    def test_ocr_subkeys(self):
        info = server_info.build_server_info()
        ocr = info["ocr"]
        for key in (
            "engine",
            "tesseract_available",
            "languages_installed",
            "default_languages",
            "ocrmypdf_version",
            "parallel_jobs_per_call",
            "parallel_jobs_env_override",
        ):
            assert key in ocr
        assert ocr["default_languages"] == "ara+fra+eng"
        assert isinstance(ocr["parallel_jobs_per_call"], int)
        assert ocr["parallel_jobs_per_call"] >= 1
        assert ocr["parallel_jobs_env_override"] == "PDF_MCP_OCR_JOBS"

    def test_transfer_subkeys(self):
        info = server_info.build_server_info()
        tr = info["transfer"]
        for key in (
            "inbox_dir",
            "max_upload_bytes",
            "ttl_seconds",
            "upload_tool",
            "download_tool",
            "move_tool",
        ):
            assert key in tr
        assert tr["upload_tool"] == "pdf_upload"
        assert tr["download_tool"] == "pdf_download"
        assert tr["move_tool"] == "file_move"
        assert isinstance(tr["max_upload_bytes"], int)
        assert tr["max_upload_bytes"] > 0

    def test_hints_is_non_empty_list_of_strings(self):
        info = server_info.build_server_info()
        hints = info["hints"]
        assert isinstance(hints, list)
        assert len(hints) >= 3
        for h in hints:
            assert isinstance(h, str)
            assert h  # non-empty

    def test_hints_mention_upload(self):
        info = server_info.build_server_info()
        joined = "\n".join(info["hints"])
        assert "pdf_upload" in joined

    def test_hints_mention_path_translation(self):
        info = server_info.build_server_info()
        joined = "\n".join(info["hints"])
        # Should mention at least one of the supported forms.
        assert "Windows" in joined or "C:\\" in joined or "POSIX" in joined

    def test_idempotent(self):
        # Two calls should return structurally identical dicts (modulo
        # any fields that might race; here all values are stable).
        a = server_info.build_server_info()
        b = server_info.build_server_info()
        assert set(a.keys()) == set(b.keys())
        assert a["version"] == b["version"]
        assert a["server_filesystem"]["user"] == b["server_filesystem"]["user"]
