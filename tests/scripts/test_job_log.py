import job_log


def test_clean_removes_terminal_noise():
    raw = ("2026-12-22T05:41:07.550123Z 00O section_start:1:step\r\x1b[0K\x1b[36;1mHello\x1b[0;m\r\n"
           "10%\r50%\r100%\nend\n")
    assert job_log.clean(raw) == "Hello\n100%\nend\n"


def test_redact_hides_credentials_and_keeps_the_rest():
    text = "\n".join([
        "token glpat-abcdefghij1234567890",
        "git clone https://ci:hunter2secret@gitlab.example.com/a/b.git",
        "Authorization: Bearer abcdefghijklmnop123",
        "DB_PASSWORD=correcthorse next",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
        "plain line, 3 tokens used",
    ])
    result = job_log.redact(text)
    for secret in ("abcdefghij", "hunter2", "correcthorse", "MIIabc"):
        assert secret not in result
    assert "@gitlab.example.com/a/b.git" in result
    assert "DB_PASSWORD=[REDACTED] next" in result
    assert "plain line, 3 tokens used" in result


def test_error_lines_skip_noise():
    text = "$ pytest --error\nE   boom happened\n12 passed, 0 failed\nValueError: bad\nERROR: Job failed: exit code 1"
    assert job_log.error_lines(text) == ["E   boom happened", "ValueError: bad"]


def test_signature_ignores_numbers_and_ids():
    one = job_log.signature(["refused by 10.0.0.4:5432 at 2026-12-22T05:41:07Z id deadbeef01"])
    two = job_log.signature(["refused by 10.0.0.9:5432 at 2026-12-23T01:00:00Z id 0badcafe99"])
    assert one == two
    assert one != job_log.signature(["denied by 10.0.0.4:5432"])
