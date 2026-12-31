"""Minimal GitLab REST client. Standard library only, so it runs in any CI image with Python."""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request


class GitLabError(Exception):
    def __init__(self, status, message):
        super().__init__(f"GitLab API {status}: {message}")
        self.status = status


class GitLabClient:
    def __init__(self, base_url, project, token):
        self.base_url = base_url.rstrip("/")
        self.project = project
        self.token = token
        self._api = f"{self.base_url}/api/v4/projects/{urllib.parse.quote(project, safe='')}"

    @classmethod
    def from_environment(cls, project=None):
        """Use GITLAB_* or the predefined CI_* variables, then fall back to the `origin` remote."""
        base_url = os.environ.get("GITLAB_URL") or os.environ.get("CI_SERVER_URL")
        project = project or os.environ.get("GITLAB_PROJECT") or os.environ.get("CI_PROJECT_PATH")
        if not base_url or not project:
            host, path = _parse_remote(_origin_url())
            base_url = base_url or (f"https://{host}" if host else None)
            project = project or path
        if not base_url or not project:
            raise SystemExit(
                "Cannot tell which GitLab project to use. Run inside its git checkout, "
                "or set GITLAB_URL and pass --project group/name."
            )
        return cls(base_url, project, os.environ.get("CI_STABILIZER_GITLAB_TOKEN"))

    def get(self, path="", **params):
        return json.loads(self._request("GET", path, params)[0])

    def get_text(self, path):
        return self._request("GET", path, {})[0].decode("utf-8", errors="replace")

    def get_all(self, path, **params):
        items, page = [], "1"
        while page:
            body, headers = self._request("GET", path, {**params, "per_page": 100, "page": page})
            items.extend(json.loads(body))
            page = headers.get("x-next-page")
        return items

    def post(self, path, payload):
        return json.loads(self._request("POST", path, {}, payload)[0])

    def _request(self, method, path, params, payload=None):
        url = self._api + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        if data:
            request.add_header("Content-Type", "application/json")
        if self.token:
            # Unredirected: a job log may redirect to object storage, which must not see the token.
            request.add_unredirected_header("PRIVATE-TOKEN", self.token)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return response.read(), response.headers
            except urllib.error.HTTPError as error:
                # A POST that got a 5xx may still have created the MR, so only 429 is safe to repeat.
                retryable = error.code == 429 or (method == "GET" and error.code >= 500)
                if not retryable or attempt == 3:
                    raise GitLabError(error.code, error.read().decode(errors="replace")[:500]) from None
                time.sleep(min(int(error.headers.get("Retry-After") or 2**attempt), 60))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if method != "GET" or attempt == 3:
                    raise GitLabError("unreachable", f"{self.base_url}: {error}") from None
                time.sleep(2**attempt)


def _origin_url():
    result = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True)
    return result.stdout.strip()


def _parse_remote(url):
    match = re.match(r"(?:https?|ssh)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+?)(?:\.git)?/?$", url) or re.match(
        r"(?:[^@/]+@)([^:/]+):(.+?)(?:\.git)?/?$", url
    )
    return match.groups() if match else (None, None)
