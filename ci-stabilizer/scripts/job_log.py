"""Turns a raw GitLab job log into something short, safe and comparable."""

import re

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SECTION = re.compile(r"section_(?:start|end):\d+:[^\r\n]*\r?")
_RUNNER_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z \d\d[OE][ +]?", re.M)

_SECRETS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:gl[a-z]{2,8}-[\w.-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|sk-[\w-]{20,})"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bxox[abprs]-[\w-]{10,}"),
    re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*"),
    re.compile(r"(?<=://)[^\s/:@]*:[^\s/@]+(?=@)"),
    re.compile(r"(?i)(?<=bearer )[\w.~+/=-]{12,}"),
    re.compile(
        r"(?i)(?<![a-z])((?:[\w-]*[_-])?(?:password|passwd|secret|token|api_?key|access_?key)"
        r"[\"']?\s*[=:]\s*[\"']?)(?!\[)[^\s\"',;]{6,}"
    ),
]

_ERROR = re.compile(
    r"(?i)\b(?:error|errors|fatal|failed|failure|exception|panic|refused|reset by peer|timed? ?out|timeout"
    r"|killed|denied|cannot|could not|unable to|too ?many ?requests|no space left|out of memory|oom\w*"
    r"|segmentation fault|not found|unhealthy|etimedout|econn\w+|enotfound)\b"
    r"|\w(?:Error|Exception)\b|^E\s{2,}"
)
_NOISE = re.compile(
    r"(?i)^(?:ERROR: Job failed(?:: exit (?:code|status) \d+)?$|WARNING: .*no matching files"
    r"|Uploading artifacts|Cleaning up project|\$ )|\b0 (?:failed|errors?|failures?)\b"
)

_VARIABLE_PARTS = [
    (re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d\S*"), "<time>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b(?:0x)?(?=[0-9a-f]*\d)[0-9a-f]{7,64}\b", re.I), "<hex>"),
    (re.compile(r"\d+(?:\.\d+)*"), "<n>"),
]


def clean(raw):
    text = _ANSI.sub("", _SECTION.sub("", raw))
    text = _RUNNER_TIMESTAMP.sub("", text).replace("\r\n", "\n")
    # A progress bar redraws one line with \r: keep only what was visible at the end.
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1].rstrip() for line in text.split("\n"))


def redact(text):
    for pattern in _SECRETS:
        text = pattern.sub(lambda m: (m.group(1) if m.lastindex else "") + "[REDACTED]", text)
    return text


def error_lines(text, limit=5):
    """The last distinct lines that look like errors, in log order."""
    found = []
    for line in reversed(text.split("\n")):
        line = line.strip()[:300]
        if line and _ERROR.search(line) and not _NOISE.search(line) and line not in found:
            found.append(line)
            if len(found) == limit:
                break
    return found[::-1]


def signature(lines):
    """Equal for two failures that differ only in numbers, ids or times."""
    text = "\n".join(lines)
    for pattern, placeholder in _VARIABLE_PARTS:
        text = pattern.sub(placeholder, text)
    return text
