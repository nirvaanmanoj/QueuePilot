"""The everyday task handlers and the catalogue behind the Add a task page."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from app.handlers import JobContext, PermanentError, get_handler, registered_job_types
from app.handlers.catalog import CATALOG, is_expert
from app.handlers.examples import make_example
from app.handlers.tasks import _alike
from app.roles import ROLE_LABELS
from app.schemas import JobCreate
from app.services.submission import request_fingerprint
from app.worker.executor import _run_handler

CTX = JobContext(job_id="j", job_type="t", attempt=1, max_attempts=1, lease_token=1, worker_id="Ana", expert=True)
BASIC = replace(CTX, expert=False)


def run(job_type: str, ctx: JobContext = CTX, **payload: Any) -> dict[str, Any]:
    fn = get_handler(job_type)
    assert fn is not None
    result = fn(payload, ctx)
    assert result is not None
    return result


def test_analyse_text() -> None:
    r = run("text.analyse", text="The lamp broke. I want a new lamp! Isn't it fair?")
    assert (r["words"], r["sentences"], r["reading_minutes"]) == (11, 3, 1)
    assert r["top_words"][0] == {"word": "lamp", "times": 2}
    assert r["summary"].startswith("11 words in 3 sentences, about 1 minute to read. Easy")
    assert [x["items"] for x in r["lists"]] == [["The lamp broke."], ["Isn't it fair?"]]


def test_clean_keeps_first_copy_order_and_header() -> None:
    r = run("data.clean", rows="name,city\nBo,Rome\n\n bo , ROME \nAl,Oslo\n,\n", has_header=True)
    assert r["cleaned"] == "name,city\nBo,Rome\nAl,Oslo\n"
    assert (r["rows_kept"], r["duplicates_removed"], r["blank_rows_removed"]) == (2, 1, 2)


def test_clean_handles_commas_inside_quotes() -> None:
    assert run("data.clean", rows='"Reed, Tom",UK\n"Reed, Tom",UK')["cleaned"] == '"Reed, Tom",UK\n'


@pytest.fixture
def site() -> Iterator[str]:
    hits: dict[str, int] = {}

    class Page(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits[self.path] = hits.get(self.path, 0) + 1
            code = {"/": 200, "/ok%20page": 200, "/gone": 404, "/links": 200, "/links2": 200}.get(self.path, 503)
            if self.path.startswith(("/moody", "/flaky-link")):
                code = 200 if hits[self.path] > 1 else 503 if "moody" in self.path else 404
            self.send_response(code)
            self.end_headers()
            if self.path.startswith("/links"):
                self.wfile.write(f'<a href="/flaky-link{self.path}">x</a>'.encode())
            if self.path == "/":
                self.wfile.write(b'<title> Tom &amp;\n Co </title><a href="/ok page">a</a>'
                                 b'<a href="gone#x">b</a><a href="/gone">c</a>'
                                 b'<a href="mailto:a@b.c">d</a><a href="#top">e</a><a href="http://[bad">f</a>')

        def log_message(self, *args: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_website_check_up_error_and_unreachable(site: str) -> None:
    up = run("web.check", url=site + "/")
    assert up["up"] and up["status_code"] == 200 and "is up" in up["summary"]
    broken = run("web.check", url=site + "/broken")
    assert not broken["up"] and broken["status_code"] == 503
    gone = run("web.check", url="http://no-such-site.invalid")
    assert not gone["up"] and gone["status_code"] is None and "no site was found" in gone["summary"]


@pytest.mark.parametrize(("job_type", "payload"), [
    ("text.analyse", {}), ("text.analyse", {"text": "  "}), ("text.analyse", {"text": "123 !!"}),
    ("data.clean", {"rows": "\n\n"}), ("data.clean", {"rows": 5}),
    ("web.check", {"url": "example.com"}), ("web.check", {"url": "file:///C:/secret.txt"}),
    ("web.check", {"url": "https://a b.com"}), ("web.check", {"url": "http://[bad"}), ("web.links", {"url": "x"}),
    ("data.compare", {"first": "a"}), ("team.split", {"names": "A\nB", "teams": 3}),
    ("team.split", {"names": "A\nB"}),
])
def test_bad_input_is_not_retried(job_type: str, payload: dict[str, Any]) -> None:
    with pytest.raises(PermanentError):
        run(job_type, **payload)


def test_catalogue_covers_every_handler_and_examples_fill_the_form() -> None:
    assert {t.job_type for t in CATALOG} == set(registered_job_types())
    for task in CATALOG:
        if not task.fields:
            assert make_example(task.job_type, 0) is None
            continue
        for n in range(30):
            example = make_example(task.job_type, n)
            assert example is not None
            assert {f.name for f in task.fields if f.required} <= set(example) <= {f.name for f in task.fields}
            for f in task.fields:
                if f.kind == "number":
                    assert (f.min or 0) <= example[f.name] <= (f.max or 10**9)


def test_every_role_has_work() -> None:
    everyday = [t.role for t in CATALOG if t.group == "everyday"]
    assert set(everyday) == set(ROLE_LABELS)
    assert all(everyday.count(r) >= 2 for r in ("data", "web", "general"))


@pytest.mark.parametrize("task", [t for t in CATALOG if t.fields], ids=lambda t: t.job_type)
def test_next_example_is_always_different(task: Any) -> None:
    for start in (0, 987_654):
        examples = [make_example(task.job_type, start + i) for i in range(20)]
        assert all(a != b for a, b in zip(examples, examples[1:], strict=False))
        if task.group == "everyday":  # and a new user won't see one again soon
            assert all(examples[i] not in examples[i + 1:i + 8] for i in range(12))


@pytest.mark.parametrize("job_type", ["text.analyse", "data.clean", "data.compare", "team.split"])
def test_examples_really_run(job_type: str) -> None:
    for n in range(12):
        assert run(job_type, **(make_example(job_type, n) or {}))["summary"]


def test_compare_lists() -> None:
    r = run("data.compare", first="Ann\nBob\nbob\n", second="BOB\n\nCy")
    assert [x["items"] for x in r["lists"]] == [["Ann"], ["Cy"], ["Bob"], []]


def test_teams_are_even_complete_and_the_same_after_a_crash() -> None:
    names = "\n".join(f"P{i}" for i in range(10))
    first, again = run("team.split", names=names, teams=3), run("team.split", names=names, teams=3)
    assert first == again
    teams = [t["items"] for t in first["lists"] if t["title"] != "Suggested leaders"]
    assert sorted(len(t) for t in teams) == [3, 3, 4]
    assert sorted(sum(teams, [])) == sorted(names.split())


def test_broken_links_are_found(site: str) -> None:
    r = run("web.links", url=site + "/")
    assert r["summary"].endswith("1 link didn't work.") and "Tried 2 of 2 links" in r["summary"]
    assert r["lists"][0]["items"] == [f"{site}/gone (code 404)"]
    assert "could not be opened" in run("web.links", url=site + "/broken")["summary"]


@pytest.mark.parametrize("job_type", ["text.analyse", "data.clean", "data.compare", "team.split"])
def test_the_right_worker_does_more_on_every_example(job_type: str) -> None:
    """The point of roles: on the same input the specialist finds more than anyone else."""
    def findings(r: dict[str, Any]) -> int:
        return sum(len(x["items"]) for x in r.get("lists", [])) + r.get("duplicates_removed", 0)

    for n in range(40):
        example = make_example(job_type, n) or {}
        expert, basic = run(job_type, **example), run(job_type, BASIC, **example)
        if job_type == "data.compare":
            titles = [{x["title"]: x["items"] for x in r["lists"]} for r in (expert, basic)]
            assert len(titles[0]["In both"]) > len(titles[1]["In both"]), example
            assert titles[0]["Probably the same"] and not titles[1]["Probably the same"], example
        else:
            assert findings(expert) > findings(basic), example


def test_only_the_data_clerk_sees_through_capitals_spacing_and_typos() -> None:
    rows = "Ana  Reed,ana@x.com\nANA REED,ana@x.com\nAna Reed,ana@x.com\nBob Lind,bob@x\nBbo Lind,bob@x\nCy"
    expert, basic = run("data.clean", rows=rows), run("data.clean", BASIC, rows=rows)
    assert (expert["rows_kept"], basic["rows_kept"]) == (4, 6)
    assert expert["lists"][0]["items"] == [
        "bob@x: not a proper email address", "Cy: has 1 column, not 2",
        "Bob Lind, bob@x / Bbo Lind, bob@x: maybe the same"]
    assert "lists" not in basic
    # Numbered items are different things, not typos.
    assert run("data.clean", rows="invoice 1001\ninvoice 1002")["lists"][0]["items"] == []


@pytest.mark.parametrize(("a", "b", "alike"), [
    ("Priya Shah", "Pirya Shah", True), ("Priya Shah", "Priya Sha", True), ("Priya Shah", "Priya Shap", True),
    ("Leo Silva", "Loe Silva", True), ("Chloe Silva", "Loe Silva", False), ("Yuki Novak", "Kofi Novak", False),
    ("invoice 1001", "invoice 1002", False), ("invoice 101", "invoice 1011", False), ("Tea", "Pea", False),
])
def test_what_counts_as_a_typo(a: str, b: str, alike: bool) -> None:
    assert _alike(a, b) == _alike(b, a) == alike


def test_different_people_are_not_called_typos() -> None:
    rows = "Yuki Novak,yuki.novak@example.com\nKofi Novak,kofi.novak@example.com"
    assert run("data.clean", rows=rows)["lists"][0]["items"] == []
    for n in range(0, 400, 2):  # each contact list and pair of lists hides exactly one typo
        found = run("data.clean", **(make_example("data.clean", n) or {}))["lists"][0]["items"]
        assert sum("maybe the same" in x for x in found) == 1, found
        pairs = run("data.compare", **(make_example("data.compare", n) or {}))["lists"][3]["items"]
        assert len(pairs) == 1, pairs


def test_only_the_web_checker_visits_again(site: str) -> None:
    def pages(r: dict[str, Any]) -> list[str]:
        return [i for x in r.get("lists", []) for i in x["items"]]

    # This page fails on the first visit only.
    assert not run("web.check", BASIC, url=site + "/moody")["up"]
    expert = run("web.check", url=site + "/moody2")
    assert expert["up"] and "Unreliable: only 2 of 3 visits worked" in pages(expert)
    normal = pages(run("web.check", url=site + "/"))
    assert "Page title: Tom & Co" in normal and "The connection is not secure (no https)" in normal
    assert pages(run("web.check", BASIC, url=site + "/")) == []
    # /flaky-link is missing once, then fine: only the expert finds out.
    assert "1 link didn't work" in run("web.links", BASIC, url=site + "/links")["summary"]
    assert "All of them work" in run("web.links", url=site + "/links2")["summary"]


def test_who_is_an_expert_and_what_people_are_told() -> None:
    assert is_expert("web.check", ["web"]) and not is_expert("web.check", ["writer", "general"])
    assert is_expert("web.check", None)  # a single worker who covers every role
    assert is_expert("demo.echo", ["web"])  # nobody's speciality
    for task in CATALOG:
        assert bool(task.expert_adds) == (task.role is not None)
    for expert in (True, False):
        ctx = replace(CTX, expert=expert).to_dict()
        result = _run_handler("team.split", {"names": "A\nB", "teams": 2}, ctx, lambda: None)[1]
        assert ("A general worker would also mix the names up" in result.get("note", "")) == (not expert)
    assert "note" not in _run_handler("demo.echo", {"message": "x"}, BASIC.to_dict(), lambda: None)[1]


def test_assignment_rules_and_old_fingerprints() -> None:
    with pytest.raises(ValueError, match="not both"):
        JobCreate(job_type="x", role="writer", assigned_worker="Ana")
    with pytest.raises(ValueError):
        JobCreate.model_validate({"job_type": "x", "role": "boss"})
    plain = request_fingerprint(JobCreate(job_type="x"))
    # Pinned: keys stored before assignment existed must still count as the same request.
    assert plain == "7c98200cfbce1284afc8d4964a13ef9c70f57420dd2cf9c1840c711816531ef8"
    assert request_fingerprint(JobCreate(job_type="x", role="writer")) != plain
    assert request_fingerprint(JobCreate(job_type="x", assigned_worker="Ana")) != plain
