"""Metric definitions and limitations shared by the dashboard and reports."""

from __future__ import annotations

METRIC_DEFINITIONS: list[tuple[str, str]] = [
    (
        "Total items",
        "Count of work items in the selected sprint after the active filters. Duplicate ids are removed.",
    ),
    (
        "Completed items",
        "Items whose workflow category is in the configured complete categories (Completed and Resolved by default).",
    ),
    (
        "Completion percentage",
        "Completed items divided by total items, times 100. Blank when there are no items.",
    ),
    (
        "Active and new items",
        "Classified from workflow categories InProgress and Proposed when metadata is available.",
    ),
    (
        "Blocked items",
        "Counted only from the Blocked field, a configured blocked state, or the configured Blocked tag.",
    ),
    (
        "Remaining, completed, and original hours",
        "Sums of recorded Remaining Work, Completed Work, and Original Estimate. Missing values are skipped, not treated as zero.",
    ),
    (
        "Sprint days remaining",
        "Calendar days from the display-timezone today until the sprint finish date. Zero after the finish date.",
    ),
    (
        "Average cycle time",
        "Average time from the first transition into an active state to the first later transition into a completed state.",
    ),
    (
        "Total sprint capacity",
        "Sum of each member's daily activity capacity multiplied by working days that are not team or member days off.",
    ),
    (
        "Capacity utilization",
        "Completed Work hours divided by total sprint capacity. Shown only when both values exist and the work-item set is unfiltered.",
    ),
]

LIMITATIONS: list[str] = [
    "The client is read-only. WIQL and the work-item batch endpoint use POST because Azure DevOps defines them that way; they do not change data.",
    "Current work item fields cannot reconstruct who was in the sprint on an earlier day. Items removed from the iteration are absent.",
    "The progress series is a reconstructed count of completed items still in the iteration. It is not a remaining-hours burndown and it is not velocity.",
    "Velocity is not calculated. A later version would need the team's estimation field and an explicit inclusion rule.",
    "Closed or resolved state is not treated as proof that Original Estimate hours were worked.",
    "Capacity and effort are compared only when both are hours. Task counts are not converted into hours.",
    "Over-allocation is evaluated only while the sprint is current or future.",
    "State-transition dates come from work item updates. The current Changed Date is not a substitute when history is missing.",
    "First Active, cycle time, and reopen count use workflow categories. First Resolved and First Closed use configured state names.",
    "Reopen count is the number of transitions from a completed state back to a new or active state. The full event list keeps every repeat.",
    "Current state duration is the latest spell in the current state, not the sum of earlier spells.",
    "Team utilization is hidden when any returned member has no activity capacity, because a partial total would not be comparable.",
    "Date-only fields keep their UTC calendar date. Timestamps are stored in UTC and shown in the display timezone.",
    "This version does not store historical snapshots. A later SnapshotStore can persist them without changing the calculations.",
]
