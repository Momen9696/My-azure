"""Field reference names and documented API limits."""

from __future__ import annotations

API_VERSION = "7.1"
BATCH_LIMIT = 200
WIQL_MAX_RESULTS = 20000
UPDATES_PAGE_SIZE = 200
MAX_UPDATE_PAGES = 50

WORK_ITEM_FIELDS = [
    "System.Id",
    "System.Title",
    "System.WorkItemType",
    "System.State",
    "System.AssignedTo",
    "System.CreatedDate",
    "System.ChangedDate",
    "System.IterationPath",
    "System.TeamProject",
    "System.Tags",
    "Microsoft.VSTS.Common.Priority",
    "Microsoft.VSTS.Scheduling.OriginalEstimate",
    "Microsoft.VSTS.Scheduling.CompletedWork",
    "Microsoft.VSTS.Scheduling.RemainingWork",
    "Microsoft.VSTS.Scheduling.DueDate",
    "Microsoft.VSTS.Scheduling.TargetDate",
    "Microsoft.VSTS.CMMI.Blocked",
]

# POST routes that do not change existing work items. WIQL and the batch read
# are queries. Creating a new work item is a separate POST to
# /_apis/wit/workitems/$Type. Creating a requirement suite is a separate POST
# under /_apis/testplan/plans/{planId}/suites. PUT and DELETE stay rejected.
READ_ONLY_POST_SUFFIXES = (
    "/_apis/wit/wiql",
    "/_apis/wit/workitemsbatch",
)

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DEFAULT_WORKING_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")
UNASSIGNED = "Unassigned"
