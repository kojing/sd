# brush_streak

Brush strokes of white paint laid over black: bristle streaks, dry-brush breakup, paint buildup at the start of a stroke, and paint pushed out sideways along the edges.

![preview](preview.png)

From left: base color (composited on black), height, alpha. This is the `gen_height.py` preview.

## Workflow

1. `python gen_height.py --seed 2` (automatic layout)
   or `python gen_height.py --path strokes_sample.json` (hand-specified strokes)
   → `height_<name>.png` / `alpha_<name>.png` (16-bit)
2. Run `build_sd.py` in SD's Python Editor (set `NAME` to match) → a graph that outputs normal / basecolor / opacity

Intended for UI assets: no tiling, everything in a single texture. The seed 2 outputs are included.

## Hand-specified strokes

```json
{"strokes": [{"points": [[0.12,0.72],[0.45,0.5],[0.85,0.25]],
              "width": 0.2, "load": 1.1, "dry_in": 0.0, "dry_out": 0.35, "blob": 1.0}]}
```

| Key | Meaning |
|---|---|
| `width` | Brush width |
| `load` | Amount of paint (thickness) |
| `dry_in` / `dry_out` | Length of the dry breakup at the start / end of the stroke (with `dry_in` at 0, the start is round) |
| `blob` | Size of the paint buildup at the start (0 for none) |

## How it works

- Each stroke is split into short sections, and each section uses the nearest point on the centerline to get coordinates along and across the stroke
- Paint is heaviest at the start of a stroke and decreases as it moves along. Where paint runs short, only the high points of the bristle signal survive, so the stroke breaks up into bundled streaks. Edges dry out more easily, and dry areas fan out
- The bristle streaks don't follow the width wobble; they run almost straight
- Where the paint is thick, the streaks are smoothed out in bands (creamy smooth areas)
- Edges occasionally push out to the side like a tongue
- Within a stroke, the higher value wins; over a different stroke, some of the paint underneath is kept and the new stroke sits on top
- Thin areas become semi-transparent and pick up the canvas weave

## Parameters (top of gen_height.py)

| Name | Role |
|---|---|
| `AUTO_*` | Stroke count, angle, spread, length and width for automatic layout |
| `BRISTLE*` | Depth and fineness of bristle streaks |
| `SMOOTH` | How much thick areas smooth out the streaks |
| `EDGE_DRY` / `SPLAY` | How easily edges dry out / how much dry areas fan out |
| `TONGUE` / `WOBBLE` / `CAP_LEN` | Sideways push-out / width wobble / depth of the rounded start |
| `OVERLAP_KEEP` | How much of the paint underneath is kept where strokes overlap |
| `THIN_ALPHA` / `WEAVE` | Thickness below which paint turns semi-transparent / canvas weave |

## Verification status (under verification on the brush-streak branch)

- `gen_height.py`: run and checked (about 10 seconds at 2048px)
- `build_sd.py`: not yet run in SD
- Differences from the reference photo: the photo has more creamy smooth areas and broader smooth ridges; the paint buildup at the start is a bigger lump with wrinkles; strokes spread out more widely on both sides
