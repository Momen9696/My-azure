"""Azure DevOps HTTP client.

Authentication is HTTP Basic with an empty username and the PAT as the
password, which is the documented PAT scheme. The token is sent only in the
Authorization header, never in the URL or logs.

POST is allowed for WIQL, the work-item batch read, creating a work item
at ``/_apis/wit/workitems/$Type``, and creating a test suite. PATCH is allowed
only to set the query on a test suite that was just created. PUT, DELETE, and
any other PATCH are rejected, so existing work items cannot be changed.
"""

from __future__ import annotations

import base64
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, unquote

import requests

from services.constants import API_VERSION, READ_ONLY_POST_SUFFIXES
from utils.logging_config import get_logger
from utils.redaction import register_secret, sanitize_text

logger = get_logger("client")

_TRANSIENT_STATUS = {429, 502, 503, 504}


class AzureDevOpsError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(sanitize_text(message))
        self.status_code = status_code


class ReadOnlyViolation(AzureDevOpsError):
    pass


@dataclass
class ApiResult:
    body: Any
    headers: Mapping[str, str] = field(default_factory=dict)

    def header(self, name: str) -> str | None:
        target = name.casefold()
        for key, value in self.headers.items():
            if key.casefold() == target:
                return value
        return None


def basic_pat_header(pat: str) -> str:
    token = base64.b64encode(f":{pat}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def assert_read_only(method: str, path: str) -> None:
    verb = method.upper()
    normalized = unquote(path.split("?", 1)[0].rstrip("/"))
    folded = normalized.lower()
    if verb in {"GET", "HEAD"}:
        return
    if verb == "POST" and any(folded.endswith(suffix) for suffix in READ_ONLY_POST_SUFFIXES):
        return
    if verb == "POST" and (_is_work_item_create(folded) or _is_test_suite_create(folded)):
        return
    if verb == "PATCH" and _is_test_suite_query_update(folded):
        return
    raise ReadOnlyViolation(
        f"Blocked {verb} {folded} because this application cannot modify existing Azure DevOps data."
    )


_TEST_SUITE_CREATE = re.compile(r"/_apis/testplan/plans/\d+/suites$")
_TEST_SUITE_QUERY = re.compile(r"/_apis/testplan/plans/\d+/suites/\d+$")


def _is_test_suite_create(path: str) -> bool:
    return _TEST_SUITE_CREATE.search(path) is not None


def _is_test_suite_query_update(path: str) -> bool:
    return _TEST_SUITE_QUERY.search(path) is not None


def _is_work_item_create(path: str) -> bool:
    marker = "/_apis/wit/workitems/$"
    if marker not in path:
        return False
    work_item_type = path.split(marker, 1)[1]
    return bool(work_item_type) and "/" not in work_item_type


def _retry_delay(response: requests.Response, attempt: int) -> float:
    header = response.headers.get("Retry-After")
    if header:
        try:
            return max(0.0, float(header))
        except ValueError:
            try:
                moment = parsedate_to_datetime(header)
                return max(0.0, moment.timestamp() - time.time())
            except (TypeError, ValueError, OSError):
                pass
    return min(8.0, 0.5 * (2**attempt))


def _error_message(response: requests.Response) -> str:
    status = response.status_code
    if status == 401:
        return (
            "Azure DevOps rejected the personal access token (HTTP 401). "
            "It may be missing, expired, or revoked. Create a new PAT with Work Items (Read) "
            "and Project and Team (Read), then update AZDO_PAT."
        )
    if status == 403:
        return (
            "Azure DevOps refused access (HTTP 403). The token authenticated but does not have "
            "permission for this resource. Grant Work Items (Read) and Project and Team (Read)."
        )
    if status == 404:
        detail = _safe_service_message(response)
        base = "Azure DevOps could not find that resource (HTTP 404). Check the organization, project, team, and sprint."
        return f"{base} {detail}".strip()
    if status == 400:
        detail = _safe_service_message(response) or "The request was rejected."
        return f"Azure DevOps rejected the request (HTTP 400). {detail}"
    if status == 429:
        return "Azure DevOps rate limit was still in effect after retries (HTTP 429). Wait and refresh."
    detail = _safe_service_message(response)
    return f"Azure DevOps request failed (HTTP {status}). {detail}".strip()


def _safe_service_message(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    parts: list[str] = []
    _collect_messages(payload, parts)
    type_key = payload.get("typeKey")
    if isinstance(type_key, str) and type_key and type_key not in parts:
        parts.append(type_key)
    text = sanitize_text(" ".join(parts))
    if text.casefold() == "internal server error":
        return "Internal Server Error. Azure DevOps rejected the work item patch."
    return text[:500]


def _collect_messages(payload: dict, parts: list[str]) -> None:
    message = payload.get("message")
    if isinstance(message, str) and message.strip() and message not in parts:
        parts.append(message.strip())
    inner = payload.get("innerException")
    if isinstance(inner, dict):
        _collect_messages(inner, parts)
    properties = payload.get("customProperties")
    if isinstance(properties, dict):
        for value in properties.values():
            if isinstance(value, str) and value.strip() and value not in parts:
                parts.append(value.strip())


class AzureDevOpsClient:
    def __init__(
        self,
        base_url: str,
        pat: str,
        *,
        api_version: str = API_VERSION,
        timeout: float = 30,
        max_retries: int = 3,
        sleeper: Callable[[float], None] = time.sleep,
        session: requests.Session | None = None,
    ):
        if not base_url.lower().startswith("https://"):
            raise AzureDevOpsError("Refusing to call Azure DevOps over a non-HTTPS URL.")
        if "@" in base_url:
            raise AzureDevOpsError("The service URL must not contain credentials.")
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleeper = sleeper
        self._pat = pat
        register_secret(pat)
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "sprint-intelligence/1.0",
            }
        )

    def get(self, *segments: str, params: dict[str, Any] | None = None) -> ApiResult:
        return self.request("GET", *segments, params=params)

    def post_json(self, *segments: str, body: dict[str, Any], params: dict[str, Any] | None = None) -> ApiResult:
        return self.request("POST", *segments, params=params, json_body=body)

    def create_work_item(self, project: str, work_item_type: str, operations: list[dict[str, Any]]) -> ApiResult:
        """Create one work item. The type is sent as ``$Type``, which is the create route.

        This does not update an existing item. Callers must include at most one
        parent relation in ``operations``.
        """
        name = work_item_type.strip()
        if not name or name.startswith("$") or "/" in name:
            raise AzureDevOpsError("Work item type is not valid for creation.")
        return self.request("POST", project, "_apis", "wit", "workitems", f"${name}", patch_body=operations)

    def request(
        self,
        method: str,
        *segments: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        patch_body: list[dict[str, Any]] | None = None,
    ) -> ApiResult:
        if json_body is not None and patch_body is not None:
            raise AzureDevOpsError("A request cannot send both a JSON body and a patch document.")
        path = "/" + "/".join(quote(str(segment), safe="") for segment in segments)
        assert_read_only(method, path)
        url = self.base_url + path
        query = dict(params or {})
        query.setdefault("api-version", self.api_version)
        headers = {"Authorization": basic_pat_header(self._pat)}
        encoded_patch: str | None = None
        if patch_body is not None:
            headers["Content-Type"] = "application/json-patch+json"
            encoded_patch = json.dumps(patch_body)
        elif json_body is not None:
            headers["Content-Type"] = "application/json"
        attempt = 0
        while True:
            try:
                response = self._session.request(
                    method.upper(),
                    url,
                    params=query,
                    json=None if encoded_patch is not None else json_body,
                    data=encoded_patch,
                    headers=headers,
                    timeout=(min(5.0, self.timeout), self.timeout),
                )
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise AzureDevOpsError(
                        "Network error while calling Azure DevOps. " + sanitize_text(str(exc))
                    ) from None
                delay = min(8.0, 0.5 * (2**attempt))
                attempt += 1
                logger.info("Transient network error on %s %s; retrying", method.upper(), path)
                self._sleeper(delay)
                continue
            if response.status_code in _TRANSIENT_STATUS and attempt < self.max_retries:
                delay = _retry_delay(response, attempt)
                attempt += 1
                logger.info("HTTP %s on %s %s; retrying", response.status_code, method.upper(), path)
                self._sleeper(delay)
                continue
            break
        logger.info("Azure DevOps %s %s -> %s", method.upper(), path, response.status_code)
        if response.status_code >= 400:
            raise AzureDevOpsError(_error_message(response), status_code=response.status_code)
        if not response.content:
            return ApiResult(body={}, headers=response.headers)
        try:
            body = response.json()
        except ValueError as exc:
            raise AzureDevOpsError("Azure DevOps returned a response that was not JSON.") from exc
        return ApiResult(body=body, headers=response.headers)
