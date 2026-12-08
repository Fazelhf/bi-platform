"""
The site's version: «2.<number of commits since 2.00>», two digits at least —
2.00 is the commit that hides یارا until «راهنما» is clicked, and every commit
after it adds one: 2.01, 2.02 … 2.99, 2.100.

Read from the git history of the folder the site runs from. Computed once per
process — a deploy restarts the app, which is exactly when it changes.
"""
from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from pathlib import Path

from django.conf import settings

MAJOR = 2
# The commit that is 2.00.
BASE = "69f5ce5d"


@lru_cache(maxsize=1)
def app_version() -> str:
    # An explicit value wins — for a host whose deploy has no .git to read.
    override = os.environ.get("APP_VERSION", "").strip()
    if override:
        return override
    repo = Path(settings.BASE_DIR).parent
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-list", "--count", f"{BASE}..HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    out = (out or "").strip()
    return f"{MAJOR}.{int(out):02d}" if out.isdigit() else f"{MAJOR}.00"
