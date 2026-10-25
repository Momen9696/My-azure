# myAzure

Azure DevOps sprint workspace. It loads a sprint from its page URL, shows workload, capacity, lifecycle history, and rule-based risks, and can create new Tasks or Bugs linked to the user stories in that sprint.

Reports do not change existing work items. Creating items is limited to **Add Work Items**, and only after an explicit preview and confirmation. Existing user stories are not edited.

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

Put the token in `AZDO_PAT`, or paste it on the Connection page. The Connection page keeps the sprint URL and token for the browser session only. They are not written to `.env` and they are not written into Excel or HTML exports.

The app sends the token as HTTPS Basic authentication with an empty username, which is the Azure DevOps PAT scheme. The token is not printed and not put in URLs.

Reports need:

- Work Items: Read
- Project and Team: Read

**Add Work Items** also needs Work Items: Read & Write. The reports pages still do not send `PUT`, `PATCH`, or `DELETE`.

### Connection

Open **Connection** and paste the full sprint page URL, for example:

`https://dev.azure.com/{org}/{project}/_sprints/taskboard/{team}/{iteration}`

The same form accepts `https://{org}.visualstudio.com/...` and an Azure DevOps Server collection URL. `http://` URLs and URLs with embedded credentials are rejected.

`AZDO_ORGANIZATION`, `AZDO_PROJECT`, and `AZDO_TEAM` remain optional defaults for the environment file. The dashboard itself starts from the sprint URL.

## Run

From IntelliJ or a terminal, after the virtual environment is active:

```bash
python -m streamlit run app.py
```

`python -m streamlit` with no script only prints help. The theme is read at startup, so restart the process after changing `.streamlit/config.toml`.

1. Open **Connection** and paste the sprint URL and token.
2. Load the sprint.
3. Use Sprint Overview, Team Workload, Work Items, Sprint Risks, and Export.
4. Use **Add Work Items** when the token can create work items.

**Refresh data** reloads the selected sprint. The last successful refresh stays visible. A failed refresh does not replace it.

## Look

The app name is **myAzure**. A blue-black title is shown at the top of every page and in the sidebar. The theme uses near-black and blue surfaces, Source Sans 3 for text, and IBM Plex Mono for code.

## Add Work Items

This page creates new Tasks or Bugs and links them to user stories in the selected sprint. It does not modify an existing story or an existing task.

1. Choose the project, team, and sprint. The lists default from the loaded sprint URL.
2. Load user stories. Search by id, title, state, or assignee. Select all, clear the selection, or select individual rows. Hidden rows stay selected when a search filter is on.
3. Choose one or more quick titles. Each selected title is a separate work item. Two selected titles on three stories create six items.
   - `[QC] Writing Test Cases`
   - `[QC] Execute Test Cases`
   - `[QC] Verify Resolved Bugs`
   - **Add a new quick action** saves another title for this session. **Remove** drops a title you added.
4. Assign from the quick list: Moamen Ali, Sherif Tawfik, or Unassigned. Filter the team members and use **Add to quick assigning list** to keep another person for this session. The same assignee is applied to every item in that run. A name that matches one team member is sent as that member's Azure DevOps account. A name that is not on the loaded team is sent as the display name.
5. For a Task, choose Activity and Original Estimate. Activity is a dropdown and defaults to **Testing**. The list includes Deployment, Design, Development, Documentation, Requirements, Review, Testing, and Implementation, plus any other values the process allows. Original Estimate is 1–10 hours. Remaining Work is set to the same number and Completed Work is set to 0, because this process rejects an estimate with empty remaining work.
6. For a Bug, Severity and Priority come from the project's allowed values. They are not a hardcoded list.
7. Link type is Child or Related. Child means exactly one parent. In shared mode, the primary story receives that parent link and every other selected story is Related.
8. Preview the plan, confirm it, then create. Nothing is written before confirmation. If you run the same plan again, a story that already has a child of the same type and exact title is skipped. Partial failures are reported per parent story, with the created work item id and link when creation succeeds.

## Tests

Default tests use mocked HTTP responses and do not call Azure DevOps.

```bash
python -m pytest
```

A live check is available only when you opt in:

```bash
AZDO_RUN_INTEGRATION=1 python -m pytest -m integration
```

### Sprint Overview cycles

Sprint Overview adds two donut charts:

- **User stories by current status** — User Story, Product Backlog Item, and Requirement items, grouped by their current state.
- **Resources by estimated effort** — people with an Original Estimate greater than zero. The workload table still lists every person. A missing estimate stays blank rather than becoming zero.

Slice colors stay in the blue range and are not reused across people. Names sit in the legend beside the ring.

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
- `GET /{organization}/_apis/connectionData` for the signed-in identity
- `GET /{organization}/_apis/projects/{project}/teams/{team}/members`
- `GET /{organization}/{project}/_apis/wit/workitemtypes/{type}` and `GET /{organization}/{project}/_apis/wit/fields/{referenceName}` for allowed Activity, Severity, and Priority values
- `POST /{organization}/{project}/_apis/wit/workitems/$Task` or `$Bug` with `Content-Type: application/json-patch+json`, only from **Add Work Items** after confirmation
- `GET /{organization}/{project}/_apis/wit/workitemtypes/{type}/states`
- `GET /{organization}/{project}/_apis/wit/workItems/{id}/updates`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/capacities`
- `GET /{organization}/{project}/{team}/_apis/work/teamsettings/iterations/{iterationId}/teamdaysoff`

Reference: [Azure DevOps REST API 7.1](https://learn.microsoft.com/en-us/rest/api/azure/devops/?view=azure-devops-rest-7.1).
