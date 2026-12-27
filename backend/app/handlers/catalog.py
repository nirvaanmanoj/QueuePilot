"""What the "Add a task" page offers: names and form fields.

The website builds its forms from this, so a new task type needs a handler and
an entry here (plus an example maker in examples.py), and no website changes.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from app.roles import ROLE_LABELS, Role


class TaskField(BaseModel):
    name: str
    label: str
    kind: Literal["text", "long_text", "number", "yes_no"]
    help: str = ""
    required: bool = True
    min: int | None = None
    max: int | None = None


class TaskType(BaseModel):
    job_type: str
    title: str
    description: str
    role: Role | None = None  # who usually does this; a suggestion, not a rule
    # What only that role does; reads on from "A web checker would also ...".
    expert_adds: str = ""
    group: Literal["everyday", "test"] = "everyday"
    fields: list[TaskField]


CATALOG: list[TaskType] = [
    TaskType(
        job_type="text.analyse", title="Analyse text", role="writer",
        description="Counts words and sentences and estimates reading time.",
        expert_adds="pick out the key sentence, the most used words and any questions, and judge how easy it is to "
                    "read",
        fields=[TaskField(name="text", label="Text", kind="long_text", help="Paste an article, email or essay.")],
    ),
    TaskType(
        job_type="data.clean", title="Clean up a list", role="data",
        description="Removes blank rows and duplicates from a list or spreadsheet, and gives you the clean version.",
        expert_adds="catch copies with different capitals or spacing, and point out likely typos, bad emails and "
                    "missing columns",
        fields=[
            TaskField(name="rows", label="List", kind="long_text",
                      help="One row per line, with commas between columns. You can paste a CSV file."),
            TaskField(name="has_header", label="The first row is column names", kind="yes_no", required=False),
        ],
    ),
    TaskType(
        job_type="data.compare", title="Compare two lists", role="data",
        description="Shows what is in both lists, and what is missing from each one.",
        expert_adds="match names despite capitals or spacing, and spot the same name spelled differently",
        fields=[
            TaskField(name="first", label="First list", kind="long_text", help="One item per line."),
            TaskField(name="second", label="Second list", kind="long_text", help="One item per line."),
        ],
    ),
    TaskType(
        job_type="web.check", title="Check a website", role="web",
        description="Visits a web address from this computer and tells you whether it's up and how fast it answered.",
        expert_adds="visit three times, read the page title and check the security certificate",
        fields=[TaskField(name="url", label="Web address", kind="text", help="Include https:// at the start.")],
    ),
    TaskType(
        job_type="web.links", title="Find broken links", role="web",
        description="Opens a web page and tries the first links on it, to find ones that no longer work.",
        expert_adds="try up to 30 links instead of 5, and try each failure again before calling it broken",
        fields=[TaskField(name="url", label="Page address", kind="text", help="Include https:// at the start.")],
    ),
    TaskType(
        job_type="team.split", title="Split people into teams", role="general",
        description="Shares a list of names out into teams of about the same size.",
        expert_adds="mix the names up fairly and suggest a leader for each team",
        fields=[
            TaskField(name="names", label="Names", kind="long_text", help="One name per line."),
            TaskField(name="teams", label="How many teams", kind="number", min=2, max=50),
        ],
    ),
    TaskType(
        job_type="document.process", title="Process a document (simulated)", role="general",
        description="Pretends to read a document of the length you choose. Useful for seeing how work is shared out.",
        expert_adds="say what the document is mostly about",
        fields=[
            TaskField(name="document_id", label="Document name", kind="text"),
            TaskField(name="pages", label="Pages", kind="number", min=1, max=500),
        ],
    ),
    TaskType(
        job_type="demo.flaky", title="Fail, then succeed", group="test",
        description="Fails the first few tries and then works, so you can watch automatic retries.",
        fields=[TaskField(name="fail_times", label="Times to fail first", kind="number", min=0, max=10)],
    ),
    TaskType(
        job_type="demo.fail", title="Always fail", group="test",
        description="Never works. Once its tries run out, it lands in Needs attention.",
        fields=[TaskField(name="message", label="Error message", kind="text")],
    ),
    TaskType(
        job_type="demo.sleep", title="Take a while", group="test",
        description="Waits for the number of seconds you choose, to keep a worker busy.",
        fields=[TaskField(name="seconds", label="Seconds", kind="number", min=0, max=3600)],
    ),
    TaskType(
        job_type="demo.crash", title="Crash", group="test",
        description="Kills the process doing the work. The worker survives and tries again.",
        fields=[],
    ),
    TaskType(
        job_type="demo.echo", title="Repeat back", group="test",
        description="Returns the message you give it.",
        fields=[TaskField(name="message", label="Message", kind="text")],
    ),
]

_BY_TYPE = {task.job_type: task for task in CATALOG}


def is_expert(job_type: str, roles: Sequence[str] | None) -> bool:
    """Is this task in the worker's own line of work? No roles set = trained in all of them."""
    task = _BY_TYPE.get(job_type)
    return roles is None or task is None or task.role is None or task.role in roles


def basic_note(job_type: str) -> str | None:
    """What to tell people when somebody else did this role's work."""
    task = _BY_TYPE.get(job_type)
    if task is None or task.role is None:
        return None
    who = "general worker" if task.role == "general" else ROLE_LABELS[task.role].lower()
    return f"This is the basic version. A {who} would also {task.expert_adds}."
