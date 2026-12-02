#!/usr/bin/env python3
"""Build a self-contained Three.js 3D page: scripts/segment_structures.py's
output — individual kelp plants drawn as one connected, possibly-branching
polyline each (root at the holdfast, branches wherever the data shows one),
the boat's own GPS track, cement-block anchors as discrete 3D shapes, and an
explicitly-labelled *inferred* mooring-line reference — inside a stylised
water cube sized to the kelp data itself, with every georeferenced drone
orthophoto in a folder as a height-slidable overlay. True-scale depth (no
vertical exaggeration).

Styled with the same glass/dark design tokens as NAMIBIA_REDESIGNED_GUI
(src/theme/tokens.css, app.css) — same background, panel, pill and colour
language as the mission-running GUI, so this reads as part of the same
product rather than a one-off tool, while staying a single standalone file.

Three.js r128: the last release with classic, non-module <script> builds of
both the core library and OrbitControls, so this works from a plain
double-clicked local file.

Usage:
  python3 scripts/build_3d_viewer.py --date 2026-11-28 \\
      --tif-dir "C:/Users/you/Downloads/L_plots_20261106/L_plots_20261106"
"""
from __future__ import annotations

import argparse
import base64
import csv
import glob
import io
import json
import math
import os
import sys

import numpy as np
import rasterio
from PIL import Image

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from process_mission import HOME_LAT, HOME_LON, M_PER_DEG  # noqa: E402

CLASS_COLOUR_HEX = {
    "kelp_confirmed": 0x3fb950,     # --ok
    "kelp_unconfirmed": 0x3a4a2e,
    "seabed_texture": 0x5a4632,
}
CLASS_LABEL = {
    "kelp_confirmed": "Kelp — confirmed plant",
    "kelp_unconfirmed": "Kelp — unconfirmed candidate",
    "seabed_texture": "Seabed texture (not a confident block/net finding)",
}
#: the confirmed tube mesh (always on) is now the primary confirmed-plant
#: visual, so the raw point layer underneath it stays off by default to
#: avoid double-rendering the same plants as both a tube and a dot cloud
DEFAULT_VISIBLE = set()


def to_en(lat, lon):
    east = (lon - HOME_LON) * M_PER_DEG * math.cos(math.radians(HOME_LAT))
    north = (lat - HOME_LAT) * M_PER_DEG
    return east, north


def load_points_csv(path: str) -> dict:
    cols = ["east_m", "north_m", "depth_m", "cluster_id"]
    if not os.path.exists(path):
        return {c: np.zeros(0) for c in cols}
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return {c: np.zeros(0) for c in cols}
    return {c: np.array([float(r[c]) for r in rows]) for c in cols}


def load_structures(classified_csv: str) -> list[dict]:
    if not os.path.exists(classified_csv):
        return []
    with open(classified_csv, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def load_edges(edges_csv: str) -> list[dict]:
    if not os.path.exists(edges_csv):
        return []
    with open(edges_csv, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def encode_f32(arr: np.ndarray) -> str:
    return base64.b64encode(np.asarray(arr, dtype="<f4").tobytes()).decode("ascii")


def layer_payload(east, north, depth, rgb: int) -> dict:
    n = len(east)
    pos = np.empty(n * 3, dtype="<f4")
    pos[0::3] = east
    pos[1::3] = -depth
    pos[2::3] = north
    return {"count": n, "positions_b64": encode_f32(pos), "colour": rgb}


def unconfirmed_edges_payload(edges: list[dict], kelp_rows: list[dict]) -> dict:
    """Unconfirmed plants' edges only, as thin lines — confirmed plants are
    rendered as tubes instead (see tube_mesh_payload); unconfirmed ones stay
    as lines since they're a secondary, dimmed-by-default layer."""
    confirmed_ids = {r["cluster_id"] for r in kelp_rows if r["class"] == "kelp" and r["confirmed"] == "True"}
    segs = []
    for e in edges:
        if e["plant_id"] in confirmed_ids:
            continue
        segs.extend([float(e["parent_e"]), -float(e["parent_depth"]), float(e["parent_n"]),
                     float(e["child_e"]), -float(e["child_depth"]), float(e["child_n"])])
    return {"count": len(segs) // 6, "positions_b64": encode_f32(np.array(segs, "<f4"))}


def encode_u32(arr: np.ndarray) -> str:
    return base64.b64encode(np.asarray(arr, dtype="<u4").tobytes()).decode("ascii")


def tube_mesh_payload(edges: list[dict], kelp_rows: list[dict], radius_m: float, sides: int) -> dict:
    """One merged triangle mesh for every *confirmed* plant's tree edges,
    each edge a short cylindrical tube — "group the line segments together
    ... create circular rings around like a tube going all the way up the
    branch." A real kelp stipe is on the order of a few cm across, not a
    1px line; radius_m is a fixed assumption (not measured — this sonar
    cannot resolve centimetre-scale stem width), not derived per plant.

    Built once here as a single merged buffer rather than one Mesh per
    edge (tens of thousands of draw calls would be a real framerate
    problem) — the whole point of embedding pre-computed binary buffers
    throughout this script, applied to geometry instead of just points."""
    confirmed_ids = {r["cluster_id"] for r in kelp_rows if r["class"] == "kelp" and r["confirmed"] == "True"}
    use = [e for e in edges if e["plant_id"] in confirmed_ids]
    if not use:
        return {"count": 0, "positions_b64": "", "indices_b64": ""}

    A = np.array([[float(e["parent_e"]), -float(e["parent_depth"]), float(e["parent_n"])] for e in use])
    B = np.array([[float(e["child_e"]), -float(e["child_depth"]), float(e["child_n"])] for e in use])
    M = len(use)

    direction = B - A
    length = np.linalg.norm(direction, axis=1, keepdims=True)
    length = np.where(length < 1e-6, 1.0, length)
    dirn = direction / length

    up = np.tile(np.array([0.0, 1.0, 0.0]), (M, 1))
    nearly_parallel = np.abs((dirn * up).sum(axis=1)) > 0.99
    up[nearly_parallel] = np.array([1.0, 0.0, 0.0])
    u = np.cross(dirn, up)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    v = np.cross(dirn, u)

    thetas = 2 * np.pi * np.arange(sides) / sides
    cos_t, sin_t = np.cos(thetas), np.sin(thetas)
    offset = radius_m * (cos_t[None, :, None] * u[:, None, :] + sin_t[None, :, None] * v[:, None, :])
    ring_a = A[:, None, :] + offset
    ring_b = B[:, None, :] + offset
    verts = np.concatenate([ring_a, ring_b], axis=1).reshape(-1, 3)

    quad = []
    for i in range(sides):
        j = (i + 1) % sides
        quad.append([i, j, sides + j])
        quad.append([i, sides + j, sides + i])
    quad = np.array(quad, dtype=np.int64)
    base = (np.arange(M) * 2 * sides)[:, None, None]
    tris = (base + quad[None, :, :]).reshape(-1, 3)

    return {
        "count": M, "vertex_count": len(verts),
        "positions_b64": encode_f32(verts.astype("<f4").ravel()),
        "indices_b64": encode_u32(tris.astype("<u4").ravel()),
    }


def plant_info_payload(kelp_rows: list[dict]) -> dict:
    """One entry per confirmed plant, keyed by cluster_id, for the
    click-to-inspect tooltip (length/points/pings) — far cheaper than a
    static text label over every one of several thousand plants."""
    out = {}
    for r in kelp_rows:
        if r["class"] != "kelp" or r["confirmed"] != "True":
            continue
        e, n = to_en(float(r["lat"]), float(r["lon"]))
        out[r["cluster_id"]] = {
            "e": e, "n": n, "depth": float(r["depth_top_m"]),
            "length_m": float(r["length_m"]), "n_points": int(r["n_points"]), "n_pings": int(r["n_pings"]),
        }
    return out


def cement_blocks_payload(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        if r["class"] != "cement_block":
            continue
        e, n = to_en(float(r["lat"]), float(r["lon"]))
        out.append({"e": e, "n": n, "depth": float(r["depth_bottom_m"]), "footprint_m": float(r["footprint_m"])})
    return out


def inferred_grid_line(blocks: list[dict], kelp_rows: list[dict]) -> dict | None:
    """A dashed reference line through the detected anchors, at the median
    base depth of confirmed kelp plants — explicitly a model, not a sonar
    detection of the grid itself (segment_structures.py did not find one;
    see its module docstring)."""
    if len(blocks) < 2:
        return None
    pts = np.array([[b["e"], b["n"]] for b in blocks])
    centroid = pts.mean(axis=0)
    centered = pts - centroid
    cov = np.cov(centered.T)
    eigvals, eigvecs = np.linalg.eigh(cov)
    axis = eigvecs[:, -1]
    order = np.argsort(centered @ axis)
    ordered = pts[order]

    base_depths = [float(r["depth_bottom_m"]) for r in kelp_rows if r["class"] == "kelp" and r["confirmed"] == "True"]
    depth = float(np.median(base_depths)) if base_depths else float(np.mean([b["depth"] for b in blocks]))

    coords = []
    for e, n in ordered:
        coords.extend([float(e), -depth, float(n)])
    return {"count": len(ordered), "positions_b64": encode_f32(np.array(coords, "<f4")), "depth_m": depth}


def load_tracks(date_dir: str) -> list[dict]:
    """The boat's own GPS track, one line per recording (never joined
    across recordings — a straight line between the end of one recording
    and the start of the next would be the boat teleporting, not sailing)."""
    tracks = []
    for path in sorted(glob.glob(os.path.join(date_dir, "*_track.csv"))):
        name = os.path.basename(path)[:-len("_track.csv")]
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if len(rows) < 2:
            continue
        lat = np.array([float(r["lat"]) for r in rows])
        lon = np.array([float(r["lon"]) for r in rows])
        e, n = to_en(lat, lon)
        # as line *segments* (consecutive pairs), not a strip — simpler to
        # decode client-side and plenty cheap at a few thousand points
        pos = np.empty((len(e) - 1) * 6, dtype="<f4")
        pos[0::6] = e[:-1]; pos[1::6] = 0.0; pos[2::6] = n[:-1]
        pos[3::6] = e[1:]; pos[4::6] = 0.0; pos[5::6] = n[1:]
        tracks.append({"name": name, "count": len(e) - 1, "positions_b64": encode_f32(pos)})
    return tracks


def raster_info(tif_path: str) -> dict:
    with rasterio.open(tif_path) as ds:
        if ds.crs is None or ds.crs.to_epsg() != 4326:
            raise SystemExit(f"{tif_path}: CRS is {ds.crs}, not EPSG:4326 — reproject first.")
        arr = ds.read()
        bounds = ds.bounds
    rgb = np.moveaxis(arr[:3], 0, -1) if arr.shape[0] >= 3 else np.repeat(np.moveaxis(arr[:1], 0, -1), 3, axis=-1)
    img = Image.fromarray(rgb, mode="RGB")
    MAX_DIM = 1600
    if max(img.size) > MAX_DIM:
        scale = MAX_DIM / max(img.size)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    data_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    e0, n0 = to_en(bounds.bottom, bounds.left)
    e1, n1 = to_en(bounds.top, bounds.right)
    return {"name": os.path.basename(tif_path), "data_uri": data_uri,
            "bounds_en": [min(e0, e1), max(e0, e1), min(n0, n1), max(n0, n1)]}


PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://unpkg.com/three@0.128.0/build/three.min.js"></script>
<script src="https://unpkg.com/three@0.128.0/examples/js/controls/OrbitControls.js"></script>
<style>
/* -- design tokens, 1:1 with NAMIBIA_REDESIGNED_GUI/src/theme/tokens.css -- */
:root {{
  --glass: rgba(255, 255, 255, 0.06);
  --glass-raised: rgba(255, 255, 255, 0.04);
  --glass-header: rgba(255, 255, 255, 0.04);
  --border: rgba(255, 255, 255, 0.14);
  --border-soft: rgba(255, 255, 255, 0.12);
  --divider: rgba(255, 255, 255, 0.12);
  --blur-panel: 16px;
  --radius: 8px;
  --radius-sm: 4px;
  --text: #e6edf3;
  --text-2: #8b949e;
  --text-3: #6e7681;
  --ok: #3fb950;
  --warn: #d29922;
  --info: #79b9cd;
  --alarm: #f85149;
  --primary: #5995aa;
  --ok-tint: rgba(63, 185, 80, 0.12);
  --info-tint: rgba(121, 185, 205, 0.12);
  --font: 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
  --mono: 'JetBrains Mono', ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; height: 100%; overflow: hidden; background: #0b141c;
              font-family: var(--font); font-size: 13px; color: var(--text); -webkit-font-smoothing: antialiased; }}
.mono {{ font-family: var(--mono); }}
.muted {{ color: var(--text-2); }}
#scene {{ position: absolute; inset: 0; }}

.topbar {{
  position: absolute; top: 0; left: 0; right: 0; height: 52px; z-index: 10; display: flex; align-items: center;
  gap: 14px; padding: 0 18px; background: var(--glass-header); border-bottom: 1px solid var(--border-soft);
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
}}
.topbar h1 {{ margin: 0; font-size: 16px; font-weight: 600; letter-spacing: 0.01em; }}
.topbar .sub {{ color: var(--text-3); font-size: 11px; }}
.pill {{
  display: inline-flex; align-items: center; gap: 6px; height: 20px; padding: 0 8px; border-radius: 4px;
  font: 700 9.5px var(--font); letter-spacing: 0.06em; text-transform: uppercase; border: 1px solid; white-space: nowrap;
}}
.pill .dot {{ width: 6px; height: 6px; border-radius: 50%; background: currentColor; }}
.pill.ok {{ color: var(--ok); background: var(--ok-tint); border-color: rgba(63,185,80,0.35); }}
.pill.info {{ color: var(--info); background: var(--info-tint); border-color: rgba(121,185,205,0.35); }}
.pill.warn {{ color: var(--warn); background: rgba(210,153,34,0.12); border-color: rgba(210,153,34,0.35); }}

.panel {{
  position: absolute; top: 68px; z-index: 10; width: 300px; max-height: calc(100vh - 84px); overflow-y: auto;
  background: var(--glass); border: 1px solid var(--border); border-radius: var(--radius);
  backdrop-filter: blur(var(--blur-panel)); -webkit-backdrop-filter: blur(var(--blur-panel));
}}
.panel.left {{ left: 12px; }}
.panel.right {{ right: 12px; }}
.panel-header {{
  height: 34px; display: flex; align-items: center; padding: 0 12px; border-bottom: 1px solid var(--border-soft);
  font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--text);
  position: sticky; top: 0; background: var(--glass-header); backdrop-filter: blur(var(--blur-panel));
}}
.panel-body {{ padding: 12px; }}
h3 {{ margin: 14px 0 6px; font-size: 10.5px; color: var(--info); text-transform: uppercase; letter-spacing: 0.06em;
     border-bottom: 1px solid var(--border-soft); padding-bottom: 4px; }}
h3:first-child {{ margin-top: 0; }}

.stat-row {{ display: flex; align-items: baseline; justify-content: space-between; padding: 7px 0; border-bottom: 1px solid var(--border-soft); }}
.stat-row:last-child {{ border-bottom: none; }}
.stat-row .label {{ font-size: 11px; color: var(--text-2); }}
.stat-row .value {{ font-size: 15px; font-weight: 300; font-family: var(--mono); color: var(--text); }}
.stat-row .value.ok {{ color: var(--ok); }}
.stat-row .value.warn {{ color: var(--warn); }}
.stat-row .unit {{ font-size: 10px; color: var(--text-3); margin-left: 3px; }}

.row {{ display: flex; align-items: center; gap: 8px; margin: 5px 0; cursor: pointer; }}
.swatch {{ width: 11px; height: 11px; border-radius: 3px; flex: none; }}
.count {{ margin-left: auto; color: var(--text-2); font-variant-numeric: tabular-nums; font-size: 11px; font-family: var(--mono); }}
.dim {{ opacity: 0.4; }}
label.slider {{ display: block; margin: 8px 0 2px; color: var(--text-2); font-size: 11px; }}
input[type=range] {{ width: 100%; accent-color: var(--primary); }}
.meta {{ margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border-soft); color: var(--text-2);
         font-size: 11px; line-height: 1.55; }}
.meta b {{ color: var(--text); }}
#hint {{
  position: absolute; bottom: 10px; left: 50%; transform: translateX(-50%); z-index: 10; color: var(--text-3);
  font-size: 11px; background: var(--glass); border: 1px solid var(--border-soft); border-radius: var(--radius-sm);
  padding: 4px 10px; backdrop-filter: blur(var(--blur-panel));
}}
#tooltip {{
  position: absolute; z-index: 20; background: rgba(4,20,16,0.95); border: 1px solid var(--ok);
  border-radius: var(--radius-sm); padding: 6px 10px; font-size: 12px; pointer-events: none; display: none;
  white-space: nowrap; font-family: var(--mono);
}}
</style>
</head>
<body>
<div id="scene"></div>
<div id="tooltip"></div>

<div class="topbar">
  <h1>{title}</h1>
  <span class="sub">3D segmentation review &middot; true scale</span>
  <span style="flex:1"></span>
  <span class="pill info"><span class="dot"></span>offline analysis</span>
  <span class="pill warn"><span class="dot"></span>net not detected</span>
</div>

<div class="panel left">
  <div class="panel-header">Controls &amp; method</div>
  <div class="panel-body">
    <h3>Layers</h3>
    <div id="legend"></div>

    <h3>Drone imagery</h3>
    <div id="raster-toggles"></div>
    <label class="slider">Raster depth: <span id="raster-depth-val"></span> m</label>
    <input type="range" id="raster-depth" min="0" max="{floor_depth_m}" step="0.1" value="0">
    <label class="slider">Raster opacity: <span id="raster-opacity-val"></span></label>
    <input type="range" id="raster-opacity" min="0.1" max="1" step="0.05" value="0.9">

    <h3>View</h3>
    <label class="slider">Line / point thickness: <span id="size-val"></span></label>
    <input type="range" id="size" min="0.1" max="3" step="0.1" value="1">

    <h3>How this was segmented</h3>
    <div class="meta">{method_html}</div>
  </div>
</div>

<div class="panel right">
  <div class="panel-header">Survey summary</div>
  <div class="panel-body" id="stats"></div>
</div>

<div id="hint">drag to orbit &middot; scroll to zoom &middot; right-drag to pan &middot; click a plant for its height</div>
<script>
const KELP_LAYERS = {kelp_layers_json};
const TUBE_MESH = {tube_mesh_json};
const UNCONFIRMED_EDGES = {unconfirmed_edges_json};
const PLANT_INFO = {plant_info_json};
const GRID_LINE = {grid_line_json};
const CEMENT_BLOCKS = {cement_blocks_json};
const TRACKS = {tracks_json};
const RASTERS = {rasters_json};
const FLOOR_DEPTH_M = {floor_depth_m};
const BOUNDS = {bounds_json};
const CLASS_LABEL = {class_label_json};
const DEFAULT_VISIBLE = {default_visible_json};
const STATS = {stats_json};

function decodeF32(b64) {{
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const view = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) view[i] = bin.charCodeAt(i);
  return new Float32Array(buf);
}}
function decodeU32(b64) {{
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const view = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) view[i] = bin.charCodeAt(i);
  return new Uint32Array(buf);
}}

const scene = new THREE.Scene();
scene.fog = new THREE.FogExp2(0x0b141c, 0.0018);
scene.background = new THREE.Color(0x0b141c);

const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.05, 6000);
const renderer = new THREE.WebGLRenderer({{antialias: true}});
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.setPixelRatio(window.devicePixelRatio || 1);
document.getElementById('scene').appendChild(renderer.domElement);

const controls = new THREE.OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;

scene.add(new THREE.AmbientLight(0x3b6b80, 0.75));
const sun = new THREE.DirectionalLight(0xdff3ff, 1.0);
sun.position.set(60, 140, 80);
scene.add(sun);
const upGlow = new THREE.PointLight(0x1f8fd9, 0.7, 500);
upGlow.position.set(0, 20, 0);
scene.add(upGlow);
const rim = new THREE.PointLight(0x7fe8ff, 0.5, 400);
rim.position.set(-80, 40, -80);
scene.add(rim);

// BOUNDS is fitted to the kelp data itself, not the (much wider)
// seabed_texture region — a cube sized to the latter would dwarf the kelp
// it's meant to contain, which is exactly what made it unnoticeable before.
const centreE = (BOUNDS[0] + BOUNDS[1]) / 2, centreN = (BOUNDS[2] + BOUNDS[3]) / 2;
const spanE = BOUNDS[1] - BOUNDS[0], spanN = BOUNDS[3] - BOUNDS[2];
const horizSpan = Math.max(spanE, spanN, 10);

const world = new THREE.Group();
scene.add(world);
world.position.set(-centreE, 0, -centreN);

// -- point clouds, one per class ------------------------------------------
const pointsByClass = {{}};
for (const [cls, layer] of Object.entries(KELP_LAYERS)) {{
  if (layer.count === 0) continue;
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(decodeF32(layer.positions_b64), 3));
  const mat = new THREE.PointsMaterial({{size: 0.12, color: layer.colour, transparent: true,
    opacity: cls === 'seabed_texture' ? 0.25 : 0.55}});
  const pts = new THREE.Points(geom, mat);
  pts.visible = DEFAULT_VISIBLE.includes(cls);
  world.add(pts);
  pointsByClass[cls] = pts;
}}

// -- confirmed plants: one merged tube mesh, a ring of triangles around
// every branch segment at the farm's assumed stem radius — "group the line
// segments together ... create circular rings around like a tube going all
// the way up the branch" — rather than a 1px line with no real thickness.
let stemTubes = null;
if (TUBE_MESH.count > 0) {{
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(decodeF32(TUBE_MESH.positions_b64), 3));
  geom.setIndex(new THREE.BufferAttribute(decodeU32(TUBE_MESH.indices_b64), 1));
  geom.computeVertexNormals();
  const mat = new THREE.MeshStandardMaterial({{color: 0x3fb950, roughness: 0.6, metalness: 0.05,
    side: THREE.DoubleSide}});
  stemTubes = new THREE.Mesh(geom, mat);
  world.add(stemTubes);
}}

// -- unconfirmed plants stay as thin lines: a secondary, dimmed-by-default
// layer, not worth the same tube treatment -------------------------------
let unconfirmedLines = null;
if (UNCONFIRMED_EDGES.count > 0) {{
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(decodeF32(UNCONFIRMED_EDGES.positions_b64), 3));
  const mat = new THREE.LineBasicMaterial({{color: 0x4a6a2e, transparent: true, opacity: 0.4}});
  unconfirmedLines = new THREE.LineSegments(geom, mat);
  unconfirmedLines.visible = false;
  world.add(unconfirmedLines);
}}

// -- the boat's own GPS track, one line per recording (never joined across
// recordings — that gap is the boat not sailing, not a straight line) -----
const trackGroup = new THREE.Group();
const trackMat = new THREE.LineBasicMaterial({{color: 0x79b9cd, transparent: true, opacity: 0.85}});
for (const tr of TRACKS) {{
  if (tr.count === 0) continue;
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(decodeF32(tr.positions_b64), 3));
  trackGroup.add(new THREE.LineSegments(geom, trackMat));
}}
world.add(trackGroup);

// -- click-to-inspect: nearest confirmed plant's height ---------------------
const plantKeys = Object.keys(PLANT_INFO);
const plantXYZ = new Float32Array(plantKeys.length * 3);
plantKeys.forEach((k, i) => {{
  const p = PLANT_INFO[k];
  plantXYZ[i * 3] = p.e; plantXYZ[i * 3 + 1] = -p.depth; plantXYZ[i * 3 + 2] = p.n;
}});
const tooltip = document.getElementById('tooltip');
renderer.domElement.addEventListener('click', (ev) => {{
  if (!plantKeys.length) return;
  const mouse = new THREE.Vector2(
    (ev.clientX / window.innerWidth) * 2 - 1, -(ev.clientY / window.innerHeight) * 2 + 1);
  const ray = new THREE.Raycaster();
  ray.setFromCamera(mouse, camera);
  const origin = ray.ray.origin.clone().sub(world.position);
  let best = -1, bestDist = 1.5;
  for (let i = 0; i < plantKeys.length; i++) {{
    const p = new THREE.Vector3(plantXYZ[i * 3], plantXYZ[i * 3 + 1], plantXYZ[i * 3 + 2]);
    const toPoint = p.clone().sub(origin);
    const t = toPoint.dot(ray.ray.direction);
    if (t < 0) continue;
    const closest = origin.clone().add(ray.ray.direction.clone().multiplyScalar(t));
    const d = closest.distanceTo(p);
    if (d < bestDist) {{ bestDist = d; best = i; }}
  }}
  if (best === -1) {{ tooltip.style.display = 'none'; return; }}
  const info = PLANT_INFO[plantKeys[best]];
  tooltip.style.display = 'block';
  tooltip.style.left = (ev.clientX + 12) + 'px';
  tooltip.style.top = (ev.clientY + 12) + 'px';
  tooltip.innerHTML = `<b>${{info.length_m.toFixed(2)}} m</b> tall &middot; ${{info.n_points}} pts, ${{info.n_pings}} pings`;
}});

// -- cement blocks as actual 3D shapes, not points -------------------------
const blockGroup = new THREE.Group();
const blockGeom = new THREE.DodecahedronGeometry(0.35, 0);
const blockMat = new THREE.MeshStandardMaterial({{color: 0xa8a8a0, roughness: 0.85, metalness: 0.05}});
for (const b of CEMENT_BLOCKS) {{
  const mesh = new THREE.Mesh(blockGeom, blockMat);
  mesh.position.set(b.e, -b.depth, b.n);
  mesh.scale.setScalar(Math.max(0.6, Math.min(2.0, b.footprint_m / 1.0)));
  blockGroup.add(mesh);
}}
world.add(blockGroup);

// -- inferred mooring-line reference (not a sonar detection) ---------------
let gridLine = null;
if (GRID_LINE) {{
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(decodeF32(GRID_LINE.positions_b64), 3));
  const mat = new THREE.LineDashedMaterial({{color: 0xd29922, dashSize: 0.6, gapSize: 0.35, linewidth: 1}});
  gridLine = new THREE.Line(geom, mat);
  gridLine.computeLineDistances();
  world.add(gridLine);
}}

// -- seabed floor + grid ----------------------------------------------------
const floorMat = new THREE.MeshStandardMaterial({{color: 0x4a3a24, roughness: 0.95, side: THREE.DoubleSide}});
const floor = new THREE.Mesh(new THREE.PlaneGeometry(horizSpan * 1.5, horizSpan * 1.5, 1, 1), floorMat);
floor.rotation.x = -Math.PI / 2;
// positioned at (centreE, y, centreN) in world-local space, not (0, y, 0) —
// world's own position already carries (-centreE, 0, -centreN), so a child
// placed at local (0, y, 0) would land FLOOR_DEPTH_M thousands of metres
// from the kelp cloud's actual centre instead of coinciding with it. This
// was the entire "no cube visible" bug: it was rendering, just ~5.5 km away.
floor.position.set(centreE, -FLOOR_DEPTH_M, centreN);
world.add(floor);
const floorGrid = new THREE.GridHelper(horizSpan * 1.5, 20, 0x5f93ab, 0x1a2730);
floorGrid.position.set(centreE, -FLOOR_DEPTH_M + 0.02, centreN);
world.add(floorGrid);

// -- the water cube: sized to the kelp data, a solid-looking glass block,
// bright edges, viewed from outside — the "sea-water sandbox" centrepiece -
// Grouped on its own so the whole "blue water thing" (box + edges + wave
// surface) toggles as one unit, separately from the seabed floor/grid.
const waterGroup = new THREE.Group();
world.add(waterGroup);

const waterMat = new THREE.MeshPhysicalMaterial({{
  color: 0x1f6f9c, transparent: true, opacity: 0.14, roughness: 0.1, metalness: 0.0,
  clearcoat: 0.8, clearcoatRoughness: 0.15, side: THREE.DoubleSide, depthWrite: false,
}});
const cubeSpan = horizSpan * 1.15;
const waterGeom = new THREE.BoxGeometry(cubeSpan, FLOOR_DEPTH_M * 1.05, cubeSpan);
const water = new THREE.Mesh(waterGeom, waterMat);
water.position.set(centreE, -FLOOR_DEPTH_M * 0.525, centreN);
waterGroup.add(water);
const edgeGeom = new THREE.EdgesGeometry(waterGeom);
const waterEdges = new THREE.LineSegments(edgeGeom,
  new THREE.LineBasicMaterial({{color: 0x8fe3ff, transparent: true, opacity: 0.95}}));
waterEdges.position.copy(water.position);
waterGroup.add(waterEdges);
const waterEdgesGlow = new THREE.LineSegments(edgeGeom,
  new THREE.LineBasicMaterial({{color: 0x2fc3e0, transparent: true, opacity: 0.3}}));
waterEdgesGlow.position.copy(water.position);
waterEdgesGlow.scale.setScalar(1.006);
waterGroup.add(waterEdgesGlow);

// -- an animated, low-poly, faceted sea surface at the cube's own top ------
const surfSegs = 16;
const surfGeom = new THREE.PlaneGeometry(cubeSpan, cubeSpan, surfSegs, surfSegs);
const surfMat = new THREE.MeshPhysicalMaterial({{
  color: 0x39d0ea, transparent: true, opacity: 0.55, roughness: 0.08, clearcoat: 1.0,
  clearcoatRoughness: 0.05, side: THREE.DoubleSide, depthWrite: false, flatShading: true,
}});
const surface = new THREE.Mesh(surfGeom, surfMat);
surface.rotation.x = -Math.PI / 2;
surface.position.set(centreE, 0.01, centreN);
waterGroup.add(surface);
const basePos = surfGeom.attributes.position.array.slice();
const waveAmp = Math.max(0.1, Math.min(0.4, horizSpan * 0.006));

// -- raster overlays, height-slidable --------------------------------------
const rasterMeshes = [];
RASTERS.forEach((r, i) => {{
  const tex = new THREE.TextureLoader().load(r.data_uri);
  const w = r.bounds_en[1] - r.bounds_en[0], h = r.bounds_en[3] - r.bounds_en[2];
  const geom = new THREE.PlaneGeometry(w, h);
  const mat = new THREE.MeshBasicMaterial({{map: tex, transparent: true, opacity: 0.9, side: THREE.DoubleSide}});
  const mesh = new THREE.Mesh(geom, mat);
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.set((r.bounds_en[0] + r.bounds_en[1]) / 2, 0, (r.bounds_en[2] + r.bounds_en[3]) / 2);
  mesh.visible = false;
  world.add(mesh);
  rasterMeshes.push(mesh);
}});

camera.position.set(cubeSpan * 0.85, FLOOR_DEPTH_M * 1.3 + cubeSpan * 0.4, cubeSpan * 1.05);
controls.target.set(0, -FLOOR_DEPTH_M * 0.4, 0);
controls.update();

// -- UI ----------------------------------------------------------------
const sizeSlider = document.getElementById('size');
const sizeVal = document.getElementById('size-val');
function applySize() {{
  const s = parseFloat(sizeSlider.value);
  sizeVal.textContent = s.toFixed(1);
  for (const pts of Object.values(pointsByClass)) pts.material.size = 0.12 * s;
}}
sizeSlider.oninput = applySize;
applySize();

const rasterDepthSlider = document.getElementById('raster-depth');
const rasterDepthVal = document.getElementById('raster-depth-val');
function applyRasterDepth() {{
  const d = parseFloat(rasterDepthSlider.value);
  rasterDepthVal.textContent = d.toFixed(1);
  for (const m of rasterMeshes) m.position.y = -d;
}}
rasterDepthSlider.oninput = applyRasterDepth;
applyRasterDepth();

const rasterOpacitySlider = document.getElementById('raster-opacity');
const rasterOpacityVal = document.getElementById('raster-opacity-val');
function applyRasterOpacity() {{
  const o = parseFloat(rasterOpacitySlider.value);
  rasterOpacityVal.textContent = o.toFixed(2);
  for (const m of rasterMeshes) m.material.opacity = o;
}}
rasterOpacitySlider.oninput = applyRasterOpacity;
applyRasterOpacity();

const rasterToggles = document.getElementById('raster-toggles');
RASTERS.forEach((r, i) => {{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<input type="checkbox"> <span>${{r.name}}</span>`;
  row.querySelector('input').onchange = (e) => {{ rasterMeshes[i].visible = e.target.checked; }};
  rasterToggles.appendChild(row);
}});

const legend = document.getElementById('legend');
for (const [cls, layer] of Object.entries(KELP_LAYERS)) {{
  if (layer.count === 0) continue;
  const colourHex = '#' + layer.colour.toString(16).padStart(6, '0');
  const row = document.createElement('div');
  row.className = 'row';
  if (!DEFAULT_VISIBLE.includes(cls)) row.classList.add('dim');
  row.innerHTML = `<span class="swatch" style="background:${{colourHex}}"></span>` +
                  `<span>${{CLASS_LABEL[cls] || cls}}</span><span class="count">${{layer.count.toLocaleString()}}</span>`;
  row.onclick = () => {{
    const shown = !pointsByClass[cls].visible;
    pointsByClass[cls].visible = shown;
    row.classList.toggle('dim', !shown);
  }};
  legend.appendChild(row);
}}
if (stemTubes) {{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:#3fb950"></span>` +
                  `<span>Plant stems (confirmed, tube)</span><span class="count">${{TUBE_MESH.count.toLocaleString()}}</span>`;
  row.onclick = () => {{ stemTubes.visible = !stemTubes.visible; row.classList.toggle('dim', !stemTubes.visible); }};
  legend.appendChild(row);
}}
if (unconfirmedLines) {{
  const row = document.createElement('div');
  row.className = 'row dim';
  row.innerHTML = `<span class="swatch" style="background:#4a6a2e"></span>` +
                  `<span>Plant lines (unconfirmed)</span><span class="count">${{UNCONFIRMED_EDGES.count.toLocaleString()}}</span>`;
  row.onclick = () => {{ unconfirmedLines.visible = !unconfirmedLines.visible; row.classList.toggle('dim', !unconfirmedLines.visible); }};
  legend.appendChild(row);
}}
{{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:#a8a8a0"></span>` +
                  `<span>Cement blocks</span><span class="count">${{CEMENT_BLOCKS.length}}</span>`;
  row.onclick = () => {{ blockGroup.visible = !blockGroup.visible; row.classList.toggle('dim', !blockGroup.visible); }};
  legend.appendChild(row);
}}
{{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:#79b9cd"></span>` +
                  `<span>Boat GPS track</span><span class="count">${{TRACKS.reduce((s,t)=>s+t.count,0).toLocaleString()}}</span>`;
  row.onclick = () => {{ trackGroup.visible = !trackGroup.visible; row.classList.toggle('dim', !trackGroup.visible); }};
  legend.appendChild(row);
}}
if (gridLine) {{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:#d29922"></span>` +
                  `<span>Mooring line — inferred, not detected</span>`;
  row.onclick = () => {{ gridLine.visible = !gridLine.visible; row.classList.toggle('dim', !gridLine.visible); }};
  legend.appendChild(row);
}}
{{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:#2fc3e0"></span>` +
                  `<span>Water volume (cube + surface)</span>`;
  row.onclick = () => {{ waterGroup.visible = !waterGroup.visible; row.classList.toggle('dim', !waterGroup.visible); }};
  legend.appendChild(row);
}}

const statsEl = document.getElementById('stats');
for (const [label, value, cls] of STATS) {{
  const row = document.createElement('div');
  row.className = 'stat-row';
  row.innerHTML = `<span class="label">${{label}}</span><span class="value${{cls ? ' ' + cls : ''}}">${{value}}</span>`;
  statsEl.appendChild(row);
}}

window.addEventListener('resize', () => {{
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
}});

let t = 0;
function animate() {{
  requestAnimationFrame(animate);
  t += 0.01;
  const posAttr = surfGeom.attributes.position;
  for (let i = 0; i < posAttr.count; i++) {{
    const x = basePos[i * 3], y = basePos[i * 3 + 1];
    posAttr.array[i * 3 + 2] = Math.sin(x * 0.22 + t) * waveAmp + Math.cos(y * 0.18 - t * 0.75) * waveAmp * 0.8;
  }}
  posAttr.needsUpdate = true;
  surfGeom.computeVertexNormals();
  controls.update();
  renderer.render(scene, camera);
}}
animate();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", required=True)
    ap.add_argument("--results-dir", default=os.path.join(REPO, "mission_results"))
    ap.add_argument("--tif-dir", default=None, help="folder of georeferenced orthophotos (EPSG:4326)")
    ap.add_argument("--tif", action="append", default=[], help="a single raster; repeatable")
    ap.add_argument("--out", default=None, help="default: mission_results/<date>/segmented/viewer3d.html")
    ap.add_argument("--stem-radius-m", type=float, default=0.07,
                     help="assumed kelp stem radius for the tube mesh (default 0.07 m — not measured, "
                          "this sonar cannot resolve cm-scale stem width; pass the real figure if known)")
    ap.add_argument("--stem-sides", type=int, default=6, help="sides per tube ring (default 6)")
    args = ap.parse_args()

    date_dir = os.path.join(args.results_dir, args.date)
    segmented_dir = os.path.join(date_dir, "segmented")
    out_path = args.out or os.path.join(segmented_dir, "viewer3d.html")

    rows = load_structures(os.path.join(segmented_dir, "classified_structures.csv"))
    edges = load_edges(os.path.join(segmented_dir, "kelp_tree_edges.csv"))
    summary_path = os.path.join(segmented_dir, "summary.json")
    summary = json.load(open(summary_path, encoding="utf-8")) if os.path.exists(summary_path) else {}

    kelp_points = load_points_csv(os.path.join(segmented_dir, "kelp_points.csv"))
    seabed_texture = load_points_csv(os.path.join(segmented_dir, "seabed_texture_points.csv"))

    confirmed_ids = {r["cluster_id"] for r in rows if r["class"] == "kelp" and r["confirmed"] == "True"}
    kelp_conf_mask = np.isin(kelp_points["cluster_id"], [float(x) for x in confirmed_ids]) \
        if len(kelp_points["cluster_id"]) else np.zeros(0, dtype=bool)

    kelp_layers = {}
    for name, data, colour in [
        ("kelp_confirmed", {k: v[kelp_conf_mask] for k, v in kelp_points.items()}, CLASS_COLOUR_HEX["kelp_confirmed"]),
        ("kelp_unconfirmed", {k: v[~kelp_conf_mask] for k, v in kelp_points.items()},
         CLASS_COLOUR_HEX["kelp_unconfirmed"]),
        ("seabed_texture", seabed_texture, CLASS_COLOUR_HEX["seabed_texture"]),
    ]:
        kelp_layers[name] = layer_payload(data["east_m"], data["north_m"], data["depth_m"], colour)
        print(f"{name}: {kelp_layers[name]['count']} points")

    tube_mesh = tube_mesh_payload(edges, rows, args.stem_radius_m, args.stem_sides)
    unconfirmed_edges = unconfirmed_edges_payload(edges, rows)
    print(f"stem tubes: {tube_mesh['count']} edges, {tube_mesh.get('vertex_count', 0)} vertices "
          f"(radius {args.stem_radius_m} m, {args.stem_sides} sides); "
          f"{unconfirmed_edges['count']} unconfirmed edges as lines")
    plant_info = plant_info_payload(rows)

    cement_blocks = cement_blocks_payload(rows)
    print(f"cement blocks: {len(cement_blocks)}")
    grid_line = inferred_grid_line(cement_blocks, rows)

    tracks = load_tracks(date_dir)
    print(f"GPS tracks: {len(tracks)} recording(s), {sum(t['count'] for t in tracks)} segments")

    # Fit the cube/world framing to the kelp data specifically — sizing it
    # to seabed_texture's much wider (and mostly kelp-free) footprint was
    # what made the cube effectively invisible relative to the kelp cloud.
    if not len(kelp_points["east_m"]):
        raise SystemExit("no kelp points found — run scripts/segment_structures.py first")
    bounds = [float(kelp_points["east_m"].min()), float(kelp_points["east_m"].max()),
              float(kelp_points["north_m"].min()), float(kelp_points["north_m"].max())]
    # The 97th-percentile depth clipped the deepest ~3% of kelp points —
    # including the rooted base of several tall, genuinely-connected plants
    # (confirmed by checking classified_structures.csv directly: their roots
    # measure within the confirmation threshold of the *local* seabed, but
    # sat below this flat floor plane, which then occluded the connecting
    # tube and made a correctly-rooted plant's upper portion look like a
    # disconnected floating tuft — a rendering artifact, not a data error).
    # The true maximum (plus a small margin) can't clip anything real.
    deepest = [kelp_points["depth_m"].max()]
    if len(seabed_texture["depth_m"]):
        deepest.append(seabed_texture["depth_m"].max())
    floor_depth = float(max(deepest)) + 0.3

    tif_paths = list(args.tif)
    if args.tif_dir:
        tif_paths += sorted(glob.glob(os.path.join(args.tif_dir, "*.tif")))
    rasters = []
    for p in tif_paths:
        print(f"reading raster {p}")
        rasters.append(raster_info(p))
    rasters.sort(key=lambda r: (r["bounds_en"][1] - r["bounds_en"][0]) * (r["bounds_en"][3] - r["bounds_en"][2]))

    kelp_summary = summary.get("kelp", {})
    stats = [
        ["Confirmed kelp plants", f"{kelp_summary.get('confirmed_plant_count', 0):,}", "ok"],
        ["Holdfast cells (total)", f"{kelp_summary.get('all_holdfast_cells', 0):,}", None],
        ["Cement blocks (candidate)", f"{len(cement_blocks):,}", None],
        ["Netting / mooring grid", "not detected", "warn"],
        ["Median plant height", f"{(kelp_summary.get('confirmed_length_m') or {}).get('median', '—')} m", None],
        ["GPS track points", f"{sum(t['count'] for t in tracks) + len(tracks):,}", None],
    ]

    method_html = (
        "Each confirmed plant is one holdfast-scale grid cell (an assumed planting spacing — fixed, "
        "not density-based, because density-based clustering percolated the dense canopy into one "
        "blob in two earlier attempts). Its points are binned into depth layers and connected to the "
        "nearest cluster in the nearest non-empty layer below — bridging sonar-sampling gaps so one "
        "plant reads as one connected line, branching wherever a layer actually splits (giant kelp "
        "really does grow several stipes off one holdfast). Cement blocks: compact raised patches in "
        "the seabed cloud. The net/mooring grid was <b>not found</b> in the sonar data (tried two "
        "ways; see segment_structures.py) — the dashed line is a modelled reference between detected "
        "anchors, not a detection."
    )

    html = PAGE_TEMPLATE.format(
        title=f"ASKET 3D — {args.date}",
        floor_depth_m=round(floor_depth, 2),
        kelp_layers_json=json.dumps(kelp_layers),
        tube_mesh_json=json.dumps(tube_mesh),
        unconfirmed_edges_json=json.dumps(unconfirmed_edges),
        plant_info_json=json.dumps(plant_info),
        grid_line_json=json.dumps(grid_line),
        cement_blocks_json=json.dumps(cement_blocks),
        tracks_json=json.dumps(tracks),
        rasters_json=json.dumps(rasters),
        bounds_json=json.dumps(bounds),
        class_label_json=json.dumps(CLASS_LABEL),
        default_visible_json=json.dumps(list(DEFAULT_VISIBLE)),
        stats_json=json.dumps(stats),
        method_html=method_html,
    )
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"\nwrote {out_path} ({len(html) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
