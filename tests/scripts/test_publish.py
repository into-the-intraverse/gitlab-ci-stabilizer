import json
import subprocess
import sys

import publish
import pytest


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def fix(checkout):
    """A prepared fix that pins ruff."""
    ci = checkout / ".gitlab-ci.yml"
    original = ci.read_text(encoding="utf-8")
    ci.write_text(original.replace("pip install ruff\n", "pip install ruff==0.14.9\n"), encoding="utf-8", newline="\n")
    folder = checkout / ".ci-stabilizer" / "fixes" / "pin-ruff"
    folder.mkdir(parents=True)
    git("diff", f"--output={folder / 'change.patch'}", cwd=checkout)
    ci.write_text(original, encoding="utf-8", newline="\n")
    (folder / "fix.json").write_text('{"title": "Pin ruff"}')
    (folder / "description.md").write_text("Почему: ruff не закреплён", encoding="utf-8")
    return folder


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["publish.py", *args])
    publish.main()
    with open(".ci-stabilizer/published.json", encoding="utf-8") as file:
        return json.load(file)


def branches(checkout):
    return git("ls-remote", "--heads", "origin", cwd=checkout)


def test_opens_a_draft_and_leaves_the_checkout_alone(checkout, fix, scenario, monkeypatch):
    (checkout / "work-in-progress.txt").write_text("mine")
    result, = run(monkeypatch)
    assert (result["status"], result["files"]) == ("opened", [".gitlab-ci.yml"])
    mr, = scenario.gitlab.created
    assert mr["title"] == "Draft: Pin ruff"
    assert mr["description"] == "Почему: ruff не закреплён"
    assert (mr["target_branch"], mr["labels"]) == ("master", "ci-stabilizer")
    pushed = git("show", "ci-stabilizer/pin-ruff:.gitlab-ci.yml", cwd=checkout.parent / "origin.git")
    assert "ruff==0.14.9" in pushed
    assert git("branch", "--show-current", cwd=checkout).strip() == "master"
    assert (checkout / "work-in-progress.txt").read_text() == "mine"
    assert len(git("worktree", "list", cwd=checkout).splitlines()) == 1


def test_second_run_does_not_duplicate(checkout, fix, scenario, monkeypatch):
    run(monkeypatch)
    result, = run(monkeypatch)
    assert result["status"] == "already open"
    assert len(scenario.gitlab.created) == 1


@pytest.mark.parametrize("url, expected", [
    ("git@gitlab.example.com:group/sub/app.git", ("gitlab.example.com", "group/sub/app")),
    ("ssh://git@gitlab.example.com:2222/group/app.git", ("gitlab.example.com", "group/app")),
    ("https://user:pw@gitlab.example.com/Group/app", ("gitlab.example.com", "group/app")),
    ("D:/repos/app.git", None),
])
def test_parse_remote(url, expected):
    assert publish.parse_remote(url) == expected


@pytest.mark.parametrize("origin", ["git@github.com:acme/shop.git", "git@gitlab.example.com:acme/other.git", ""])
def test_nothing_is_pushed_to_another_repository(checkout, fix, scenario, monkeypatch, origin):
    before = branches(checkout)
    git("config", "remote.origin.url", origin, cwd=checkout)
    with pytest.raises(SystemExit, match="origin of this checkout"):
        run(monkeypatch)
    assert git("ls-remote", "--heads", str(checkout.parent / "origin.git")) == before
    assert scenario.gitlab.created == []


def test_closed_fix_is_not_reopened(checkout, fix, scenario, monkeypatch):
    run(monkeypatch)
    scenario.gitlab.created[0]["state"] = "closed"
    with pytest.raises(SystemExit):
        run(monkeypatch)
    assert len(scenario.gitlab.created) == 1


def test_dry_run_pushes_nothing(checkout, fix, scenario, monkeypatch, capsys):
    before = branches(checkout)
    result, = run(monkeypatch, "--dry-run")
    assert result["status"] == "ready (dry run)"
    assert "    .gitlab-ci.yml" in capsys.readouterr().out
    assert branches(checkout) == before
    assert scenario.gitlab.created == []


@pytest.mark.parametrize("breakage", ["patch", "title", "lint"])
def test_bad_fix_is_refused_before_pushing(checkout, fix, scenario, monkeypatch, breakage):
    if breakage == "patch":
        (fix / "change.patch").write_text((fix / "change.patch").read_text().replace("ruff\n", "mypy\n"))
    elif breakage == "title":
        (fix / "fix.json").write_text('{"title": ""}')
    else:
        scenario.gitlab.lint_errors = ["jobs:lint config contains unknown keys"]
    before = branches(checkout)
    with pytest.raises(SystemExit):
        run(monkeypatch)
    assert branches(checkout) == before
    assert scenario.gitlab.created == []


def test_one_bad_fix_does_not_block_the_others(checkout, fix, scenario, monkeypatch):
    (fix.parent / "broken").mkdir()
    with pytest.raises(SystemExit):
        run(monkeypatch)
    assert [mr["title"] for mr in scenario.gitlab.created] == ["Draft: Pin ruff"]


def test_too_many_fixes_are_refused(checkout, fix, monkeypatch):
    with pytest.raises(SystemExit, match="max-mrs"):
        run(monkeypatch, "--max-mrs", "0")


def test_results_are_added_to_an_existing_report_once(checkout, fix, scenario, monkeypatch):
    report = checkout / ".ci-stabilizer" / "report.md"
    report.write_text("# Сбои CI\n", encoding="utf-8")
    run(monkeypatch, "--dry-run")
    assert report.read_text(encoding="utf-8") == "# Сбои CI\n"
    (fix.parent / "broken").mkdir()
    for status in ("opened", "already open"):
        with pytest.raises(SystemExit):
            run(monkeypatch)
        text = report.read_text(encoding="utf-8")
        assert text.startswith("# Сбои CI\n")
        assert text.count(publish.REPORT_HEADING) == 1
        assert f"- `pin-ruff`: {status}, {scenario.gitlab.created[0]['web_url']}" in text
        assert "- `broken`: not opened, incomplete fix" in text


def test_report_says_why_nothing_was_published(checkout, fix, monkeypatch):
    report = checkout / ".ci-stabilizer" / "report.md"
    report.write_text("# CI\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(monkeypatch, "--max-mrs", "0")
    assert "- None was opened: 1 fixes, but --max-mrs is 0." in report.read_text(encoding="utf-8")


def test_no_report_is_created(checkout, fix, monkeypatch):
    run(monkeypatch)
    assert not (checkout / ".ci-stabilizer" / "report.md").exists()


def test_token_in_ci_goes_through_the_header_and_never_into_errors(monkeypatch, checkout):
    import base64
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class Refusing(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(403)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GITLAB_CI", "true")
    with pytest.raises(publish.FixError) as error:
        publish.git("ls-remote", f"http://127.0.0.1:{server.server_port}/acme/shop.git", token="s3cret")
    server.shutdown()
    assert base64.b64decode(seen[0].removeprefix("Basic ")) == b"oauth2:s3cret"
    assert "s3cret" not in str(error.value)
