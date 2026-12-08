"""多后端 Datasheet PDF / 文本读取器与关键章节页码智能切片器。"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from pathlib import Path


class PdfReadError(RuntimeError):
    """无法读取或解析 PDF 手册时抛出。"""


# 用于从数百页芯片手册中精准筛选高价值页的关键词打分表
SECTION_KEYWORDS: tuple[tuple[str, int], ...] = (
    ("pinout", 5),
    ("pin definition", 6),
    ("pin description", 6),
    ("pin assignment", 6),
    ("alternate function", 6),
    ("strapping", 6),
    ("引脚定义", 6),
    ("引脚说明", 6),
    ("引脚功能", 6),
    ("复用功能", 6),
    ("absolute maximum", 5),
    ("绝对最大额定", 5),
    ("electrical characteristics", 4),
    ("电气特性", 4),
    ("thermal resistance", 5),
    ("thermal characteristics", 5),
    ("rthja", 5),
    ("θja", 5),
    ("热阻", 5),
    ("dropout voltage", 4),
    ("v_ih", 4),
    ("vih", 4),
    ("5v-tolerant", 5),
    ("five-volt tolerant", 5),
)


@dataclass
class DatasheetDocument:
    source_path: str
    backend: str
    total_pages: int
    pages: list[str]

    def full_text(self) -> str:
        return "\n\n".join(self.pages)

    def select_key_excerpts(self, max_chars: int = 18000) -> tuple[str, list[int]]:
        """按工程关键章节相关性精选页面片段，防止百页 PDF 撑爆大模型上下文。"""
        if not self.pages:
            return "", []

        scored: list[tuple[int, int]] = []
        for idx, page_txt in enumerate(self.pages):
            low = page_txt.lower()
            score = 0
            # 第 1~2 页通常是概述与核心特征摘要，给基础权重
            if idx < 2:
                score += 4
            for kw, w in SECTION_KEYWORDS:
                if kw in low:
                    score += w
            if score > 0:
                scored.append((-score, idx))

        if not scored:
            scored = [(0, i) for i in range(min(8, len(self.pages)))]
        scored.sort()

        selected_indices: list[int] = []
        chunks: list[str] = []
        budget = max_chars
        for _, idx in scored:
            text = self.pages[idx].strip()
            if not text:
                continue
            header = f"\n--- [Page {idx + 1}] ---\n"
            piece = header + text
            if len(piece) > budget:
                if budget > 500:
                    chunks.append(piece[:budget])
                    selected_indices.append(idx + 1)
                break
            chunks.append(piece)
            selected_indices.append(idx + 1)
            budget -= len(piece)

        selected_indices.sort()
        return "".join(chunks), selected_indices


def _fallback_extract_pdf_streams(pdf_bytes: bytes) -> list[str]:
    """零依赖轻量兜底：扫描标准文字型 PDF 中的 FlateDecode 流与括号文本操作符 (Tj/TJ)。"""
    extracted_segments: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        raw_stream = match.group(1)
        data = raw_stream
        try:
            data = zlib.decompress(raw_stream)
        except zlib.error:
            pass
        # 提取 ASCII/UTF-8 可读括号文本块
        tokens = re.findall(rb"\(([^()\\]{2,200})\)", data)
        if tokens:
            line = " ".join(t.decode("latin-1", errors="ignore") for t in tokens)
            cleaned = re.sub(r"\s+", " ", line).strip()
            if len(cleaned) >= 12:
                extracted_segments.append(cleaned)
    return extracted_segments


def read_datasheet_document(file_path: str | Path) -> DatasheetDocument:
    """读取本地 .pdf / .txt / .md 芯片手册，自动探测最优已安装 PDF 解析后端。"""
    p = Path(file_path).expanduser().resolve()
    if not p.is_file():
        raise PdfReadError(f"芯片手册文件不存在: {p}")

    suffix = p.suffix.lower()
    if suffix in (".txt", ".md", ".csv", ".json"):
        raw = p.read_text(encoding="utf-8", errors="replace")
        # 按分页符或固定长度切分为逻辑页
        pages = [chunk.strip() for chunk in re.split(r"\f|(?:\r?\n---+\s*Page\s+\d+.*?\r?\n)", raw) if chunk.strip()]
        if not pages:
            pages = [raw]
        return DatasheetDocument(source_path=str(p), backend="plain_text", total_pages=len(pages), pages=pages)

    if suffix != ".pdf":
        raise PdfReadError(f"不支持的手册文件扩展名 '{suffix}'（支持 .pdf / .txt / .md）")

    # 1. 优先尝试 PyMuPDF (fitz)
    try:
        import fitz  # type: ignore[import-not-found]

        doc = fitz.open(str(p))
        pages = [page.get_text("text") or "" for page in doc]
        doc.close()
        return DatasheetDocument(source_path=str(p), backend="pymupdf", total_pages=len(pages), pages=pages)
    except ImportError:
        pass

    # 2. 其次尝试 pdfplumber
    try:
        import pdfplumber  # type: ignore[import-not-found]

        with pdfplumber.open(str(p)) as pdf:
            pages = [(page.extract_text() or "") for page in pdf.pages]
        return DatasheetDocument(source_path=str(p), backend="pdfplumber", total_pages=len(pages), pages=pages)
    except ImportError:
        pass

    # 3. 其次尝试 pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(str(p))
            pages = [(page.extract_text() or "") for page in reader.pages]
            return DatasheetDocument(source_path=str(p), backend=mod_name, total_pages=len(pages), pages=pages)
        except ImportError:
            continue

    # 4. 零第三方库兜底：尝试基础 FlateDecode 文本流提取；若仍为空则提示安装 pypdf/pymupdf
    pdf_bytes = p.read_bytes()
    fallback_pages = _fallback_extract_pdf_streams(pdf_bytes)
    if fallback_pages:
        return DatasheetDocument(
            source_path=str(p),
            backend="builtin_flate_fallback",
            total_pages=len(fallback_pages),
            pages=fallback_pages,
        )

    raise PdfReadError(
        "当前 Python 环境未安装 PDF 解析库且该 PDF 使用了高级字体编码/压缩。"
        "请运行 `pip install pypdf` 或 `pip install pymupdf` 后重试。"
    )
