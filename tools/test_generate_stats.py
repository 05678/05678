#!/usr/bin/env python3
"""Unit tests for generate_stats.py on synthetic data (no network)."""
from __future__ import annotations

import datetime as dt
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_stats as g  # noqa: E402

TODAY = dt.date(2026, 12, 17)  # a Thursday


def data(days: dict[dt.date, int], **kw) -> g.Data:
    base = dict(login="someone", created=dt.date(2024, 3, 5), today=TODAY, days=days, commits=42,
                languages={"Python": (30.0, "#3572A5"), "Shell": (10.0, "#89e051")})
    base.update(kw)
    return g.Data(**base)


def run(start: dt.date, length: int, count: int = 1) -> dict[dt.date, int]:
    return {start + dt.timedelta(days=i): count for i in range(length)}


class Streaks(unittest.TestCase):
    def test_longest_streak_and_range(self):
        days = run(dt.date(2026, 1, 1), 3) | run(dt.date(2026, 2, 1), 5)
        s = g.compute(data(days))
        self.assertEqual(s.longest, (5, dt.date(2026, 2, 1), dt.date(2026, 2, 5)))

    def test_current_streak_counts_today(self):
        s = g.compute(data(run(TODAY - dt.timedelta(days=3), 4)))
        self.assertEqual(s.current, 4)

    def test_current_streak_may_end_yesterday(self):
        days = run(TODAY - dt.timedelta(days=4), 4) | {TODAY: 0}
        self.assertEqual(g.compute(data(days)).current, 4)

    def test_current_streak_broken(self):
        days = run(TODAY - dt.timedelta(days=5), 3)
        self.assertEqual(g.compute(data(days)).current, 0)

    def test_no_contributions(self):
        s = g.compute(data({}))
        self.assertEqual((s.total, s.active_days, s.longest[0], s.current), (0, 0, 0, 0))
        self.assertEqual(s.busiest_weekday, "-")
        self.assertEqual(s.per_year, {2024: 0, 2025: 0, 2026: 0})


class Totals(unittest.TestCase):
    def test_years_months_weekdays(self):
        days = {dt.date(2025, 12, 2): 2, dt.date(2026, 12, 14): 5, dt.date(2026, 12, 15): 1}
        s = g.compute(data(days))
        self.assertEqual(s.total, 8)
        self.assertEqual(s.this_year, 6)
        self.assertEqual(s.per_year, {2024: 0, 2025: 2, 2026: 6})
        self.assertEqual(s.per_month[-1], (dt.date(2026, 12, 1), 6))
        self.assertEqual(s.per_month[0][0], dt.date(2026, 1, 1))
        self.assertEqual(len(s.per_month), 12)
        self.assertEqual(s.per_weekday[1], 5)        # 14 Dec 2026 is a Monday
        self.assertEqual(s.busiest_weekday, "Monday")
        self.assertEqual(s.best, (5, dt.date(2026, 12, 14)))
        self.assertAlmostEqual(s.per_active_day, 8 / 3)

    def test_language_shares_sum_to_one_and_fold_the_rest(self):
        langs = {f"L{i}": (float(i + 1), "#000000") for i in range(12)}
        shares = g.language_shares(data({}, languages=langs))
        self.assertEqual(len(shares), g.TOP_LANGUAGES + 1)
        self.assertEqual(shares[-1][0], "Other")
        self.assertAlmostEqual(sum(s for _, s, _ in shares), 1.0)
        self.assertEqual(shares[0][0], "L11")


class Rendering(unittest.TestCase):
    def setUp(self):
        self.files = g.render_all(data(run(dt.date(2026, 6, 1), 40, 3)))

    def test_every_svg_is_well_formed(self):
        svgs = [p for p in self.files if p.endswith(".svg")]
        self.assertEqual(len(svgs), 8)
        for path in svgs:
            ET.fromstring(self.files[path])

    def test_readme_references_only_generated_assets(self):
        refs = set(re.findall(r'(?:src|srcset)="(assets/[^"]+)"', self.files["README.md"]))
        self.assertEqual(refs, {p for p in self.files if p.startswith("assets/")})

    def test_deterministic(self):
        again = g.render_all(data(run(dt.date(2026, 6, 1), 40, 3)))
        self.assertEqual(self.files, again)

    def test_heatmap_covers_53_weeks(self):
        cells = re.findall(r'<rect x="[\d.]+" y="[\d.]+" width="7.6" height="7.6" rx="1.8"',
                           self.files["assets/heatmap-dark.svg"])
        days = (TODAY - (TODAY - dt.timedelta(days=(TODAY.weekday() + 1) % 7 + 52 * 7))).days + 1
        self.assertEqual(len(cells), days + 5)  # every day, plus the 5 legend squares

    def test_text_is_escaped(self):
        files = g.render_all(data({}, login="a<b>&c", languages={"C<script>": (1.0, "#000000")}))
        self.assertNotIn("<script>", "".join(files.values()))
        for path, text in files.items():
            if path.endswith(".svg"):
                ET.fromstring(text)


class CommittedFiles(unittest.TestCase):
    """The README and charts in the repository, as published."""

    def test_readme_and_assets_match(self):
        readme = g.ROOT / "README.md"
        if not readme.exists():
            self.skipTest("not generated yet")
        refs = set(re.findall(r'(?:src|srcset)="(assets/[^"]+)"', readme.read_text(encoding="utf-8")))
        on_disk = {f"assets/{p.name}" for p in g.ASSETS.glob("*.svg")}
        self.assertEqual(refs, on_disk)
        for rel in on_disk:
            ET.fromstring((g.ROOT / rel).read_text(encoding="utf-8"))


class Privacy(unittest.TestCase):
    def test_refuses_a_private_name_in_any_case(self):
        files = {"README.md": "Work on Secret-Repo shipped", "assets/a.svg": "<svg/>"}
        with self.assertRaises(g.PrivacyError) as ctx:
            g.check_privacy(files, {"secret-repo"})
        self.assertIn("README.md", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception).lower())  # the term itself is never printed

    def test_refuses_a_name_inside_an_svg(self):
        files = g.render_all(data({}, languages={"HiddenOrg": (1.0, "#000000")}))
        with self.assertRaises(g.PrivacyError):
            g.check_privacy(files, {"hiddenorg"})

    def test_passes_clean_output_and_ignores_blank_terms(self):
        g.check_privacy(g.render_all(data({})), {"some-private-repo", "  ", ""})

    def test_load_terms_skips_comments_and_blanks(self):
        path = Path(self.id().replace(".", "_") + ".tmp")
        try:
            path.write_text("# comment\n\nAlpha\n  Beta  \n", encoding="utf-8")
            self.assertEqual(g.load_terms(path), {"Alpha", "Beta"})
        finally:
            path.unlink()
        self.assertEqual(g.load_terms(Path("/nonexistent/terms.txt")), set())


if __name__ == "__main__":
    unittest.main()
