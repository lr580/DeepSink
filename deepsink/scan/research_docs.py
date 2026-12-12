"""独立提取研究索引和状态页的标题、列表、时间原文及链接。"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit


OBSERVED_TIME = re.compile(r'(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?|\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?')
LIST_ITEM = re.compile(r'^( *)(?:[-+*]|\d+[.)])\s+(.*)$')
HEADING = re.compile(r'^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$')
FENCE = re.compile(r'^\s*(`{3,}|~{3,})')


@dataclass(frozen=True)
class ResearchLink:
    """文档中的一个行内 Markdown 链接。"""

    label: str
    """ 链接的展示文本，保留原 Markdown 标记。 """
    target: str
    """ 原始链接目标，包含查询参数与片段。 """
    line: int
    """ 链接起始行号，从 1 开始。 """
    resolved_target: str
    """ 相对文件链接按源文档目录解析为绝对路径并保留片段；URL 保留原值。 """


@dataclass
class ResearchEntry:
    """一个列表条目及其子条目；同一条目中的多项实验保留共同上下文。"""

    text: str
    """ 本条目的正文及续行，移除首行列表符号，保留 Markdown 内容。 """
    line: int
    """ 首行在原文中的行号，从 1 开始。 """
    end_line: int
    """ 本条目含子条目的最后一行，闭区间。 """
    links: list[ResearchLink] = field(default_factory=list)
    """ 本条目正文中的链接，子条目的链接保存在各自条目。 """
    children: list['ResearchEntry'] = field(default_factory=list)
    """ 按原文顺序保存的下级列表条目。 """

    @property
    def observed_times(self) -> list[str]:
        """返回正文出现的日期及时间原文；省略的年份与时区由使用方结合上下文解释。"""
        return OBSERVED_TIME.findall(self.text)

    @property
    def next_steps(self) -> list['ResearchEntry']:
        """收集本条目及下级条目中以“下一步”开头的正文。"""
        own = [self] if self.text.lstrip('*_ ').startswith('下一步') else []
        return own + [item for child in self.children for item in child.next_steps]

    @property
    def observations(self) -> list['ResearchEntry']:
        """收集带日期或时间的原文条目，保留一条记录涉及多个任务的情况。"""
        own = [self] if self.observed_times else []
        return own + [item for child in self.children for item in child.observations]


@dataclass
class ResearchSection:
    """标题层级及其直接正文；下一级标题通过 heading_path 定位。"""

    heading_path: tuple[str, ...]
    """ 从文档标题到当前标题的路径；标题前的正文使用空元组。 """
    level: int
    """ Markdown 标题级别 1–6，标题前的正文为 0。 """
    line: int
    """ 标题所在行号；无标题的开头正文从第 1 行起。 """
    end_line: int
    """ 下一个标题之前的最后一行，闭区间。 """
    body: str
    """ 当前标题之后、下一个标题之前的 Markdown 原文，包含列表和普通段落。 """
    entries: list[ResearchEntry]
    """ 直接正文中的列表树，保留原始顺序和嵌套关系。 """
    links: list[ResearchLink]
    """ 当前标题及直接正文内的行内链接，包含列表中的链接。 """


@dataclass
class ResearchDocument:
    """可独立消费的研究文档提取结果。"""

    source_path: str
    """ 读取的源文件绝对路径，作为行号和相对链接的定位基准。 """
    kind: str
    """ index 或 status，分别由两个公开读取函数指定。 """
    original_body: str
    """ 整份 Markdown 原文，保留换行格式，供后续录入 plan 或人工核对。 """
    sections: list[ResearchSection]
    """ 按原文顺序保存的标题及直接正文。 """


def _links(text, line, source):
    """读取行内链接，兼容括号路径与尖括号路径，并保留原目标。"""
    result = []
    for match in re.finditer(r'(?<!!)\[([^\]\n]+)\]\(', text):
        start, cursor, depth = match.end(), match.end(), 1
        angled = text[start:start + 1] == '<'
        while cursor < len(text) and depth:
            char = text[cursor]
            if char == '\\':
                cursor += 2
                continue
            if char == '>' and angled:
                angled = False
            elif not angled and char in '()':
                depth += 1 if char == '(' else -1
            cursor += 1
        if depth:
            continue
        raw = text[start:cursor - 1].strip()
        target = raw[1:raw.index('>')] if raw.startswith('<') and '>' in raw else raw.split()[0] if raw else ''
        parts = urlsplit(target)
        resolved = target
        if not parts.scheme and not parts.netloc:
            resolved = str((source.parent / unquote(parts.path)).resolve()) if parts.path else str(source)
            resolved += ('?' + parts.query if parts.query else '') + ('#' + parts.fragment if parts.fragment else '')
        result.append(ResearchLink(match[1], target, line + text.count('\n', 0, match.start()), resolved))
    return result


def _entries(lines, source):
    """按缩进构建列表树，代码围栏内的文本仅作为原文保存。"""
    roots, stack, fence = [], [], ''
    for number, raw in lines:
        marker = FENCE.match(raw)
        if marker and not fence:
            fence = marker[1]
        elif marker and marker[1][0] == fence[:1] and len(marker[1]) >= len(fence):
            fence = ''
            marker = None
        item = LIST_ITEM.match(raw) if not fence and marker is None else None
        if item:
            indent = len(item[1])
            while stack and stack[-1][0] >= indent:
                stack.pop()
            entry = ResearchEntry(item[2], number, number, _links(item[2], number, source))
            (stack[-1][1].children if stack else roots).append(entry)
            stack.append((indent, entry))
        elif stack and raw.strip():
            indent = len(raw) - len(raw.lstrip(' '))
            while stack and indent <= stack[-1][0]:
                stack.pop()
            if stack:
                stack[-1][1].text += '\n' + raw
                if not fence and marker is None:
                    stack[-1][1].links.extend(_links(raw, number, source))
        for _, parent in stack:
            parent.end_line = number
    return roots


def _read(path, kind):
    """读取源文件并提取标题与列表；行号以原文件为准。"""
    source = Path(path).expanduser().resolve(strict=True)
    with source.open(encoding='utf-8-sig', newline='') as stream:
        original = stream.read()
    lines = original.splitlines(keepends=True)
    document = ResearchDocument(str(source), kind, original, [])
    headings, fence = [], ''
    section, body_lines, section_lines = None, [], []
    for number, raw in enumerate(lines, 1):
        marker = FENCE.match(raw)
        if marker and not fence:
            fence = marker[1]
        elif marker and marker[1][0] == fence[:1] and len(marker[1]) >= len(fence):
            fence = ''
        heading = HEADING.match(raw.rstrip('\r\n')) if not fence and marker is None else None
        if heading:
            if section is not None:
                section.body = ''.join(body_lines)
                section.entries = _entries(section_lines, source)
                section.end_line = number - 1
            level, title = len(heading[1]), heading[2]
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, title))
            section = ResearchSection(tuple(item[1] for item in headings), level, number, number, '', [], _links(raw, number, source))
            document.sections.append(section)
            body_lines, section_lines = [], []
        else:
            if section is None:
                section = ResearchSection((), 0, number, number, '', [], [])
                document.sections.append(section)
            body_lines.append(raw)
            section_lines.append((number, raw.rstrip('\r\n')))
            if not fence and marker is None:
                section.links.extend(_links(raw, number, source))
    if section is not None:
        section.body = ''.join(body_lines)
        section.entries = _entries(section_lines, source)
        section.end_line = len(lines)
    return document


def read_research_index(path) -> ResearchDocument:
    """提取研究问题、层级及资料链接，返回带原文和来源位置的 index 文档。"""
    return _read(path, 'index')


def read_research_status(path) -> ResearchDocument:
    """提取进展、下一步及时间原文，返回带完整条目上下文的 status 文档。"""
    return _read(path, 'status')
