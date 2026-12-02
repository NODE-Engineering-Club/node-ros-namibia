#!/usr/bin/env python3
"""Build a single self-contained HTML page to look at one mission's segmented
structures (scripts/segment_structures.py's output) against the route plan
and every georeferenced drone orthophoto in a folder.

This is a *data* viewer, not a finished visualization: a Leaflet map with the
rasters, the route, and the classified points, so the processing can be
checked before anyone designs what the real viewer should look like. Colours
match scripts/segment_structures.py's CLASS_COLOUR.

Everything is embedded inline (each raster as a base64 PNG, the points and
route as inline GeoJSON) so the page opens directly from disk — no local
server, no fetch()-from-file:// problems. With several full-resolution
orthophotos embedded this page can run to tens of MB and take a few seconds
to open; that trade is deliberate for a zero-setup local file.

Usage:
  python3 scripts/build_viewer.py --date 2026-11-28 \\
      --tif-dir "C:/Users/you/Downloads/L_plots_20261106/L_plots_20261106" \\
      --route "Navigation mission/Navigation_away_shore_(-20 to 0).geojson"
"""
from __future__ import annotations

import argparse
import base64
import csv
import glob
import io
import json
import os

import numpy as np
import rasterio
from PIL import Image

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLASS_COLOUR_HEX = {
    "kelp": "#228b22",
    "net": "#1e90ff",
    "cement_block": "#787878",
}
CLASS_LABEL = {
    "kelp": "Kelp (candidate)",
    "net": "Net module (candidate)",
    "cement_block": "Cement block / anchor (candidate)",
}


def raster_info(tif_path: str) -> dict:
    with rasterio.open(tif_path) as ds:
        if ds.crs is None or ds.crs.to_epsg() != 4326:
            raise SystemExit(
                f"{tif_path}: CRS is {ds.crs}, not EPSG:4326 — this script assumes every "
                "raster is already in lat/lon; reproject it first if not."
            )
        arr = ds.read()  # (bands, h, w)
        bounds = ds.bounds
    if arr.shape[0] >= 3:
        rgb = np.moveaxis(arr[:3], 0, -1)
    else:
        rgb = np.repeat(np.moveaxis(arr[:1], 0, -1), 3, axis=-1)
    img = Image.fromarray(rgb, mode="RGB")
    # Downscale anything very large: this is a background reference layer,
    # not the data being analysed, and keeping every embedded raster at full
    # drone resolution is what turns "a few MB" into "a few hundred".
    MAX_DIM = 2000
    if max(img.size) > MAX_DIM:
        scale = MAX_DIM / max(img.size)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "name": os.path.basename(tif_path),
        "data_uri": data_uri,
        "bounds_wgs84": (bounds.left, bounds.bottom, bounds.right, bounds.top),
        "leaflet_bounds": [[bounds.bottom, bounds.left], [bounds.top, bounds.right]],
    }


def bbox_intersects(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def overlap_report(rasters: list[dict], route_bbox: tuple) -> str:
    lines = ["Raster overlap (bounding-box test):"]
    for i in range(len(rasters)):
        for j in range(i + 1, len(rasters)):
            a, b = rasters[i], rasters[j]
            ov = bbox_intersects(a["bounds_wgs84"], b["bounds_wgs84"])
            lines.append(f"  {a['name']} <-> {b['name']}: {'OVERLAP' if ov else 'no overlap'}")
    lines.append("vs the route's survey area:")
    for r in rasters:
        ov = bbox_intersects(r["bounds_wgs84"], route_bbox)
        lines.append(f"  {r['name']}: {'overlaps the route' if ov else 'does not overlap the route'}")
    return "\n".join(lines)


def route_to_geojson(route_path: str) -> tuple[dict, tuple]:
    with open(route_path, encoding="utf-8") as fh:
        doc = json.load(fh)
    coords = []
    for feat in doc.get("features", []):
        geom = feat.get("geometry", {})
        props = feat.get("properties", {})
        if geom.get("type") == "Point":
            x = props.get("co-ordinatesx", geom["coordinates"][0])
            y = props.get("co-ordinatesy", geom["coordinates"][1])
            coords.append((float(x), float(y), props.get("id")))
    coords.sort(key=lambda c: int(c[2]) if c[2] is not None else 0)
    xs, ys = [c[0] for c in coords], [c[1] for c in coords]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    line = {
        "type": "Feature",
        "properties": {"name": os.path.basename(route_path)},
        "geometry": {"type": "LineString", "coordinates": [[c[0], c[1]] for c in coords]},
    }
    return {"type": "FeatureCollection", "features": [line]}, bbox


def structures_to_geojson(segmented_dir: str) -> dict:
    path = os.path.join(segmented_dir, "classified_structures.csv")
    features = []
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            features.append({
                "type": "Feature",
                "properties": {k: v for k, v in row.items()},
                "geometry": {"type": "Point", "coordinates": [float(row["lon"]), float(row["lat"])]},
            })
    return {"type": "FeatureCollection", "features": features}


PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  body {{ margin: 0; background: #0f172a; color: #f1f5f9; font-family: system-ui, sans-serif; }}
  #map {{ position: absolute; inset: 0; }}
  .panel {{
    position: absolute; top: 12px; right: 12px; z-index: 1000; background: rgba(15,23,42,0.92);
    border: 1px solid #334155; border-radius: 8px; padding: 12px 14px; font-size: 13px; max-width: 300px;
    max-height: 90vh; overflow-y: auto;
  }}
  .panel h3 {{ margin: 0 0 8px; font-size: 14px; }}
  .row {{ display: flex; align-items: center; gap: 8px; margin: 3px 0; cursor: pointer; }}
  .swatch {{ width: 12px; height: 12px; border-radius: 3px; flex: none; }}
  .count {{ margin-left: auto; color: #94a3b8; }}
  .dim {{ opacity: 0.35; }}
  .meta {{ margin-top: 10px; padding-top: 8px; border-top: 1px solid #334155; color: #94a3b8; font-size: 11px;
           white-space: pre-wrap; }}
  .leaflet-popup-content {{ font-size: 12px; }}
</style>
</head>
<body>
<div id="map"></div>
<div class="panel">
  <h3>{title}</h3>
  <div id="legend"></div>
  <div id="raster-toggles"></div>
  <div class="meta">{overlap_report}

Classification is a first-pass geometric heuristic over sonar echoes — no
acoustic ground truth. See segmented/README.md.</div>
</div>
<script>
const RASTERS = {rasters_json};
const ROUTE_GEOJSON = {route_geojson_json};
const STRUCTURES_GEOJSON = {structures_geojson_json};
const CLASS_COLOUR = {class_colour_json};
const CLASS_LABEL = {class_label_json};

const map = L.map('map', {{preferCanvas: true}});
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
  maxZoom: 21, maxNativeZoom: 19, attribution: '&copy; OpenStreetMap',
}}).addTo(map);

let fitBounds = null;
const rasterToggles = document.getElementById('raster-toggles');
RASTERS.forEach((r, i) => {{
  const layer = L.imageOverlay(r.data_uri, r.bounds, {{opacity: 0.85}});
  if (i === 0) {{ layer.addTo(map); fitBounds = L.latLngBounds(r.bounds); }}
  else fitBounds.extend(r.bounds);

  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<input type="checkbox" ${{i === 0 ? 'checked' : ''}}> <span>${{r.name}}</span>`;
  const checkbox = row.querySelector('input');
  checkbox.onchange = () => {{ if (checkbox.checked) layer.addTo(map); else map.removeLayer(layer); }};
  rasterToggles.appendChild(row);
}});

L.geoJSON(ROUTE_GEOJSON, {{
  style: {{color: 'red', weight: 3, dashArray: '6 6'}},
}}).bindTooltip('Planned route (manual reference line)').addTo(map);

const renderer = L.canvas({{padding: 0.5}});  // thousands of points: canvas, not one SVG node each
const classLayers = {{}};
for (const cls of Object.keys(CLASS_COLOUR)) classLayers[cls] = L.layerGroup();

let counts = {{}};
L.geoJSON(STRUCTURES_GEOJSON, {{
  pointToLayer: (feature, latlng) => {{
    const cls = feature.properties['class'];
    const colour = CLASS_COLOUR[cls] || '#999';
    const radius = cls === 'net' ? 6 : 4;
    return L.circleMarker(latlng, {{
      renderer, radius, color: colour, fillColor: colour, fillOpacity: 0.85, weight: 1,
    }});
  }},
  onEachFeature: (feature, layer) => {{
    const p = feature.properties;
    const cls = p['class'];
    counts[cls] = (counts[cls] || 0) + 1;
    layer.on('click', () => {{
      const lines = [
        `<b>${{CLASS_LABEL[cls] || cls}}</b>`,
        `recording: ${{p.recording}} / cluster ${{p.cluster_id}}`,
        p.length_m ? `length: ${{p.length_m}} m` : null,
        `footprint: ${{p.footprint_m}} m, vertical extent: ${{p.vert_extent_m}} m`,
        `height above local surface: ${{p.height_above_seabed_m}} m`,
        `depth: ${{p.depth_top_m}}-${{p.depth_bottom_m}} m`,
        `points: ${{p.n_points}}${{p.n_pings ? ', pings: ' + p.n_pings : ''}}`,
        `<i>${{p.note}}</i>`,
      ].filter(Boolean);
      layer.bindPopup(lines.join('<br>')).openPopup();
    }});
    classLayers[cls].addLayer(layer);
  }},
}});

const legend = document.getElementById('legend');
for (const cls of Object.keys(CLASS_COLOUR)) {{
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = `<span class="swatch" style="background:${{CLASS_COLOUR[cls]}}"></span>` +
                  `<span>${{CLASS_LABEL[cls] || cls}}</span><span class="count">${{counts[cls] || 0}}</span>`;
  let shown = true;
  row.onclick = () => {{
    shown = !shown;
    row.classList.toggle('dim', !shown);
    if (shown) classLayers[cls].addTo(map); else map.removeLayer(classLayers[cls]);
  }};
  legend.appendChild(row);
  classLayers[cls].addTo(map);
}}

map.fitBounds(fitBounds);
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", required=True)
    ap.add_argument("--tif", action="append", default=[], help="a georeferenced orthophoto (EPSG:4326); repeatable")
    ap.add_argument("--tif-dir", default=None, help="a folder: every *.tif in it is added as a toggleable layer")
    ap.add_argument("--route", required=True, help="the mission's waypoint .geojson")
    ap.add_argument("--results-dir", default=os.path.join(REPO, "mission_results"))
    ap.add_argument("--out", default=None, help="default: mission_results/<date>/segmented/viewer.html")
    args = ap.parse_args()

    tif_paths = list(args.tif)
    if args.tif_dir:
        tif_paths += sorted(glob.glob(os.path.join(args.tif_dir, "*.tif")))
    if not tif_paths:
        raise SystemExit("no rasters given — pass --tif (repeatable) and/or --tif-dir")

    segmented_dir = os.path.join(args.results_dir, args.date, "segmented")
    out_path = args.out or os.path.join(segmented_dir, "viewer.html")

    rasters = []
    for p in tif_paths:
        print(f"reading raster {p}")
        rasters.append(raster_info(p))
    # smallest-footprint (most detailed) first in the layer list, so the
    # page opens showing a plot tile rather than the whole-area overview
    rasters.sort(key=lambda r: (r["bounds_wgs84"][2] - r["bounds_wgs84"][0])
                 * (r["bounds_wgs84"][3] - r["bounds_wgs84"][1]))

    route_geojson, route_bbox = route_to_geojson(args.route)
    structures_geojson = structures_to_geojson(segmented_dir)
    print(f"route points: {len(route_geojson['features'][0]['geometry']['coordinates'])}")
    print(f"structure clusters: {len(structures_geojson['features'])}")

    report = overlap_report(rasters, route_bbox)
    print("\n" + report)

    html = PAGE_TEMPLATE.format(
        title=f"ASKET segmented structures — {args.date}",
        overlap_report=report,
        rasters_json=json.dumps([
            {"name": r["name"], "data_uri": r["data_uri"], "bounds": r["leaflet_bounds"]} for r in rasters
        ]),
        route_geojson_json=json.dumps(route_geojson),
        structures_geojson_json=json.dumps(structures_geojson),
        class_colour_json=json.dumps(CLASS_COLOUR_HEX),
        class_label_json=json.dumps(CLASS_LABEL),
    )
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"\nwrote {out_path} ({len(html) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
