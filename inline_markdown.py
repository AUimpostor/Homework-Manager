# SPDX-FileCopyrightText: 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# Homework Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Homework Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Homework Manager. If not, see <https://www.gnu.org/licenses/>.

"""The four inline styles understood by the display and dashboard."""

from collections import Counter
import html
import re

_TAGS = {"*": "i", "**": "b", "***": "bi", "~~": "s", "++": "u"}
_TOKEN = re.compile(
    r"\\(?:\*+|~+|\++)"
    r"|!?\[[^\]\n]*\]\([^)\n]*\)"
    r"|(?:https?://|mailto:)[^\s<>]+"
    r"|<[^<>\n]*>"
    r"|\x60+[^\x60\n]+\x60+"
    r"|\*+|~+|\++"
)


def _source_parts(text):
    """保留原始转义和源码位置，供显示和选区编辑共用"""
    base = 0
    for row, line in enumerate(text.split("\n")):
        if row:
            yield base - 1, "\n", frozenset()
        tokens = list(_TOKEN.finditer(line))
        stack = []
        pairs = {}
        for index, token in enumerate(tokens):
            marker = token.group()
            if marker not in _TAGS:
                continue
            if (
                stack and stack[-1][0] == marker
                and not line[token.start() - 1].isspace()
                and tokens[stack[-1][1]].end() < token.start()
            ):
                _, opener = stack.pop()
                pairs[opener] = (_TAGS[marker], 1)
                pairs[index] = (_TAGS[marker], -1)
            elif token.end() < len(line) and not line[token.end()].isspace():
                stack.append((marker, index))

        styles = Counter()
        offset = 0
        for index, token in enumerate(tokens):
            if token.start() > offset:
                yield base + offset, line[offset:token.start()], frozenset(styles)
            marker = token.group()
            if index in pairs:
                tag, change = pairs[index]
                for style in tag:
                    styles[style] += change
                    if not styles[style]:
                        del styles[style]
                offset = token.end()
                continue
            else:
                if marker.startswith("\\"):
                    yield base + token.start() + 1, marker[1:], frozenset(styles)
                else:
                    yield base + token.start(), marker, frozenset(styles)
            offset = token.end()
        if offset < len(line):
            yield base + offset, line[offset:], frozenset(styles)
        base += len(line) + 1


def inline_parts(text):
    """Return (text, styles) spans, pairing delimiters only on the same line."""
    for _, part, styles in _source_parts(text):
        yield part[1:] if part.startswith("\\") and _TOKEN.fullmatch(part) else part, styles


def toggle_inline_style(text, start, end, marker):
    """按可见字符切换格式，返回更新后的源码及选区边界"""
    tag = _TAGS[marker]
    chars = [
        (pos + i, char, styles)
        for pos, part, styles in _source_parts(text)
        for i, char in enumerate(part)
    ]
    selected = [styles for pos, char, styles in chars
                if start <= pos < end and not char.isspace()]
    if not selected:
        return text, start, end
    remove = all(tag in styles for styles in selected)
    runs = []
    for pos, char, styles in chars:
        if start <= pos < end and char != "\n":
            styles = styles - {tag} if remove else styles | {tag}
        runs.append(styles)
    # 行内标记的内侧不能紧邻空白
    for indices, step in ((range(len(chars)), -1), (reversed(range(len(chars))), 1)):
        for i in indices:
            if chars[i][1].isspace():
                neighbor = i + step
                runs[i] &= runs[neighbor] if 0 <= neighbor < len(chars) else frozenset()

    markers = {style: token for token, style in _TAGS.items()}
    output = []
    active = []
    length = 0
    first = last = None
    for i, (pos, char, _) in enumerate(chars):
        styles = runs[i]
        while active and not styles.issuperset(active):
            token = markers[active.pop()]
            output.append(token)
            length += len(token)
        for style in sorted(styles.difference(active)):
            active.append(style)
            output.append(markers[style])
            length += len(markers[style])
        if start <= pos < end:
            if first is None:
                first = length
            last = length + 1
        output.append(char)
        length += 1
    output.extend(markers[style] for style in reversed(active))
    result = "".join(output)
    # 相邻星号可能合并为另一种标记，避免把无法表达的格式写回正文
    actual = [(char, styles) for _, part, styles in _source_parts(result) for char in part]
    if actual != [(char, runs[i]) for i, (_, char, _) in enumerate(chars)]:
        return text, start, end
    return result, first, last


def _plain_text(text):
    # 只有样式标记和对应的反斜杠转义会改变显示内容
    return "*" not in text and "~" not in text and "+" not in text


def inline_html(text):
    """Return safe rich text, or None when the native plain renderer can be used."""
    if _plain_text(text):
        return None
    parts = list(inline_parts(text))
    if not any(styles for _, styles in parts) and "".join(part for part, _ in parts) == text:
        return None
    chunks = []
    for part, styles in parts:
        chunk = html.escape(part)
        for tag in sorted(styles):
            chunk = f"<{tag}>{chunk}</{tag}>"
        chunks.append(chunk)
    return '<span style="white-space: pre-wrap">' + "".join(chunks).replace("\n", "<br>") + "</span>"


def inline_tooltip(text):
    # Qt otherwise guesses whether a tooltip is HTML from its contents
    escaped = html.escape(text)
    return inline_html(text) or ("<span>" + escaped + "</span>" if escaped != text else text)


def formatted_text_layout(text, font):
    """Prepare the text and spans before choosing a wrapping policy."""
    from PySide6.QtGui import QFont, QTextCharFormat, QTextLayout

    if _plain_text(text):
        return QTextLayout(text, font)
    parts = list(inline_parts(text))
    layout = QTextLayout("".join(part for part, _ in parts), font)
    formats = []
    offset = 0
    for part, styles in parts:
        length = len(part.encode("utf-16-le", errors="surrogatepass")) // 2
        if styles:
            entry = QTextLayout.FormatRange()
            entry.start = offset
            entry.length = length
            char_format = QTextCharFormat()
            if "b" in styles:
                char_format.setFontWeight(max(font.weight(), QFont.Weight.Bold))
            if "i" in styles:
                char_format.setFontItalic(True)
            if "s" in styles:
                char_format.setFontStrikeOut(True)
            if "u" in styles:
                char_format.setFontUnderline(True)
            entry.format = char_format
            formats.append(entry)
        offset += length
    layout.setFormats(formats)
    return layout


def inline_layout(text, font):
    """Shape the full line so formatted spans share its baseline and direction."""
    from PySide6.QtGui import QTextOption

    layout = formatted_text_layout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.NoWrap)
    layout.setTextOption(option)
    layout.beginLayout()
    line = layout.createLine()
    layout.endLayout()
    return layout, line


def draw_inline_text(painter, rect, alignment, text, *, elide=False, highlights=None):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QPainter

    rect = QRectF(rect)
    if rect.isEmpty():
        return
    if inline_html(text) is None:
        if elide:
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.drawText(rect, alignment, text)
        painter.restore()
        return
    layout, line = inline_layout(text.replace("\n", " "), painter.font())
    if not line.isValid():
        return
    width = line.horizontalAdvance()
    x = rect.left()
    if alignment & Qt.AlignmentFlag.AlignRight:
        x += rect.width() - width
    elif alignment & Qt.AlignmentFlag.AlignHCenter:
        x += (rect.width() - width) / 2
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
    if elide and width > rect.width():
        ellipsis = "…"
        ellipsis_width = painter.fontMetrics().horizontalAdvance(ellipsis)
        if ellipsis_width < rect.width():
            area = rect.adjusted(0, 0, -ellipsis_width, 0)
            painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, ellipsis)
            painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
        else:
            painter.restore()
            return
    spans = highlights(layout.text()) if highlights else []
    layout.draw(painter, QPointF(x, rect.center().y() - line.height() / 2), spans)
    painter.restore()
