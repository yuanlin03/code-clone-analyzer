from dataclasses import FrozenInstanceError
import pytest

from codeclone.tokenizer import tokenize_java


def pairs(source):
    return [(t.kind, t.text) for t in tokenize_java(source)]


def test_whitespace_comments_invariant_and_keywords_operators():
    a = "class A{int f(int x){return x+1;}}"
    b = "class A { /*gone*/ int f ( int x ) { //gone\n return x + 1 ; } }"
    assert pairs(a) == pairs(b)
    assert [text for kind, text in pairs(a) if kind in {"class", "return", "+"}] == ["class", "return", "+"]


def test_literal_atoms_comments_escapes_text_blocks_and_numbers():
    source = '''class A { String s="// not comment /* x */"; String e="a\\\"b"; char c='\\n';
      String t="""text // and /* */"""; int n=0x2a; double d=1.25e2; }'''
    ts = tokenize_java(source)
    literals = [t.text for t in ts if t.kind in {"string_literal", "character_literal", "hex_integer_literal", "decimal_floating_point_literal"}]
    assert literals == ['"// not comment /* x */"', '"a\\\"b"', "'\\n'", '"""text // and /* */"""', "0x2a", "1.25e2"]
    assert all(t.kind not in {"line_comment", "block_comment"} for t in ts)


def test_empty_comments_utf8_ranges_crlf_and_ordering():
    assert tokenize_java("") == []
    assert tokenize_java("//x\n/*y*/") == []
    source = "class É {\r\n int café;\r\n}"
    ts = tokenize_java(source)
    assert [t.start_byte for t in ts] == sorted(t.start_byte for t in ts)
    token = next(t for t in ts if t.text == "café")
    data = source.encode()
    assert data[token.start_byte:token.end_byte].decode() == "café"
    assert token.end_byte - token.start_byte == len("café".encode())
    assert (token.start_line, token.start_column) == (2, 5)
    assert ts[0].text == "class" and ts[0].start_line == 1


def test_token_immutable():
    token = tokenize_java("class A {}")[0]
    with pytest.raises(FrozenInstanceError):
        token.text = "other"
