# Sprint Intelligence

Read-only Azure DevOps sprint dashboard. It loads a team's iteration, calculates workload, capacity, lifecycle history, and rule-based risks, and exports Excel and HTML reports.

The application never creates or updates Azure DevOps data. `POST` is used only for the documented WIQL query and work-item batch read.

## Setup

Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`. `.env` is gitignored. `.env.example` contains placeholders only.

### Personal access token

Create a PAT with only:

- Work Items: Read
- Project and Team: Read

Do not grant write scopes. Put the token in `AZDO_PAT`. The app sends it as HTTPS Basic authentication with an empty username, which is the Azure DevOps PAT scheme. The token is not printed, not put in URLs, and not written into Excel or HTML exports.

### Organization

`AZDO_ORGANIZATION` accepts either a name or an HTTPS URL:

- `fabrikam` → `https://dev.azure.com/fabrikam`
- `https://dev.azure.com/fabrikam`
- `https://fabrikam.visualstudio.com`
- `https://tfs.example.com/tfs/DefaultCollection` for Azure DevOps Server

A project path on a `dev.azure.com` URL is ignored. Choose the project in the dashboard. Do not put the token in the URL.

`AZDO_PROJECT` and `AZDO_TEAM` are optional defaults.

## Run

```bash
python -m streamlit run app.py
```

1. Open **Connection**.
2. Validate the connection. Projects, teams, and sprints load from the API.
3. Choose a sprint and load it.
4. Use Overview, Team Workload, Work Items, and Sprint Risks.
5. Export the current sprint and filters from **Export**. Open the HTML file and use the browser print dialog to save a PDF.

**Refresh data** reloads the selected sprint. The last successful refresh stays visible. A failed refresh does not replace it. Changing project, team, or sprint hides the previous sprint until you load the new selection.

## Tests

Default tests use mocked HTTP responses and do not call Azure DevOps.

```bash
python -m pytest
```

A live check is available only when you opt in:

```bash
AZDO_RUN_INTEGRATION=1 python -m pytest -m integration
```

## What is included

Work items are selected with WIQL:

- Iteration path `UNDER` the sprint by default (`AZDO_ITERATION_SCOPE=exact` for an exact path). Child iterations are included when the scope is `under`.
- Team area paths when `AZDO_SCOPE_TEAM_AREAS=true` and the team has area values.
- Optional `AZDO_WORK_ITEM_TYPES`. Empty means every type.

Details are read in batches of 200. State changes come from the work item updates API, paged with `$top` and `$skip`.

### Metrics

- **Total items** — work items in the sprint after filters, with duplicate ids removed.
- **Completed items** — workflow categories in `AZDO_COMPLETE_CATEGORIES` (`Completed` and `Resolved` by default).
- **Completion percentage** — completed / total × 100. Blank when there are no items.
- **Active / new** — `InProgress` and `Proposed` when workflow metadata is available. Configured state names are used only when metadata does not list the state.
- **Blocked** — `Microsoft.VSTS.CMMI.Blocked` is Yes, the state is in `AZDO_BLOCKED_STATES`, or the tag in `AZDO_BLOCKED_TAG` is present. Titles are not scanned. Set `AZDO_BLOCKED_TAG` empty to disable the tag rule.
- **Hours** — sums of recorded Original Estimate, Completed Work, and Remaining Work. Missing values stay blank. Closing a task does not copy its estimate into completed hours.
- **Sprint days remaining** — calendar days from today in `AZDO_DISPLAY_TIMEZONE` until the finish date.
- **Cycle time** — first transition into an active state until the first later transition into a completed state. The average ignores items that lack either timestamp.
- **Capacity** — for each person, sum of activity hours per day × working days in the sprint, minus team days off and that person's days off. A day off that overlaps is removed once. The API team total is not added again. No 8-hour day is invented.
- **Utilization** — Completed Work / capacity × 100, only when every returned member has capacity, capacity is greater than zero, completed hours exist, and dashboard filters are not hiding part of the sprint.
- **Over-allocation** — remaining work hours greater than remaining capacity hours, and only while the sprint is current or future.

### History

Updates are ordered by revision. The event time is `System.ChangedDate` on that update, then `System.CreatedDate`, then `revisedDate`. The year-9999 sentinel is ignored. The work item's current Changed Date is not used when history is missing.

- **First Active** — earliest transition into an active category.
- **First Resolved** — earliest state name in `AZDO_RESOLVED_STATES`.
- **First Closed** — earliest state name in `AZDO_CLOSED_STATES` (`Closed`, `Done`, `Completed`).
- **Reopen count** — transitions from a completed state back to a new or active state. Every repeat stays in the lifecycle sheet. The count is not collapsed to one.
- **State duration** — time since the latest state change. It is the current spell, not the sum of earlier spells.

Timestamps are stored in UTC and shown in `AZDO_DISPLAY_TIMEZONE`. Iteration dates, due dates, and days off keep their calendar date.

### Risks

Thresholds default from the environment and can be changed in the sidebar:

- `AZDO_RISK_STALE_ACTIVE_DAYS` — current active spell.
- `AZDO_RISK_REOPEN_THRESHOLD`
- `AZDO_RISK_HIGH_PRIORITY_MAX` — open bugs with priority less than or equal to this number. A lower number is more urgent.
- Missing assignee.
- Task missing Original Estimate or Remaining Work (`AZDO_ESTIMATE_TYPES`).
- Due date, or target date when due date is empty, before today on an incomplete item.
- Capacity overload when the hour totals are comparable.

Each finding includes the reason.

### Exports

Excel sheets: Executive Summary, Work Items, Team Workload, Team Capacity, Lifecycle History, Risks and Data Quality.

On Team Capacity, sum **member-total** rows only. Activity rows are the parts of that daily total.

Text that could be an Excel formula is prefixed so it stays text. HTML is escaped. Filenames look like `sprint-report-Sprint-1-20260304.xlsx`.

## Known limitations

- There is no database. The design has a `SnapshotStore` placeholder for a later SQLite or PostgreSQL history, and a `SummaryProvider` placeholder for a later written summary. Neither is implemented, and this version does not invent a burndown from missing history.
- Items that used to be in the sprint but were moved out are not returned by the current WIQL query, so carry-over and official burndown are not reported.
- The progress chart counts completed items that are still in the iteration. It is not velocity and not remaining-hours burndown.
- Update history is one request per work item because that is how the updates API works. Large sprints are slower.
- Team utilization is hidden when any returned member has no activity capacity.
- Utilization is hidden while filters are active, because a filtered hour total is not comparable to full team capacity.
- API version `7.1` is sent on these calls. Transient HTTP 429, 502, 503, and 504 responses are retried. HTTP 400, 401, 403, and 404 are not.

## API surface

Read-only calls, all under `api-version=7.1`:

- `GET /{organization}/_apis/projects`
- `GET /{organization}/_apis/projects/{project}/teams`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/iterations`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/teamfieldvalues`
- `POST /{organization}/{project}/{team}/_apis/wit/wiql`
- `POST /{organization}/{project}/_apis/wit/workitemsbatch`
- `GET /{organization}/{project}/_apis/wit/workitemtypes/{type}/states`
- `GET /{organization}/{project}/_apis/wit/workItems/{id}/updates`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/capacities`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/teamdaysoff`

Reference: [Azure DevOps REST API 7.1](https://learn.microsoft.com/en-us/rest/api/azure/devops/?view=azure-devops-rest-7.1).
