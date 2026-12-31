"""Minimal GitLab REST client. Standard library only, so it runs in any CI image with Python."""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT_URL = "CI_STABILIZER_GITLAB_PROJECT_URL"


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
    def from_environment(cls):
        """The project comes from its link, in a pipeline from GitLab itself. It is never guessed from a git remote."""
        link = os.environ.get(PROJECT_URL)
        if link:
            base_url, project = parse_project_url(link)
        else:
            base_url, project = os.environ.get("CI_SERVER_URL"), os.environ.get("CI_PROJECT_PATH")
        if not base_url or not project:
            problem = "is not a link to a GitLab project" if link else "is not set"
            raise SystemExit(f"{PROJECT_URL} {problem}. It needs the full link, like https://gitlab.com/group/project.")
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


def parse_project_url(url):
    match = re.fullmatch(r"(https?://[^/@\s?#]+)/([^/@\s?#]+(?:/[^/@\s?#]+)+)", url.strip().rstrip("/").removesuffix(".git"))
    return match.groups() if match and "/-/" not in url else (None, None)
