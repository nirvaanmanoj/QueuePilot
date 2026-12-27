"""Everyday tasks people can add from the website. All do real work.

They only read their input and return a result, so running one twice (after a
crash) is harmless. Each result has a `summary`: one plain sentence for people.

Anyone can do any task, but `ctx.expert` is only true for a worker whose role it
is, and only they do the thorough version. Nobody is slowed down on purpose:
the basic version simply does less. catalog.py describes what each expert adds.
"""

from __future__ import annotations

import csv
import html
import http.client
import io
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any, NamedTuple
from urllib.parse import quote, urldefrag, urljoin, urlsplit

import certifi

from app.handlers.registry import JobContext, PermanentError, handler

WORDS_PER_MINUTE = 200
WEB_TIMEOUT_SECONDS = 10
LINK_TIMEOUT_SECONDS = 6
BASIC_LINKS = 5
EXPERT_LINKS = 30  # tried 10 at a time, twice at most: ~36 s of waiting, inside the 60 s limit
EXPERT_VISITS = 3
MAX_CHECKED_FOR_TYPOS = 200  # every pair is compared, so the work grows with the square
COMMON_WORDS = frozenset(
    "a an and are as at be but by for from had has have he her his i in is it its of on or our she so "
    "that the their them they this to was we were which will with you your".split()
)


def _text(payload: dict[str, Any], field: str, label: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise PermanentError(f"{label} is empty")
    return value


def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _tidy(value: str) -> str:
    return " ".join(value.split())


def _alike(a: str, b: str) -> bool:
    """Equal, or one slip of the keys apart: a letter added, missed, changed, or two swapped."""
    a, b = a.casefold(), b.casefold()
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False  # in very short words one letter usually makes a different word
    start = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    a, b = a[start:], b[start:]
    while a and b and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    if re.search(r"\d", a + b):
        return False  # item 1 and item 2 are different things
    return max(len(a), len(b)) <= 1 or (len(a) == 2 and a == b[::-1])


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", text.lower())


@handler("text.analyse")
def analyse_text(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    text = _text(payload, "text", "The text")
    words = _words(text)
    if not words:
        raise PermanentError("The text has no words in it")
    sentences = [_tidy(s) for s in re.split(r"(?<=[.!?])\s+", text) if re.search(r"\w", s)]
    minutes = max(1, round(len(words) / WORDS_PER_MINUTE))
    result: dict[str, Any] = {
        "summary": f"{_count(len(words), 'word')} in {_count(len(sentences), 'sentence')}, "
                   f"about {_count(minutes, 'minute')} to read.",
        "words": len(words),
        "sentences": len(sentences),
        "reading_minutes": minutes,
    }
    if not ctx.expert:
        return result

    counts = Counter(w for w in words if w not in COMMON_WORDS and len(w) > 2)
    per_sentence = len(words) / len(sentences)
    ease = "Easy" if per_sentence <= 12 else "Fairly easy" if per_sentence <= 20 else "Hard"
    result["summary"] += f" {ease} to read: about {_count(round(per_sentence), 'word')} per sentence."
    result["top_words"] = [{"word": w, "times": n} for w, n in counts.most_common(5)]
    # The key sentence is the one that uses the text's own common words the most.
    key = max(sentences, key=lambda s: sum(counts[w] - 1 for w in set(_words(s)) if w in counts))
    questions = list(dict.fromkeys(s for s in sentences if s.endswith("?")))
    result["lists"] = [{"title": "Key sentence", "items": [key]}, {"title": "Questions asked", "items": questions}]
    return result


@handler("data.clean")
def clean_data(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    tidy: Callable[[str], str] = _tidy if ctx.expert else str.strip
    rows = [[tidy(cell) for cell in row] for row in csv.reader(io.StringIO(_text(payload, "rows", "The list")))]
    filled = [row for row in rows if any(row)]
    if not filled:
        raise PermanentError("The list has no rows in it")
    header = [filled.pop(0)] if payload.get("has_header") and filled else []
    # The first copy is kept. An expert also sees through capitals ("ANA" is "Ana").
    same: Callable[[str], str] = str.casefold if ctx.expert else str
    unique = list({tuple(same(cell) for cell in row): row for row in reversed(filled)}.values())[::-1]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(header + unique)
    blank, duplicate = len(rows) - len(filled) - len(header), len(filled) - len(unique)
    result: dict[str, Any] = {
        "summary": f"Kept {_count(len(unique), 'row')}. Removed {_count(duplicate, 'duplicate')} "
                   f"and {_count(blank, 'blank row')}.",
        "rows_kept": len(unique),
        "duplicates_removed": duplicate,
        "blank_rows_removed": blank,
        "cleaned": out.getvalue(),
    }
    if ctx.expert:
        doubts = _doubtful_rows(unique, header)
        result["lists"] = [{"title": "Worth a look", "items": doubts}]
        if doubts:
            result["summary"] += f" {_count(len(doubts), 'thing')} to check by hand."
    return result


def _doubtful_rows(rows: list[list[str]], header: list[list[str]]) -> list[str]:
    """Things a person should decide on, so they are pointed out and not changed."""
    if not rows:
        return []
    doubts = []
    width = len(header[0]) if header else Counter(len(row) for row in rows).most_common(1)[0][0]
    for row in rows:
        line = ", ".join(row)
        if len(row) != width:
            doubts.append(f"{line}: has {_count(len(row), 'column')}, not {width}")
        elif "" in row:
            doubts.append(f"{line}: something is missing")
        doubts += [f"{cell}: not a proper email address" for cell in row
                   if "@" in cell and not re.fullmatch(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+", cell)]
    # Cell by cell: long shared text (an email domain) must not hide two different names.
    some = rows[:MAX_CHECKED_FOR_TYPOS]
    doubts += [f"{', '.join(a)} / {', '.join(b)}: maybe the same" for i, a in enumerate(some) for b in some[i + 1:]
               if len(a) == len(b) and all(_alike(x, y) for x, y in zip(a, b, strict=True))]
    return list(dict.fromkeys(doubts))


def _tls_context() -> ssl.SSLContext:
    # Windows only fetches some root certificates on demand, and Python can't trigger
    # that, so healthy sites can look untrusted. Add the standard public list too.
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


def _why_unreachable(exc: Exception) -> str:
    cause = getattr(exc, "reason", exc)
    if isinstance(cause, socket.gaierror):
        return "no site was found at that address"
    if isinstance(cause, ssl.SSLCertVerificationError):
        return "its security certificate isn't trusted"
    if isinstance(cause, TimeoutError):
        return "it took too long to answer"
    if isinstance(cause, ConnectionRefusedError):
        return "it refused the connection"
    return str(cause)


class Visit(NamedTuple):
    code: int | None  # None = never answered, and `why` says why
    why: str
    body: bytes
    url: str  # where the visit ended up, after any redirects
    ms: int

    @property
    def up(self) -> bool:
        return self.code is not None and self.code < 400


def _visit(url: str, timeout: float, read_bytes: int = 0) -> Visit:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; QueuePilot link check)"})
    started = time.perf_counter()

    def ms() -> int:
        return round((time.perf_counter() - started) * 1000)

    try:
        with urllib.request.urlopen(request, timeout=timeout, context=_tls_context()) as response:
            answered = ms()
            body = response.read(read_bytes) if read_bytes else b""
            return Visit(response.status, "", body, response.url, answered)
    except urllib.error.HTTPError as exc:  # it answered, but with an error page
        return Visit(exc.code, "", b"", url, ms())
    except (OSError, http.client.HTTPException) as exc:  # DNS failure, refused, timed out, bad certificate
        return Visit(None, _why_unreachable(exc), b"", url, ms())


def _web_address(payload: dict[str, Any]) -> tuple[str, str]:
    """The checked address and its host name."""
    url = _text(payload, "url", "The address").strip()
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
        str(parts.hostname).encode("idna")
    except ValueError:
        valid = False
    if not valid or not url.isascii() or re.search(r"\s", url):
        raise PermanentError("The address must be a full web address, like https://example.com")
    return url, str(parts.hostname)


@handler("web.check")
def check_website(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    url, host = _web_address(payload)
    # One visit can catch a site at a bad moment, so the expert makes three.
    visits = [_visit(url, WEB_TIMEOUT_SECONDS, read_bytes=200_000 if ctx.expert else 0)]
    while ctx.expert and len(visits) < EXPERT_VISITS:
        time.sleep(0.5)
        visits.append(_visit(url, WEB_TIMEOUT_SECONDS))
    good = [v for v in visits if v.up]
    last = good[0] if good else visits[-1]
    ms = sorted(v.ms for v in good or visits)[len(good or visits) // 2]

    if good:
        summary = f"{host} is up. It answered in {ms:,} ms."
    elif last.code is not None:
        summary = f"{host} answered with an error (code {last.code})."
    else:
        summary = f"{host} could not be reached: {last.why}."
    result = {"summary": summary, "url": url, "up": bool(good), "status_code": last.code, "response_ms": ms}
    if ctx.expert:
        found = _site_report(url, visits, last) if good else [f"Tried {len(visits)} times, with the same result"]
        result["lists"] = [{"title": "What the web checker found", "items": found}]
    return result


def _site_report(url: str, visits: list[Visit], good: Visit) -> list[str]:
    times = [v.ms for v in visits if v.up]
    found = []
    page = next((v.body for v in visits if v.body), b"").decode("utf-8", errors="replace")
    if title := re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.DOTALL):
        found.append(f"Page title: {_tidy(html.unescape(title[1]))[:120]}")
    if len(times) < len(visits):
        found.append(f"Unreliable: only {len(times)} of {len(visits)} visits worked")
    speed = "fast" if max(times) < 1000 else "slow" if min(times) > 2000 else "a normal speed"
    found.append(f"Answered in {min(times):,} to {max(times):,} ms over {_count(len(times), 'visit')}: {speed}")
    if good.url.rstrip("/") != url.rstrip("/"):
        found.append(f"Sends visitors on to {good.url}")
    if not good.url.startswith("https:"):
        found.append("The connection is not secure (no https)")
    elif (days := _certificate_days(good.url)) is not None:
        soon = ": renew it soon" if days < 14 else ""
        found.append(f"Security certificate runs out in {_count(days, 'day')}{soon}")
    return found


def _certificate_days(url: str) -> int | None:
    parts = urlsplit(url)
    try:
        with (socket.create_connection((str(parts.hostname), parts.port or 443), timeout=5) as plain,
              _tls_context().wrap_socket(plain, server_hostname=parts.hostname) as secure):
            expires = (secure.getpeercert() or {}).get("notAfter")
        return int((ssl.cert_time_to_seconds(str(expires)) - time.time()) // 86400)
    except (OSError, ValueError):
        return None  # an extra; the check itself already succeeded


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.found.append(href)


def _link_targets(page: str, html: str) -> list[str]:
    parser = _Links()
    parser.feed(html)
    targets: dict[str, None] = {}  # ordered, without repeats
    for href in parser.found:
        try:
            link = quote(urldefrag(urljoin(page, href.strip())).url, safe="%/:=&?~#+!$,;'@()*[]")
            if urlsplit(link).scheme in ("http", "https") and urlsplit(link).hostname and link != page:
                targets[link] = None
        except ValueError:
            continue  # not a usable address
    return list(targets)


@handler("web.links")
def find_broken_links(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    url, host = _web_address(payload)
    page = _visit(url, WEB_TIMEOUT_SECONDS, read_bytes=1_000_000)
    if not page.up:
        problem = page.why or f"it answered with an error (code {page.code})"
        return {"summary": f"The page on {host} could not be opened: {problem}.", "lists": []}
    links = _link_targets(page.url, page.body.decode("utf-8", errors="replace"))
    if not links:
        return {"summary": f"There are no links on that page of {host}.", "lists": []}

    tried = links[:EXPERT_LINKS if ctx.expert else BASIC_LINKS]
    with ThreadPoolExecutor(max_workers=10 if ctx.expert else 5) as pool:
        def failures(some: list[str]) -> dict[str, Visit]:
            answers = pool.map(lambda link: _visit(link, LINK_TIMEOUT_SECONDS), some)
            # Other codes (403, 429...) usually mean "no robots", not "gone".
            return {link: v for link, v in zip(some, answers, strict=True) if v.code in (None, 404, 410)}

        bad = failures(tried)
        if ctx.expert and bad:  # a passing hiccup shouldn't be reported as a broken link
            bad = failures(list(bad))
    broken = [f"{link} ({v.why or f'code {v.code}'})" for link, v in bad.items()]
    verdict = "All of them work" if not broken else f"{_count(len(broken), 'link')} didn't work"
    return {
        "summary": f"Tried {len(tried)} of {_count(len(links), 'link')} on {host}. {verdict}.",
        "lists": [{"title": "Not working", "items": broken}, {"title": "Tried", "items": tried}],
    }


def _lines(payload: dict[str, Any], field: str, label: str, key: Callable[[str], str] = str.casefold) -> list[str]:
    """Non-blank lines in order; of lines with the same `key`, only the first."""
    seen: dict[str, str] = {}
    for line in _text(payload, field, label).splitlines():
        if line.strip():
            seen.setdefault(key(line.strip()), line.strip())
    return list(seen.values())


@handler("data.compare")
def compare_lists(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    # An expert sees that "ANA  REED" and "Ana Reed" are the same; otherwise only exact copies match.
    key: Callable[[str], str] = (lambda x: _tidy(x).casefold()) if ctx.expert else str
    first = {key(x): x for x in _lines(payload, "first", "The first list", key)}
    second = {key(x): x for x in _lines(payload, "second", "The second list", key)}
    both = [x for k, x in first.items() if k in second]
    only_first = [x for k, x in first.items() if k not in second]
    only_second = [x for k, x in second.items() if k not in first]

    pairs = []
    if ctx.expert:
        for a in only_first[:MAX_CHECKED_FOR_TYPOS]:
            if b := next((b for b in only_second[:MAX_CHECKED_FOR_TYPOS] if _alike(a, b)), None):
                pairs.append(f"{a} / {b}")
                only_first.remove(a)
                only_second.remove(b)
    maybe = f" {len(pairs)} more probably match, with a different spelling." if pairs else ""
    return {
        "summary": f"{len(both)} in both lists, {len(only_first)} only in the first, "
                   f"{len(only_second)} only in the second.{maybe}",
        "lists": [{"title": "Only in the first list", "items": only_first},
                  {"title": "Only in the second list", "items": only_second},
                  {"title": "In both", "items": both},
                  {"title": "Probably the same", "items": pairs}],
    }


@handler("team.split")
def split_into_teams(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    names, teams = _lines(payload, "names", "The list of names"), payload.get("teams")
    if not isinstance(teams, int) or isinstance(teams, bool) or teams < 2:
        raise PermanentError("Choose at least 2 teams")
    if teams > len(names):
        raise PermanentError(f"{_count(len(names), 'person').replace('persons', 'people')} can't fill {teams} teams")
    if ctx.expert:
        # Seeded with the task's own id: if a crash makes it run twice, the teams stay the same.
        random.Random(ctx.job_id).shuffle(names)
    lists = [{"title": f"Team {i + 1}", "items": names[i::teams]} for i in range(teams)]
    if ctx.expert:
        lists.append({"title": "Suggested leaders", "items": [f"Team {i + 1}: {names[i]}" for i in range(teams)]})
    how = "mixed at random" if ctx.expert else "in the order they were listed"
    return {"summary": f"{len(names)} people in {teams} teams, {how}.", "lists": lists}
