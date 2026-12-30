import pytest
from gitlab_client import GitLabClient, GitLabError, _parse_remote


@pytest.mark.parametrize("url, expected", [
    ("git@gitlab.example.com:group/sub/app.git", ("gitlab.example.com", "group/sub/app")),
    ("ssh://git@gitlab.example.com:2222/group/app.git", ("gitlab.example.com", "group/app")),
    ("https://user:pw@gitlab.example.com/group/app", ("gitlab.example.com", "group/app")),
    ("D:/repos/app.git", (None, None)),
])
def test_parse_remote(url, expected):
    assert _parse_remote(url) == expected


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
