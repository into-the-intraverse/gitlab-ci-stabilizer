import json

import pytest

import verdict_eval
from verdict_cases import SETS


@pytest.mark.parametrize("cases", SETS)
def test_right_answers_get_the_full_score_and_wrong_ones_are_counted(tmp_path, cases):
    verdict_eval.prepare(tmp_path / "run", cases, skill=None)
    folder = tmp_path / "run" / "shop" / ".ci-stabilizer"
    groups = json.loads((folder / "failures.json").read_text(encoding="utf-8"))["groups"]
    by_job = {case.job: case for case in SETS[cases]}
    assert {group["job"] for group in groups} == set(by_job)

    def answer(verdict_of, fix_of):
        answers = [{"group": g["id"], "verdict": verdict_of(by_job[g["job"]]), "fix": fix_of(by_job[g["job"]])}
                   for g in groups]
        (folder / "verdicts.json").write_text(json.dumps(answers), encoding="utf-8")
        return verdict_eval.grade(tmp_path / "run").values()

    rows = answer(lambda case: case.verdict, lambda case: case.fix)
    assert all(row["verdict_ok"] and not row["unneeded_fix"] and not row["missed_fix"] for row in rows)

    rows = answer(lambda case: "instability", lambda case: True)
    assert sum(row["false_instability"] for row in rows) == sum(c.verdict != "instability" for c in SETS[cases])
    assert sum(row["unneeded_fix"] for row in rows) == sum(not c.fix for c in SETS[cases])


def test_missing_answer_scores_nothing(tmp_path):
    verdict_eval.prepare(tmp_path / "run", "tuning", skill=None)
    assert not any(row["verdict_ok"] for row in verdict_eval.grade(tmp_path / "run").values())
