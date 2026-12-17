#!/usr/bin/env python3
"""Generate the profile README's statistics from the GitHub API.

Private and organization work is counted, never named: only totals, dates,
weekdays and language shares reach the output. Before anything is written,
every output file, and every other file git would publish, is checked against the names of all private, shared and
organization repositories, their owners and the organizations (fetched live,
never stored), plus the terms in an optional local file outside the repo.
If any of them appears, nothing is written.

Needs the GitHub CLI (`gh`), logged in as the profile's owner. Standard
library only.

Usage:
  tools/generate_stats.py                  fetch, check, write README.md and assets/
  tools/generate_stats.py --terms FILE     extra private terms, one per line
                                           (default ~/.config/github-profile/private-terms.txt)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
DEFAULT_TERMS = Path.home() / ".config" / "github-profile" / "private-terms.txt"
GH_TIMEOUT = 60  # seconds per API call
WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
TOP_LANGUAGES = 8


class PrivacyError(Exception):
    """An output file contains a private term."""


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
@dataclass
class Data:
    login: str
    created: dt.date
    today: dt.date
    days: dict[dt.date, int]                    # contribution calendar, every day since the account began
    commits: int                                # commits authored, on default branches
    languages: dict[str, tuple[float, str]]     # name -> (weight, colour)
    private_terms: set[str] = field(default_factory=set)


def gh(*args: str) -> object:
    out = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=GH_TIMEOUT, check=False)
    if out.returncode != 0:
        raise RuntimeError(f"gh api {args[0]} failed: {out.stderr.strip()}")
    return json.loads(out.stdout)


def graphql(query: str) -> dict:
    result = gh("graphql", "-f", f"query={query}")
    assert isinstance(result, dict)
    if result.get("errors"):
        raise RuntimeError(f"GraphQL errors: {result['errors']}")
    return result["data"]


def fetch(today: dt.date) -> Data:
    viewer = graphql("{ viewer { login id createdAt } }")["viewer"]
    login, uid = viewer["login"], viewer["id"]
    created = dt.date.fromisoformat(viewer["createdAt"][:10])

    days: dict[dt.date, int] = {}
    for year in range(created.year, today.year + 1):
        to = f"{year}-12-31T23:59:59Z" if year < today.year else f"{today.isoformat()}T23:59:59Z"
        cal = graphql(f'{{ viewer {{ contributionsCollection(from: "{year}-01-01T00:00:00Z", to: "{to}") '
                      f'{{ contributionCalendar {{ weeks {{ contributionDays {{ date contributionCount }} }} }} }} }} }}')
        for week in cal["viewer"]["contributionsCollection"]["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                d = dt.date.fromisoformat(day["date"])
                if created <= d <= today:
                    days[d] = day["contributionCount"]

    repos = gh("user/repos?affiliation=owner,collaborator,organization_member&per_page=100", "--paginate")
    assert isinstance(repos, list)
    terms: set[str] = set()
    for r in repos:
        owner = r["owner"]["login"]
        if owner != login:
            terms.add(owner)
        if r["private"] or owner != login:
            terms.update({r["name"], r["full_name"]})
    for org in gh("user/orgs"):  # type: ignore[union-attr]
        terms.add(org["login"])
        name = gh(f"orgs/{org['login']}").get("name")  # type: ignore[union-attr]
        if name:
            terms.add(name)

    commits = 0
    languages: dict[str, tuple[float, str]] = {}
    ids = [r["node_id"] for r in repos]
    for i in range(0, len(ids), 40):
        chunk = json.dumps(ids[i:i + 40])
        nodes = graphql(
            f'{{ nodes(ids: {chunk}) {{ ... on Repository {{ '
            'languages(first: 20, orderBy: {field: SIZE, direction: DESC}) { totalSize edges { size node { name color } } } '
            f'defaultBranchRef {{ target {{ ... on Commit {{ history(author: {{id: "{uid}"}}) {{ totalCount }} }} }} }} '
            '} } }')["nodes"]
        for node in nodes:
            ref = node.get("defaultBranchRef")
            mine = ref["target"]["history"]["totalCount"] if ref and ref.get("target") else 0
            commits += mine
            total = node["languages"]["totalSize"]
            if not mine or not total:
                continue
            # A repository's languages, weighted by how many of its commits are mine.
            for edge in node["languages"]["edges"]:
                name, colour = edge["node"]["name"], edge["node"]["color"] or "#8b949e"
                weight = languages.get(name, (0.0, colour))[0] + mine * edge["size"] / total
                languages[name] = (weight, colour)

    return Data(login=login, created=created, today=today, days=days, commits=commits,
                languages=languages, private_terms=terms)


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
    per_month: list[tuple[dt.date, int]]        # last 12 months, oldest first
    per_weekday: list[int]                      # Sunday first


def compute(data: Data) -> Stats:
    days = dict(sorted(data.days.items()))
    total = sum(days.values())
    active = [d for d, n in days.items() if n > 0]

    longest, run, start, best_range = 0, 0, None, (None, None)
    prev = None
    for d in active:
        run = run + 1 if prev is not None and (d - prev).days == 1 else 1
        if run == 1:
            start = d
        if run > longest:
            longest, best_range = run, (start, d)
        prev = d

    # The current streak may end yesterday: today is not over yet.
    current, d = 0, data.today
    if days.get(d, 0) == 0:
        d -= dt.timedelta(days=1)
    while days.get(d, 0) > 0:
        current += 1
        d -= dt.timedelta(days=1)

    best_day = max(days.items(), key=lambda kv: (kv[1], kv[0]), default=(None, 0))
    # Every year since the account began, quiet ones too.
    per_year = Counter({year: 0 for year in range(data.created.year, data.today.year + 1)})
    per_weekday = [0] * 7
    for d, n in days.items():
        per_year[d.year] += n
        per_weekday[(d.weekday() + 1) % 7] += n

    months = []
    y, m = data.today.year, data.today.month
    for _ in range(12):
        months.append(dt.date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    per_month = [(first, sum(n for d, n in days.items() if (d.year, d.month) == (first.year, first.month)))
                 for first in months]

    return Stats(
        total=total,
        this_year=per_year.get(data.today.year, 0),
        active_days=len(active),
        longest=(longest, *best_range),
        current=current,
        best=(best_day[1], best_day[0]),
        per_active_day=total / len(active) if active else 0.0,
        busiest_weekday=WEEKDAYS[per_weekday.index(max(per_weekday))] if total else "-",
        per_year=dict(sorted(per_year.items())),
        per_month=per_month,
        per_weekday=per_weekday,
    )


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------
THEMES = {
    "dark": dict(bg="#0d1117", card="#161a22", border="#2b2f3a", text="#e8e9ee", text2="#b4b8c4",
                 text3="#9aa0ad", accent="#8b7bff", bar="#6250e4", track="#20232c",
                 scale=("#20232c", "#3a3266", "#5241c8", "#7b6cf6", "#a69bff")),
    "light": dict(bg="#ffffff", card="#ffffff", border="#d0d7de", text="#1f2328", text2="#4b535d",
                  text3="#59636e", accent="#5241c8", bar="#6250e4", track="#eef0f3",
                  scale=("#ebedf0", "#d6d0ff", "#a69bff", "#7b6cf6", "#5241c8")),
}
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif"
WIDTH = 560   # GitHub shows the profile README about 535 px wide: drawn at this size, text stays legible
PAD = 24


def fmt(n: int) -> str:
    return f"{n:,}"


def fmt_date(d: dt.date | None) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}" if d else "-"


def svg(height: int, body: list[str], t: dict, title: str, desc: str) -> str:
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img" aria-labelledby="t d">',
        f'<title id="t">{escape(title)}</title><desc id="d">{escape(desc)}</desc>',
        f'<style>text{{font-family:{FONT};fill:{t["text"]}}}.h{{font-size:16px;font-weight:600}}'
        f'.s{{font-size:11.5px;fill:{t["text3"]}}}.v{{font-size:22px;font-weight:700}}'
        f'.l{{font-size:12px;fill:{t["text2"]}}}.n{{font-size:10.5px;fill:{t["text3"]}}}</style>',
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
    tiles = [   # value, label, detail line, highlighted
        (fmt(s.total), "contributions in total", "", True),
        (fmt(s.this_year), f"contributions in {data.today.year}", "", True),
        (fmt(data.commits), "commits authored", "on default branches", True),
        (fmt(s.active_days), "active days", "", False),
        (f"{s.per_active_day:.1f}", "avg. per active day", "contributions", False),
        (fmt(s.best[0]), "on the best day", fmt_date(s.best[1]) if s.best[0] else "", False),
        (f"{longest} days", "longest streak", f"{fmt_date(l_from)} – {fmt_date(l_to)}" if longest else "", False),
        (f"{s.current} days", "current streak", "", False),
        (s.busiest_weekday, "busiest weekday", "", False),
    ]
    body = header("Contribution overview",
                  "Every repository counted; private and organization work as anonymous totals.",
                  f"On GitHub since {MONTHS[data.created.month - 1]} {data.created.year} · "
                  f"updated {fmt_date(data.today)}")
    col_w = (WIDTH - 2 * PAD) / 3
    for i, (value, label, detail, hi) in enumerate(tiles):
        x = PAD + (i % 3) * col_w
        y = 120 + (i // 3) * 74
        colour = f' style="fill:{t["accent"]}"' if hi else ""
        body.append(f'<text x="{x:.1f}" y="{y}" class="v"{colour}>{escape(value)}</text>')
        body.append(f'<text x="{x:.1f}" y="{y + 19}" class="l">{escape(label)}</text>')
        if detail:
            body.append(f'<text x="{x:.1f}" y="{y + 34}" class="n">{escape(detail)}</text>')
    return svg(120 + 2 * 74 + 52, body, t, "Contribution overview",
               f"{s.total} contributions in total, {s.this_year} this year, {data.commits} commits authored.")


def level(n: int, top: int) -> int:
    if n <= 0 or top <= 0:
        return 0
    return min(4, 1 + (4 * (n - 1)) // top)


def render_heatmap(data: Data, t: dict) -> str:
    # 53 weeks ending with this week, Sunday on top, as on GitHub.
    end = data.today
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7 + 52 * 7)
    top = max((data.days.get(start + dt.timedelta(days=i), 0)
               for i in range((end - start).days + 1)), default=0)
    x0, y0, size = 44, 92, 7.6
    step = (WIDTH - PAD - x0) / 53
    cells, labels, months_seen, total = [], [], set(), 0
    d = start
    while d <= end:
        week = (d - start).days // 7
        row = (d.weekday() + 1) % 7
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
    """Vertical bars with their value above and label below."""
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
    h = 76
    y1 = 108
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


def language_shares(data: Data) -> list[tuple[str, float, str]]:
    total = sum(w for w, _ in data.languages.values())
    if not total:
        return []
    ranked = sorted(((name, w / total, c) for name, (w, c) in data.languages.items()),
                    key=lambda x: (-x[1], x[0]))
    top = ranked[:TOP_LANGUAGES]
    rest = sum(share for _, share, _ in ranked[TOP_LANGUAGES:])
    if rest > 0:
        top.append(("Other", rest, "#8b949e"))
    return top


def render_languages(data: Data, t: dict) -> str:
    shares = language_shares(data)
    body = header("Languages", "Share of code in every repository I commit to, weighted by my commits there")
    x, w, by = float(PAD), WIDTH - 2 * PAD, 74
    body.append(f'<clipPath id="bar"><rect x="{PAD}" y="{by}" width="{w}" height="10" rx="5"/></clipPath>')
    body.append(f'<g clip-path="url(#bar)"><rect x="{PAD}" y="{by}" width="{w}" height="10" fill="{t["track"]}"/>')
    for name, share, colour in shares:
        body.append(f'<rect x="{x:.2f}" y="{by}" width="{w * share:.2f}" height="10" fill="{colour}"/>')
        x += w * share
    body.append("</g>")
    col_w = w / 3
    for i, (name, share, colour) in enumerate(shares):
        cx = PAD + (i % 3) * col_w
        cy = by + 40 + (i // 3) * 24
        body.append(f'<circle cx="{cx + 5:.1f}" cy="{cy - 4}" r="4.5" fill="{colour}"/>')
        body.append(f'<text x="{cx + 16:.1f}" y="{cy}" class="l">{escape(name)} '
                    f'<tspan style="fill:{t["text3"]}">{share * 100:.1f}%</tspan></text>')
    rows = (len(shares) + 2) // 3
    return svg(by + 40 + rows * 24, body, t, "Languages",
               ", ".join(f"{n} {s * 100:.1f}%" for n, s, _ in shares) or "No language data.")


def picture(name: str, alt: str) -> str:
    return (f'<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="assets/{name}-dark.svg">\n'
            f'  <img alt="{escape(alt)}" src="assets/{name}-light.svg" width="100%">\n</picture>')


def render_readme(s: Stats, data: Data) -> str:
    longest = s.longest[0]
    langs = ", ".join(n for n, _, _ in language_shares(data)[:5] if n != "Other")
    return "\n".join([
        f'<h1 align="center">{escape(data.login)}</h1>',
        "",
        '<p align="center">Most of my work lives in private and organization repositories. The statistics below',
        "count it as anonymous totals: no repository, organization or project is named.</p>",
        "",
        '<p align="center">',
        f"  <b>{fmt(s.total)}</b> contributions &nbsp;·&nbsp; <b>{fmt(data.commits)}</b> commits &nbsp;·&nbsp; "
        f"<b>{fmt(s.active_days)}</b> active days &nbsp;·&nbsp; <b>{longest}-day</b> longest streak",
        "</p>",
        "",
        "## Overview",
        "",
        picture("overview", f"{s.total} contributions in total, {s.this_year} in {data.today.year}, "
                            f"{data.commits} commits authored, {s.active_days} active days"),
        "",
        "## Contribution calendar",
        "",
        picture("heatmap", "Contribution calendar of the last 12 months"),
        "",
        "## Activity",
        "",
        picture("activity", "Contributions per year, per month and per weekday"),
        "",
        "## Languages",
        "",
        picture("languages", f"Languages by share: {langs}"),
        "",
        "<details>",
        "<summary>How these numbers are made</summary>",
        "",
        "- **Contributions** are GitHub's own count (commits, pull requests, issues, reviews and new",
        "  repositories), including private and organization work, which GitHub reports without names.",
        "- **Commits authored** counts commits on the default branch of every repository I can access",
        "  that are linked to this account.",
        "- **Streaks** count consecutive days with at least one contribution; the current streak may end",
        "  yesterday, since today is not over.",
        "- **Languages** are each repository's languages by size, weighted by the number of my commits in",
        "  that repository.",
        f"- Generated on {fmt_date(data.today)} by `tools/generate_stats.py` from the GitHub API. Before",
        "  anything is written, every file is checked against the names of all private and organization",
        "  repositories, their owners and the organizations; if one appears, nothing is published.",
        "",
        "</details>",
        "",
    ])


def render_all(data: Data) -> dict[str, str]:
    s = compute(data)
    files = {"README.md": render_readme(s, data)}
    for theme, t in THEMES.items():
        files[f"assets/overview-{theme}.svg"] = render_overview(s, data, t)
        files[f"assets/heatmap-{theme}.svg"] = render_heatmap(data, t)
        files[f"assets/activity-{theme}.svg"] = render_activity(s, t)
        files[f"assets/languages-{theme}.svg"] = render_languages(data, t)
    return files


# --------------------------------------------------------------------------
# Privacy guard
# --------------------------------------------------------------------------
def check_privacy(files: dict[str, str], terms: set[str]) -> None:
    """Refuse output that names anything private (case-insensitive)."""
    found = []
    for term in sorted({t.strip() for t in terms if t.strip()}):
        needle = term.lower()
        for path, text in files.items():
            if needle in text.lower():
                found.append(path)
    if found:
        # Name only the files, never the term: this message may end up in a log.
        raise PrivacyError(f"{len(found)} private term match(es) in: {', '.join(sorted(set(found)))}")


def repo_files() -> dict[str, str]:
    """Every text file git would publish: tracked, and untracked but not ignored."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True, timeout=GH_TIMEOUT, check=True).stdout
    files = {}
    for rel in filter(None, out.split("\0")):
        try:
            files[rel] = (ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
    return files


def load_terms(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--terms", type=Path, default=DEFAULT_TERMS, help="extra private terms, one per line")
    args = parser.parse_args()
    data = fetch(dt.date.today())
    files = render_all(data)
    try:
        # The generated files as they will be, and everything else in the repository as it is.
        check_privacy(repo_files() | files, data.private_terms | load_terms(args.terms))
    except PrivacyError as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 1
    for rel, text in files.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(f"wrote {len(files)} files; privacy check passed against "
          f"{len(data.private_terms)} live and {len(load_terms(args.terms))} local terms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
