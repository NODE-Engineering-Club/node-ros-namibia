# 2026-11-28 — segmented structures (individual kelp plants / cement blocks)

Produced by `scripts/segment_structures.py` from the light outputs in
`mission_results/2026-11-28/`. This is the sixth revision of the kelp
model specifically — see below for what changed and why.

## Confirmed plants are now only ones actually rooted to the seabed

Asked to stop counting the "floating" clusters visible in the 3D viewer as
confirmed plants — the gap-cap fix above has a side effect: the *upper*
half of a split cell is its own tree, rooted at whatever its own lowest
point happens to be, which can be well clear of the seabed. That's a
fragment with nothing detected below it, not a plant.

Fixed with `MAX_ROOT_HEIGHT_M` (1.5 m): a tree's root (its own deepest
point) must sit within this of the local seabed to count as confirmed.
**Height-above-seabed has no clean statistical gap between "rooted" and
"floating" on this date — it decays smoothly — so this is a documented
judgement call, not a measured cutoff** (see the constant's comment in
`segment_structures.py` for the actual numbers checked at several
candidate thresholds). Effect: confirmed count dropped from 6,283 to
**3,331**; median height rose slightly to 1.11 m (floating fragments
tended to be short).

**Finding this also surfaced a real rendering bug, not just a data one:**
re-checking the result in the viewer, some genuinely-rooted tall plants
still looked like they were floating, with a gap down to the ground. Their
own numbers said otherwise (root height within the 1.5 m limit, base depth
within centimetres of the true seabed) — so the problem was the *floor
plane*, not the plant: it was drawn at the 97th percentile of kelp depth,
which clipped the deepest ~3% of points, including the rooted base of
several tall plants, and the opaque floor then occluded the connecting
tube. Fixed by using the true maximum depth (plus a small margin) instead
of a percentile. Verified from directly above (`rooted_topdown_verification.png`)
that every remaining cluster does sit on the seabed — the earlier
"floating" look at low oblique camera angles was this clipping bug plus
ordinary perspective foreshortening, not a logic error.

## Caught by actually comparing the tube mesh against the point cloud

Asked directly to calibrate the rendered tubes against the data they come
from, not just assert they match. They didn't, in a specific, measurable
way: a tube segment is drawn between two depth layers whenever *any* two
layers have points, however far apart — with no cap, 11.6% of confirmed-
plant edges already spanned more than 1 m, and the single longest spanned
**10.6 m**, a straight tube from one end of a plant's height to the other
on one unbroken jump, with zero detections anywhere in between. That is the
model drawing material the sonar never reported.

Fixed with `MAX_BRIDGE_GAP_M` (0.75 m — past the natural peak in the edge-
length distribution, 0.2–0.5 m, and before the long tail): a connection
between layers wider than that is refused, splitting one cell into
separate reported plants rather than bridging a gap the data doesn't
support. The effect was large: **median confirmed plant height dropped
from 2.93 m to 1.04 m.** `cube_gapfix_wide.png` and `tube_gapfix_closeup.png`
in this folder are the actual re-rendered views after the fix — visibly
shorter, more fragmented stems, which is the correct direction: less
impressive, more honest.

## The net / mooring grid: not detected, and here is the evidence

Two different approaches were tried, both rejected on real evidence, not
just parameter tuning:

1. **A net lying on the seabed.** The one "net-shaped" region this found
   was ~0.14 m of relief spread over 34,930 fine-grid cells — statistically
   indistinguishable from ordinary seabed texture at this resolution, and
   at the wrong depth anyway (the seabed, not the sub-surface grid depth a
   reference diagram of this farm's rig shows).
2. **A net suspended mid-water at a fixed depth**, after that diagram
   showed the actual rig: a grid 5-10 m below the surface, held by floats,
   moored to seabed anchors. Checked two ways — binning the water-column
   cloud by depth and looking for a spatial-footprint spike (none exists),
   and looking directly at the echograms (`*_objects.png`, two different
   recordings) — both show dense *vertical* streaks throughout, no
   horizontal line at any depth. Most likely explanation: a mooring rope is
   a far smaller acoustic target than a kelp blade or a cement block.

**The 3D viewer draws a dashed reference line between detected anchors,
explicitly labelled as inferred/modelled — not a sonar detection.**

## Kelp: one connected, possibly-branching line per plant

This went through four real revisions, each fixing a genuine failure the
previous one had, not just a parameter retune:

1. **Horizontal grid, one point-cluster per cell.** Over-counted (14,507)
   and could only ever report upright plants — a cell has no idea which of
   its points are one slanted frond and which are two unrelated echoes at
   different heights.
2. **3D proximity graph, connected components = plants.** Fixed slant
   (no axis is privileged in a 3D radius graph) but the densest canopy
   still percolated into single blobs of thousands of points at a flat
   radius — the same failure DBSCAN had. Recursively re-splitting those
   blobs down to a radius floor worked, but then **under-counted length**:
   sparse sonar sampling leaves real gaps along one frond, so a plant with
   no detections for a stretch of its height came back as several short,
   disconnected stubs floating with nothing joining them — exactly the
   "floating in nowhere" problem flagged after seeing the viewer.
3. **This revision: holdfast-scale grid cells + a depth-layered tree.**
   Candidates are still binned onto a fixed horizontal grid (KELP_CELL_M,
   an assumed planting spacing) — fixed, not density-based, specifically
   because a fixed grid cannot percolate regardless of how dense the
   canopy gets. But instead of treating a cell's points as one undifferen-
   tiated blob, they're binned into depth layers from the seabed up; within
   a layer, points are sub-clustered to find distinct stipe positions; each
   layer's cluster(s) connect to the **nearest cluster in the nearest
   non-empty layer below** — not necessarily the layer immediately below,
   so a detection gap is bridged rather than reported as a break. The
   result is one connected tree per cell: root(s) at the holdfast, branches
   wherever a layer actually splits, read bottom to top.

Branching is real biology, not a convenience: giant kelp (*Macrocystis
pyrifera*, what Kelp Blue grows) has a single holdfast with several stipes
typically branching off it 3-7 times close to the base, each then rising
mostly unbranched to its own blade ([Giant kelp –
Wikipedia](https://www.wikipedia.org/wiki/Giant_kelp), [FAO Macrocystis
monograph](https://www.fao.org/4/X5819E/x5819e0a.htm)). A cell with more
than one root in its deepest layer is reported as such (see `note`) —
plausible as one holdfast with several basal stipes, though not
distinguishable here from two separate plants that happen to share a cell.

A plant's `length_m` is the full depth span of its own tree (seabed-ward
point to shallowest, however many branches it took to get there). It
counts as **confirmed** — in the headline count and length statistics —
once it clears MIN_CONFIRMED_POINTS, MIN_CONFIRMED_PINGS and
MIN_CONFIRMED_LENGTH_M. Unconfirmed cells are still reported
(`confirmed: false`) and still shown, dimmer, in the viewer.

## Results

| Class | Count | Notes |
|---|---:|---|
| **Kelp — confirmed plants** | **3,331** | median height 1.11 m, p5-p95: 0.37-3.55 m; rooted (within 1.5 m of the local seabed) |
| **Kelp — holdfast cells (total)** | 27,104 | includes unconfirmed and floating candidates |
| **Cement block (candidate)** | 7 | drawn as 3D shapes in the viewer, sized by footprint |
| **Netting / mooring grid** | not detected | see evidence above; viewer shows an inferred line only |
| **Seabed texture** | 1 region | wide seabed relief, not a confident block/net finding |

Treat this as geometry over an assumed planting spacing, not a validated
plant count — the one real free parameter (`--kelp-cell-m`, default 0.5 m)
should be set to this farm's actual spacing if it's known.

## The 3D viewer (`viewer3d.html`)

**The water cube was never actually invisible from distance or sizing — it
was positioned ~5.5 km from the kelp cloud.** Found this by headlessly
rendering the page and screenshotting it (`msedge --headless --screenshot`)
rather than continuing to guess: the floor/water/surface were placed at
local `(0, y, 0)`, but as children of a group already shifted by
`(-centreE, 0, -centreN)` to bring the kelp data near the scene origin, that
put them at the *un-shifted* coordinate instead of the data's own centre —
thousands of metres away, comfortably outside any reasonable camera
framing. Fixed by positioning them at `(centreE, y, centreN)` so they land
exactly where the kelp data does. `cube_verification_wide.png` and
`tube_verification_closeup.png` in this folder are the actual headless
renders used to confirm the fix, not just reasoning about the code.

**Kelp stems are now tubes, not 1px lines** — "group the line segments
together ... create circular rings around like a tube going all the way up
the branch." Every confirmed plant's tree edges are now a merged mesh of
short cylindrical segments (default radius 7 cm — the middle of the 5-10 cm
you gave, since this sonar cannot measure stem width directly; pass
`--stem-radius-m` to use a different figure), lit so the roundness actually
reads. `tube_verification_closeup.png` shows this rendering correctly — a
small forest of stems, including visibly slanted/bent ones at branch
points.

Also added or changed this round:

- **The boat's own GPS track** (`*_track.csv`, all four recordings), drawn
  as a teal line at the surface — one line per recording, never joined
  across recordings (a straight line between the end of one and the start
  of the next would be the boat teleporting, not sailing).
- **No vertical exaggeration.** Depth renders at true 1:1 scale.
- **A plant's height, on click.** Rather than a static text label over
  several thousand plants (expensive and cluttered), clicking near a
  plant's stem shows its height and point/ping support in a small tooltip.
- **Cement blocks as actual 3D shapes** (dodecahedra sized by footprint),
  not point splats.
- **Every drone orthophoto in the `L_plots_20261106` folder**, each an
  independently toggleable textured plane with its own real-world extent
  (off by default now, given the tighter cube framing — toggle on from the
  left panel), plus shared height and opacity sliders so a raster can be
  slid up or down through the water column.
- **A stylised glass-cube water volume**: a lit, clearcoat-shaded box with
  a brighter double-line edge, and a low-poly, flat-shaded, animated wave
  surface (closer to a cartoon-water look than a smooth ripple).
- An inferred dashed mooring line between detected anchors (explicitly
  labelled as modelled, not detected — see above).
- **Restyled to match `NAMIBIA_REDESIGNED_GUI`'s own design tokens**
  (`src/theme/tokens.css` / `app.css`): same dark glass panels, status
  colours (`--ok` green, `--warn` amber, `--info` teal), Inter/JetBrains
  Mono type, and pill badges as the mission-running GUI — while staying one
  standalone HTML file. Static survey counts are a glass panel on the
  **right**; controls, layer toggles and the segmentation methodology are
  on the **left**.

Self-contained, opens directly in a browser, no server. ~21 MB (the tube
mesh — 477,540 vertices across 39,795 gap-capped stem segments — is most of
that).

## Files

- `classified_structures.csv` / `.json` — one row per plant/cluster, every
  class. Kelp rows carry `n_points`/`n_pings`/`length_m`/`note` (the note
  says how many roots the cell had); the tree geometry itself is in:
- `kelp_tree_edges.csv` — the branching skeleton: `plant_id`,
  `parent_e/n/depth`, `child_e/n/depth`, one row per segment. This is what
  the 3D viewer draws as lines.
- `kelp_points.csv` / `.ply` — every point belonging to a kelp cell
  (confirmed and unconfirmed together; join on `cluster_id` against
  `classified_structures.csv` to tell them apart).
- `cement_block_points.csv` / `.ply`, `seabed_texture_points.csv` / `.ply`.
- `summary.json` — counts, kelp length percentiles, the full method text.
- `viewer.html` — the earlier Leaflet top-down map. Stale (built against
  classes that no longer exist) — not maintained this round since the ask
  has been the 3D viewer; say if you want this one kept current too.

## Reproducing

```
python3 scripts/segment_structures.py --date 2026-11-28 \
    [--kelp-cell-m 0.5] [--depth-layer-m 0.3] [--branch-radius-m 0.15] \
    [--max-bridge-gap-m 0.75] [--max-root-height-m 1.5]
python3 scripts/build_3d_viewer.py --date 2026-11-28 \
    --tif-dir "<path to the L_plots_20261106 folder>" \
    [--stem-radius-m 0.07] [--stem-sides 6]
```
