"""文档解析：把上传的 Word / 纯文本文件转成纯文本，交给 RAG 切块与向量化。

只负责「文件 → 文本」，不做切块、不碰数据库，方便单独测试。
"""

import io
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# 文件后缀 -> source_type（写入 sys_knowledge_docs.source_type）
SUPPORTED_SUFFIXES = {
    ".docx": "word",
    ".txt": "text",
    ".md": "text",
    ".markdown": "text",
}

# 单文件文本上限，防止一篇超长文档把向量库撑爆
MAX_TEXT_CHARS = 200_000


class DocumentError(ValueError):
    """解析失败，message 直接返回给前端展示。"""


def parse_document(filename, data):
    """返回 (文本, source_type)。

    失败抛 DocumentError，message 是给用户看的中文提示。
    """
    suffix = Path(filename or "").suffix.lower()

    if suffix == ".doc":
        raise DocumentError(
            "暂不支持 .doc（Word 97-2003 旧格式），请在 Word 里另存为 .docx 后再上传"
        )

    if suffix not in SUPPORTED_SUFFIXES:
        readable = "、".join(sorted(SUPPORTED_SUFFIXES))
        raise DocumentError(f"不支持的文件类型 {suffix or '（无后缀）'}，目前支持 {readable}")

    if not data:
        raise DocumentError("文件内容为空")

    if suffix == ".docx":
        text = _extract_docx(data)
    else:
        text = _decode_text(data)

    text = _normalize(text)

    if not text:
        raise DocumentError("文档里没有解析到文字内容，可能是纯图片或空文档")

    if len(text) > MAX_TEXT_CHARS:
        raise DocumentError(
            f"文档过长（{len(text)} 字），请拆分后上传，单篇上限 {MAX_TEXT_CHARS} 字"
        )

    return text, SUPPORTED_SUFFIXES[suffix]


def _extract_docx(data):
    """按正文顺序抽取段落与表格。

    只取 paragraphs 会丢掉表格，而口径说明常常是表格写的，
    所以这里按 body 子元素顺序遍历。
    """
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise DocumentError("服务端缺少 python-docx 依赖，无法解析 Word") from exc

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        logger.warning("Word 解析失败：%s", exc)
        raise DocumentError("Word 文件解析失败，请确认文件未损坏且为 .docx 格式") from exc

    blocks = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            blocks.append(Paragraph(child, document).text)
        elif child.tag == qn("w:tbl"):
            blocks.append(_table_to_text(Table(child, document)))

    return "\n".join(blocks)


def _table_to_text(table):
    """表格按「单元格 | 单元格」逐行输出，保留表头语义。"""
    lines = []
    for row in table.rows:
        cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _decode_text(data):
    """纯文本按常见编码依次尝试。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentError("文本文件编码无法识别，请另存为 UTF-8 后重试")


def _normalize(text):
    """清理多余空白：行尾空格、连续空行、首尾空白。"""
    lines = [line.rstrip() for line in (text or "").replace("\r\n", "\n").split("\n")]
    cleaned = []
    blank = 0
    for line in lines:
        if line:
            blank = 0
            cleaned.append(line)
            continue
        blank += 1
        if blank <= 1:  # 最多保留一个空行
            cleaned.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned)).strip()
