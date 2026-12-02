#!/usr/bin/env python3
"""Split a mission's sonar returns into individual kelp plants and cement
anchor blocks, from the light outputs `process_mission.py` already wrote.

**On the net / mooring grid: this version does not detect one, and says so,
rather than guess.** Two prior attempts both failed on real evidence, not
just parameter tuning:

  1. A net lying *on the seabed* (tried first): rejected after discovering
     that the one "net-shaped" seabed-relief region found this way was
     ~0.14 m of relief over 34,930 fine-grid cells — indistinguishable from
     ordinary seabed texture at that scale, and at the wrong depth besides
     (the seabed, not the 5-10 m sub-surface grid depth a reference diagram
     of this farm's actual rig showed).
  2. A net suspended mid-water at a fixed depth (tried after seeing that
     diagram): looked for it directly — binned the combined water-column +
     filtered-out cloud into 0.2 m depth slices and compared each slice's
     spatial footprint (how many distinct 1 m map cells it touches) against
     a smoothed trend, since a sheet should show as a local spike in
     footprint that plain depth-related noise would not. No such spike
     exists in this date's data; footprint increases smoothly with depth
     with no isolated bump. Visually inspecting the actual echograms
     (`*_objects.png`) for two different recordings shows why: the dominant
     pattern is dense *vertical* streaks (kelp), not a horizontal line — a
     mooring rope is a much smaller acoustic target than a kelp blade or a
     cement block, and may simply not reflect enough to resolve on its own
     against this background.

If a net/grid line is detected in a later survey or by a different method,
add that detection back in here rather than fabricate one from the kelp
positions. For now the 3D viewer renders an explicitly-labelled *inferred*
reference line between detected anchors, not a sonar detection.

**cement_block** — mined from the full seabed cloud (several million points
per recording): grid it twice, fine (0.3 m) and coarse (3 m); a fine cell
sitting measurably shallower than the coarse regional trend is a bump.
Bumps are grouped spatially (DBSCAN); a *compact* group is a candidate
anchor block. A *wide* group is reported separately as `seabed_texture` —
not called a block or a net, because the evidence above says this pipeline
cannot tell a wide, shallow seabed-relief region from ordinary bed texture.

**kelp — one plant from its holdfast to its canopy, branches included.**
Two earlier versions of this script both got this wrong in opposite
directions, and the fix below comes directly from that:

  * Binning onto a horizontal grid and treating every occupied cell as a
    plant over-counted *and* fragmented anything not upright (a grid cell
    can't tell a slanted frond from two unrelated echoes at different
    heights).
  * Building the actual 3D proximity graph and taking connected components
    fixed the slant problem but then under-counted length: sparse sonar
    sampling leaves real gaps along a single frond, so a plant with no
    detections for a stretch of its height came back as several short,
    disconnected stubs — "floating in nowhere," as it should look, because
    nothing joined them.

What giant kelp (Macrocystis pyrifera, what Kelp Blue grows) actually looks
like settles this: one holdfast, with several stipes typically branching
off it close to the base (reported 3-7 divisions in the literature — see
this script's accompanying notes), each stipe then rising mostly unbranched
to its own blade. So:

  1. **Candidates are grouped into holdfast-scale cells** (KELP_CELL_M,
     horizontal only — this is a fixed grid specifically because a fixed
     grid cannot percolate into one giant blob the way density-based
     clustering did in both earlier attempts, regardless of how dense the
     canopy gets).
  2. **Within a cell, points are binned into depth layers** (DEPTH_LAYER_M)
     from the seabed up. Within each non-empty layer, points are
     sub-clustered at a tight radius (BRANCH_RADIUS_M) — if there are two
     distinct clumps at the same height, that's two stipes, not one.
  3. **Each layer's cluster(s) connect to the nearest cluster in the
     nearest non-empty layer below** — not necessarily the layer
     immediately below, so a gap in detection is bridged rather than
     reported as a break. This is the fix for "interconnect the middle
     lines": the result is one connected tree per cell, root(s) at the
     bottom, branches wherever a layer actually splits, read bottom to top.
  4. **...but not an unlimited bridge.** Checked by comparing the rendered
     tube mesh against the raw point cloud it came from: some tube segments
     spanned gaps over a metre — one spanned 10.6 m, a single straight jump
     across a plant's *entire* height with no detections in between at all.
     That is the tube claiming material the sonar never saw. A connection
     wider than MAX_BRIDGE_GAP_M is now refused: the two sides become
     separate trees (and separate reported plants) instead of one
     over-long one. This is also why the plant count moved again after
     this fix — some cells that looked like one (implausibly tall) plant
     are genuinely two, each with its own real support.

A plant's `length_m` is the full depth span of its own (gap-capped) tree
(seabed-ward point to shallowest), not a per-edge measurement. It counts as
**confirmed** — in the headline count and length statistics — once it
clears MIN_CONFIRMED_POINTS, MIN_CONFIRMED_PINGS, MIN_CONFIRMED_LENGTH_M,
**and MAX_ROOT_HEIGHT_M.** That last one exists because splitting on
MAX_BRIDGE_GAP_M (above) has a side effect: the *upper* half of a split
cell is now its own tree, rooted at whatever its own lowest point happens
to be — which can be well clear of the seabed, i.e. a fragment with
nothing detected below it at all, visually "floating" rather than attached
to anything. A tree's root height above the local seabed has no clean
statistical gap between "near the floor" and "floating" (it decays
smoothly), so MAX_ROOT_HEIGHT_M is a documented judgment call, not a
measured cutoff — see that constant's comment for the number actually
checked. A plant failing this (or any other confirmation rule) is still
reported (`confirmed: false`) and still shown, dimmer, not dropped.

**Processed once across the whole date, not once per recording.** The
four recordings on a given date usually re-survey overlapping ground;
running per-recording and summing would double- or quadruple-count the
same physical plants and blocks. Every input file for the date is pooled
before anything is clustered.

**This is still geometry, not acoustic ground truth.** No diver survey, no
labelled backscatter library, no planting map. The holdfast-cell size is an
assumed planting spacing, not a measured one — treat every count as a first
pass for someone who has actually seen this farm plot.

Inputs, per recording, from mission_results/<date>/:
  <name>_seabed.csv.gz        the full seabed cloud: lat, lon, depth_m, power, ping, utc_ms
  <name>_water.csv.gz          water-column echoes, same columns
  <name>_filtered_out.csv.gz   seabed-filter rejects, same columns (may be absent/empty)

Outputs, into mission_results/<date>/segmented/:
  classified_structures.csv / .json   one row per plant/cluster, every class
  kelp_tree_edges.csv                 the branching skeleton: one row per
                                       segment (parent -> child point), for
                                       3D line rendering — this is what
                                       lets a plant be drawn as one
                                       connected, possibly-branching
                                       polyline rather than a point cloud
  kelp_points.csv / .ply              every point belonging to a kelp cell
  cement_block_points.csv / .ply      candidate anchor-block points
  seabed_texture_points.csv / .ply    wide seabed-relief regions — not a
                                       confident block or net finding
  summary.json                        counts, kelp lengths, method notes

Usage:
  python3 scripts/segment_structures.py --date 2026-11-28
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import sys
import time

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.cluster import DBSCAN

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from process_mission import HOME_LAT, HOME_LON, M_PER_DEG  # noqa: E402  (same frame as process_mission's outputs)

# -- cement_block / seabed_texture: seabed micro-relief ----------------------

FINE_CELL_M = 0.3        # a block's footprint shows up at this scale
COARSE_CELL_M = 3.0      # the regional seabed trend bumps are measured against
#: Roughly symmetric sensor noise out to about +-0.3 m on 2026-11-28 (re-run
#: this module's relief histogram by hand to re-check on a new date).
#: Deliberately loose — spatial clustering (BUMP_EPS_M / BUMP_MIN_SAMPLES) is
#: what actually separates a real, connected lump from scattered noise.
BUMP_MIN_M = 0.05
BUMP_MAX_M = 1.5         # above this it's standing well clear of the seabed: kelp, not hardware
BUMP_EPS_M = 1.8
BUMP_MIN_SAMPLES = 4
CEMENT_MAX_FOOTPRINT_M = 2.5   # a bump group this wide or wider is seabed_texture, not a block

# -- kelp: water-column + filtered-out, resolved into individual plants ------

KELP_MIN_HAB_M = 0.4         # clear of the fine-grid local surface by at least this much
#: The assumed holdfast spacing. A fixed grid, not DBSCAN or a radius graph
#: — both of those percolated the dense canopy into single blobs of
#: thousands of points in earlier attempts; a fixed grid cannot do that
#: regardless of density, by construction. Tune this to the farm's actual
#: planting spacing if it's known.
KELP_CELL_M = 0.5
DEPTH_LAYER_M = 0.3      # vertical bin for building each cell's branching tree
BRANCH_RADIUS_M = 0.15   # within one depth layer, points this far apart are different stipes
#: How far a connection between depth layers may bridge before it stops
#: being "sonar sampling gap" and starts being "two things with nothing
#: between them." On 2026-11-28, confirmed-plant edge lengths peak sharply
#: at 0.2-0.5 m (matching DEPTH_LAYER_M) with a long tail out past 2 m and
#: one edge as long as 10.6 m — a single tube segment spanning a plant's
#: *entire* height on one unbroken jump, which the data does not support.
#: 11.6% of edges were already over 1.0 m before this cap existed. 0.75 m
#: (2.5x DEPTH_LAYER_M) sits past the natural peak and before the long tail.
MAX_BRIDGE_GAP_M = 0.75
MIN_CONFIRMED_POINTS = 3     # a confirmed plant needs more than one stray echo
MIN_CONFIRMED_PINGS = 2      # seen on more than one pass of the beam
MIN_CONFIRMED_LENGTH_M = 0.3   # and a real, measurable length (base to tip)
#: A plant's root is its own deepest point — which, after MAX_BRIDGE_GAP_M
#: stopped bridging unsupported gaps, can now be a fragment's own local
#: bottom sitting well clear of the seabed: a piece with nothing detected
#: below it at all, not a plant attached to anything. The height-above-
#: seabed of confirmed roots on 2026-11-28 has no clean gap between "near
#: the floor" and "floating" — it decays smoothly — so this is a judgment
#: call, not a measured cutoff: 1.5 m (2x MAX_BRIDGE_GAP_M) keeps about half
#: of otherwise-confirmed plants as genuinely rooted. Tune with
#: --max-root-height-m; a plant failing this is still reported
#: (`confirmed: false`) and still shown, dimmer, not dropped.
MAX_ROOT_HEIGHT_M = 1.5

CLASS_COLOUR = {
    "kelp": (34, 139, 34),              # forest green: one holdfast cell's plant(s)
    "cement_block": (120, 120, 120),    # grey
    "seabed_texture": (90, 70, 50),     # brown: wide seabed relief, not a confident finding
}


# -- shared geometry helpers -------------------------------------------------

def load_csv_gz(path: str) -> pd.DataFrame:
    if not os.path.exists(path):
        return pd.DataFrame(columns=["lat", "lon", "depth_m", "power", "ping", "utc_ms"])
    return pd.read_csv(path, compression="gzip")


def to_en(lat, lon):
    east = (lon - HOME_LON) * M_PER_DEG * math.cos(math.radians(HOME_LAT))
    north = (lat - HOME_LAT) * M_PER_DEG
    return east, north


def to_latlon(east, north):
    lat = HOME_LAT + north / M_PER_DEG
    lon = HOME_LON + east / (M_PER_DEG * math.cos(math.radians(HOME_LAT)))
    return lat, lon


def footprint_pca(e: np.ndarray, n: np.ndarray) -> tuple[float, float]:
    """(major axis length, minor axis length) of a 2D point set — the useful
    "how wide is this" figure, robust to a single outlier point the way a
    bounding-box diagonal is not."""
    if len(e) < 3:
        return float(np.ptp(e) if len(e) else 0.0), float(np.ptp(n) if len(n) else 0.0)
    cov = np.cov(np.c_[e, n].T)
    eigvals = np.linalg.eigvalsh(cov)
    major = float(2 * math.sqrt(max(eigvals[-1], 0) * 2))
    minor = float(2 * math.sqrt(max(eigvals[0], 0) * 2))
    return major, minor


def grid_median(e: np.ndarray, n: np.ndarray, depth: np.ndarray, cell_m: float) -> pd.DataFrame:
    """Median depth per cell_m square — the fast way to summarise millions of
    points without a per-point Python loop."""
    ke = np.floor(e / cell_m).astype(np.int64)
    kn = np.floor(n / cell_m).astype(np.int64)
    key = ke * 20_000_000 + kn
    df = pd.DataFrame({"key": key, "e": e, "n": n, "depth": depth})
    grp = df.groupby("key").agg(e=("e", "median"), n=("n", "median"),
                                 depth=("depth", "median"), count=("depth", "size"))
    return grp.reset_index(drop=True)


# -- cement_block / seabed_texture --------------------------------------------

def find_bumps(seabed: pd.DataFrame) -> tuple[pd.DataFrame, cKDTree]:
    """Fine-grid cells sitting measurably shallower than the coarse regional
    trend. Returns (all fine cells with a 'relief' column, a KD-tree over
    every fine cell — reused by kelp to measure height above the *local*
    surface)."""
    e, n = to_en(seabed["lat"].values, seabed["lon"].values)
    depth = seabed["depth_m"].values
    fine = grid_median(e, n, depth, FINE_CELL_M)
    coarse = grid_median(e, n, depth, COARSE_CELL_M)
    coarse_tree = cKDTree(coarse[["e", "n"]].values)
    _, nn = coarse_tree.query(fine[["e", "n"]].values, k=1)
    fine["relief"] = coarse["depth"].values[nn] - fine["depth"].values
    fine_tree = cKDTree(fine[["e", "n"]].values)
    return fine, fine_tree


def cluster_bumps(fine: pd.DataFrame) -> list[dict]:
    """cement_block / seabed_texture from the *combined* date's seabed cloud —
    a seabed feature belongs to the plot, not to whichever survey pass
    happened to cross it, so this runs once per date, not once per
    recording."""
    bumps = fine[(fine["relief"] >= BUMP_MIN_M) & (fine["relief"] <= BUMP_MAX_M)].reset_index(drop=True)
    if not len(bumps):
        return []
    X = bumps[["e", "n"]].values
    labels = DBSCAN(eps=BUMP_EPS_M, min_samples=BUMP_MIN_SAMPLES).fit_predict(X)
    next_id = (labels.max() + 1) if len(labels) and labels.max() >= 0 else 0
    labels = labels.copy()
    noise_idx = np.nonzero(labels == -1)[0]
    for i, idx in enumerate(noise_idx):
        labels[idx] = next_id + i

    results = []
    for c in sorted(set(labels)):
        sel = labels == c
        e, n, depth = bumps["e"].values[sel], bumps["n"].values[sel], bumps["depth"].values[sel]
        relief = bumps["relief"].values[sel]
        major, minor = footprint_pca(e, n)
        footprint_m = major if major > 0 else 0.3
        cls = "cement_block" if footprint_m < CEMENT_MAX_FOOTPRINT_M else "seabed_texture"
        note = (
            f"seabed bump, {int(sel.sum())} grid cells, relief {relief.min():.2f}-{relief.max():.2f} m above "
            f"the regional trend — {'compact: a candidate anchor block' if cls == 'cement_block' else 'wide: not distinguishable from ordinary seabed texture at this resolution'}"
        )
        lat_c, lon_c = to_latlon(np.median(e), np.median(n))
        results.append({
            "recording": "combined (all of the date's recordings)", "source": "seabed_relief",
            "cluster_id": int(c), "class": cls, "confirmed": cls == "cement_block", "note": note,
            "n_points": int(sel.sum()), "n_pings": None, "footprint_m": round(footprint_m, 2),
            "length_m": None, "elongation": None,
            "height_above_seabed_m": round(float(np.median(relief)), 2),
            "depth_top_m": round(float(depth.min()), 2), "depth_bottom_m": round(float(depth.max()), 2),
            "lat": round(float(lat_c), 7), "lon": round(float(lon_c), 7),
            "east_m": round(float(np.median(e)), 2), "north_m": round(float(np.median(n)), 2),
            "base_lat": None, "base_lon": None, "base_depth_m": None,
            "tip_lat": None, "tip_lon": None, "tip_depth_m": None,
            "_points": {"e": e, "n": n, "depth": depth},
        })
    return results


# -- kelp: one branching tree per holdfast cell ------------------------------

def _radius_clusters(e: np.ndarray, n: np.ndarray, radius: float) -> list[np.ndarray]:
    """Indices (into e/n) grouped by simple radius connectivity — used
    within one depth layer of one holdfast cell, so always a handful of
    points; a plain union-find over query_pairs is plenty fast at this
    scale."""
    if len(e) == 1:
        return [np.array([0])]
    tree = cKDTree(np.c_[e, n])
    pairs = tree.query_pairs(r=radius, output_type="ndarray")
    parent = list(range(len(e)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[ra] = rb
    groups: dict[int, list[int]] = {}
    for i in range(len(e)):
        groups.setdefault(find(i), []).append(i)
    return [np.array(g) for g in groups.values()]


def build_plant_tree(ce: np.ndarray, cn: np.ndarray, cd: np.ndarray, depth_layer_m: float,
                      branch_radius_m: float, max_gap_m: float) -> list[tuple[np.ndarray, list[dict], int]]:
    """One holdfast cell's points -> one or more branching trees, each from
    its deepest point(s) (presumed root/holdfast) up to its shallowest.
    Connects each depth layer's cluster(s) to the nearest cluster in the
    nearest non-empty layer *below* — skipping empty layers bridges exactly
    the sonar-sampling gaps that made an earlier version report one plant
    as several disconnected stubs — but only up to max_gap_m: beyond that,
    the data does not support claiming the plant continues through a
    stretch with no detections that large, so the two sides become
    *separate* trees (and, at cluster_kelp level, separately reported
    plants) rather than one implausibly long one.

    Returns a list of (point indices, edges, n_roots) — one per resulting
    tree. n_roots > 1 means that tree's deepest layer had more than one
    distinct position: plausible as several stipes branching right at the
    holdfast (real kelp anatomy), not distinguishable here from two
    separate plants sharing a cell."""
    layer_idx = np.floor(cd / depth_layer_m).astype(np.int64)
    layers: dict[int, list[int]] = {}
    for li, i in zip(layer_idx, range(len(cd))):
        layers.setdefault(int(li), []).append(i)

    node_point_idx: list[np.ndarray] = []
    node_centroid: list[tuple[float, float, float]] = []
    edges_raw: list[tuple[int, int]] = []  # (parent_node_id, child_node_id)

    prev_nodes: list[int] | None = None
    for li in sorted(layers.keys(), reverse=True):  # deepest (base) first
        idx = np.array(layers[li])
        sub_clusters = _radius_clusters(ce[idx], cn[idx], branch_radius_m)
        this_layer_nodes = []
        for c in sub_clusters:
            pt_idx = idx[c]
            node_centroid.append((float(np.mean(ce[pt_idx])), float(np.mean(cn[pt_idx])), float(np.mean(cd[pt_idx]))))
            node_point_idx.append(pt_idx)
            this_layer_nodes.append(len(node_point_idx) - 1)

        if prev_nodes is not None:
            prev_xyz = np.array([node_centroid[nid] for nid in prev_nodes])
            for nid in this_layer_nodes:
                cen = np.array(node_centroid[nid])
                gaps = np.linalg.norm(prev_xyz - cen, axis=1)
                nearest = int(np.argmin(gaps))
                if gaps[nearest] <= max_gap_m:
                    edges_raw.append((prev_nodes[nearest], nid))
        prev_nodes = this_layer_nodes

    n_nodes = len(node_point_idx)
    uf = list(range(n_nodes))

    def find(x):
        while uf[x] != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    for a, b in edges_raw:
        ra, rb = find(a), find(b)
        if ra != rb:
            uf[ra] = rb

    node_groups: dict[int, list[int]] = {}
    for nid in range(n_nodes):
        node_groups.setdefault(find(nid), []).append(nid)
    edges_by_root: dict[int, list[tuple[int, int]]] = {}
    children: set[int] = set()
    for a, b in edges_raw:
        edges_by_root.setdefault(find(a), []).append((a, b))
        children.add(b)

    trees = []
    for root, node_ids in node_groups.items():
        pt_idx = np.concatenate([node_point_idx[nid] for nid in node_ids])
        edges = [
            {"parent_e": node_centroid[a][0], "parent_n": node_centroid[a][1], "parent_depth": node_centroid[a][2],
             "child_e": node_centroid[b][0], "child_n": node_centroid[b][1], "child_depth": node_centroid[b][2]}
            for a, b in edges_by_root.get(root, [])
        ]
        n_roots = sum(1 for nid in node_ids if nid not in children)
        trees.append((pt_idx, edges, n_roots))
    return trees


def cluster_kelp(water: pd.DataFrame, filtered_out: pd.DataFrame, fine: pd.DataFrame, fine_tree: cKDTree,
                  cell_m: float = KELP_CELL_M, depth_layer_m: float = DEPTH_LAYER_M,
                  branch_radius_m: float = BRANCH_RADIUS_M, max_gap_m: float = MAX_BRIDGE_GAP_M,
                  min_points: int = MIN_CONFIRMED_POINTS, min_pings: int = MIN_CONFIRMED_PINGS,
                  min_length_m: float = MIN_CONFIRMED_LENGTH_M,
                  max_root_height_m: float = MAX_ROOT_HEIGHT_M) -> tuple[list[dict], list[dict]]:
    """water and filtered_out are already the *combined* pools across every
    recording of the date (each row still tagged with its own 'recording'),
    so the same physical plant seen on two overlapping passes is counted
    once, not twice. Returns (per-plant summary rows, tree edges for 3D
    line rendering)."""
    if len(water) and len(filtered_out):
        pool = pd.concat([water, filtered_out], ignore_index=True)
    else:
        pool = water if len(water) else filtered_out
    if not len(pool):
        return [], []
    e, n = to_en(pool["lat"].values, pool["lon"].values)
    depth = pool["depth_m"].values
    dist, nn = fine_tree.query(np.c_[e, n], k=1)
    local_surface_depth = fine["depth"].values[nn]
    hab = local_surface_depth - depth

    MAX_LOOKUP_DIST_M = 2.0
    candidate = (hab > KELP_MIN_HAB_M) & (dist <= MAX_LOOKUP_DIST_M)
    if not candidate.any():
        return [], []
    ce, cn, cd = e[candidate], n[candidate], depth[candidate]
    c_hab = hab[candidate]
    c_ping = pool["ping"].values[candidate]
    c_rec = pool["recording"].values[candidate]

    cell_e = np.floor(ce / cell_m).astype(np.int64)
    cell_n = np.floor(cn / cell_m).astype(np.int64)
    cell_key = cell_e * 20_000_000 + cell_n
    order = np.argsort(cell_key, kind="stable")
    sorted_key = cell_key[order]
    _, starts = np.unique(sorted_key, return_index=True)
    cell_groups = np.split(order, starts[1:])

    results: list[dict] = []
    all_edges: list[dict] = []
    for idx in cell_groups:
        # One cell can now produce more than one reported plant: a gap in
        # the cell's own data bigger than max_gap_m is no longer bridged
        # (see build_plant_tree), so the two sides are separate trees here,
        # not one plant with an implausibly long, unsupported tube segment.
        for sub_idx, edges, n_roots in build_plant_tree(ce[idx], cn[idx], cd[idx], depth_layer_m,
                                                          branch_radius_m, max_gap_m):
            pts = idx[sub_idx]
            n_pts = len(pts)
            plant_id = len(results)
            for ed in edges:
                ed["plant_id"] = plant_id
            all_edges.extend(edges)

            top_depth, bottom_depth = float(cd[pts].min()), float(cd[pts].max())
            length_m = bottom_depth - top_depth
            pings_here = np.unique(c_ping[pts])
            n_pings = int(len(pings_here))
            recs_here = sorted(set(c_rec[pts].tolist()))
            # the root is this tree's own deepest point — its height above
            # the local seabed says whether the tree actually reaches down
            # to something, or is a fragment floating with nothing below it
            root_height_m = float(c_hab[pts[int(np.argmax(cd[pts]))]])
            rooted = root_height_m <= max_root_height_m
            confirmed = (n_pts >= min_points and n_pings >= min_pings and length_m >= min_length_m
                         and rooted)
            branch_note = f"{n_roots} root(s) at the base" if n_roots > 1 else "1 root"
            if not rooted:
                confidence = f"floating: root sits {root_height_m:.2f} m above the local seabed, " \
                             f"not attached to anything below"
            elif confirmed:
                confidence = "good"
            else:
                confidence = "low (single detection)" if n_pts == 1 else "below the confirmation threshold"
            note = (
                f"{n_pts} point(s) over {n_pings} ping(s), seen in {len(recs_here)} recording(s), "
                f"{branch_note}; confidence: {confidence}"
                f"{'' if confirmed else ' — not counted in the confirmed plant total'}"
            )
            lat_c, lon_c = to_latlon(float(np.median(ce[pts])), float(np.median(cn[pts])))
            results.append({
                "recording": ",".join(recs_here), "source": "water+filtered_out", "cluster_id": plant_id,
                "class": "kelp", "confirmed": bool(confirmed), "note": note, "n_points": n_pts,
                "n_pings": n_pings, "footprint_m": cell_m, "length_m": round(length_m, 2),
                "elongation": None, "height_above_seabed_m": round(root_height_m, 2),
                "depth_top_m": round(top_depth, 2), "depth_bottom_m": round(bottom_depth, 2),
                "lat": round(lat_c, 7), "lon": round(lon_c, 7),
                "east_m": round(float(np.median(ce[pts])), 2), "north_m": round(float(np.median(cn[pts])), 2),
                "base_lat": None, "base_lon": None, "base_depth_m": None,
                "tip_lat": None, "tip_lon": None, "tip_depth_m": None,
                "_points": {"e": ce[pts], "n": cn[pts], "depth": cd[pts]},
            })
    return results, all_edges


# -- output --------------------------------------------------------------

def write_class_ply(path: str, pts: list[dict], rgb: tuple[int, int, int]):
    e = np.concatenate([p["e"] for p in pts]) if pts else np.zeros(0)
    n = np.concatenate([p["n"] for p in pts]) if pts else np.zeros(0)
    depth = np.concatenate([p["depth"] for p in pts]) if pts else np.zeros(0)
    cnt = len(e)
    rec = np.zeros(cnt, dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                ("red", "u1"), ("green", "u1"), ("blue", "u1")])
    rec["x"], rec["y"], rec["z"] = e, n, -depth
    rec["red"], rec["green"], rec["blue"] = (np.full(cnt, rgb[0], "u1"), np.full(cnt, rgb[1], "u1"),
                                              np.full(cnt, rgb[2], "u1"))
    hdr = ("ply\nformat binary_little_endian 1.0\n"
           f"comment metres from home {HOME_LAT},{HOME_LON}; x east y north z up\n"
           f"element vertex {cnt}\nproperty float x\nproperty float y\nproperty float z\n"
           "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
    with open(path, "wb") as fh:
        fh.write(hdr.encode())
        fh.write(rec.tobytes())


def write_class_csv(path: str, clusters: list[dict]):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["lat", "lon", "east_m", "north_m", "depth_m", "cluster_id", "recording"])
        for c in clusters:
            pts = c["_points"]
            lat, lon = to_latlon(pts["e"], pts["n"])
            for i in range(len(pts["e"])):
                w.writerow([f"{lat[i]:.7f}", f"{lon[i]:.7f}", f"{pts['e'][i]:.2f}", f"{pts['n'][i]:.2f}",
                            f"{pts['depth'][i]:.2f}", c["cluster_id"], c["recording"]])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", required=True, help="mission_results/<date>/ to process")
    ap.add_argument("--results-dir", default=os.path.join(REPO, "mission_results"))
    ap.add_argument("--out", default=None, help="default: mission_results/<date>/segmented/")
    ap.add_argument("--kelp-cell-m", type=float, default=KELP_CELL_M,
                     help=f"assumed holdfast spacing (default {KELP_CELL_M} m)")
    ap.add_argument("--depth-layer-m", type=float, default=DEPTH_LAYER_M)
    ap.add_argument("--branch-radius-m", type=float, default=BRANCH_RADIUS_M)
    ap.add_argument("--max-bridge-gap-m", type=float, default=MAX_BRIDGE_GAP_M,
                     help=f"a gap bigger than this between depth layers is not bridged (default {MAX_BRIDGE_GAP_M} m)")
    ap.add_argument("--min-confirmed-points", type=int, default=MIN_CONFIRMED_POINTS)
    ap.add_argument("--min-confirmed-pings", type=int, default=MIN_CONFIRMED_PINGS)
    ap.add_argument("--min-confirmed-length-m", type=float, default=MIN_CONFIRMED_LENGTH_M)
    ap.add_argument("--max-root-height-m", type=float, default=MAX_ROOT_HEIGHT_M,
                     help="a plant whose root sits higher than this above the local seabed is floating, "
                          f"not attached to anything below, and is excluded from the confirmed count "
                          f"(default {MAX_ROOT_HEIGHT_M} m)")
    args = ap.parse_args()

    date_dir = os.path.join(args.results_dir, args.date)
    out_dir = args.out or os.path.join(date_dir, "segmented")
    os.makedirs(out_dir, exist_ok=True)

    for stale in glob.glob(os.path.join(out_dir, "*_points.csv")) + glob.glob(os.path.join(out_dir, "*_points.ply")):
        cls = os.path.basename(stale).rsplit("_points.", 1)[0]
        if cls not in CLASS_COLOUR:
            os.remove(stale)

    seabed_files = sorted(glob.glob(os.path.join(date_dir, "*_seabed.csv.gz")))
    recordings = [os.path.basename(f)[:-len("_seabed.csv.gz")] for f in seabed_files]

    t0 = time.time()
    seabed_parts, water_parts, filtered_parts = [], [], []
    for rec_name in recordings:
        seabed_parts.append(load_csv_gz(os.path.join(date_dir, f"{rec_name}_seabed.csv.gz")))
        w = load_csv_gz(os.path.join(date_dir, f"{rec_name}_water.csv.gz"))
        w["recording"] = rec_name
        water_parts.append(w)
        fo = load_csv_gz(os.path.join(date_dir, f"{rec_name}_filtered_out.csv.gz"))
        fo["recording"] = rec_name
        filtered_parts.append(fo)

    def _concat_nonempty(parts):
        nonempty = [p for p in parts if len(p)]
        return pd.concat(nonempty, ignore_index=True) if nonempty else pd.DataFrame()

    seabed_all = _concat_nonempty(seabed_parts)
    water_all = _concat_nonempty(water_parts)
    filtered_all = _concat_nonempty(filtered_parts)
    print(f"loaded {len(recordings)} recording(s): seabed={len(seabed_all)}, water={len(water_all)}, "
          f"filtered_out={len(filtered_all)} [{time.time() - t0:.1f}s]")

    all_clusters: list[dict] = []
    kelp_edges: list[dict] = []
    if len(seabed_all):
        fine, fine_tree = find_bumps(seabed_all)
        bump_clusters = cluster_bumps(fine)
        kelp_clusters, kelp_edges = cluster_kelp(water_all, filtered_all, fine, fine_tree, args.kelp_cell_m,
                                                   args.depth_layer_m, args.branch_radius_m, args.max_bridge_gap_m,
                                                   args.min_confirmed_points, args.min_confirmed_pings,
                                                   args.min_confirmed_length_m, args.max_root_height_m)
        all_clusters.extend(bump_clusters)
        all_clusters.extend(kelp_clusters)
        n_cement = sum(1 for c in bump_clusters if c["class"] == "cement_block")
        n_texture = sum(1 for c in bump_clusters if c["class"] == "seabed_texture")
        n_confirmed = sum(1 for c in kelp_clusters if c["confirmed"])
        print(f"{len(fine)} fine cells -> {n_cement} cement_block + {n_texture} seabed_texture; "
              f"{len(kelp_clusters)} kelp cells, {n_confirmed} confirmed, {len(kelp_edges)} tree edges "
              f"[{time.time() - t0:.1f}s total]")
    else:
        print("no seabed data for this date", file=sys.stderr)

    by_class: dict[str, list[dict]] = {}
    for c in all_clusters:
        by_class.setdefault(c["class"], []).append(c)

    for cls_name, rgb in CLASS_COLOUR.items():
        clusters = by_class.get(cls_name, [])
        write_class_ply(os.path.join(out_dir, f"{cls_name}_points.ply"), [c["_points"] for c in clusters], rgb)
        write_class_csv(os.path.join(out_dir, f"{cls_name}_points.csv"), clusters)

    table = [{k: v for k, v in c.items() if k != "_points"} for c in all_clusters]
    with open(os.path.join(out_dir, "classified_structures.json"), "w", encoding="utf-8") as fh:
        json.dump(table, fh, indent=2)
    if table:
        cols = list(table[0].keys())
        with open(os.path.join(out_dir, "classified_structures.csv"), "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=cols)
            writer.writeheader()
            writer.writerows(table)

    with open(os.path.join(out_dir, "kelp_tree_edges.csv"), "w", newline="", encoding="utf-8") as fh:
        edge_cols = ["plant_id", "parent_e", "parent_n", "parent_depth", "child_e", "child_n", "child_depth"]
        writer = csv.DictWriter(fh, fieldnames=edge_cols)
        writer.writeheader()
        writer.writerows(kelp_edges)

    counts = {}
    for c in table:
        counts[c["class"]] = counts.get(c["class"], 0) + 1
    kelp_confirmed = [c for c in table if c["class"] == "kelp" and c["confirmed"]]
    kelp_all = [c for c in table if c["class"] == "kelp"]

    def _quantiles(values):
        if not values:
            return None
        a = np.array(values)
        return {
            "min": round(float(a.min()), 2), "median": round(float(np.median(a)), 2),
            "max": round(float(a.max()), 2),
            "p5_p95": [round(float(np.percentile(a, 5)), 2), round(float(np.percentile(a, 95)), 2)],
        }

    summary = {
        "date": args.date,
        "recordings": recordings,
        "input_points": {
            "seabed": int(len(seabed_all)), "water_column": int(len(water_all)),
            "filtered_out": int(len(filtered_all)),
        },
        "total_clusters": len(table),
        "counts_by_class": counts,
        "kelp": {
            "confirmed_plant_count": len(kelp_confirmed),
            "all_holdfast_cells": len(kelp_all),
            "tree_edges": len(kelp_edges),
            "confirmed_length_m": _quantiles([c["length_m"] for c in kelp_confirmed]),
            "confirmation_rule": (
                f">= {args.min_confirmed_points} points, >= {args.min_confirmed_pings} pings, and a "
                f">= {args.min_confirmed_length_m} m base-to-tip length"
            ),
        },
        "net_or_mooring_grid": (
            "Not detected. See this module's docstring for the two approaches tried (seabed relief; "
            "fixed-depth water-column sheet) and the evidence against both. The 3D viewer renders an "
            "explicitly inferred reference line between cement_block anchors, not a sonar detection."
        ),
        "method": (
            "Processed once across every recording of the date pooled together. cement_block / "
            "seabed_texture: seabed micro-relief (fine {}m cells vs coarse {}m regional trend) over "
            "the combined seabed cloud, bumps (relief {}-{} m) grouped by DBSCAN(eps={}m, "
            "min_samples={}) on (east, north); a group narrower than {}m is 'cement_block', wider is "
            "'seabed_texture' (not a confident block or net finding). kelp: candidates (clear of the "
            "local surface by > {}m) are binned onto a {}m holdfast grid (a fixed grid, not density-"
            "based clustering, specifically because density-based clustering percolated the dense "
            "canopy into single blobs of thousands of points in two earlier attempts). Within each "
            "cell, points are binned into {}m depth layers and, within a layer, sub-clustered at {}m to "
            "find distinct stipe positions; each layer's cluster(s) connect to the nearest cluster in "
            "the nearest non-empty layer below, bridging sonar-sampling gaps instead of reporting a "
            "break — but only up to {}m: a gap wider than that is not bridged, so a stretch with no "
            "detections that large splits one cell into separate reported plants instead of one tube "
            "spanning a gap the data does not support (measured on 2026-11-28: without this cap, 11.6% "
            "of edges already exceeded 1 m, one reaching 10.6 m — effectively one unbroken jump across "
            "a plant's entire height). Layers also naturally branch wherever one actually splits — "
            "matching how giant kelp (Macrocystis) really grows, several stipes off one holdfast. "
            "length_m is the full depth span of the resulting (gap-capped) tree. A tree only counts as "
            "confirmed if, in addition, its own deepest point ('root') sits within {}m of the local "
            "seabed — a tree whose root is higher than that has nothing detected below it at all, i.e. "
            "is floating, not attached to anything (height-above-seabed has no clean statistical gap "
            "between 'rooted' and 'floating' on 2026-11-28, so this is a documented judgment call, not "
            "a measured threshold).".format(
                FINE_CELL_M, COARSE_CELL_M, BUMP_MIN_M, BUMP_MAX_M, BUMP_EPS_M, BUMP_MIN_SAMPLES,
                CEMENT_MAX_FOOTPRINT_M, KELP_MIN_HAB_M, args.kelp_cell_m, args.depth_layer_m,
                args.branch_radius_m, args.max_bridge_gap_m, args.max_root_height_m,
            )
        ),
    }
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)

    print(f"\n{json.dumps(summary, indent=2)}")
    print(f"\nWrote {out_dir}")


if __name__ == "__main__":
    main()
