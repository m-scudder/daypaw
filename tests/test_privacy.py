"""Titles that must never be kept. All names, keys and pages are made up."""

import unittest
from datetime import date

from daypaw.config import Config, parse_config
from daypaw.privacy import HIDDEN, PRIVATE_PAGE, PRIVATE_TITLE, clean
from daypaw.report import build_day_report, format_digest, format_today
from daypaw.summary import build_plan
from daypaw.store import Store
from tests.fakes import UTC, ts

DAY, BASE = date(2026, 3, 2), ts(2026, 3, 2, 9)
ENV = ("site — esbuild ◂ npm exec deploy --name shop TERM_PROGRAM\\=Apple_Terminal "
       "MY_KEY=tops3cret PATH\\=/usr/bin:/bin — 170×50")


class CleanTests(unittest.TestCase):
    def test_private_windows_by_title(self):
        for app, title in [
            ("Google Chrome", "Gift ideas - Google Chrome (Incognito)"),
            ("Google Chrome", "Gift ideas - Google Chrome (Incognito) – Sam"),
            ("chrome.exe", "Gift ideas - Google Chrome (Incognito)"),
            ("Brave Browser", "Gift ideas - Brave (Private)"),
            ("Microsoft Edge", "Gift ideas - [InPrivate] - Microsoft Edge"),
            ("msedge.exe", "Gift ideas - InPrivate - Microsoft​ Edge"),
            ("Firefox", "Gift ideas — Mozilla Firefox Private Browsing"),
            ("Firefox", "Gift ideas — Private Browsing"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(clean(app, title, "https://shop.example/x"), (PRIVATE_TITLE, ""))

    def test_ordinary_titles_are_untouched(self):
        for app, title in [
            ("Google Chrome", "How incognito mode works - Google Chrome – Sam"),
            ("Google Chrome", "acme/shop (private) - Google Chrome"),
            ("Google Chrome", "Reset your password: Acme help - Google Chrome"),
            ("Code", "a=b.py — shop-api"), ("Code", "TOKEN=1 notes.md — shop-api"),
            ("Notes", "Private Browsing"), ("Terminal", "shop-api — -zsh — 170×50"),
            ("Terminal", "shop-api — Python -m daypaw summarize — 170×50"),
            ("Terminal", "shop — npm run build --mode=prod — 80×24"), ("Slack", "")]:
            with self.subTest(title=title):
                self.assertEqual(clean(app, title, "u"), (title, "u"))

    def test_bank_payment_and_insurance_pages(self):
        for title, url in [
            ("Accounts", "https://netbanking.hdfcbank.com/x"), ("Welcome", "https://www.onlinesbi.sbi.bank.in/a"),
            ("Pay EMI | LIC HFL", ""), ("Home", "https://customer.lichousing.com/x"),
            ("Home", "https://secure.chase.com/web"), ("Renewal", "https://healthrenewal.policybazaar.com/p"),
            ("Pay", "https://pay.shop.example/1"), ("Checkout", "https://checkout.stripe.com/c/pay"),
            ("", "https://www.paypal.com/myaccount"), ("Payment Gateway - Google Chrome – Sam", ""),
            ("secureacme-acs2.acme.bank.in/v1/acs/creq/L/8888/c326 - Google Chrome – Sam", ""),
            ("Verify", "https://secure-acs.example.net/v1/acs/creq")]:
            with self.subTest(title=title, url=url):
                self.assertEqual(clean("Google Chrome", title, url), (PRIVATE_PAGE, ""))

    def test_work_about_payments_is_kept(self):
        for app, title, url in [
            ("Google Chrome", "Idempotent requests", "https://docs.stripe.com/api"),
            ("Google Chrome", "Payments", "https://dashboard.stripe.com/test/payments"),
            ("Google Chrome", "Payments latency | Grafana", "https://grafana.acme.example/d/pay"),
            ("Google Chrome", "Add payment gateway by sam · Pull Request #4", "https://github.com/acme/shop/pull/4"),
            ("Google Chrome", "Checkout", "http://localhost:3000/checkout"),
            ("Google Chrome", "Seed bank research", "https://databank.example.org/x"),
            ("Google Chrome", "Insurance plan - Google Docs", "https://docs.google.com/document/d/1/edit"),
            ("Google Chrome", "Likewise", "https://www.likewise.com/"),
            ("Code", "payment gateway", "")]:
            with self.subTest(url=url):
                self.assertEqual(clean(app, title, url), (title, url))

    def test_terminal_settings_are_dropped(self):
        self.assertEqual(clean("Terminal", ENV)[0], "site — esbuild ◂ npm exec deploy --name shop — 170×50")
        self.assertEqual(clean("iTerm2", "API_KEY=abc ./run")[0], "")
        self.assertNotIn("tops3cret", clean("Code", ENV)[0])

    def test_secrets_in_commands(self):
        for title, secret in [
            ("x — tool --token abc123 go", "abc123"), ("x — tool --api-key='a b' go", "a b"),
            ("x — mysql --password=hunter2", "hunter2"), ("x — curl -u sam:hunter2 example.org", "hunter2"),
            ("x — git clone https://sam:hunter2@example.org/r", "hunter2"),
            ("x — curl -H Authorization: Bearer abcdefgh12345", "abcdefgh12345"),
            ("x — login ghp_" + "a1" * 12, "a1a1"), ("x — run sk-" + "b2" * 12, "b2b2"), ("x — AKIA" + "Q7" * 8, "Q7Q7")]:
            with self.subTest(title=title):
                out = clean("Terminal", title)[0]
                self.assertNotIn(secret, out)
                self.assertIn(HIDDEN, out)


class ReportTests(unittest.TestCase):
    def test_days_recorded_earlier_are_cleaned_too(self):
        s = Store(":memory:")
        s.open_session(BASE, BASE + 600, "Terminal", ENV, "active")
        s.open_session(BASE + 600, BASE + 1200, "Google Chrome", "Gift ideas - Google Chrome (Incognito)", "active",
                       "https://shop.example/gifts")
        r = build_day_report(s, Config(), DAY, UTC)
        everything = format_today(r, UTC, 0) + (format_digest(r, UTC) + build_plan(r).render()) + repr(r)
        for leak in ("tops3cret", "Apple_Terminal", "Gift ideas", "shop.example"):
            self.assertNotIn(leak, everything)
        self.assertEqual(r.active_seconds, 1200)
        hidden = build_day_report(s, parse_config({"excluded_title_keywords": ["incognito"]}), DAY, UTC)
        self.assertEqual(hidden.active_seconds, 600)  # exclusions still see the original title
        self.assertNotIn(PRIVATE_TITLE, (format_digest(r, UTC) + build_plan(r).render()))

    def test_personal_sites_stay_in_the_note_but_not_in_the_prompt(self):
        s = Store(":memory:")
        pages = [("Hotels in Goa - Booking.com", "https://www.booking.com/x"), ("Films", "https://www.netflix.com/b"),
                 ("Manage Time Off / Leave - Workday", "https://wd5.myworkday.com/x"),
                 ("Q2 plan - Google Docs", "https://docs.google.com/document/d/1/edit"),
                 ("Netflix engineering blog", "https://netflixtechblog.com/a")]
        for i, (title, url) in enumerate(pages):
            s.open_session(BASE + i * 600, BASE + i * 600 + 600, "Google Chrome", title, "active", url)
        r = build_day_report(s, Config(), DAY, UTC)
        prompt = (format_digest(r, UTC) + build_plan(r).render())
        for gone in ("Goa", "booking.com", "netflix.com", "Time Off"):
            self.assertNotIn(gone, prompt)
        self.assertIn("Q2 plan", prompt)
        self.assertIn("Netflix engineering blog", prompt)
        self.assertIn("Hotels in Goa", format_today(r, UTC, 0))
        self.assertEqual(r.active_seconds, 3000)


if __name__ == "__main__":
    unittest.main()
