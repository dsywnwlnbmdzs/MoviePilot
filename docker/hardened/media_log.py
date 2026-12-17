"""Filter update output before writing to the terminal, journal or disk."""
import re
import sys


def redact(line):
    line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
    line = re.sub(r"(?i)\b(?:https?|socks5?)://\S+", "[URL]", line)
    line = re.sub(r"(?i)\b(?:authorization|cookie|[\w-]*(?:token|password|api[_-]?key|secret))\s*[:=].*",
                  "[REDACTED]", line)
    line = re.sub(r"(?i)\b(?:bearer\s+\S+|gh[pousr]_\w+|github_pat_\w+)", "[REDACTED]", line)
    return re.sub(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\w.])", "[IP]", line)


if __name__ == "__main__":
    for row in sys.stdin:
        sys.stdout.write(redact(row))
