"""State-transition history.

Interpretation
--------------
Updates are ordered by revision, then update id. Each update that changes
`System.State` becomes one event. The full ordered list is kept.

The event time is `System.ChangedDate.newValue` on that update. If that field
is absent, `System.CreatedDate.newValue` is used. The update `revisedDate` is
only a last resort, and the year-9999 sentinel is ignored. The work item's
current Changed Date is never used as a substitute for a missing transition.

* First Active is the earliest event whose new state classifies as active.
* First Resolved is the earliest event whose new state name is in the
  configured resolved names (default: Resolved).
* First Closed is the earliest event whose new state name is in the configured
  closed names (default: Closed, Done, Completed).
* First completed, used for cycle time, is the earliest event that classifies
  as completed and occurs after the first Active transition.
* A reopen is a transition from a completed state to an active or new state.
  Repeated transitions all remain in the event list. The reopen count is the
  number of those transitions, not a boolean collapsed to one.
* Current state duration is the time since the last state-change event with a
  timestamp. It is the current spell, not the sum of earlier spells.
"""

from __future__ import annotations

from datetime import datetime

from config.settings import Settings
from models.history_event import HistoryEvent
from models.work_item import WorkItem
from services.classification import StateCatalog, category_bucket, is_named_state
from utils.dates import parse_datetime


def list_updates(client, project: str, work_item_id: int, *, page_size: int = 200, max_pages: int = 50) -> list[dict]:
    """Page through one work item's updates.

    The updates API is per work item and pages with `$top` and `$skip`.
    Repeated update ids stop the loop so an ignored `$skip` cannot spin.
    """
    collected: list[dict] = []
    seen: set[int] = set()
    skip = 0
    for _ in range(max_pages):
        result = client.get(
            project,
            "_apis",
            "wit",
            "workItems",
            str(work_item_id),
            "updates",
            params={"$top": page_size, "$skip": skip},
        )
        body = result.body if hasattr(result, "body") else result
        values = body.get("value") if isinstance(body, dict) else None
        page = [item for item in values or [] if isinstance(item, dict)]
        fresh: list[dict] = []
        for item in page:
            update_id = item.get("id")
            if isinstance(update_id, int):
                if update_id in seen:
                    continue
                seen.add(update_id)
            fresh.append(item)
        if not fresh:
            break
        collected.extend(fresh)
        if len(page) < page_size:
            break
        skip += len(page)
    collected.sort(key=_update_sort_key)
    return collected


def parse_state_events(work_item_id: int, updates: list[dict]) -> list[HistoryEvent]:
    ordered = list(enumerate(updates))
    ordered.sort(key=lambda pair: _update_sort_key(pair[1], pair[0]))
    events: list[HistoryEvent] = []
    for _, update in ordered:
        fields = update.get("fields") if isinstance(update.get("fields"), dict) else {}
        if "System.State" not in fields:
            continue
        old_state, new_state = _field_values(fields.get("System.State"))
        if new_state is None or str(new_state) == ("" if old_state is None else str(old_state)):
            continue
        events.append(
            HistoryEvent(
                work_item_id=work_item_id,
                revision=_as_int(update.get("rev")),
                changed_at=_event_time(fields, update),
                old_state=None if old_state is None else str(old_state),
                new_state=str(new_state),
                changed_by=_identity_name(update.get("revisedBy")),
            )
        )
    return events


def apply_history(
    item: WorkItem,
    events: list[HistoryEvent],
    catalog: StateCatalog,
    settings: Settings,
    now: datetime,
) -> None:
    item.events = []
    item.history_status = "loaded"
    reopen_count = 0
    annotated: list[HistoryEvent] = []
    for event in events:
        old_bucket, old_fallback = category_bucket(event.old_state, item.work_item_type, catalog, settings)
        new_bucket, new_fallback = category_bucket(event.new_state, item.work_item_type, catalog, settings)
        item.used_name_fallback = item.used_name_fallback or old_fallback or new_fallback
        is_reopen = old_bucket == "completed" and new_bucket in {"active", "new"}
        if is_reopen:
            reopen_count += 1
        annotated.append(
            HistoryEvent(
                work_item_id=event.work_item_id,
                revision=event.revision,
                changed_at=event.changed_at,
                old_state=event.old_state,
                new_state=event.new_state,
                changed_by=event.changed_by,
                is_reopen=is_reopen,
            )
        )
        if item.first_active_at is None and new_bucket == "active" and event.changed_at is not None:
            item.first_active_at = event.changed_at
        if item.first_resolved_at is None and is_named_state(event.new_state, settings.resolved_states):
            item.first_resolved_at = event.changed_at
        if item.first_closed_at is None and is_named_state(event.new_state, settings.closed_states):
            item.first_closed_at = event.changed_at
        if (
            item.first_completed_at is None
            and new_bucket == "completed"
            and event.changed_at is not None
            and item.first_active_at is not None
            and event.changed_at >= item.first_active_at
        ):
            item.first_completed_at = event.changed_at
    item.events = annotated
    item.reopen_count = reopen_count
    item.reopened = reopen_count > 0
    if not annotated:
        item.history_note = "History was retrieved and contains no state transitions."
        return
    last = annotated[-1]
    item.last_state_change_at = last.changed_at
    if last.new_state and item.state and last.new_state.casefold() != item.state.casefold():
        item.history_inconsistent = True
        item.history_note = (
            "The current state does not match the last recorded transition, so state duration "
            "and the long-active rule were not applied."
        )
    elif last.changed_at is not None:
        duration = now - last.changed_at
        item.state_duration = duration if duration.total_seconds() >= 0 else None
    if item.first_active_at and item.first_completed_at and item.first_completed_at >= item.first_active_at:
        item.cycle_time = item.first_completed_at - item.first_active_at
    elif item.first_completed_at and item.first_active_at and item.first_completed_at < item.first_active_at:
        item.cycle_time = None


def mark_history_unavailable(item: WorkItem, reason: str) -> None:
    item.history_status = "unavailable"
    item.history_note = reason
    item.events = []
    item.first_active_at = None
    item.first_resolved_at = None
    item.first_closed_at = None
    item.first_completed_at = None
    item.state_duration = None
    item.cycle_time = None
    item.reopen_count = 0
    item.reopened = False


def _event_time(fields: dict, update: dict) -> datetime | None:
    for field_name in ("System.ChangedDate", "System.CreatedDate"):
        _, new_value = _field_values(fields.get(field_name))
        parsed = parse_datetime(new_value)
        if parsed is not None:
            return parsed
    return parse_datetime(update.get("revisedDate"))


def _field_values(raw: object) -> tuple[object, object]:
    if isinstance(raw, dict) and ("newValue" in raw or "oldValue" in raw):
        return raw.get("oldValue"), raw.get("newValue")
    return None, raw


def _identity_name(value: object) -> str | None:
    if isinstance(value, dict):
        name = value.get("displayName") or value.get("uniqueName")
        return str(name) if name else None
    if isinstance(value, str) and value.strip():
        return value.split("<")[0].strip() or value.strip()
    return None


def _as_int(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _update_sort_key(update: dict, index: int = 0) -> tuple[int, int, int]:
    revision = update.get("rev")
    update_id = update.get("id")
    return (
        revision if isinstance(revision, int) else 10**9,
        update_id if isinstance(update_id, int) else 10**9,
        index,
    )
