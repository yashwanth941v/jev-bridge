"""Page state in a form any model can read."""

from __future__ import annotations

from dataclasses import dataclass, field

ARROW = " \u2192 "

OPERATIONS = {"click": "CLICK", "fill": "TYPE_TEXT", "select": "SELECT"}


@dataclass
class Element:
    index: str
    role: str
    label: str
    value: str = ""
    operations: list[str] = field(default_factory=list)

    def line(self) -> str:
        parts = ["[" + self.index + "]", self.role, repr(self.label)]
        if self.value:
            parts.append("value=" + repr(self.value))
        if self.operations:
            parts.append("ops=" + ",".join(self.operations))
        return " ".join(parts)


@dataclass
class Observation:
    url: str
    title: str
    text: str
    elements: list[Element]
    raw: dict

    @classmethod
    def from_page(cls, page: dict, *, limit: int = 120) -> "Observation":
        elements: dict[int, Element] = {}
        for action in page.get("actions") or []:
            kind = action.get("kind")
            if kind not in OPERATIONS:
                continue
            node = action.get("node")
            if not isinstance(node, int):
                continue
            element = elements.get(node)
            if element is None:
                label = str(action.get("label") or action.get("role") or "element")
                if kind == "select":
                    label = label.split(ARROW)[0]
                element = Element(
                    index=str(len(elements) + 1),
                    role=str(action.get("role") or "element"),
                    label=label,
                )
                elements[node] = element
            operation = OPERATIONS[kind]
            if operation not in element.operations:
                element.operations.append(operation)
            if kind == "select":
                option = str(action.get("label") or "").split(ARROW)[-1]
                element.value = (element.value + ", " + option) if element.value else option
            else:
                value = action.get("value")
                if value:
                    element.value = str(value)
        return cls(
            url=str(page.get("url") or ""),
            title=str(page.get("title") or ""),
            text=str(page.get("text") or ""),
            elements=list(elements.values())[:limit],
            raw=page,
        )

    @classmethod
    def from_snapshot(cls, snapshot: dict) -> "Observation":
        return cls.from_page(snapshot.get("page") or {})

    def prompt_block(self, *, max_text: int = 6000) -> str:
        lines = [
            "URL: " + self.url,
            "TITLE: " + self.title,
            "",
            "VISIBLE TEXT:",
            self.text[:max_text],
            "",
            "ELEMENTS:",
        ]
        lines.extend(element.line() for element in self.elements)
        return "\n".join(lines)

    def looks_visual(self) -> bool:
        return len(self.elements) < 8 or len(self.text.strip()) < 400

    def element_payload(self) -> list[dict]:
        return [
            {"index": e.index, "role": e.role, "label": e.label, "value": e.value, "operations": e.operations}
            for e in self.elements
        ]
