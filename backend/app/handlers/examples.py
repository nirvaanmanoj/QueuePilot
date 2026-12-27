"""Example inputs for the "Add a task" page, a different one on every click.

`make_example(job_type, n)` is deterministic: the website counts n up, so
consecutive examples differ, and nothing has to be remembered on the server.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

FIRST = "Priya Tom Lena Omar Grace Mateo Yuki Nora Sam Aisha Leo Ingrid Ravi Chloe Kofi Hugo".split()
LAST = "Shah Reed Koch Haddad Obi Silva Tanaka Lind Patel Moreau Mensah Novak Walsh Costa".split()
ITEMS = ("Milk Eggs Bread Apples Rice Coffee Tomatoes Butter Pasta Onions Cheese Tea Lemons Oats Yoghurt Carrots "
         "Honey Lentils Spinach Olives").split()
PRODUCTS = ("desk lamp", "office chair", "water bottle", "backpack", "keyboard", "coffee grinder", "tent", "bike light")
CITIES = "Leeds Porto Pune Oslo Austin Nairobi Lyon Osaka".split()

# Real public pages, chosen because they are stable. The last one shows what failure looks like.
SITES = (
    "https://www.wikipedia.org", "https://www.mozilla.org", "https://www.python.org", "https://github.com",
    "https://www.postgresql.org", "https://developer.mozilla.org", "https://www.bbc.co.uk", "https://www.nasa.gov",
    "https://www.gutenberg.org", "https://react.dev", "https://www.w3.org", "https://no-such-site.invalid",
)
PAGES_WITH_LINKS = (
    "https://www.iana.org/help/example-domains", "https://www.mozilla.org/en-US/about/", "https://www.python.org/about/",
    "https://www.postgresql.org/about/", "https://www.w3.org/about/", "https://www.gutenberg.org/about/",
    "https://react.dev/learn", "https://peps.python.org/pep-0020/",
)


def _people(rng: random.Random, count: int) -> list[str]:
    return [f"{f} {rng.choice(LAST)}" for f in rng.sample(FIRST, count)]


def _email(person: str) -> str:
    return person.lower().replace(" ", ".") + "@example.com"


def _typo(value: str) -> str:
    """Swap two neighbouring letters near the start."""
    i = next((i for i in range(1, len(value) - 1) if value[i] != value[i + 1] and value[i:i + 2].isalpha()), 0)
    return value[:i] + value[i + 1] + value[i] + value[i + 2:] if i else value


def _text(rng: random.Random, n: int) -> dict[str, Any]:
    product, person, city = rng.choice(PRODUCTS), rng.choice(_people(rng, 3)), rng.choice(CITIES)
    order, days, percent = rng.randint(10_000, 99_999), rng.randint(2, 9), rng.randint(5, 40)
    letter = (
        f"Hello, I ordered a {product} {days} days ago and it arrived damaged. Could you send a new {product}, "
        f"or refund me? My order number is {order}. Thank you! {person}, {city}")
    update = (
        f"Sales of our {product} in {city} grew by {percent}% this month. Most customers found it through a "
        f"friend. Returns stayed low, and delivery now takes {days} days. Next month we will offer the {product} "
        f"in two new colours, and {person} will lead the launch.")
    minutes = (
        f"{person} opened the meeting in {city}. We agreed to order {percent} more units of the {product}. "
        f"The supplier needs {days} days. Everyone will test the {product} at home. We meet again next week.")
    return {"text": (letter, update, minutes)[n % 3]}


def _clean(rng: random.Random, n: int) -> dict[str, Any]:
    if n % 2:
        items = rng.sample(ITEMS, rng.randint(5, 8))
        rows = [*items, items[0].lower(), "", items[2], _typo(max(items, key=len))]
        header = False
    else:
        people = _people(rng, rng.randint(4, 6))
        rows = [f"{p},{_email(p)}" for p in people]
        # Mistakes a data clerk catches: capitals, a typo and a broken email address.
        rows += [rows[0].upper(), "", rows[1], _typo(rows[2])]
        rows[3] = rows[3].replace("@example.com", "@example")
        header = True
    rng.shuffle(rows)
    return {"rows": "\n".join((["name,email"] if header else []) + rows), "has_header": header}


def _compare(rng: random.Random, n: int) -> dict[str, Any]:
    people = _people(rng, 9)
    first, second = people[:6], people[3:]
    second[0], second[1] = second[0].upper(), _typo(second[1])  # still the same people
    rng.shuffle(second)
    return {"first": "\n".join(first), "second": "\n".join(second)}


def _teams(rng: random.Random, n: int) -> dict[str, Any]:
    return {"names": "\n".join(_people(rng, rng.randint(7, 12))), "teams": rng.randint(2, 4)}


def _document(rng: random.Random, n: int) -> dict[str, Any]:
    kind = rng.choice(("contract", "invoice", "annual-report", "insurance-claim", "lease", "budget"))
    return {"document_id": f"{kind}-{rng.randint(1000, 9999)}", "pages": rng.randint(2, 200)}


_MAKERS: dict[str, Callable[[random.Random, int], dict[str, Any]]] = {
    "text.analyse": _text,
    "data.clean": _clean,
    "data.compare": _compare,
    "web.check": lambda rng, n: {"url": SITES[n % len(SITES)]},
    "web.links": lambda rng, n: {"url": PAGES_WITH_LINKS[n % len(PAGES_WITH_LINKS)]},
    "team.split": _teams,
    "document.process": _document,
    "demo.flaky": lambda rng, n: {"fail_times": n % 4 + 1},
    "demo.fail": lambda rng, n: {"message": (
        "payment service unavailable", "printer is out of paper", "disk is full", "password expired")[n % 4]},
    "demo.sleep": lambda rng, n: {"seconds": (n * 7) % 28 + 2},
    "demo.echo": lambda rng, n: {"message": f"hello from {CITIES[n % len(CITIES)]}"},
}


def make_example(job_type: str, n: int) -> dict[str, Any] | None:
    maker = _MAKERS.get(job_type)
    return maker(random.Random(f"{job_type}:{n}"), n) if maker else None
