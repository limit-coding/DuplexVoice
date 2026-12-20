"""Read one setting from the user's login shell only on explicit selection."""

import os
import re
import subprocess


def terminal_key():
    # A user profile can print banners. Never use an arbitrary stdout line as a
    # credential or forward shell output (including diagnostics) to the UI.
    try:
        result = subprocess.run(
            [
                "/bin/zsh",
                "-lic",
                """builtin printf '\\n__XIAOLAN_KEY__%s\\n' "${DEEPSEEK_API_KEY-}" """,
            ],
            cwd=os.path.expanduser("~"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    matches = re.findall(
        rb"^__XIAOLAN_KEY__(sk-[a-zA-Z0-9_-]{8,256})$", result.stdout, re.MULTILINE
    )
    if result.returncode or len(matches) != 1:
        return ""
    return matches[0].decode("ascii")
