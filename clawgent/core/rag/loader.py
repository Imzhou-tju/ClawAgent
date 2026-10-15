from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup, NavigableString
import markdown

from .pdf_backends import PyPDF2Backend, get_pdf_backend
from .text_utils import normalize_text


SUPPORTED_EXTENSIONS = {'.txt', '.md', '.markdown', '.pdf'}

# 读完要换行的块级标签
_BLOCK_TAGS = {
    'p', 'div', 'tr', 'br', 'li', 'ul', 'ol', 'table', 'thead', 'tbody',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'blockquote', 'hr', 'section',
}
# 行内标签：前后都不加分隔符，避免把一句话劈成好几行
_INLINE_TAGS = {'code', 'span', 'a', 'strong', 'em', 'b', 'i', 'del', 'sup', 'sub'}
# 表格单元格之间的连接符
_CELL_SEP = ' | '

_CANDIDATE_ENCODINGS = ('utf-8', 'gb18030', 'utf-16')


def read_text_any(path: Path) -> str:
    """读文本文件，按 utf-8 → gb18030 → utf-16 顺序试编码，不再静默丢字符。

    原来写死 `read_text(encoding='utf-8', errors='ignore')`：一份 GBK 文档会丢掉
    大半内容且没有任何提示，带着残缺文本进库，检索时表现为「好像没收录」却查不出原因。
    """
    data = path.read_bytes()
    for enc in _CANDIDATE_ENCODINGS:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        text = data.decode('utf-8', errors='replace')
    except Exception:
        text = data.decode('gb18030', errors='ignore')
    bad = text.count('\ufffd')
    if bad:
        print(f"[Loader] {path.name} 不是 utf-8/gbk/utf-16，替换了 {bad} 个无法识别的字符")
    return text


def _render_table(table) -> str:
    """把 <table> 渲染成每行一条、自带列名的文本。

    一行一个单元格那种写法（原来 get_text 的默认行为）会让每一行丢掉列名，
    检索只能拿到孤立的词。这里把表头的值写进每一行：
        `判定=VERIFIED；条件=quote 归一化后完整出现在来源正文中`
    """
    rows = []
    for tr in table.find_all('tr'):
        cells = [c.get_text(' ', strip=True) for c in tr.find_all(['th', 'td'])]
        cells = [c for c in cells if c]
        if not cells:
            continue
        rows.append(cells)

    if not rows:
        return ""
    if len(rows) == 1:
        return _CELL_SEP.join(rows[0])

    header = rows[0]
    out = []
    for cells in rows[1:]:
        # 全都是分隔线的一行跳过：`|------|------|`
        if all(set(c) <= set('-:| ') for c in cells):
            continue
        # 列数对不上时不做列名对齐，避免把值塞进错误的列
        if len(cells) == len(header) and any(h.strip() for h in header):
            out.append('；'.join(f"{h}={c}" for h, c in zip(header, cells)))
        else:
            out.append(_CELL_SEP.join(cells))
    if out:
        return '\n'.join(out)
    return _CELL_SEP.join(header)


def _render(node) -> str:
    """按标签决定要不要换行：块级换行，行内不换，表格走单独渲染。"""
    if isinstance(node, NavigableString):
        return str(node)
    tag = getattr(node, 'name', None)
    if tag is None:
        return str(node)
    if tag == 'table':
        return '\n' + _render_table(node) + '\n'
    if tag == 'pre':
        # 代码块整段保留，缩进交给 normalize_text 保护
        return '\n' + node.get_text() + '\n'
    if tag == 'br':
        return '\n'
    inner = ''.join(_render(c) for c in node.children)
    if tag in _BLOCK_TAGS:
        return inner + '\n'
    if tag in _INLINE_TAGS:
        return inner
    return inner


class DocumentLoader:
    def __init__(self) -> None:
        # 可插拔 PDF 后端（pypdf2 / mineru），由 config.RAG_PDF_BACKEND 决定
        self._pdf_backend = get_pdf_backend()

    def load(self, file_path: str) -> str:
        path = Path(file_path)
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError(f'Unsupported file type: {suffix}')
        if suffix == '.pdf':
            return self._load_pdf(path)
        if suffix in {'.md', '.markdown'}:
            return self._load_markdown(path)
        return normalize_text(read_text_any(path))

    def _load_pdf(self, path: Path) -> str:
        try:
            return self._pdf_backend.parse(path)
        except Exception as e:
            # 任何后端失败（MinerU 超时/网络等）都降级本地 PyPDF2，绝不阻断索引
            print(f"[PDF] {type(self._pdf_backend).__name__} 解析失败，降级 PyPDF2: {e}")
            return PyPDF2Backend().parse(path)

    def _load_markdown(self, path: Path) -> str:
        raw = read_text_any(path)
        # 开 tables 扩展：不然 markdown 表会以 `| a | b |` 的原始样子混在正文里
        html = markdown.markdown(raw, extensions=['tables', 'fenced_code'])
        soup = BeautifulSoup(html, 'html.parser')
        text = ''.join(_render(c) for c in soup.children)
        return normalize_text(text)
