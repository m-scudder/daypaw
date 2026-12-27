"""Notes as web pages: only DayPaw's Markdown, everything else shown as text."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from daypaw.obsidian import FINAL, IN_PROGRESS, md, render_note
from daypaw.page import body, inline, page, write_pages
from daypaw.report import DayReport


def note(day="2026-03-02", summary="**Done**\n- **shop**: Added refunds", status=FINAL, my_notes=""):
    r = DayReport(day=date.fromisoformat(day), active_seconds=3600, by_app=[("Editor", 3600)],
                  by_title=[("Editor", "<script>alert(1)</script> | *x*", 3600)],
                  timeline=[(1772445600, 1772449200, "Editor", "a | b [[2026-03-01]]")], hourly={9: 1800, 10: 1800})
    return render_note(r, status=status, summary=summary, model="DayPaw", my_notes=my_notes)


class PageTests(unittest.TestCase):
    def test_titles_stay_text(self):
        out = page(note(), frozenset({"2026-03-01"}))
        self.assertNotIn("<script", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; | *x*", out)
        self.assertIn("<td>a | b [[2026-03-01]]</td>", out)
        for bad in ("http://", "https://", "src=", "javascript:"):
            self.assertNotIn(bad, out)

    def test_every_escaped_character_comes_back(self):
        title = r"""a\b `c` *d* _e_ [f] #g <h> | ~i =j $k ^l & "m" """.strip()
        import html
        self.assertEqual(html.unescape(inline(md(title))), title)

    def test_nested_lists_are_balanced(self):
        out = body(["- **a**", "  - one", "  - two", "- b", "", "after"])
        self.assertEqual("".join(out.split("\n")),
                         "<ul><li><strong>a</strong><ul><li>one</li><li>two</li></ul></li><li>b</li></ul><p>after</p>")

    def test_sections(self):
        out = page(note(my_notes="call *Asha*"))
        self.assertIn("<h1>Monday 02 March 2026</h1>", out)
        self.assertIn("09:00, 30 active minutes", out)
        self.assertIn("<strong>shop</strong>: Added refunds", out)
        self.assertIn("call <em>Asha</em>", out)
        self.assertNotIn("daypaw_status", out)

    def test_a_day_without_summary_gets_the_plain_one(self):
        self.assertIn("so far", page(note(summary=None, status=IN_PROGRESS), fallback="so far"))
        self.assertNotIn("so far", page(note(), fallback="so far"))

    def test_folder(self):
        with tempfile.TemporaryDirectory() as d:
            notes, out = Path(d) / "Daily", Path(d) / "pages"
            notes.mkdir()
            for day in ("2026-03-02", "2026-03-03"):
                (notes / f"{day}.md").write_text(note(day))
            (notes / "2026-03-04.md").write_text("someone else's")
            out.mkdir()
            (out / "2020-01-01.html").write_text("old")
            self.assertEqual(write_pages(notes, out), ["2026-03-02", "2026-03-03"])
            self.assertEqual(sorted(p.stem for p in out.iterdir()), ["2026-03-02", "2026-03-03"])
            self.assertIn('href="2026-03-02.html">← Mon 2 Mar', (out / "2026-03-03.html").read_text())
            self.assertEqual((out / "2026-03-03.html").stat().st_mode & 0o77, 0)


if __name__ == "__main__":
    unittest.main()
