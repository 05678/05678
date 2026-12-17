#!/usr/bin/env python3
"""Unit tests for the profile statistics (synthetic data, no network)."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import sys
import unittest
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_stats as g  # noqa: E402
import github_api  # noqa: E402
import techdetect  # noqa: E402

TODAY = dt.date(2026, 12, 17)  # a Thursday


def owners() -> list[g.Owner]:
    return [g.Owner("me", "me", "", "", False),
            g.Owner("org-a", "Org A", "Builds things", "data:image/png;base64,AAAA", True),
            g.Owner("org-b", "Org B", "", "", True)]


def repos() -> list[g.Repo]:
    return [g.Repo("org-a", 30, {"Java": (900, "#b07219"), "Shell": (100, "#89e051")},
                   {"Gradle": techdetect.BUILD, "Docker": techdetect.INFRA}),
            g.Repo("org-b", 10, {"TypeScript": (500, "#3178c6")}, {"React": techdetect.FRAMEWORKS}),
            g.Repo("me", 0, {"Python": (999, "#3572A5")}, {"Docker": techdetect.INFRA})]


def data(days: dict[dt.date, int] | None = None, **kw) -> g.Data:
    base = dict(login="someone", created=dt.date(2024, 3, 5), today=TODAY, days=days or {},
                owners=owners(), repos=repos())
    base.update(kw)
    return g.Data(**base)


def run(start: dt.date, length: int, count: int = 1) -> dict[dt.date, int]:
    return {start + dt.timedelta(days=i): count for i in range(length)}


class Streaks(unittest.TestCase):
    def test_longest_streak_and_range(self):
        s = g.compute(data(run(dt.date(2026, 1, 1), 3) | run(dt.date(2026, 2, 1), 5)))
        self.assertEqual(s.longest, (5, dt.date(2026, 2, 1), dt.date(2026, 2, 5)))

    def test_current_streak_counts_today(self):
        self.assertEqual(g.compute(data(run(TODAY - dt.timedelta(days=3), 4))).current, 4)

    def test_current_streak_may_end_yesterday(self):
        days = run(TODAY - dt.timedelta(days=4), 4) | {TODAY: 0}
        self.assertEqual(g.compute(data(days)).current, 4)

    def test_current_streak_broken(self):
        self.assertEqual(g.compute(data(run(TODAY - dt.timedelta(days=5), 3))).current, 0)

    def test_no_contributions(self):
        s = g.compute(data({}, repos=[]))
        self.assertEqual((s.total, s.active_days, s.longest[0], s.current, s.commits), (0, 0, 0, 0, 0))
        self.assertEqual(s.per_year, {2024: 0, 2025: 0, 2026: 0})


class Totals(unittest.TestCase):
    def test_years_months_weekdays_commits(self):
        days = {dt.date(2025, 12, 2): 2, dt.date(2026, 12, 14): 5, dt.date(2026, 12, 15): 1}
        s = g.compute(data(days))
        self.assertEqual((s.total, s.this_year, s.commits), (8, 6, 40))
        self.assertEqual(s.per_year, {2024: 0, 2025: 2, 2026: 6})
        self.assertEqual(s.per_month[-1], (dt.date(2026, 12, 1), 6))
        self.assertEqual(s.per_weekday[1], 5)        # 14 Dec 2026 is a Monday
        self.assertEqual(s.busiest_weekday, "Monday")
        self.assertEqual(s.best, (5, dt.date(2026, 12, 14)))

    def test_languages_weighted_by_my_commits(self):
        shares = dict((n, s) for n, s, _ in g.language_shares(repos()))
        # Java: 30 commits * 0.9; Shell 30 * 0.1; TypeScript 10 * 1; Python 0 commits -> left out.
        self.assertAlmostEqual(shares["Java"], 27 / 40)
        self.assertAlmostEqual(shares["TypeScript"], 10 / 40)
        self.assertNotIn("Python", shares)

    def test_languages_fold_the_rest(self):
        many = [g.Repo("me", 1, {f"L{i}": (i + 1, "#000000") for i in range(12)})]
        shares = g.language_shares(many)
        self.assertEqual(shares[-1][0], "Other")
        self.assertAlmostEqual(sum(s for _, s, _ in shares), 1.0)

    def test_tech_shares_per_category(self):
        shares = g.tech_shares(repos())
        self.assertEqual(shares[techdetect.INFRA], [("Docker", 30 / 40)])   # 0-commit repo adds nothing
        self.assertEqual(shares[techdetect.FRAMEWORKS], [("React", 10 / 40)])
        self.assertEqual(set(shares), set(techdetect.CATEGORIES))


class Rendering(unittest.TestCase):
    def setUp(self):
        self.files = g.render_all(data(run(dt.date(2026, 6, 1), 40, 3)))

    def test_every_chart_in_both_themes_and_well_formed(self):
        expected = {f"{c}-{t}.svg" for c in g.CHARTS for t in g.THEMES}
        self.assertEqual(set(self.files), expected)
        for text in self.files.values():
            ET.fromstring(text)

    def test_deterministic(self):
        self.assertEqual(self.files, g.render_all(data(run(dt.date(2026, 6, 1), 40, 3))))

    def test_organizations_card(self):
        card = self.files["organizations-dark.svg"]
        for text in ("Org A", "Org B", "Personal projects", "@org-a", "Builds things", "Gradle", "Docker"):
            self.assertIn(text, card)
        self.assertIn('href="data:image/png;base64,AAAA"', card)   # avatar embedded
        self.assertLess(card.index("Org A"), card.index("Personal projects"))   # organizations first

    def test_no_language_chip_reads_zero_percent(self):
        repos = [g.Repo("org-a", 5, {"Java": (999, "#b07219"), "Tiny": (1, "#000000")}, {})]
        card = g.render_organizations(data(repos=repos), g.THEMES["dark"])
        self.assertIn("Java 100%", card)
        self.assertNotIn("Tiny", card)

    def test_every_chart_fills_the_readme_width(self):
        for name, text in self.files.items():
            self.assertRegex(text, rf'^<svg [^>]*width="{g.WIDTH}" ', name)

    def test_leaves_out_what_githubs_profile_already_shows(self):
        # The contribution calendar, yearly totals and the organization count are on GitHub's own page.
        self.assertFalse(any(name.startswith("calendar-") for name in self.files))
        overview, activity = self.files["overview-dark.svg"], self.files["activity-dark.svg"]
        self.assertNotIn(f"contributions in {TODAY.year}", overview)
        self.assertNotIn(">organizations<", overview)
        self.assertIn("on GitHub since", overview)
        self.assertNotIn("Per year", activity)
        self.assertIn("Per weekday", activity)
        self.assertIn("Last 12 months", activity)

    def test_text_is_escaped(self):
        evil = [g.Owner("x", "A<b>&", "<script>", "", True)]
        files = g.render_all(data(owners=evil, repos=[g.Repo("x", 1, {"C<s>": (1, "#000000")},
                                                             {"<i>": techdetect.INFRA})]))
        self.assertNotIn("<script>", "".join(files.values()))
        for text in files.values():
            ET.fromstring(text)


class CommitIds(unittest.TestCase):
    def node(self, oids, more):
        return {"owner": {"login": "o"}, "name": "r", "defaultBranchRef": {"target": {"history": {
            "pageInfo": {"hasNextPage": more, "endCursor": "c1"}, "nodes": [{"oid": x} for x in oids]}}}}

    def test_follows_every_page(self):
        page2 = {"repository": self.node(["c", "a"], False)}
        client = mock.Mock()
        client.graphql.return_value = page2
        self.assertEqual(g.my_commit_oids(client, self.node(["a", "b"], True), "u"), {"a", "b", "c"})
        self.assertEqual(client.graphql.call_args[0][1]["a"], "c1")

    def test_single_page_needs_no_call(self):
        client = mock.Mock()
        self.assertEqual(g.my_commit_oids(client, self.node(["a"], False), "u"), {"a"})
        client.graphql.assert_not_called()

    def test_endless_history_is_bounded(self):
        client = mock.Mock()
        client.graphql.return_value = {"repository": self.node(["x"], True)}
        with self.assertRaises(github_api.ApiError):
            g.my_commit_oids(client, self.node(["a"], True), "u")
        self.assertEqual(client.graphql.call_count, g.MAX_HISTORY_PAGES)


class ClipText(unittest.TestCase):
    def test_keeps_short_text_and_ends_on_a_word(self):
        self.assertEqual(g.clip_text("short  text", 20), "short text")
        self.assertEqual(g.clip_text("Plugins, web services and infrastructure", 24), "Plugins, web services…")
        self.assertEqual(g.clip_text("Averyveryverylongword", 8), "Averyve…")


class Readme(unittest.TestCase):
    def test_readme_shows_every_chart_from_the_stats_branch(self):
        readme = (g.ROOT / "README.md").read_text(encoding="utf-8")
        refs = set(re.findall(r'(?:src|srcset)="([^"]+)"', readme))
        expected = {f"{g.STATS_URL}/{c}-{t}.svg" for c in g.CHARTS for t in g.THEMES}
        self.assertEqual(refs, expected)


class Privacy(unittest.TestCase):
    def test_refuses_a_private_name_in_any_case(self):
        with self.assertRaises(g.PrivacyError) as ctx:
            g.check_privacy({"README.md": "Work on Secret-Repo", "a.svg": "<svg/>"}, {"secret-repo"})
        self.assertIn("README.md", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception).lower())   # the term itself is never printed

    def test_refuses_a_name_inside_a_chart(self):
        files = g.render_all(data(owners=[g.Owner("x", "Hidden Thing", "", "", True)], repos=[]))
        with self.assertRaises(g.PrivacyError):
            g.check_privacy(files, {"hidden thing"})

    def test_passes_clean_output_and_ignores_blank_terms(self):
        g.check_privacy(g.render_all(data()), {"some-private-repo", "  ", ""})

    def test_load_terms_from_file_and_env(self):
        path = Path(self.id().replace(".", "_") + ".tmp")
        try:
            path.write_text("# comment\n\nAlpha\n  Beta  \n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PRIVATE_TERMS": "Gamma\n#x\n"}):
                self.assertEqual(g.load_terms(path), {"Alpha", "Beta", "Gamma"})
        finally:
            path.unlink()
        with mock.patch.dict(os.environ, {"PRIVATE_TERMS": ""}):
            self.assertEqual(g.load_terms(Path("/nonexistent/terms.txt")), set())

    def test_partial_tokens_are_refused(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("TOKEN_")}
        env["TOKEN_" + g.ORGS[0].upper()] = "t"
        with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
            g.tokens()


class TechDetect(unittest.TestCase):
    def test_files_and_manifests(self):
        files = {"package.json": '{"dependencies": {"react": "^19", "ioredis": "5"}}',
                 "api/build.gradle.kts": 'compileOnly("io.papermc.paper:paper-api:1.21")'}
        paths = ["Dockerfile", ".github/workflows/ci.yml", "api/build.gradle.kts", "package.json",
                 "node_modules/x/package.json", "deploy/nginx.conf"]
        found = techdetect.detect(paths, files.get)
        for tech in ("Docker", "GitHub Actions", "Gradle", "Node.js", "React", "Redis", "Paper", "Nginx"):
            self.assertIn(tech, found)
        self.assertEqual(found["Paper"], techdetect.FRAMEWORKS)

    def test_manifests_skip_vendored_and_are_bounded(self):
        paths = ["node_modules/a/package.json", "vendor/b/composer.json"] + \
                [f"p{i}/package.json" for i in range(40)]
        found = techdetect.manifests(paths)
        self.assertEqual(len(found), techdetect.MAX_MANIFESTS)
        self.assertFalse(any("node_modules" in p or "vendor" in p for p, _ in found))

    def test_unreadable_manifest_is_skipped(self):
        self.assertEqual(techdetect.detect(["package.json"], lambda _p: None), {"Node.js": techdetect.FRAMEWORKS})

    def test_only_names_leave_the_module(self):
        found = techdetect.detect(["secret-dir/Dockerfile"], lambda _p: None)
        self.assertEqual(found, {"Docker": techdetect.INFRA})


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ApiClient(unittest.TestCase):
    def client(self, responses):
        calls = []

        def opener(req, timeout):
            calls.append((req.full_url, timeout))
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return _Resp(json.dumps(item).encode())
        return github_api.Client("tok", sleep=lambda _s: None, opener=opener), calls

    def http_error(self, code):
        return urllib.error.HTTPError("https://api.github.com/x?secret=1", code, "err", {}, None)

    def test_retries_server_errors_then_succeeds(self):
        c, calls = self.client([self.http_error(503), urllib.error.URLError("down"), {"ok": 1}])
        self.assertEqual(c.get("x"), {"ok": 1})
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(t == github_api.TIMEOUT for _, t in calls))

    def test_client_errors_are_not_retried_and_hide_the_query(self):
        c, calls = self.client([self.http_error(404)])
        with self.assertRaises(github_api.ApiError) as ctx:
            c.get("repos/o/r?ref=private-branch")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("private-branch", str(ctx.exception))

    def test_gives_up_after_the_retries(self):
        c, calls = self.client([self.http_error(502)] * (github_api.RETRIES + 1))
        with self.assertRaises(github_api.ApiError):
            c.get("x")
        self.assertEqual(len(calls), github_api.RETRIES + 1)

    def test_paginate_stops_on_a_short_page(self):
        c, calls = self.client([[1] * 100, [2] * 3])
        self.assertEqual(len(c.paginate("items")), 103)
        self.assertIn("page=2", calls[-1][0])

    def test_graphql_errors_name_only_their_type(self):
        c, _ = self.client([{"errors": [{"type": "NOT_FOUND", "message": "private-repo-name not found"}]}])
        with self.assertRaises(github_api.ApiError) as ctx:
            c.graphql("{ x }")
        self.assertIn("NOT_FOUND", str(ctx.exception))
        self.assertNotIn("private-repo-name", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
