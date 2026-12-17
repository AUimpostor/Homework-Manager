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

import csv
from datetime import datetime
import io
import json
import re
import unicodedata

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QPainter

from assignment_schedule import normalize_schedule
from config import DEFAULT_CONFIG, DEFAULT_SUBJECTS
from dashboard.constants import ASSIGNMENT_SUBJECT_NAMES


_UAF_DATE_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?"
)


_UAF_PAYLOAD_NAME = "uaf_payload.csv"


_UAF_HEADER = "subject,date,content,tags"


_UAF_WATERMARK = "本文件符合UAF标准规范"


_UAF_CSV_FIELD = r'(?:"(?:[^"]|"")*"|[^,"\r\n]*)'


_UAF_CSV_RECORD = re.compile(
    rf"{_UAF_CSV_FIELD}(?:,{_UAF_CSV_FIELD}){{3}}(?:\r\n|\r|\n|$)"
)


def _validate_uaf_date(value):
    if not isinstance(value, str) or not _UAF_DATE_PATTERN.fullmatch(value):
        raise ValueError("日期格式无效")
    datetime.fromisoformat(value.removesuffix("Z"))


def _validate_uaf_tags(tags):
    if not isinstance(tags, list) or len(tags) > 20 or any(
        not isinstance(tag, str) or not 1 <= len(tag) <= 50 or ";" in tag
        for tag in tags
    ):
        raise ValueError("最多可有 20 个标签，每个须为 1 至 50 个字符且不含英文分号")


def _parse_uaf_payload(payload):
    csv_text = payload.decode("utf-8")
    header = re.match(r"subject,date,content,tags(?:\r\n|\r|\n|$)", csv_text)
    if header is None:
        raise ValueError("UAF CSV 必须使用无 BOM 的 UTF-8 和固定表头")
    records = []
    position = header.end()
    while position < len(csv_text):
        index = len(records) + 1
        record = _UAF_CSV_RECORD.match(csv_text, position)
        if record is None:
            raise ValueError(f"UAF 第 {index} 项的 CSV 列数或引号无效")
        subject, date, content, label_text = next(
            csv.reader(io.StringIO(record[0], newline=""), strict=True)
        )
        tags = label_text.split(";") if label_text else []
        if not 1 <= len(subject) <= 200 or not 1 <= len(content) <= 2000:
            raise ValueError(f"UAF 第 {index} 项的科目或正文长度无效")
        try:
            _validate_uaf_date(date)
            _validate_uaf_tags(tags)
        except ValueError as error:
            raise ValueError(f"UAF 第 {index} 项：{error}") from error
        records.append((subject, date, content, tags))
        position = record.end()
    if not records:
        raise ValueError("UAF 至少需要一项作业")
    return records


def _read_uaf_archive(path, *, existing_subjects=()):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        from pypdf.generic import NullObject, TextStringObject
        import pymupdf
    except ImportError as error:
        raise ValueError("导入 UAF PDF 需要 pypdf 和 PyMuPDF") from error

    try:
        with path.open("rb") as source:
            pdf = PdfReader(source, strict=True)
            if pdf.is_encrypted or not len(pdf.pages):
                raise ValueError("UAF 必须是可读取且至少有一页的 PDF")
            payloads = [
                file for file in pdf.attachment_list
                if _UAF_PAYLOAD_NAME in (file.name, file.alternative_name)
            ]
            if len(payloads) != 1:
                raise ValueError(f"PDF 必须包含唯一且文件名正确的 {_UAF_PAYLOAD_NAME} 附件")
            filename = payloads[0].pdf_object.get("/UF", NullObject()).get_object()
            if not isinstance(filename, TextStringObject) or filename != _UAF_PAYLOAD_NAME:
                raise ValueError(f"PDF 附件的 Unicode 文件名必须为 {_UAF_PAYLOAD_NAME}")
            records = _parse_uaf_payload(payloads[0].content)
            # A visible watermark can be drawn without extractable text.
            try:
                source.seek(0)
                with pymupdf.open(stream=source.read(), filetype="pdf") as document:
                    watermark_found = len(document) == len(pdf.pages) and all(
                        _UAF_WATERMARK in re.sub(
                            r"\s+", "", unicodedata.normalize("NFKC", page.get_text())
                        )
                        for page in document
                    )
            except (RuntimeError, ValueError):
                watermark_found = False
    except (PyPdfError, KeyError, IndexError, AttributeError, TypeError, RuntimeError, csv.Error) as error:
        raise ValueError(f"无法读取 UAF PDF：{error}") from error

    archive = {}
    subject_keys = {name: key for key, name in ASSIGNMENT_SUBJECT_NAMES.items()}
    known_subjects = set(DEFAULT_SUBJECTS).union(existing_subjects)
    for subject, date, content, tags in records:
        key = subject if subject in known_subjects else subject_keys.get(subject, "other")
        archive.setdefault(key, []).append({
            "assignment": content,
            "date_modified": date,
            "tags": tags,
        })
    return archive, watermark_found


def _validate_assignment_archive(raw):
    groups = [raw] if isinstance(raw, dict) else raw
    if not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups):
        raise ValueError("作业档案必须按科目分组")
    archive = {}
    for group in groups:
        for subject, items in group.items():
            if not isinstance(subject, str) or not subject or not isinstance(items, list):
                raise ValueError("科目名称不能为空，且每科作业须为列表")
            if subject in archive:
                raise ValueError(f"档案包含重复的科目“{subject}”")
            for index, item in enumerate(items, 1):
                location = f"科目“{subject}”第 {index} 项作业"
                if isinstance(item, dict):
                    content = item.get("assignment")
                    for key in ("hide", "secondary", "hide_marker", "ignore_prefix", "ignore_suffix"):
                        if key in item and not isinstance(item[key], bool):
                            raise ValueError(f"{location}的 {key} 必须为布尔值")
                    try:
                        normalize_schedule(item.get("schedule"))
                        if "tags" in item:
                            _validate_uaf_tags(item["tags"])
                        if item.get("date_modified") not in (None, ""):
                            _validate_uaf_date(item["date_modified"])
                    except ValueError as error:
                        raise ValueError(f"{location}：{error}") from error
                else:
                    content = item
                if not isinstance(content, str) or not content:
                    raise ValueError(f"{location}的正文须为非空文本")
            archive[subject] = items
    return archive


def _read_archive_json(path):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 字段“{key}”重复")
            result[key] = value
        return result

    raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    # 写入前检查非有限数值和无法编码的 Unicode
    json.dumps(raw, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return raw


def _read_json_archive(path):
    return _validate_assignment_archive(_read_archive_json(path))


def _validate_config_archive(path):
    raw = _read_archive_json(path)
    if isinstance(raw, list):
        if any(not isinstance(item, dict) for item in raw):
            raise ValueError("旧版配置档案必须包含配置对象")
        sections = [item["config"] for item in raw if "config" in item]
    else:
        sections = [raw.get("config", raw)] if isinstance(raw, dict) else []
    if not sections or any(not isinstance(section, dict) for section in sections):
        raise ValueError("配置档案必须包含配置对象")
    known_fields = DEFAULT_CONFIG.keys() | {
        "font_color", "title_width", "title_length", "section_spacing",
        "display_range_left", "display_range_right", "display_range_top", "display_range_bottom",
    }
    for section in sections:
        if section and not known_fields.intersection(section):
            raise ValueError("JSON 文件中没有可识别的配置项")
        for key in DEFAULT_CONFIG.keys() & section.keys():
            expected = type(DEFAULT_CONFIG[key])
            value = section[key]
            if expected is int:
                valid = type(value) in (int, float)
            else:
                valid = isinstance(value, expected)
            if not valid:
                raise ValueError(f"配置项“{key}”的数据类型无效")


def _uaf_assignments(raw, backup_date):
    groups = [raw] if isinstance(raw, dict) else raw
    if not isinstance(groups, list):
        raise ValueError("作业档案必须按科目分组")

    assignments = []
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("科目分组必须是 JSON 对象")
        for subject, items in group.items():
            name = ASSIGNMENT_SUBJECT_NAMES.get(subject, subject)
            if not isinstance(items, list):
                raise ValueError(f"科目“{name}”的作业必须是列表")
            for index, item in enumerate(items, 1):
                # Filter once so hidden text cannot reach either PDF layer.
                if isinstance(item, dict) and item.get("hide") is True:
                    continue
                location = f"科目“{name}”第 {index} 项作业"
                if not 1 <= len(name) <= 200:
                    raise ValueError(f"{location}的科目名称须为 1 至 200 个字符")
                if isinstance(item, dict):
                    content, tags = item.get("assignment"), item.get("tags", [])
                    assignment_date = item.get("date_modified")
                else:
                    content, tags = item, []
                    assignment_date = None
                if not isinstance(content, str) or not 1 <= len(content) <= 2000:
                    raise ValueError(f"{location}的正文须为 1 至 2000 个字符")
                try:
                    _validate_uaf_tags(tags)
                except ValueError as error:
                    raise ValueError(f"{location}：{error}") from error
                if assignment_date in (None, ""):
                    assignment_date = backup_date.isoformat()
                else:
                    try:
                        _validate_uaf_date(assignment_date)
                    except ValueError as error:
                        raise ValueError(f"{location}的日期不符合 UAF 日期格式") from error
                assignments.append((name, assignment_date, content, ";".join(tags)))
    if not assignments:
        raise ValueError("没有可导出的作业")
    return assignments


def export_uaf_pdf(raw, output_path, backup_date):
    from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSaveFile, QSizeF
    from PySide6.QtGui import (
        QAbstractTextDocumentLayout,
        QPageSize,
        QPalette,
        QPdfWriter,
        QTextDocument,
        QTextOption,
    )

    if output_path.suffix.lower() != ".pdf":
        raise ValueError("UAF 文件名须以 .pdf 结尾")
    try:
        from pypdf import PdfWriter
        from pypdf.errors import PyPdfError
        from pypdf.generic import ArrayObject, NameObject, NumberObject, create_string_object
    except ImportError as error:
        raise ValueError("生成 UAF PDF 需要 pypdf") from error

    assignments = _uaf_assignments(raw, backup_date)
    payload_buffer = io.StringIO(newline="")
    payload_buffer.write(_UAF_HEADER + "\n")
    # 为所有数据字段加引号，包括含独立 CR 的字段
    writer = csv.writer(payload_buffer, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerows(assignments)
    payload = payload_buffer.getvalue().encode("utf-8")

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pdf_writer = QPdfWriter(buffer)
    pdf_writer.setResolution(72)
    pdf_writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    pdf_writer.setPageMargins(QMarginsF(16, 16, 16, 16))
    pdf_writer.setTitle("作业")

    font = QFont("Microsoft YaHei")
    font.setPixelSize(12)
    document = QTextDocument()
    document.setDefaultFont(font)
    options = document.defaultTextOption()
    options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    document.setDefaultTextOption(options)
    document.setPlainText(
        "\n\n".join(
            f"科目：{subject}\n日期：{date}\n{content}\n标签：{tags}"
            for subject, date, content, tags in assignments
        ).replace("\r\n", "\n").replace("\r", "\n")
    )

    page = pdf_writer.pageLayout().paintRectPixels(pdf_writer.resolution())
    header_height = 26
    body_height = page.height() - header_height
    document.setPageSize(QSizeF(page.width(), body_height))
    paint_context = QAbstractTextDocumentLayout.PaintContext()
    # PDF pages are white even when the application uses a dark palette.
    paint_context.palette.setColor(QPalette.ColorRole.Text, QColor("#202020"))
    layout = document.documentLayout()
    painter = QPainter()
    if not painter.begin(pdf_writer):
        raise OSError("无法创建 PDF 页面")
    try:
        for index in range(document.pageCount()):
            if index and not pdf_writer.newPage():
                raise OSError("无法创建 PDF 续页")
            painter.setFont(font)
            painter.setPen(QColor("#444444"))
            painter.drawText(QPointF(4, 13), _UAF_WATERMARK)
            page_top = index * body_height
            body = QRectF(0, page_top, page.width(), body_height)
            painter.save()
            painter.translate(0, header_height - page_top)
            painter.setClipRect(body)
            paint_context.clip = body
            layout.draw(painter, paint_context)
            painter.restore()
    finally:
        painter.end()
    buffer.close()

    try:
        pdf = PdfWriter(clone_from=io.BytesIO(bytes(buffer.data())), strict=True)
        pdf.pdf_header = "%PDF-1.7"
        attachment = pdf.add_attachment(_UAF_PAYLOAD_NAME, payload)
        attachment.pdf_object[NameObject("/UF")] = create_string_object(
            b"\xfe\xff" + _UAF_PAYLOAD_NAME.encode("utf-16-be")
        )
        attachment.subtype = NameObject("/text/csv")
        attachment.size = NumberObject(len(payload))
        attachment.associated_file_relationship = NameObject("/Data")

        # Both entries point to the same FileSpec, so there is only one payload.
        pdf.root_object[NameObject("/AF")] = ArrayObject([attachment.pdf_object.indirect_reference])
        output_buffer = io.BytesIO()
        pdf.write(output_buffer)
        result = output_buffer.getvalue()
    except (PyPdfError, ValueError) as error:
        raise ValueError(f"无法嵌入 UAF 作业数据：{error}") from error

    target = QSaveFile(str(output_path))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())
    if target.write(result) != len(result) or not target.commit():
        raise OSError(target.errorString())
