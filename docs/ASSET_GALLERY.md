# Asset gallery — the workspace

The site at `https://95.111.197.198:8443/gallery/` is not a gallery any more. It is one
workspace surface: a folder rail on the left, and on the right the newest Actions run with
the files it produced directly underneath it, then that repository's recent runs.

## Surfaces

| route | what it is |
| --- | --- |
| `/gallery/` | newest run anywhere + its output frames + the runs that made them |
| `/gallery/runs/` | every repository's Actions history, newest first; `?repo=owner/name` filters |
| `/gallery/brief/` | one screen, no interaction: six pipelines, three runs each |
| `/gallery/renders/` | every image, grouped by the folder the deploy step wrote |
| `/gallery/models/` | GLB files, orbitable (`model-viewer`, uncompressed asset) |
| `/gallery/f/<path>/` | one file: the frame, its siblings, and the builds that produced it |

Nothing heavy is fetched until a route is opened. The rail is data, a run row is data, a
thumbnail is 2–5 KB of WebP. No client-side routing, no directory listing: an unknown path
is a 404.

## Data

Two JSON snapshots are baked in at build time. The browser never talks to the GitHub API —
the token has admin scopes and the unauthenticated limit is 60 requests an hour.

```
/data/manifest.json   files: path, kind, bytes, mtime, thumb      (make_manifest.py)
/data/fleet.json      repos + runs + steps + rate limit            (ghmon.py, every 45 s)
```

`ghmon.timer` refreshes `fleet.json` on the VPS continuously; `/gallery/fleet.json` and
`/gallery/manifest.json` are served publicly, but the build reads them over rsync.
`web/nofiforu/src/lib/fleet.ts` is the only place the shapes are described.

The GitHub workflow (`.github/workflows/gallery.yml`) runs on `workflow_dispatch`, after a
successful `Character pipeline`, and hourly (`cron: 17 * * * *`) so the monitor is never
more than an hour stale in the static build.

## Stack

Astro 5 static, Tailwind 3 (`@astrojs/tailwind`, preflight on, base styles off) with the
tokens from `design/DESIGN_PLAN.md` in `tailwind.config.mjs`. Archivo 400/500/600 and IBM
Plex Mono 400/500 are self-hosted woff2, referenced through the deployment base
(`/gallery/fonts/…`) — a root-relative `/fonts/` would 404 under the sub-path.

Type scale: `3xs 10 · 2xs 11 · xs 12.5 · sm 14 · base 16 · title 18–22 · display 25–40`.
Colour tokens are the only colours used; status is carried by one 6 px dot
(`pass #6E9E86`, `fail #C4645A`, `run #D9964A`, `idle #2A3038`).

## Build and deploy

```bash
cd web/nofiforu
XDG_CONFIG_HOME=/home/user/.local/bl/xdg \
PUBLIC_BASE="https://95.111.197.198:8443/gallery" npx astro build
```

`XDG_CONFIG_HOME` is required in this sandbox only (`/home/user/.config` is a file).
Deploying is always the workflow: it rsyncs `dist/` into `/data/gallery/` with `--delete`,
so never rsync into that directory by hand while uncommitted vendor files are sitting there.

## Traps already paid for

- A percentage height inside a centred grid row is indefinite — images need
  `position:absolute; inset:0` inside a fixed-height stage, or they overflow it.
- `.astro` cannot recurse into itself by name; `Tree.astro` builds its markup as a string.
- Font URLs must be built from `PUBLIC_BASE`, not written as `/fonts/…`.
- `?repo=` is read from `Astro.url` at build time; rebuild after changing it.
- A green build is not a working page. Screenshot the live URL before saying it is done.
