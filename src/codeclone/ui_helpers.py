"""Small safe rendering helpers for the Streamlit presentation layer."""

from html import escape

from .clone_detector import SourceRegion


def highlighted_source_html(source: str, region: SourceRegion, label: str = "") -> str:
    """Return escaped HTML highlighting the exact half-open UTF-8 byte span."""
    data = source.encode("utf-8")
    if not (0 <= region.start_byte <= region.end_byte <= len(data)):
        raise ValueError("source region byte range is outside the source")
    try:
        prefix = data[:region.start_byte].decode("utf-8")
        selected = data[region.start_byte:region.end_byte].decode("utf-8")
        suffix = data[region.end_byte:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("source region splits a UTF-8 character") from exc
    title = f'<div class="source-label">{escape(label, quote=True)}</div>' if label else ""
    return (
        '<div class="source-view">'
        f"{title}<pre><code>{escape(prefix, quote=True)}"
        f'<mark>{escape(selected, quote=True)}</mark>{escape(suffix, quote=True)}'
        "</code></pre></div>"
    )


def uploaded_display_names(uploaded_files) -> tuple[str, ...]:
    """Return uploaded names only for display and reject duplicate basenames."""
    names = tuple(file.name for file in uploaded_files)
    if len(set(names)) != len(names):
        raise ValueError("上传文件中存在重复文件名，请重命名后再试。")
    return names


def decode_java_uploads(uploaded_files, max_source_bytes: int) -> tuple[dict[str, str], tuple[str, ...]]:
    """Strictly decode uploads under generated safe names; filenames stay labels only."""
    names = uploaded_display_names(uploaded_files)
    if any(not name.lower().endswith(".java") for name in names):
        raise ValueError("只接受 .java 文件。")
    sources = {}
    for index, item in enumerate(uploaded_files):
        content = item.getvalue()
        if len(content) > max_source_bytes:
            raise ValueError(f"{item.name}: 文件超过 {max_source_bytes} 字节上限。")
        try:
            text = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{item.name}: 文件必须是有效的 UTF-8 文本。") from exc
        sources[f"upload_{index:03d}.java"] = text
    return sources, names
