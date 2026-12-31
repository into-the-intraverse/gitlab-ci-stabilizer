import pytest
from gitlab_client import GitLabClient, GitLabError, parse_project_url


@pytest.mark.parametrize("url, expected", [
    ("https://gitlab.com/group/app", ("https://gitlab.com", "group/app")),
    ("https://gitlab.example.com:8443/group/sub/app.git/", ("https://gitlab.example.com:8443", "group/sub/app")),
    ("https://gitlab.com/app", (None, None)),
    ("https://gitlab.com/group/app/-/pipelines", (None, None)),
    ("https://user:pw@gitlab.com/group/app", (None, None)),
    ("git@gitlab.com:group/app.git", (None, None)),
    ("group/app", (None, None)),
])
def test_parse_project_url(url, expected):
    assert parse_project_url(url) == expected


@pytest.mark.parametrize("link, problem", [(None, "is not set"), ("group/app", "is not a link")])
def test_project_is_never_guessed_from_origin(checkout, monkeypatch, link, problem):
    monkeypatch.delenv("CI_STABILIZER_GITLAB_PROJECT_URL")
    if link:
        monkeypatch.setenv("CI_STABILIZER_GITLAB_PROJECT_URL", link)
    with pytest.raises(SystemExit, match=f"CI_STABILIZER_GITLAB_PROJECT_URL {problem}"):
        GitLabClient.from_environment()


def test_pipeline_knows_its_project(checkout, monkeypatch):
    monkeypatch.delenv("CI_STABILIZER_GITLAB_PROJECT_URL")
    monkeypatch.setenv("CI_SERVER_URL", "https://gitlab.example.com")
    monkeypatch.setenv("CI_PROJECT_PATH", "acme/shop")
    found = GitLabClient.from_environment()
    assert (found.base_url, found.project) == ("https://gitlab.example.com", "acme/shop")


def client(scenario, token="test-token"):
    return GitLabClient(scenario.gitlab.url, "acme/shop", token)


def test_get_all_follows_pages(scenario):
    scenario.gitlab.page_size = 4
    assert len(client(scenario).get_all("/pipelines")) == len(scenario.gitlab.pipelines) > 8


def test_rate_limit_is_retried(scenario):
    scenario.gitlab.fail_next = [429, 429]
    assert client(scenario).get()["default_branch"] == "master"


def test_post_is_not_repeated_after_a_server_error(scenario):
    scenario.gitlab.fail_next = [502]
    with pytest.raises(GitLabError):
        client(scenario).post("/merge_requests", {"source_branch": "x", "labels": ""})
    assert scenario.gitlab.created == []


def test_bad_token(scenario):
    with pytest.raises(GitLabError) as error:
        client(scenario, "wrong").get()
    assert error.value.status == 401
