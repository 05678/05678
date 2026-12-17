#!/usr/bin/env python3
"""Generate the profile's statistics charts from the GitHub API.

The charts cover the account and the featured organizations, by name. Private
repositories are counted but never named: only totals, dates, weekdays,
languages and technologies reach the output. Before anything is written, the
output and every other file git would publish are checked against the names
of all private repositories, the logins of other accounts, and extra private
terms (env PRIVATE_TERMS, one per line, and an optional local file). A match
writes nothing.

Tokens: env TOKEN_<OWNER> (upper case, e.g. TOKEN_BLOCKSTORMHU) per owner, as
the daily workflow passes GitHub App installation tokens; without them, the
`gh` CLI's login is used for every owner. Standard library only.

Usage:
  tools/generate_stats.py [--out DIR] [--terms FILE]
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import os
import subprocess
import sys
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import techdetect  # noqa: E402
from github_api import ApiError, Client  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOGIN = "05678"
ORGS = ("blockstormhu", "akenyer", "stormsolutionshu")     # featured, in display order
OWNERS = (LOGIN, *ORGS)
CREDIT_ORDER = (*ORGS, LOGIN)     # a commit found under several owners counts for the first of these
MAX_HISTORY_PAGES = 100           # 100 commits each, per repository
STATS_URL = f"https://raw.githubusercontent.com/{LOGIN}/{LOGIN}/stats"
DEFAULT_TERMS = Path.home() / ".config" / "github-profile" / "private-terms.txt"
WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
TOP_LANGUAGES = 8
CHARTS = ("overview", "organizations", "technologies", "languages", "calendar", "activity")


class PrivacyError(Exception):
    """An output file contains a private term."""


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
@dataclass
class Repo:
    owner: str
    commits: int                                      # mine, on the default branch
    languages: dict[str, tuple[int, str]]             # name -> (bytes, colour)
    techs: dict[str, str] = field(default_factory=dict)   # technology -> category


@dataclass
class Owner:
    login: str
    name: str
    description: str
    avatar: str        # data: URI, or "" if it could not be fetched
    is_org: bool


@dataclass
class Data:
    login: str
    created: dt.date
    today: dt.date
    days: dict[dt.date, int]
    owners: list[Owner]
    repos: list[Repo]
    private_terms: set[str] = field(default_factory=set)


def tokens() -> tuple[dict[str, str], bool]:
    """(owner -> token, whether these are per-owner App installation tokens)."""
    found = {o: os.environ[f"TOKEN_{o.upper()}"] for o in OWNERS if os.environ.get(f"TOKEN_{o.upper()}")}
    if found and set(found) != set(OWNERS):
        raise SystemExit(f"tokens missing for: {', '.join(sorted(set(OWNERS) - set(found)))}")
    if found:
        return found, True
    out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30, check=False)
    if out.returncode != 0 or not out.stdout.strip():
        raise SystemExit("no TOKEN_<OWNER> variables and no gh login")
    return {o: out.stdout.strip() for o in OWNERS}, False


def fetch(today: dt.date, toks: dict[str, str], app_mode: bool) -> Data:
    clients = {o: Client(t) for o, t in toks.items()}
    me = clients[LOGIN]

    user = me.graphql("query($l:String!){ user(login:$l){ id createdAt } }", {"l": LOGIN})["user"]
    uid, created = user["id"], dt.date.fromisoformat(user["createdAt"][:10])
    days: dict[dt.date, int] = {}
    for year in range(created.year, today.year + 1):
        to = f"{year}-12-31T23:59:59Z" if year < today.year else f"{today.isoformat()}T23:59:59Z"
        cal = me.graphql(
            "query($l:String!,$f:DateTime!,$t:DateTime!){ user(login:$l){ contributionsCollection(from:$f,to:$t){"
            " contributionCalendar{ weeks{ contributionDays{ date contributionCount } } } } } }",
            {"l": LOGIN, "f": f"{year}-01-01T00:00:00Z", "t": to})
        for week in cal["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                d = dt.date.fromisoformat(day["date"])
                if created <= d <= today:
                    days[d] = day["contributionCount"]

    # Repositories per owner, and every private name for the privacy check.
    listing: dict[str, list[dict]] = {}
    terms: set[str] = set()
    if app_mode:
        for o in OWNERS:
            listing[o] = clients[o].paginate("installation/repositories", key="repositories")
    else:
        mine = me.paginate("user/repos?affiliation=owner,organization_member,collaborator")
        for r in mine:
            if r["owner"]["login"] not in OWNERS:
                terms.add(r["owner"]["login"])   # other people's accounts: never shown
                if r["private"]:
                    terms.update({r["name"], r["full_name"]})
        for o in OWNERS:
            listing[o] = [r for r in mine if r["owner"]["login"] == o]
    for repos in listing.values():
        for r in repos:
            if r["private"]:
                terms.update({r["name"], r["full_name"]})

    owners = []
    for o in OWNERS:
        info = clients[o].get(f"orgs/{o}" if o in ORGS else f"users/{o}")
        assert isinstance(info, dict)
        owners.append(Owner(login=o, name=info.get("name") or o,
                            description=info.get("description") or info.get("bio") or "",
                            avatar=avatar(me, info["avatar_url"]), is_org=o in ORGS))

    # A commit can sit in several repositories (a fork, a move to an organization, a copy): count each one
    # once, for the first owner in CREDIT_ORDER whose repositories contain it.
    repos: list[Repo] = []
    seen: set[str] = set()
    for o in CREDIT_ORDER:
        c = clients[o]
        ids = [r["node_id"] for r in listing[o]]
        for i in range(0, len(ids), 40):
            nodes = c.graphql(
                "query($ids:[ID!]!,$u:ID!){ nodes(ids:$ids){ ... on Repository {"
                " owner{ login } name defaultBranchRef{ name target{ ... on Commit{"
                " history(author:{id:$u}, first:100){ pageInfo{ hasNextPage endCursor } nodes{ oid } } } } }"
                " languages(first:20, orderBy:{field:SIZE, direction:DESC}){ edges{ size node{ name color } } } } } }",
                {"ids": ids[i:i + 40], "u": uid})["nodes"]
            for node in nodes:
                if not node:
                    continue
                ref = node.get("defaultBranchRef")
                oids = my_commit_oids(c, node, uid) if ref and ref.get("target") else set()
                new_oids = oids - seen
                seen |= new_oids
                langs = {e["node"]["name"]: (e["size"], e["node"]["color"] or "#8b949e")
                         for e in node["languages"]["edges"]}
                repo = Repo(owner=o, commits=len(new_oids), languages=langs)
                if repo.commits and ref:
                    repo.techs = repo_techs(c, node["owner"]["login"], node["name"], ref["name"])
                repos.append(repo)
    return Data(login=LOGIN, created=created, today=today, days=days, owners=owners, repos=repos,
                private_terms=terms)


def my_commit_oids(c: Client, node: dict, uid: str) -> set[str]:
    """Ids of my commits on the repository's default branch (first page from `node`, the rest fetched)."""
    history = node["defaultBranchRef"]["target"]["history"]
    oids = {n["oid"] for n in history["nodes"]}
    for _ in range(MAX_HISTORY_PAGES):
        if not history["pageInfo"]["hasNextPage"]:
            return oids
        history = c.graphql(
            "query($o:String!,$n:String!,$u:ID!,$a:String!){ repository(owner:$o, name:$n){ defaultBranchRef{"
            " target{ ... on Commit{ history(author:{id:$u}, first:100, after:$a){"
            " pageInfo{ hasNextPage endCursor } nodes{ oid } } } } } } }",
            {"o": node["owner"]["login"], "n": node["name"], "u": uid,
             "a": history["pageInfo"]["endCursor"]})["repository"]["defaultBranchRef"]["target"]["history"]
        oids |= {n["oid"] for n in history["nodes"]}
    raise ApiError(f"more than {MAX_HISTORY_PAGES * 100} commits in one repository")


def repo_techs(c: Client, owner: str, name: str, branch: str) -> dict[str, str]:
    base = f"repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}"
    ref = urllib.parse.quote(branch, safe="")
    try:
        tree = c.get(f"{base}/git/trees/{ref}?recursive=1")
    except ApiError:
        return {}
    paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"]  # type: ignore[union-attr]

    def read(path: str) -> str | None:
        try:
            raw = c.get_raw(f"{base}/contents/{urllib.parse.quote(path)}?ref={ref}")
        except ApiError:
            return None
        return raw[:200_000].decode("utf-8", errors="replace")

    return techdetect.detect(paths, read)


def avatar(c: Client, url: str) -> str:
    sep = "&" if "?" in url else "?"
    try:
        png = c.get_url(f"{url}{sep}s=96")
    except Exception:   # an avatar is decoration: the card falls back to an initial
        return ""
    return "data:image/png;base64," + base64.b64encode(png).decode()


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
@dataclass
class Stats:
    total: int
    this_year: int
    active_days: int
    longest: tuple[int, dt.date | None, dt.date | None]
    current: int
    best: tuple[int, dt.date | None]
    per_active_day: float
    busiest_weekday: str
    per_year: dict[int, int]
    per_month: list[tuple[dt.date, int]]
    per_weekday: list[int]
    commits: int


def compute(data: Data) -> Stats:
    days = dict(sorted(data.days.items()))
    total = sum(days.values())
    active = [d for d, n in days.items() if n > 0]
    longest, run, start, best_range, prev = 0, 0, None, (None, None), None
    for d in active:
        run = run + 1 if prev is not None and (d - prev).days == 1 else 1
        if run == 1:
            start = d
        if run > longest:
            longest, best_range = run, (start, d)
        prev = d
    current, d = 0, data.today
    if days.get(d, 0) == 0:     # today is not over: the streak may end yesterday
        d -= dt.timedelta(days=1)
    while days.get(d, 0) > 0:
        current += 1
        d -= dt.timedelta(days=1)
    best_day = max(days.items(), key=lambda kv: (kv[1], kv[0]), default=(None, 0))
    per_year = Counter({year: 0 for year in range(data.created.year, data.today.year + 1)})
    per_weekday = [0] * 7
    for d, n in days.items():
        per_year[d.year] += n
        per_weekday[(d.weekday() + 1) % 7] += n
    months, y, m = [], data.today.year, data.today.month
    for _ in range(12):
        months.append(dt.date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    per_month = [(first, sum(n for d, n in days.items() if (d.year, d.month) == (first.year, first.month)))
                 for first in months]
    return Stats(total=total, this_year=per_year.get(data.today.year, 0), active_days=len(active),
                 longest=(longest, *best_range), current=current, best=(best_day[1], best_day[0]),
                 per_active_day=total / len(active) if active else 0.0,
                 busiest_weekday=WEEKDAYS[per_weekday.index(max(per_weekday))] if total else "-",
                 per_year=dict(sorted(per_year.items())), per_month=per_month, per_weekday=per_weekday,
                 commits=sum(r.commits for r in data.repos))


def language_shares(repos: list[Repo], top_n: int = TOP_LANGUAGES) -> list[tuple[str, float, str]]:
    """Each repository's languages by size, weighted by my commits there."""
    weights: dict[str, float] = defaultdict(float)
    colours: dict[str, str] = {}
    for r in repos:
        size = sum(b for b, _ in r.languages.values())
        if not r.commits or not size:
            continue
        for name, (b, colour) in r.languages.items():
            weights[name] += r.commits * b / size
            colours[name] = colour
    total = sum(weights.values())
    if not total:
        return []
    ranked = sorted(((n, w / total, colours[n]) for n, w in weights.items()), key=lambda x: (-x[1], x[0]))
    top = ranked[:top_n]
    rest = sum(s for _, s, _ in ranked[top_n:])
    if rest > 0:
        top.append(("Other", rest, "#8b949e"))
    return top


def tech_shares(repos: list[Repo]) -> dict[str, list[tuple[str, float]]]:
    """Per category: (technology, share of my commits made in repositories using it), largest first."""
    total = sum(r.commits for r in repos)
    weights: dict[tuple[str, str], int] = defaultdict(int)
    for r in repos:
        for tech, cat in r.techs.items():
            weights[(cat, tech)] += r.commits
    out: dict[str, list[tuple[str, float]]] = {c: [] for c in techdetect.CATEGORIES}
    for (cat, tech), w in weights.items():
        if w and total:
            out[cat].append((tech, w / total))
    for cat in out:
        out[cat].sort(key=lambda x: (-x[1], x[0]))
    return out


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------
THEMES = {
    "dark": dict(card="#161a22", border="#2b2f3a", text="#e8e9ee", text2="#b4b8c4", text3="#9aa0ad",
                 accent="#8b7bff", bar="#6250e4", track="#20232c", chip="#20232c",
                 scale=("#20232c", "#3a3266", "#5241c8", "#7b6cf6", "#a69bff")),
    "light": dict(card="#ffffff", border="#d0d7de", text="#1f2328", text2="#4b535d", text3="#59636e",
                  accent="#5241c8", bar="#6250e4", track="#eef0f3", chip="#f3f1ff",
                  scale=("#ebedf0", "#d6d0ff", "#a69bff", "#7b6cf6", "#5241c8")),
}
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif"
WIDTH = 560   # GitHub shows the profile README about 535 px wide: drawn at this size, text stays legible
PAD = 24


def fmt(n: int) -> str:
    return f"{n:,}"


def fmt_date(d: dt.date | None) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}" if d else "-"


def clip_text(text: str, max_chars: int) -> str:
    text = " ".join(text.split())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars - 1]
    cut = cut.rsplit(" ", 1)[0] if " " in cut else cut      # end on a whole word
    return cut.rstrip(" ,.;:·") + "…"


def svg(height: int, body: list[str], t: dict, title: str, desc: str) -> str:
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img" aria-labelledby="t d">',
        f'<title id="t">{escape(title)}</title><desc id="d">{escape(desc)}</desc>',
        f'<style>text{{font-family:{FONT};fill:{t["text"]}}}.h{{font-size:16px;font-weight:600}}'
        f'.s{{font-size:11.5px;fill:{t["text3"]}}}.v{{font-size:22px;font-weight:700}}'
        f'.o{{font-size:14px;font-weight:600}}.l{{font-size:12px;fill:{t["text2"]}}}'
        f'.n{{font-size:10.5px;fill:{t["text3"]}}}</style>',
        f'<rect x="0.5" y="0.5" width="{WIDTH - 1}" height="{height - 1}" rx="12" '
        f'fill="{t["card"]}" stroke="{t["border"]}"/>',
        *body,
        "</svg>",
        "",
    ])


def header(title: str, *lines: str) -> list[str]:
    out = [f'<text x="{PAD}" y="36" class="h">{escape(title)}</text>']
    out += [f'<text x="{PAD}" y="{55 + 15 * i}" class="s">{escape(line)}</text>' for i, line in enumerate(lines)]
    return out


def render_overview(s: Stats, data: Data, t: dict) -> str:
    longest, l_from, l_to = s.longest
    orgs = sum(1 for o in data.owners if o.is_org)
    tiles = [
        (fmt(s.total), "contributions in total", "", True),
        (fmt(s.this_year), f"contributions in {data.today.year}", "", True),
        (fmt(s.commits), "commits authored", "on default branches", True),
        (fmt(s.active_days), "active days", "", False),
        (str(orgs), "organizations", "below", False),
        (fmt(s.best[0]), "on the best day", fmt_date(s.best[1]) if s.best[0] else "", False),
        (f"{longest} days", "longest streak", f"{fmt_date(l_from)} – {fmt_date(l_to)}" if longest else "", False),
        (f"{s.current} days", "current streak", "", False),
        (s.busiest_weekday, "busiest weekday", "", False),
    ]
    body = header(f"{data.login} · GitHub statistics",
                  "Private repositories counted, never named; organizations below.",
                  f"On GitHub since {MONTHS[data.created.month - 1]} {data.created.year} · "
                  f"updated {fmt_date(data.today)}")
    col_w = (WIDTH - 2 * PAD) / 3
    for i, (value, label, detail, hi) in enumerate(tiles):
        x, y = PAD + (i % 3) * col_w, 120 + (i // 3) * 74
        colour = f' style="fill:{t["accent"]}"' if hi else ""
        body.append(f'<text x="{x:.1f}" y="{y}" class="v"{colour}>{escape(value)}</text>')
        body.append(f'<text x="{x:.1f}" y="{y + 19}" class="l">{escape(label)}</text>')
        if detail:
            body.append(f'<text x="{x:.1f}" y="{y + 34}" class="n">{escape(detail)}</text>')
    return svg(120 + 2 * 74 + 52, body, t, "GitHub statistics",
               f"{s.total} contributions in total, {s.this_year} this year, {s.commits} commits authored.")


def render_organizations(data: Data, t: dict) -> str:
    total = sum(r.commits for r in data.repos) or 1
    body = header("Where I work", "My commits per organization, and in my own repositories")
    y, row_h = 84, 104
    order = [o for o in data.owners if o.is_org] + [o for o in data.owners if not o.is_org]
    for i, o in enumerate(order):
        repos = [r for r in data.repos if r.owner == o.login]
        commits = sum(r.commits for r in repos)
        top = y + i * row_h
        if i:
            body.append(f'<line x1="{PAD}" y1="{top - 14}" x2="{WIDTH - PAD}" y2="{top - 14}" '
                        f'stroke="{t["border"]}"/>')
        cx, cy, r = PAD + 22, top + 22, 22
        if o.avatar:
            body.append(f'<clipPath id="a{i}"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>')
            body.append(f'<image href="{o.avatar}" x="{cx - r}" y="{cy - r}" width="{2 * r}" height="{2 * r}" '
                        f'clip-path="url(#a{i})"/>')
        else:
            body.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{t["chip"]}"/>')
            body.append(f'<text x="{cx}" y="{cy + 6}" class="o" text-anchor="middle">{escape(o.name[:1])}</text>')
        tx = PAD + 56
        title = o.name if o.is_org else "Personal projects"
        body.append(f'<text x="{tx}" y="{top + 14}" class="o">{escape(title)} '
                    f'<tspan class="n">@{escape(o.login)}</tspan></text>')
        if o.description:
            body.append(f'<text x="{tx}" y="{top + 31}" class="n">{escape(clip_text(o.description, 54))}</text>')
        body.append(f'<text x="{WIDTH - PAD}" y="{top + 16}" class="v" text-anchor="end" '
                    f'style="fill:{t["accent"]};font-size:20px">{fmt(commits)}</text>')
        body.append(f'<text x="{WIDTH - PAD}" y="{top + 32}" class="n" text-anchor="end">'
                    f'commits · {100 * commits / total:.0f}% of mine</text>')
        x = float(tx)   # languages as chips
        for name, share, colour in language_shares(repos, top_n=4):
            if name == "Other":
                continue
            label = f"{name} {share * 100:.0f}%"
            w = 22 + 6.1 * len(label)
            if x + w > WIDTH - PAD:
                break
            body.append(f'<rect x="{x:.1f}" y="{top + 42}" width="{w:.1f}" height="20" rx="10" fill="{t["chip"]}"/>')
            body.append(f'<circle cx="{x + 11:.1f}" cy="{top + 52}" r="4" fill="{colour}"/>')
            body.append(f'<text x="{x + 19:.1f}" y="{top + 56}" class="n" style="fill:{t["text2"]}">'
                        f'{escape(label)}</text>')
            x += w + 6
        techs = sorted(((tech, sh) for cat in tech_shares(repos).values() for tech, sh in cat),
                       key=lambda x: (-x[1], x[0]))
        line = clip_text(" · ".join(tech for tech, _ in techs[:7]), 76)
        if line:
            body.append(f'<text x="{tx}" y="{top + 80}" class="n">{escape(line)}</text>')
    return svg(y + len(order) * row_h - 10, body, t, "Where I work",
               "; ".join(f"{o.name}: {sum(r.commits for r in data.repos if r.owner == o.login)} commits"
                         for o in order))


def render_technologies(data: Data, t: dict) -> str:
    shares = tech_shares(data.repos)
    body = header("Technologies", "Share of my commits made in repositories that use each one")
    col_w = (WIDTH - 2 * PAD - 24) / 2
    rows, height = 5, 80
    for i, cat in enumerate(techdetect.CATEGORIES):
        x = PAD + (i % 2) * (col_w + 24)
        y = 88 + (i // 2) * (34 + rows * 24)
        body.append(f'<text x="{x:.1f}" y="{y}" class="l" style="font-weight:600">{escape(cat)}</text>')
        for j, (tech, share) in enumerate(shares[cat][:rows] or [("none detected", 0.0)]):
            ry = y + 22 + j * 24
            body.append(f'<text x="{x:.1f}" y="{ry}" class="n" style="fill:{t["text2"]}">{escape(tech)}</text>')
            body.append(f'<text x="{x + col_w:.1f}" y="{ry}" class="n" text-anchor="end">{share * 100:.0f}%</text>')
            body.append(f'<rect x="{x:.1f}" y="{ry + 5}" width="{col_w:.1f}" height="4" rx="2" fill="{t["track"]}"/>')
            if share:
                body.append(f'<rect x="{x:.1f}" y="{ry + 5}" width="{col_w * min(share, 1.0):.1f}" height="4" '
                            f'rx="2" fill="{t["bar"]}"/>')
        height = max(height, int(y + 22 + rows * 24 + 4))
    return svg(height, body, t, "Technologies",
               "; ".join(f"{c}: " + ", ".join(n for n, _ in shares[c][:rows]) for c in techdetect.CATEGORIES))


def level(n: int, top: int) -> int:
    if n <= 0 or top <= 0:
        return 0
    return min(4, 1 + (4 * (n - 1)) // top)


def render_calendar(data: Data, t: dict) -> str:
    end = data.today
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7 + 52 * 7)
    top = max((data.days.get(start + dt.timedelta(days=i), 0) for i in range((end - start).days + 1)), default=0)
    x0, y0, size = 44, 92, 7.6
    step = (WIDTH - PAD - x0) / 53
    cells, labels, months_seen, total = [], [], set(), 0
    d = start
    while d <= end:
        week, row = (d - start).days // 7, (d.weekday() + 1) % 7
        n = data.days.get(d, 0)
        total += n
        cells.append(f'<rect x="{x0 + week * step:.1f}" y="{y0 + row * step:.1f}" width="{size}" height="{size}" '
                     f'rx="1.8" fill="{t["scale"][level(n, top)]}"/>')
        if d.day <= 7 and row == 0 and (d.year, d.month) not in months_seen and week < 51:
            months_seen.add((d.year, d.month))
            labels.append(f'<text x="{x0 + week * step:.1f}" y="{y0 - 8}" class="n">{MONTHS[d.month - 1]}</text>')
        d += dt.timedelta(days=1)
    for row, name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        labels.append(f'<text x="{PAD}" y="{y0 + row * step + 7:.1f}" class="n">{name}</text>')
    ly = y0 + 7 * step + 12
    lx = WIDTH - PAD - 5 * (size + 4) - 58
    labels.append(f'<text x="{lx:.1f}" y="{ly + 7.5:.1f}" class="n">Less</text>')
    for i, colour in enumerate(t["scale"]):
        labels.append(f'<rect x="{lx + 26 + i * (size + 4):.1f}" y="{ly:.1f}" width="{size}" height="{size}" '
                      f'rx="1.8" fill="{colour}"/>')
    labels.append(f'<text x="{lx + 26 + 5 * (size + 4) + 4:.1f}" y="{ly + 7.5:.1f}" class="n">More</text>')
    head = header(f"{fmt(total)} contributions in the last year", f"{fmt_date(start)} – {fmt_date(end)}")
    return svg(int(ly + size + 22), head + cells + labels, t, "Contribution calendar",
               f"{total} contributions between {start} and {end}.")


def bars(x: float, y: float, w: float, h: float, items: list[tuple[str, int]], t: dict,
         highlight: int | None = None, gap: float = 6) -> list[str]:
    out: list[str] = []
    if not items:
        return out
    top = max((n for _, n in items), default=0) or 1
    bw = (w - gap * (len(items) - 1)) / len(items)
    for i, (label, n) in enumerate(items):
        bh = max(2.0, h * n / top) if n else 2.0
        bx = x + i * (bw + gap)
        fill = t["accent"] if i == highlight else t["bar"]
        out.append(f'<rect x="{bx:.1f}" y="{y + h - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="3" '
                   f'fill="{fill if n else t["track"]}"/>')
        out.append(f'<text x="{bx + bw / 2:.1f}" y="{y + h - bh - 5:.1f}" class="n" text-anchor="middle">'
                   f'{fmt(n)}</text>')
        out.append(f'<text x="{bx + bw / 2:.1f}" y="{y + h + 14:.1f}" class="n" text-anchor="middle">'
                   f'{escape(label)}</text>')
    return out


def render_activity(s: Stats, t: dict) -> str:
    body = header("Activity", "Contributions per year, per weekday and per month")
    h, y1 = 76, 108
    years = [(str(year), n) for year, n in s.per_year.items()]
    body.append(f'<text x="{PAD}" y="{y1 - 26}" class="l">Per year</text>')
    body += bars(PAD, y1, 196, h, years, t, highlight=len(years) - 1, gap=10)
    wd = [(name[:3], n) for name, n in zip(WEEKDAYS, s.per_weekday)]
    busiest = s.per_weekday.index(max(s.per_weekday)) if any(s.per_weekday) else None
    wx = PAD + 196 + 40
    body.append(f'<text x="{wx}" y="{y1 - 26}" class="l">Per weekday</text>')
    body += bars(wx, y1, WIDTH - PAD - wx, h, wd, t, highlight=busiest)
    y2 = y1 + h + 70
    months = [(MONTHS[d.month - 1], n) for d, n in s.per_month]
    body.append(f'<text x="{PAD}" y="{y2 - 26}" class="l">Last 12 months</text>')
    body += bars(PAD, y2, WIDTH - 2 * PAD, h, months, t, highlight=len(months) - 1)
    return svg(int(y2 + h + 34), body, t, "Activity", "Contributions per year, per weekday and per month.")


def render_languages(data: Data, t: dict) -> str:
    shares = language_shares(data.repos)
    body = header("Languages", "Share of code in every repository I commit to, weighted by my commits there")
    x, w, by = float(PAD), WIDTH - 2 * PAD, 74
    body.append(f'<clipPath id="bar"><rect x="{PAD}" y="{by}" width="{w}" height="10" rx="5"/></clipPath>')
    body.append(f'<g clip-path="url(#bar)"><rect x="{PAD}" y="{by}" width="{w}" height="10" fill="{t["track"]}"/>')
    for _, share, colour in shares:
        body.append(f'<rect x="{x:.2f}" y="{by}" width="{w * share:.2f}" height="10" fill="{colour}"/>')
        x += w * share
    body.append("</g>")
    col_w = w / 3
    for i, (name, share, colour) in enumerate(shares):
        cx, cy = PAD + (i % 3) * col_w, by + 40 + (i // 3) * 24
        body.append(f'<circle cx="{cx + 5:.1f}" cy="{cy - 4}" r="4.5" fill="{colour}"/>')
        body.append(f'<text x="{cx + 16:.1f}" y="{cy}" class="l">{escape(name)} '
                    f'<tspan style="fill:{t["text3"]}">{share * 100:.1f}%</tspan></text>')
    rows = (len(shares) + 2) // 3
    return svg(by + 40 + rows * 24, body, t, "Languages",
               ", ".join(f"{n} {s * 100:.1f}%" for n, s, _ in shares) or "No language data.")


def render_all(data: Data) -> dict[str, str]:
    s = compute(data)
    files = {}
    for theme, t in THEMES.items():
        files[f"overview-{theme}.svg"] = render_overview(s, data, t)
        files[f"organizations-{theme}.svg"] = render_organizations(data, t)
        files[f"technologies-{theme}.svg"] = render_technologies(data, t)
        files[f"languages-{theme}.svg"] = render_languages(data, t)
        files[f"calendar-{theme}.svg"] = render_calendar(data, t)
        files[f"activity-{theme}.svg"] = render_activity(s, t)
    return files


# --------------------------------------------------------------------------
# Privacy guard
# --------------------------------------------------------------------------
def check_privacy(files: dict[str, str], terms: set[str]) -> None:
    """Refuse output that names anything private (case-insensitive)."""
    found = []
    for term in sorted({t.strip() for t in terms if t.strip()}):
        needle = term.lower()
        found += [path for path, text in files.items() if needle in text.lower()]
    if found:
        # Name only the files, never the term: this message ends up in a log.
        raise PrivacyError(f"{len(found)} private term match(es) in: {', '.join(sorted(set(found)))}")


def repo_files() -> dict[str, str]:
    """Every text file git would publish from this checkout: tracked, and untracked but not ignored."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    files = {}
    for rel in filter(None, out.split("\0")):
        try:
            files[rel] = (ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
    return files


def load_terms(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines += os.environ.get("PRIVATE_TERMS", "").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "out", help="where the charts are written")
    parser.add_argument("--terms", type=Path, default=DEFAULT_TERMS, help="extra private terms, one per line")
    args = parser.parse_args()
    toks, app_mode = tokens()
    try:
        data = fetch(dt.date.today(), toks, app_mode)
    except ApiError as exc:
        print(f"GitHub API failed, nothing written: {exc}", file=sys.stderr)
        return 1
    files = render_all(data)
    terms = data.private_terms | load_terms(args.terms)
    try:
        check_privacy(repo_files() | files, terms)
    except PrivacyError as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (args.out / name).write_text(text, encoding="utf-8")
    # This line ends up in a public Actions log: no repository or term counts.
    print(f"wrote {len(files)} charts to {args.out}; privacy check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
