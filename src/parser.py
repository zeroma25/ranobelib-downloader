"""
Модуль для парсинга контента RanobeLIB
"""

import html as html_lib
import json
import re
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from .api import RanobeLibAPI
from .events import EventSink, ImageWarningEvent, ensure_operation_id

_SAFE_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto", ""})


class RanobeLibParser:
    """Класс для парсинга контента с RanobeLIB"""

    _SIMPLE_TAG_MAP = {
        "paragraph": "p",
        "orderedList": "ol",
        "listItem": "li",
        "blockquote": "blockquote",
        "italic": "i",
        "bold": "b",
        "underline": "u",
        "heading": "h2",
    }

    def __init__(self, api: RanobeLibAPI):
        self.api = api

        self._element_handlers: Dict[str, Callable[..., str]] = {
            "hardBreak": self._handle_hard_break,
            "horizontalRule": self._handle_horizontal_rule,
            "image": self._handle_image,
            "paragraph": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "p", **kw
            ),
            "orderedList": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "ol", **kw
            ),
            "listItem": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "li", **kw
            ),
            "blockquote": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "blockquote", **kw
            ),
            "italic": lambda element, attachments, **kw: self._handle_simple_tag(element, attachments, "i", **kw),
            "bold": lambda element, attachments, **kw: self._handle_simple_tag(element, attachments, "b", **kw),
            "underline": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "u", **kw
            ),
            "heading": lambda element, attachments, **kw: self._handle_simple_tag(
                element, attachments, "h2", **kw
            ),
            "text": self._handle_text,
        }

        self._mark_tags: List[tuple] = [
            ("bold", "b"),
            ("italic", "i"),
            ("underline", "u"),
            ("strike", "s"),
            ("code", "code"),
            ("subscript", "sub"),
            ("superscript", "sup"),
        ]

    @staticmethod
    def _sanitize_url(raw: Any) -> Optional[str]:
        """Проверяет URL на допустимость схемы."""
        if not isinstance(raw, str):
            return None
        candidate = raw.strip()
        candidate = re.sub(r"[\x00-\x20]+", "", candidate)
        if not candidate:
            return None
        try:
            scheme = urlparse(candidate).scheme.lower()
        except ValueError:
            return None
        if scheme not in _SAFE_URL_SCHEMES:
            return None
        return candidate

    def json_to_html(
        self,
        json_content: List[Dict[str, Any]],
        attachments: List[Dict[str, Any]],
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> str:
        """Преобразование JSON-содержимого в HTML."""
        if not json_content:
            return ""

        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        html_parts = []
        for element in json_content:
            element_type = element.get("type")
            if element_type == "image":
                html_parts.append(
                    self._handle_image(element, attachments, event_sink=event_sink, operation_id=operation_id)
                )
            elif element_type in self._SIMPLE_TAG_MAP:
                tag = self._SIMPLE_TAG_MAP[element_type]
                html_parts.append(
                    self._handle_simple_tag(
                        element, attachments, tag, event_sink=event_sink, operation_id=operation_id
                    )
                )
            else:
                handler = self._element_handlers.get(element_type, self._handle_default) if isinstance(element_type, str) else self._handle_default
                html_parts.append(handler(element, attachments))

        return "".join(html_parts)

    def decode_html_entities(self, text: str, max_iterations: int = 5) -> str:
        """Рекурсивное декодирование HTML-сущностей."""
        if not isinstance(text, str):
            return text  # type: ignore

        previous = text
        for _ in range(max_iterations):
            decoded = html_lib.unescape(previous)
            if decoded == previous:
                break
            previous = decoded
        return previous

    def _handle_simple_tag(
        self,
        element: Dict[str, Any],
        attachments: List[Dict[str, Any]],
        tag: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> str:
        """Обработка простого тега с вложенным контентом."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        content = (
            self.json_to_html(
                element.get("content", []),
                attachments,
                event_sink=event_sink,
                operation_id=operation_id,
            )
            if element.get("content")
            else "<br>"
        )
        return f"<{tag}>{content}</{tag}>"

    def _handle_hard_break(self, element: Dict[str, Any], attachments: List[Dict[str, Any]]) -> str:
        """Обработка тега <br>."""
        return "<br>"

    def _handle_horizontal_rule(
        self, element: Dict[str, Any], attachments: List[Dict[str, Any]]
    ) -> str:
        """Обработка тега <hr>."""
        return "<hr>"

    def _handle_image(
        self,
        element: Dict[str, Any],
        attachments: List[Dict[str, Any]],
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> str:
        """Обработка тега <img> (+ подпись/примечание)."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        html = ""
        attrs = element.get("attrs", {})
        if attrs.get("images"):
            for img in attrs["images"]:
                image_id = img.get("image")
                file = next(
                    (
                        f
                        for f in attachments
                        if f.get("name") == image_id or f.get("id") == image_id
                    ),
                    None,
                )
                if file:
                    safe_url = self._sanitize_url(file.get("url"))
                    if safe_url:
                        html += f'<img src="{html_lib.escape(safe_url, quote=True)}">'
                    else:
                        if event_sink:
                            event_sink.emit(
                                ImageWarningEvent(
                                    operation_id=operation_id,
                                    code="parser.invalid_attachment_url",
                                    reason=f"Вложение {image_id} содержит недопустимый или пустой url — пропущено",
                                )
                            )
        elif attrs:
            safe_attrs = []
            allowed_attrs = {"alt", "width", "height", "title"}
            raw_src = attrs.get("src")
            safe_src = self._sanitize_url(raw_src)
            if safe_src:
                safe_attrs.append(f'src="{html_lib.escape(safe_src, quote=True)}"')
            elif raw_src:
                if event_sink:
                    event_sink.emit(
                        ImageWarningEvent(
                            operation_id=operation_id,
                            code="parser.disallowed_image_scheme",
                            reason=f"Недопустимая схема src у <img>: {str(raw_src)[:80]!r} — атрибут удалён",
                        )
                    )
            for key, value in attrs.items():
                if key in allowed_attrs and value:
                    safe_val = html_lib.escape(str(value), quote=True)
                    safe_attrs.append(f'{key}="{safe_val}"')
            attr_str = " ".join(safe_attrs)
            if attr_str:
                html += f"<img {attr_str}>"
            else:
                html += "<img>"

        description = attrs.get("description")
        if html and isinstance(description, str) and description.strip():
            caption = self.decode_html_entities(description)
            caption = html_lib.escape(caption, quote=True)
            caption = re.sub(" +", " ", caption.replace("\n", "<br>"))
            html = f"<figure>{html}<figcaption>{caption}</figcaption></figure>"

        return html

    def _handle_text(self, element: Dict[str, Any], attachments: List[Dict[str, Any]]) -> str:
        """Обработка текста с учётом инлайн-форматирования."""
        text_val = element.get("text", "")
        text_val = self.decode_html_entities(text_val)
        text_val = html_lib.escape(text_val, quote=True)
        processed_text = re.sub(" +", " ", text_val.replace("\n", "<br>"))

        marks = element.get("marks")
        if not marks or not isinstance(marks, list):
            return processed_text

        mark_types = {
            m.get("type"): m for m in marks if isinstance(m, dict) and m.get("type")
        }

        for mark_type, tag in self._mark_tags:
            if mark_type in mark_types:
                processed_text = f"<{tag}>{processed_text}</{tag}>"

        link_mark = mark_types.get("link")
        if link_mark:
            safe_href = self._sanitize_url((link_mark.get("attrs") or {}).get("href"))
            if safe_href:
                processed_text = f'<a href="{html_lib.escape(safe_href, quote=True)}">{processed_text}</a>'

        return processed_text

    def _handle_default(self, element: Dict[str, Any], attachments: List[Dict[str, Any]]) -> str:
        """Обработка неизвестного типа элемента."""
        safe_json = html_lib.escape(json.dumps(element, indent=2))
        return f"<pre>{safe_json}</pre>" 