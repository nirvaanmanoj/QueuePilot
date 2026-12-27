"""Worker roles: what kinds of tasks a worker is there to do.

A task can be left open to anyone, addressed to a role, or addressed to one
worker by name. A worker started without --roles takes work for every role.
"""

from __future__ import annotations

from typing import Literal

Role = Literal["writer", "data", "web", "general"]

ROLE_LABELS: dict[str, str] = {
    "writer": "Writer",
    "data": "Data clerk",
    "web": "Web checker",
    "general": "General",
}

WORKER_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
