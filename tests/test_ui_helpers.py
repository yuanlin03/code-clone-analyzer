import pytest

from codeclone.clone_detector import SourceRegion
from codeclone.ui_helpers import decode_java_uploads, highlighted_source_html, uploaded_display_names


def region(source, start_text, end_text):
    data = source.encode("utf-8")
    start = data.index(start_text.encode("utf-8"))
    end = start + len(end_text.encode("utf-8"))
    return SourceRegion(0, 1, start, end, 1, 1, 0, 0)


def test_highlight_utf8_multiline_and_exclusive_end():
    source = "class A {\r\n  String café = \"值\";\r\n}"
    selected = '"值"'
    start = source.encode().index(selected.encode())
    end = start + len(selected.encode())
    html = highlighted_source_html(source, SourceRegion(1, 2, start, end, 2, 2, 17, 22), "A.java")
    assert "<mark>&quot;值&quot;</mark>" in html
    assert "café" in html and "\r\n" in html
    assert "<mark>" not in html[html.index("</mark>") + len("</mark>"):]
    assert "A.java" in html


def test_highlight_escapes_html_and_script_like_source_and_label():
    source = '<script>alert("x")</script> & value'
    start = source.index("alert")
    region = SourceRegion(0, 1, start, start + len("alert"), 1, 1, start, start + 5)
    html = highlighted_source_html(source, region, '<img src=x onerror="x">')
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html and "&lt;img" in html
    assert "<mark>alert</mark>" in html


def test_highlight_ascii_preserves_unselected_source_and_full_source_match():
    source = "class A {\n    int f() { return 1; }\n}\n"
    region = SourceRegion(0, 1, 0, len(source.encode("utf-8")), 1, 3, 0, 0)
    html = highlighted_source_html(source, region)
    assert f"<mark>{source}</mark>" in html
    assert html.count("<mark>") == html.count("</mark>") == 1


def test_highlight_partial_region_preserves_prefix_and_suffix_with_utf8():
    source = "class Café {\n    // 前置\n    int 値 = 1;\n}\n"
    selected = "int 値 = 1;"
    start = source.encode("utf-8").index(selected.encode("utf-8"))
    end = start + len(selected.encode("utf-8"))
    region = SourceRegion(2, 7, start, end, 3, 3, 4, 16)
    html = highlighted_source_html(source, region)
    before, after = source.encode("utf-8")[:start].decode(), source.encode("utf-8")[end:].decode()
    assert f"{before}<mark>{selected}</mark>{after}" in html


def test_highlight_rejects_invalid_byte_ranges():
    with pytest.raises(ValueError, match="outside"):
        highlighted_source_html("é", SourceRegion(0, 1, -1, 2, 1, 1, 1, 2))
    with pytest.raises(ValueError, match="outside"):
        highlighted_source_html("x", SourceRegion(0, 1, 0, 2, 1, 1, 0, 2))


def test_upload_names_duplicate_detection_and_path_display():
    class Upload:
        def __init__(self, name):
            self.name = name
            self.data = b"class A {}"

        def getvalue(self):
            return self.data

    assert uploaded_display_names([Upload("../../A.java"), Upload("B.java")]) == ("../../A.java", "B.java")
    sources, labels = decode_java_uploads([Upload("../../A.java"), Upload("B.java")], 100)
    assert tuple(sources) == ("upload_000.java", "upload_001.java")
    assert labels == ("../../A.java", "B.java")
    with pytest.raises(ValueError, match="重复"):
        uploaded_display_names([Upload("same.java"), Upload("same.java")])
    with pytest.raises(ValueError, match="上限"):
        decode_java_uploads([Upload("large.java")], 2)

    broken = Upload("broken.java")
    broken.data = b"\xff"
    with pytest.raises(ValueError, match="UTF-8"):
        decode_java_uploads([broken], 10)
