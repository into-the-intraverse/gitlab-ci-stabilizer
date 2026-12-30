from exposed_scenario import ExposedScenario
from shop_scenario import create_repository


def test_only_the_merge_requests_fail_and_for_the_intended_reason(tmp_path):
    scenario = ExposedScenario(create_repository(tmp_path))
    try:
        by_ref = {}
        for pipeline in scenario.gitlab.pipelines:
            for job in scenario.gitlab.jobs[pipeline["id"]]:
                by_ref.setdefault(pipeline["ref"], []).append((job["status"], scenario.gitlab.traces[job["id"]]))
    finally:
        scenario.gitlab.server.server_close()

    assert {status for status, _ in by_ref.pop("master")} == {"success"}
    expected = {61: "mug: 12.50 EUR", 62: "could not convert string to float: '1.299.00'", 63: "src/shop/invoice.py"}
    assert set(by_ref) == {f"refs/merge-requests/{iid}/head" for iid in expected}
    for iid, text in expected.items():
        runs = by_ref[f"refs/merge-requests/{iid}/head"]
        assert [status for status, _ in runs] == ["failed", "failed"]
        assert text in runs[0][1] and "1 failed" in runs[0][1]
