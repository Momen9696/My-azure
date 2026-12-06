"""User-story context for download.

A field is included only when it has a value. Names come from the process
definition, and HTML is stored as plain text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from html.parser import HTMLParser

from services.azure_devops_client import AzureDevOpsError
from services.constants import BATCH_LIMIT
from services.parsing import values_from
from services.work_item_create import STORY_TYPES, StoryRow
from utils.redaction import sanitize_text

DESCRIPTION_FIELD = "System.Description"
ACCEPTANCE_FIELD = "Microsoft.VSTS.Common.AcceptanceCriteria"
TITLE_FIELD = "System.Title"

_FONT_PATH = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoNaskhArabic-Regular.ttf"
_BOLD_FONT_PATH = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoNaskhArabic-Bold.ttf"
_NAMED_FIELDS = (
    ("description", "Description", "description"),
    ("acceptance_criteria", "Acceptance criteria", "acceptance criteria"),
    ("field_validations", "Field Validations", "field validations"),
    ("scenarios_validations", "Scenarios Validations", "scenarios validations"),
    ("core_mapping", "Core Mapping", "core mapping"),
    ("dependencies", "Dependencies", "dependencies"),
)
_EXPORT_FIELDS = (
    ("description", "Description"),
    ("acceptance_criteria", "Acceptance criteria"),
    ("design", "Design"),
    ("field_validations", "Field Validations"),
    ("scenarios_validations", "Scenarios Validations"),
    ("core_mapping", "Core Mapping"),
    ("dependencies", "Dependencies"),
)
_ARABIC = (
    ("\u0600", "\u06FF"),
    ("\u0750", "\u077F"),
    ("\u08A0", "\u08FF"),
    ("\uFB50", "\uFDFF"),
    ("\uFE70", "\uFEFF"),
)

_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}


@dataclass(frozen=True)
class ContextFields:
    description: str
    acceptance: str | None
    design: tuple[tuple[str, str], ...]
    named: tuple[tuple[str, str, str], ...] = ()

    def reference_names(self) -> list[str]:
        names = ["System.Id", TITLE_FIELD, self.description]
        if self.acceptance:
            names.append(self.acceptance)
        names.extend(ref for ref, _label in self.design)
        names.extend(ref for _key, _label, ref in self.named)
        unique: list[str] = []
        for name in names:
            if name not in unique:
                unique.append(name)
        return unique


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")
        if tag == "img":
            alt = next((value for key, value in attrs if key == "alt" and value), "")
            if alt:
                self.parts.append(alt)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(value: object) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    parser = _HTMLText()
    parser.feed(raw)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


def user_stories_only(stories: list[StoryRow]) -> list[StoryRow]:
    """Keep work items whose type is User Story."""
    return [story for story in stories if getattr(story, "work_item_type", "").casefold() == "user story"]


def resolve_context_fields(client, project: str) -> ContextFields:
    """Use the process field names for the story body."""
    description = DESCRIPTION_FIELD
    acceptance: str | None = None
    design: list[tuple[str, str]] = []
    named: dict[str, tuple[str, str, str]] = {}
    saw_type = False
    names = {folded: (key, label) for key, label, folded in _NAMED_FIELDS}
    for work_item_type in STORY_TYPES:
        try:
            result = client.get(project, "_apis", "wit", "workitemtypes", work_item_type)
        except AzureDevOpsError:
            continue
        body = result.body if isinstance(result.body, dict) else {}
        entries = body.get("fields") if isinstance(body.get("fields"), list) else []
        if not entries:
            continue
        saw_type = True
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            reference = str(entry.get("referenceName") or "").strip()
            label = str(entry.get("name") or "").strip()
            if not reference or not label:
                continue
            folded = " ".join(label.casefold().split())
            if folded == "description":
                description = reference
            elif folded == "acceptance criteria":
                acceptance = reference
            elif _is_design_name(folded) and reference not in {ref for ref, _name in design}:
                design.append((reference, label))
            elif folded in names and names[folded][0] not in named:
                key, export_label = names[folded]
                named[key] = (key, export_label, reference)
        break
    if not saw_type:
        acceptance = ACCEPTANCE_FIELD
    ordered = tuple(named[key] for key, _label, _folded in _NAMED_FIELDS if key in named and key not in {"description", "acceptance_criteria"})
    return ContextFields(description, acceptance, tuple(design), ordered)


def load_story_context(
    client,
    project: str,
    stories: list[StoryRow],
    context_fields: ContextFields | None = None,
) -> list[dict]:
    """Read the story body for each selected story, in selection order."""
    if context_fields is None:
        context_fields = resolve_context_fields(client, project)
    identifiers = [story.id for story in stories]
    details = _fetch_work_items(client, project, identifiers, context_fields.reference_names())
    if identifiers and not any(_body_text(details.get(story.id, {}), context_fields) for story in stories):
        # One extra read for the whole selection when the filtered read has no description text.
        unfiltered = _fetch_work_items(client, project, identifiers, None)
        for story in stories:
            details[story.id] = _merge_fields(details.get(story.id, {}), unfiltered.get(story.id, {}))
    return [_story_context(story, details.get(story.id, {}), context_fields) for story in stories]


def story_context_document(
    stories: list[dict],
    *,
    project: str,
    team: str,
    sprint: str,
    iteration_path: str,
) -> dict:
    return {
        "project": project,
        "team": team,
        "sprint": sprint,
        "iteration_path": iteration_path,
        "story_count": len(stories),
        "stories": stories,
    }


def story_context_json(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def story_context_pdf(document: dict) -> bytes:
    from fpdf import FPDF

    if not _FONT_PATH.is_file():
        raise FileNotFoundError(f"Arabic font is missing: {_FONT_PATH.name}")
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.add_font("Naskh", "", str(_FONT_PATH))
    if _BOLD_FONT_PATH.is_file():
        pdf.add_font("Naskh", "B", str(_BOLD_FONT_PATH))
    pdf.set_text_shaping(True)
    stories = list(document.get("stories") or [])
    total = len(stories)
    for index, story in enumerate(stories, start=1):
        if total > 1:
            _write(pdf, 14, 8, f"User story {index} :-", bold=True)
        _write(pdf, 12, 7, "ID", bold=True)
        _write(pdf, 12, 7, str(story.get("id", "")))
        if story.get("name"):
            _write(pdf, 12, 7, "User story name", bold=True)
            _write(pdf, 12, 7, str(story["name"]))
        for key, label in _EXPORT_FIELDS:
            value = story.get(key)
            if not value:
                continue
            pdf.ln(1)
            _write(pdf, 12, 7, label, bold=True)
            _write(pdf, 11, 8, str(value))
        if index != total:
            _separator(pdf)
    return bytes(pdf.output())


def _is_design_name(folded_name: str) -> bool:
    return folded_name in {"design", "design value", "design values"} or folded_name.startswith("design ")


def _fetch_work_items(client, project: str, identifiers: list[int], fields: list[str] | None) -> dict[int, dict]:
    details: dict[int, dict] = {}
    for start in range(0, len(identifiers), BATCH_LIMIT):
        chunk = identifiers[start : start + BATCH_LIMIT]
        result = _get_work_items(client, project, chunk, fields)
        for payload in values_from(result.body):
            item_id = payload.get("id")
            if isinstance(item_id, int):
                item_fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
                details[item_id] = item_fields
    return details


def _get_work_items(client, project: str, identifiers: list[int], fields: list[str] | None):
    params = {"ids": ",".join(str(item_id) for item_id in identifiers)}
    if fields:
        params["fields"] = ",".join(fields)
    try:
        return client.get(project, "_apis", "wit", "workitems", params=params)
    except AzureDevOpsError:
        if not fields:
            raise
        params = {"ids": params["ids"], "fields": ",".join(["System.Id", TITLE_FIELD, DESCRIPTION_FIELD])}
        return client.get(project, "_apis", "wit", "workitems", params=params)


def _merge_fields(base: dict, extra: dict) -> dict:
    merged = dict(base)
    for key, value in extra.items():
        if value is not None and value != "":
            merged[key] = value
    return merged


def _body_text(fields: dict, context_fields: ContextFields) -> str:
    return field_text(fields.get(context_fields.description))


def _story_context(story: StoryRow, fields: dict, context_fields: ContextFields) -> dict:
    design_fields = list(context_fields.design)
    known = {ref for ref, _label in design_fields}
    for reference, value in fields.items():
        leaf = reference.rsplit(".", 1)[-1].casefold()
        if reference not in known and leaf in {"design", "designvalue", "designvalues"} and field_text(value):
            design_fields.append((reference, "Design"))
    exported = {"id": story.id}
    name = field_text(fields.get(TITLE_FIELD)) or _clean(story.title)
    if name:
        exported["name"] = name
    _put_if_present(exported, "description", field_text(fields.get(context_fields.description)))
    if context_fields.acceptance:
        _put_if_present(exported, "acceptance_criteria", field_text(fields.get(context_fields.acceptance)))
    _put_if_present(exported, "design", _design_text(fields, design_fields))
    for key, _label, reference in context_fields.named:
        _put_if_present(exported, key, field_text(fields.get(reference)))
    return exported


def _put_if_present(exported: dict, key: str, value: str) -> None:
    text = value.strip()
    if text:
        exported[key] = text


def _design_text(fields: dict, design_fields: list[tuple[str, str]]) -> str:
    parts: list[str] = []
    for reference, label in design_fields:
        text = field_text(fields.get(reference))
        if not text:
            continue
        parts.append(text if len(design_fields) == 1 else f"{label}\n{text}")
    return "\n\n".join(parts)


def field_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(part for part in (field_text(item) for item in value) if part)
    if isinstance(value, dict):
        if value.get("displayName"):
            return _clean(value.get("displayName"))
        if "value" in value:
            return field_text(value.get("value"))
        return ""
    return _clean(html_to_text(value))


def _clean(value: object) -> str:
    return sanitize_text(value).strip()


def _write(pdf, size: int, height: int, text: str, *, bold: bool = False) -> None:
    style = "B" if bold and _BOLD_FONT_PATH.is_file() else ""
    pdf.set_font("Naskh", style, size)
    pdf.multi_cell(0, height, _soft_wrap(text), align=_paragraph_align(text), new_x="LMARGIN", new_y="NEXT")


def _separator(pdf) -> None:
    pdf.ln(2)
    y = pdf.get_y()
    pdf.set_draw_color(80, 80, 80)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(4)


def _paragraph_align(text: str) -> str:
    """Right-align a paragraph whose first strong letter is Arabic."""
    for char in text:
        if any(start <= char <= end for start, end in _ARABIC):
            return "R"
        if char.isascii() and char.isalpha():
            return "L"
    return "L"


def _soft_wrap(value: str) -> str:
    lines: list[str] = []
    for line in value.splitlines() or [""]:
        words: list[str] = []
        for word in line.split(" "):
            if len(word) <= 80:
                words.append(word)
                continue
            words.extend(word[index : index + 80] for index in range(0, len(word), 80))
        lines.append(" ".join(words))
    return "\n".join(lines)
