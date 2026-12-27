"""Removes what a window title should never give away.

Runs twice: before a reading is saved, and again when a day is reported, so
titles recorded before a rule existed are covered too.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from . import web

PRIVATE_TITLE = "Private window"
PRIVATE_PAGE = "Private page"  # banks, payments and insurance
HIDDEN = "[hidden]"

# How browsers mark a private window in its title. The browser is also asked
# directly (adapters/macos.py), but it doesn't always answer in time.
_PRIVATE = re.compile(
    r"\(incognito\)\s*$|\bBrave \(private\)"               # Chrome, Brave
    r"|\(incognito\) [-–—] [^-–—]+$"                       # Chrome with a profile name
    r"|[-–—\[] ?InPrivate\]?(?: [-–—] .*)?$"                # Edge
    r"|[-–—(] ?(?:Mozilla Firefox )?Private Browsing\)?$"  # Firefox, Safari
    , re.I)

# Bank, payment and insurance sites, by address. Developer sites of payment
# companies (docs.stripe.com, dashboard.stripe.com) are work and stay.
_MONEY_HOST = re.compile(
    r"\.bank(?:\.in)?$"                                        # names only banks can register
    r"|(?:^|[.-])(?:net|online|internet|e|i|m)?-?banking\."
    r"|(?:^|\.)[a-z]*bank\.(?:com|in|net|co\.in|co\.uk|de|eu)$"  # hdfcbank.com, axisbank.com
    r"|(?:^|\.)(?:sbi|onlinesbi|bankofamerica|chase|wellsfargo|citi|capitalone|americanexpress|barclays|hsbc"
    r"|lloydsbank|natwest|santander|monzo|revolut|wise|paypal|venmo|paytm|phonepe|mobikwik|billdesk|ccavenue|payu"
    r"|policybazaar|insurancedekho|coverfox|acko|godigit|licindia|starhealth|hdfcergo|icicilombard|bajajallianz"
    r"|nivabupa|careinsurance|geico|progressive|statefarm|allstate|lemonade|aviva"
    r"|lichousing|lichfl|bajajfinserv|pnbhousing|tatacapital|muthootfinance|manappuram|cibil|zerodha|groww|upstox)"
    r"\.(?:com|in|co|co\.in|co\.uk|org|net)$"
    r"|^pay\.|^(?:checkout|buy)\.stripe\.com$|^(?:api|checkout)\.razorpay\.com$", re.I)
_MONEY_PATH = re.compile(r"/acs/", re.I)  # the bank's card check during a payment (3-D Secure)
_MONEY_TITLE = re.compile(r"^(?:payment gateway|net ?banking|internet banking|online banking)$"
                          r"|\bLIC HFL\b|\bLIC Housing Finance\b", re.I)
_ADDRESS = re.compile(r"^(?:https?://)?((?:[\w-]+\.)+[a-z]{2,})(/\S*)?$", re.I)

_TERMINALS = re.compile(r"terminal|iterm|warp|ghostty|kitty|alacritty|wezterm|hyper|tabby|powershell|pwsh|^cmd", re.I)

# macOS Terminal can show a command's whole environment: "npm TERM=xterm PATH=/usr/bin".
_SETTING = r"(?<![\w-])[A-Za-z_][A-Za-z0-9_]*\\?="
_SETTINGS = re.compile(rf"\s*{_SETTING}.*?(?=\s[—–]\s|$)", re.S)
_ENVIRONMENT = re.compile(r"\s*(?<![\w-])[A-Z_][A-Z0-9_]+\\?=\S*\s+[A-Z_][A-Z0-9_]+\\?=.*?(?=\s[—–]\s|$)", re.S)

_SECRETS = [
    # --token abc, --api-key=abc, password: abc
    (re.compile(r"(--?(?:[\w-]*(?:password|passwd|token|secret|api-?key|access-?key))[= ]\s*)(\"[^\"]*\"|'[^']*'|\S+)", re.I),
     rf"\1{HIDDEN}"),
    (re.compile(r"(\b(?:bearer|basic) )[\w.~+/=-]{8,}", re.I), rf"\1{HIDDEN}"),
    (re.compile(r"(\s-u\s+[^\s:]+:)\S+"), rf"\1{HIDDEN}"),  # curl -u user:password
    (re.compile(r"(://[^/\s:@]*:)[^/\s@]+(?=@)"), rf"\1{HIDDEN}"),  # https://user:password@host
    (re.compile(r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{10,}"
                r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)"), HIDDEN),
]


def is_private(app: str, title: str) -> bool:
    return web.is_browser(app) and bool(_PRIVATE.search((title or "").strip()))


def is_money(app: str, title: str, url: str = "") -> bool:
    if not web.is_browser(app):
        return False
    page = web.page_title(title or "")
    places = [(urlsplit(url).hostname or "", urlsplit(url).path)] if url else []
    if m := _ADDRESS.match(page):  # a page without a title shows its address instead
        places.append((m.group(1), m.group(2) or ""))
    return bool(_MONEY_TITLE.search(page)) or any(
        _MONEY_HOST.search(host) or (_MONEY_PATH.search(path) and "secure" in host) for host, path in places)


def clean(app: str, title: str, url: str = "") -> tuple[str, str]:
    """(title, url) that are safe to keep."""
    if is_private(app, title):
        return PRIVATE_TITLE, ""
    if is_money(app, title, url):
        return PRIVATE_PAGE, ""
    if not title:
        return title, url
    title = (_SETTINGS if _TERMINALS.search(app or "") else _ENVIRONMENT).sub("", title)
    for pattern, safe in _SECRETS:
        title = pattern.sub(safe, title)
    return title.strip(), url
