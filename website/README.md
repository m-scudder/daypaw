# DayPaw website

One-screen landing page for [DayPaw](https://daypaw.whomayank.com): drag through a day and watch the cat work, stretch, nap and write everything down. An email box collects early access requests.

| Path | What it is |
|---|---|
| `public/index.html` | The page: markup, styles and the 3D desk |
| `public/three.min.js` | three.js 0.158.0 |
| `public/cat.webp` | Still picture for browsers without 3D |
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

In `public/index.html`: `SEG` is the sample day, `SAY` the captions, `SKY` the colours of the sky by hour, and `mood()` decides what the cat does.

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
