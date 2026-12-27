# DayPaw website

Homepage for [DayPaw](https://daypaw.whomayank.com): the cat takes notes on your visit, inside the tab only, and shows them as a page at the end. An email box collects early access requests, and a section shows how to install DayPaw with Homebrew.

| Path | What it is |
|---|---|
| `public/index.html` | The page: markup, styles and the visit notes |
| `public/three.min.js` | three.js 0.158.0. Only the previous homepage used it |
| `public/cat.js` | The cat that walks along the floor: its skeleton, gaits and moods. `daypaw/cat.swift` is the same cat for the Mac, so change its looks in both |
| `public/cat.webp` | The cat at its desk |
| `public/og.jpg`, `public/icon.svg` | Link preview picture and tab icon |
| `public/_headers` | Response headers. Search engines are blocked for now |
| `src/worker.js` | Saves early access emails |
| `migrations/` | The signups table |
| `wrangler.jsonc` | Cloudflare settings |

There is no build step.

## Work on it

```sh
cd website
npx wrangler d1 migrations apply daypaw-signups --local
npx wrangler dev
```

## Deploy

Push to `main`. Cloudflare deploys this folder: the Worker's root directory is `website`, and its build watch path is `website/*`, so changes to the app don't redeploy the site.

## See who signed up

```sh
npx wrangler d1 execute daypaw-signups --remote --command "SELECT * FROM signups ORDER BY created_at DESC"
```

Or open **Storage & databases > D1 > daypaw-signups** in the Cloudflare dashboard.

## Before the public launch

1. Remove the `X-Robots-Tag` line in `public/_headers` so search engines can list the page.
2. Add a privacy page that says what happens to emails.
