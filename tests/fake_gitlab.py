"""An in-memory GitLab with just the endpoints the skill uses."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


class FakeGitLab:
    def __init__(self, project, default_branch="master", token="test-token", port=0):
        self.project, self.default_branch, self.token = project, default_branch, token
        self.pipelines, self.jobs, self.traces, self.bridges = [], {}, {}, {}
        self.mr_pipelines, self.merge_requests, self.created = {}, [], []
        self.fail_next = []  # HTTP statuses to answer before behaving normally
        self.page_size = 100
        self.lint_errors = []
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def _handler(fake):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.answer("GET")

            def do_POST(self):
                self.answer("POST")

            def answer(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length)) if length else None
                url = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                if fake.fail_next:
                    return self.reply(fake.fail_next.pop(0), {"message": "try later"})
                if self.headers.get("PRIVATE-TOKEN") != fake.token:
                    return self.reply(401, {"message": "401 Unauthorized"})
                prefix = "/api/v4/projects/"
                encoded, _, rest = url.path[len(prefix):].partition("/")
                if not url.path.startswith(prefix) or unquote(encoded) != fake.project:
                    return self.reply(404, {"message": "404 Project Not Found"})
                status, body = fake.route(method, "/" + rest if rest else "", query, payload)
                if isinstance(body, list):
                    size = min(int(query.get("per_page", 20)), fake.page_size)
                    page = int(query.get("page", 1))
                    more = len(body) > page * size
                    return self.reply(status, body[(page - 1) * size: page * size], str(page + 1) if more else "")
                self.reply(status, body)

            def reply(self, status, body, next_page=None):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                if status == 429:
                    self.send_header("Retry-After", "0")
                if next_page is not None:
                    self.send_header("x-next-page", next_page)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler

    def route(self, method, path, query, payload):
        if path == "":
            return 200, {"id": 1, "default_branch": self.default_branch, "web_url": f"{self.url}/{self.project}",
                         "ssh_url_to_repo": f"git@gitlab.example.com:{self.project}.git",
                         "http_url_to_repo": f"{self.url}/{self.project}.git"}
        if path == "/pipelines":
            wants_children = query.get("source") == "parent_pipeline"
            return 200, [p for p in self.pipelines
                         if p["updated_at"] >= query.get("updated_after", "")
                         and (p.get("source") == "parent_pipeline") == wants_children]
        if match := re.fullmatch(r"/pipelines/(\d+)/(jobs|bridges)", path):
            if match[2] == "bridges":
                return 200, self.bridges.get(int(match[1]), [])
            jobs = self.jobs.get(int(match[1]), [])
            if query.get("include_retried") != "true":
                jobs = list({j["name"]: j for j in jobs}.values())
            return 200, jobs
        if match := re.fullmatch(r"/jobs/(\d+)/trace", path):
            trace = self.traces.get(int(match[1]))
            return (200, trace.encode()) if trace is not None else (404, {"message": "404 Not found"})
        if match := re.fullmatch(r"/merge_requests/(\d+)/pipelines", path):
            found = self.mr_pipelines.get(int(match[1]))
            return (200, found) if found is not None else (404, {"message": "404 Not found"})
        if path == "/merge_requests" and method == "GET":
            return 200, [m for m in self.merge_requests
                         if query.get("state", "all") in ("all", m["state"])
                         and query.get("source_branch", m["source_branch"]) == m["source_branch"]
                         and query.get("labels", m["labels"]) == m["labels"]]
        if path == "/merge_requests" and method == "POST":
            iid = 900 + len(self.created)
            mr = {**payload, "iid": iid, "state": "opened", "merged_at": None,
                  "web_url": f"{self.url}/{self.project}/-/merge_requests/{iid}"}
            self.merge_requests.append(mr)
            self.created.append(mr)
            return 201, mr
        if path == "/ci/lint" and method == "POST":
            return 200, {"valid": not self.lint_errors, "errors": self.lint_errors}
        return 404, {"message": f"404 {method} {path}"}
