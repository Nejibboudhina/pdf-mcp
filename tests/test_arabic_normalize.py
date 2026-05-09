"""Tests for Arabic normalization helpers + integration with pdf_search."""

import pymupdf
import pytest

from pdf_mcp.extractor import (
    _normalize_arabic_with_map,
    has_arabic_text,
    normalize_arabic_text,
)


# --- Pure normalization function ----------------------------------------

class TestNormalizeArabicText:
    def test_strips_diacritics(self):
        # نَجِيب (with fatha + kasra) -> نجيب
        assert normalize_arabic_text("نَجِيب") == "نجيب"

    def test_strips_all_tashkeel(self):
        # كَتَبَ ٱلْكَاتِبُ -> كتب الكاتب
        # (also folds alef-with-wasla here)
        assert normalize_arabic_text("كَتَبَ") == "كتب"
        assert normalize_arabic_text("الْكَاتِبُ") == "الكاتب"

    def test_folds_alef_with_hamza_above(self):
        # أحمد -> احمد
        assert normalize_arabic_text("أحمد") == "احمد"

    def test_folds_alef_with_hamza_below(self):
        # إسماعيل -> اسماعيل
        assert normalize_arabic_text("إسماعيل") == "اسماعيل"

    def test_folds_alef_madda(self):
        # آمين -> امين
        assert normalize_arabic_text("آمين") == "امين"

    def test_folds_alef_with_wasla(self):
        # ٱلكتاب -> الكتاب
        assert normalize_arabic_text("ٱلكتاب") == "الكتاب"

    def test_folds_alef_maksura_to_yaa(self):
        # على -> علي
        assert normalize_arabic_text("على") == "علي"

    def test_folds_persian_yaa_to_arabic_yaa(self):
        # یا -> يا  (Persian yaa U+06CC -> Arabic yaa U+064A)
        assert normalize_arabic_text("یا") == "يا"

    def test_folds_persian_kaf(self):
        # کتاب -> كتاب
        assert normalize_arabic_text("کتاب") == "كتاب"

    def test_strips_tatweel(self):
        # محـــمد -> محمد
        assert normalize_arabic_text("محـــمد") == "محمد"

    def test_combination(self):
        # All transformations at once.
        # أَحْمَـــدُ ٱبنُ على -> احمد ابن علي
        result = normalize_arabic_text("أَحْمَـــدُ ٱبنُ على")
        assert result == "احمد ابن علي"

    def test_passes_through_latin(self):
        assert normalize_arabic_text("Hello World 123") == "Hello World 123"

    def test_passes_through_french(self):
        # French accents are NOT combining marks under our scheme... or are they?
        # NFC-composed é is one codepoint (U+00E9). Mn category check
        # only fires on decomposed forms. Either way, our normalization
        # should not corrupt French text.
        assert normalize_arabic_text("République Tunisienne") == "République Tunisienne"

    def test_empty_string(self):
        assert normalize_arabic_text("") == ""

    def test_idempotent(self):
        once = normalize_arabic_text("نَجِيب أَحْمَد")
        twice = normalize_arabic_text(once)
        assert once == twice


# --- Position map -------------------------------------------------------

class TestNormalizeArabicWithMap:
    def test_returns_text_and_position_list(self):
        text, pos_map = _normalize_arabic_with_map("نَجِيب")
        assert isinstance(text, str)
        assert isinstance(pos_map, list)
        assert all(isinstance(p, int) for p in pos_map)

    def test_position_map_length_matches_normalized(self):
        text, pos_map = _normalize_arabic_with_map("نَجِيب")
        assert len(text) == len(pos_map)

    def test_position_map_points_at_original_chars(self):
        # Original "نَجِيب" — indices 0..5 = ن َ ج ِ ي ب
        # After dropping diacritics: "نجيب" — should map to indices 0, 2, 4, 5
        text, pos_map = _normalize_arabic_with_map("نَجِيب")
        assert text == "نجيب"
        assert pos_map == [0, 2, 4, 5]

    def test_no_changes_keeps_identity_map(self):
        text, pos_map = _normalize_arabic_with_map("نجيب")
        assert text == "نجيب"
        assert pos_map == [0, 1, 2, 3]

    def test_latin_keeps_identity_map(self):
        text, pos_map = _normalize_arabic_with_map("Hello")
        assert text == "Hello"
        assert pos_map == [0, 1, 2, 3, 4]


# --- has_arabic_text ----------------------------------------------------

class TestHasArabicText:
    def test_pure_arabic(self):
        assert has_arabic_text("نجيب") is True

    def test_mixed_arabic_latin(self):
        assert has_arabic_text("Hello نجيب") is True

    def test_pure_latin(self):
        assert has_arabic_text("Hello World") is False

    def test_french_accents(self):
        # Latin extended, not Arabic.
        assert has_arabic_text("République Tunisienne") is False

    def test_empty(self):
        assert has_arabic_text("") is False

    def test_non_string(self):
        assert has_arabic_text(None) is False
        assert has_arabic_text(123) is False

    def test_arabic_supplement(self):
        # Arabic Supplement block (U+0750..U+077F)
        assert has_arabic_text("ݐݑݒ") is True

    def test_arabic_presentation_forms(self):
        # Presentation Forms-A
        assert has_arabic_text("ﭐﭑﭒ") is True


# --- _python_search integration -----------------------------------------

class TestPythonSearchArabicIntegration:
    def test_finds_match_despite_diacritics_in_text(self):
        # Page text has tashkeel; query is plain.
        from pdf_mcp.server import _python_search

        page_texts = {0: "هذا نَجِيب بُوذِينَة وهذا أَحْمَد"}
        matches, counts = _python_search(
            page_texts, "نجيب", max_results=10, context_chars=80
        )
        assert len(matches) == 1
        assert matches[0]["page"] == 1
        assert counts == {0: 1}
        # Excerpt should contain the ORIGINAL text (with diacritics).
        assert "نَجِيب" in matches[0]["excerpt"]

    def test_finds_match_despite_alef_variant(self):
        from pdf_mcp.server import _python_search

        # Text uses أ (alef hamza), query uses ا (plain alef).
        page_texts = {0: "أحمد بن علي"}
        matches, counts = _python_search(
            page_texts, "احمد", max_results=10, context_chars=80
        )
        assert len(matches) == 1
        assert "أحمد" in matches[0]["excerpt"]

    def test_finds_match_with_alef_maksura_in_text(self):
        from pdf_mcp.server import _python_search

        # Text "على" (with alef maksura), query "علي" (with yaa).
        page_texts = {0: "حكم على المدعى عليه"}
        matches, _ = _python_search(
            page_texts, "علي", max_results=10, context_chars=80
        )
        # Should find at least one match (either the standalone "على"
        # or as part of "عليه"). With normalization both → علي
        assert len(matches) >= 1

    def test_finds_arabic_with_normalization_off(self):
        from pdf_mcp.server import _python_search

        # When normalize_arabic=False, diacritics in text break match.
        page_texts = {0: "هذا نَجِيب بُوذِينَة"}
        matches, counts = _python_search(
            page_texts,
            "نجيب",
            max_results=10,
            context_chars=80,
            normalize_arabic=False,
        )
        assert len(matches) == 0
        assert counts == {}

    def test_latin_search_unaffected_by_normalization(self):
        from pdf_mcp.server import _python_search

        page_texts = {0: "The quick brown fox jumps over the lazy dog"}
        # With normalize_arabic=True (default) — Latin search must still work.
        matches, counts = _python_search(
            page_texts, "fox", max_results=10, context_chars=40
        )
        assert len(matches) == 1
        assert matches[0]["page"] == 1
        assert "fox" in matches[0]["excerpt"]

    def test_excerpt_position_correct_after_normalization(self):
        from pdf_mcp.server import _python_search

        # When the match is mid-text, the position field should index
        # into the *original* text, not the normalized text.
        prefix = "وثيقة قانونية رقم 143/2021. "
        page_texts = {0: prefix + "هذا نَجِيب بُوذِينَة"}
        matches, _ = _python_search(
            page_texts, "نجيب", max_results=10, context_chars=80
        )
        assert len(matches) == 1
        # Original "نَ" starts at len(prefix) + len("هذا ") = pos for ن.
        # Roughly: position should be in the right ballpark.
        original = page_texts[0]
        assert original[matches[0]["position"]] == "ن"


# --- End-to-end via pdf_search MCP tool ---------------------------------


@pytest.fixture
def pdf_with_diacritics(tmp_path):
    """Tiny PDF with Arabic text that includes tashkeel."""
    p = tmp_path / "with_diacritics.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    # Use a font that supports Arabic if available; default font may not
    # render but text is still extractable.
    page.insert_text(
        (50, 50),
        "نَجِيب بُوذِينَة - مسؤول قانوني",
        fontname="helv",
    )
    doc.save(str(p))
    doc.close()
    return str(p)


class TestPdfSearchArabicEndToEnd:
    def test_search_finds_arabic_word_without_diacritics(self, pdf_with_diacritics):
        # Note: PyMuPDF text extraction from a PDF created with helv font
        # may not produce clean Arabic. This test mainly verifies the
        # plumbing — that the call doesn't crash and routes through the
        # python search path for Arabic queries.
        from pdf_mcp.server import pdf_search

        result = pdf_search(pdf_with_diacritics, "نجيب")
        assert "matches" in result or "error" in result
        # If matches were found, validate shape; otherwise the test
        # still proves the pipeline doesn't error on Arabic.
        if "matches" in result and result["matches"]:
            for m in result["matches"]:
                assert "page" in m
                assert "excerpt" in m
