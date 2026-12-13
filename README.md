# NofiForU — character pipeline

Headless, CPU-only 3D character build on GitHub Actions.

```
recipe.json → MPFB2 human + Mixamo rig → GLB → review renders → Gate A → deploy
```

- **Blender 4.5.3 LTS** + **MPFB2 2.0.18**, both pinned and checksum-verified
- **Cycles CPU only** — EEVEE cannot run without a GPU
- Review artifacts 14 days; the durable copy lives on the VPS under `/data`

## Secrets (repo-level, not environment-level)

| Secret | Value |
|---|---|
| `VPS_HOST` | `95.111.197.198` |
| `VPS_DEPLOY_KEY` | ed25519 private key, restricted to `rrsync /data` |
| `VPS_KNOWN_HOSTS` | pinned host key |

The deploy key can only rsync inside `/data`. It cannot open a shell.

## Run

Actions → *Character pipeline* → Run workflow → pick a `stage`.

| stage | does |
|---|---|
| `body` | build human + rig, export GLB |
| `review` | render front / side / 3-4 |
| `face` | project a face image onto the head, bake |
| `all` | everything, including the approval gate |

## Edit the character

`pipeline/recipes/character.json` — every number is explicit on purpose, so a change in
output is traceable to a change in the recipe:

```json
"phenotype": { "gender": 1.0, "age": 0.35, "muscle": 0.55, "weight": 0.45 }
```

## Licences

Blender GPL · MPFB code GPL-3.0, **core assets CC0** · output unclaimed by MakeHuman
