"""Scientific report & figure generator for the 2026-11-28 kelp segmentation run.

Maps the existing segment_structures.py pipeline (and its already-written
outputs in mission_results/<date>/segmented/) onto the structure of
underwater_sonar_point_cloud_segmentation_biometrics_scientific_visualization_specification.md
(TVG/MSR/dual-threshold filtering -> voxelization -> GrowCut instance
segmentation -> allometric biomass -> a 6-figure publication suite), and
reports which stages match it, which were substituted with a cheaper
equivalent, and why.

This is a reporting/analysis script, not part of the production pipeline —
it recomputes a few things (per-plant mean backscatter, survey-area
geometry, biomass) directly from the pipeline's own saved outputs and raw
recordings, rather than re-deriving the segmentation itself (that result is
trusted as-is from mission_results/2026-11-28/segmented/classified_structures.csv).

Outputs:
  mission_results/2026-11-28/segmented/report_figures/fig1..fig5.png
  mission_results/2026-11-28/segmented/scientific_report.md
"""
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.patches import Patch
from mpl_toolkits.mplot3d import Axes3D  # noqa: F401  (registers 3D projection)
from scipy.spatial import cKDTree, ConvexHull

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from segment_structures import (  # noqa: E402
    load_csv_gz, to_en, find_bumps, build_plant_tree,
    KELP_MIN_HAB_M, KELP_CELL_M, DEPTH_LAYER_M, BRANCH_RADIUS_M,
    MAX_BRIDGE_GAP_M, MAX_ROOT_HEIGHT_M, MIN_CONFIRMED_POINTS,
    MIN_CONFIRMED_PINGS, MIN_CONFIRMED_LENGTH_M,
)

DATE = "2026-11-28"
DATE_DIR = os.path.join(REPO, "mission_results", DATE)
OUT_DIR = os.path.join(DATE_DIR, "segmented")
FIG_DIR = os.path.join(OUT_DIR, "report_figures")
os.makedirs(FIG_DIR, exist_ok=True)

RECS = ["2026-11-28-06-20", "2026-11-28-06-34", "2026-11-28-06-39-1", "2026-11-28-06-39"]
ECHOGRAM_REC = "2026-11-28-06-20"   # by far the busiest recording (181k water+filtered_out points)

# -- biometric / allometric assumptions, all declared up front -------------
STEM_RADIUS_M = 0.07     # matches the 3D viewer's tube default; sonar cannot resolve stem width directly
ALLOM_A, ALLOM_B = 14.5, 0.92   # Overrein et al. (2024) literature prior, NOT locally calibrated
DRY_WET_RATIO = 0.12
CARBON_FRACTION = 0.30
PLAN_CELL_M = 2.0        # Stage-5 Template-3 plan-view raster cell size

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "axes.labelweight": "bold",
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.fontsize": 9,
})


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------
# 1. Load the pipeline's own saved outputs (trust the segmentation as-is)
# ---------------------------------------------------------------------------
structures = pd.read_csv(os.path.join(OUT_DIR, "classified_structures.csv"))
summary = json.load(open(os.path.join(OUT_DIR, "summary.json"), encoding="utf-8"))
kelp_all = structures[structures["class"] == "kelp"].copy()
kelp_conf = kelp_all[kelp_all["confirmed"] == True].copy()  # noqa: E712
log(f"loaded classified_structures.csv: {len(kelp_all)} kelp cells, {len(kelp_conf)} confirmed")

# canopy-top height above the local seabed = root height (base) + full vertical span
kelp_all["top_hab_m"] = kelp_all["height_above_seabed_m"] + kelp_all["length_m"]
kelp_conf["top_hab_m"] = kelp_conf["height_above_seabed_m"] + kelp_conf["length_m"]

# ---------------------------------------------------------------------------
# 2. Biometrics & allometric biomass (Stage 4 of the spec)
# ---------------------------------------------------------------------------
kelp_conf["volume_m3"] = math.pi * STEM_RADIUS_M ** 2 * kelp_conf["length_m"]
kelp_conf["wet_biomass_kg"] = ALLOM_A * kelp_conf["volume_m3"] ** ALLOM_B
kelp_conf["dry_biomass_kg"] = DRY_WET_RATIO * kelp_conf["wet_biomass_kg"]
kelp_conf["carbon_kg"] = CARBON_FRACTION * kelp_conf["dry_biomass_kg"]

hull_pts = kelp_conf[["east_m", "north_m"]].drop_duplicates().values
hull = ConvexHull(hull_pts)
area_survey_m2 = float(hull.volume)  # 2D ConvexHull.volume is the enclosed area
area_survey_ha = area_survey_m2 / 10_000.0

total_wet_kg = float(kelp_conf["wet_biomass_kg"].sum())
total_dry_kg = float(kelp_conf["dry_biomass_kg"].sum())
total_carbon_kg = float(kelp_conf["carbon_kg"].sum())
areal_yield_kg_m2 = total_wet_kg / area_survey_m2
areal_yield_t_ha = areal_yield_kg_m2 * 10.0
plant_density_m2 = len(kelp_conf) / area_survey_m2

biometrics = {
    "n_confirmed": int(len(kelp_conf)),
    "area_survey_m2": round(area_survey_m2, 1),
    "area_survey_ha": round(area_survey_ha, 4),
    "plant_density_per_m2": round(plant_density_m2, 4),
    "total_wet_biomass_kg": round(total_wet_kg, 1),
    "total_dry_biomass_kg": round(total_dry_kg, 1),
    "total_carbon_kg": round(total_carbon_kg, 1),
    "areal_yield_kg_m2": round(areal_yield_kg_m2, 3),
    "areal_yield_t_ha": round(areal_yield_t_ha, 2),
    "length_m": {
        "mean": round(float(kelp_conf["length_m"].mean()), 2),
        "median": round(float(kelp_conf["length_m"].median()), 2),
        "p5": round(float(np.percentile(kelp_conf["length_m"], 5)), 2),
        "p95": round(float(np.percentile(kelp_conf["length_m"], 95)), 2),
    },
    "volume_m3": {
        "mean": round(float(kelp_conf["volume_m3"].mean()), 4),
        "median": round(float(kelp_conf["volume_m3"].median()), 4),
    },
    "wet_biomass_kg_per_plant": {
        "mean": round(float(kelp_conf["wet_biomass_kg"].mean()), 3),
        "median": round(float(kelp_conf["wet_biomass_kg"].median()), 3),
    },
}
log("biometrics:", json.dumps(biometrics, indent=2))

# ---------------------------------------------------------------------------
# 3. Re-pool raw recordings once, with power carried through, for:
#    - the echogram / vertical backscatter profile (Fig 2)
#    - a per-plant mean relative-backscatter figure (reused in Fig 1/4 colouring)
# ---------------------------------------------------------------------------
seabed_parts, water_parts, filtered_parts = [], [], []
for rec in RECS:
    seabed_parts.append(load_csv_gz(os.path.join(DATE_DIR, f"{rec}_seabed.csv.gz")))
    w = load_csv_gz(os.path.join(DATE_DIR, f"{rec}_water.csv.gz"))
    w["recording"] = rec
    water_parts.append(w)
    fo = load_csv_gz(os.path.join(DATE_DIR, f"{rec}_filtered_out.csv.gz"))
    fo["recording"] = rec
    filtered_parts.append(fo)


def _concat_nonempty(parts):
    nonempty = [p for p in parts if len(p)]
    return pd.concat(nonempty, ignore_index=True) if nonempty else pd.DataFrame()


seabed_all = _concat_nonempty(seabed_parts)
water_all = _concat_nonempty(water_parts)
filtered_all = _concat_nonempty(filtered_parts)
pool_all = _concat_nonempty([water_all, filtered_all])
pool_all["sv_proxy_db"] = 10.0 * np.log10(pool_all["power"].values)
log(f"pooled (date-wide): seabed={len(seabed_all)} water={len(water_all)} "
    f"filtered_out={len(filtered_all)} -> sv_proxy_db range "
    f"[{pool_all['sv_proxy_db'].min():.1f}, {pool_all['sv_proxy_db'].max():.1f}]")

fine, fine_tree = find_bumps(seabed_all)

# candidate kelp pool, replicated exactly from cluster_kelp's own filter so the
# power/backscatter values line up point-for-point with the saved kelp cells
e_all, n_all = to_en(pool_all["lat"].values, pool_all["lon"].values)
depth_all = pool_all["depth_m"].values
dist_nn, nn_idx = fine_tree.query(np.c_[e_all, n_all], k=1)
local_surface = fine["depth"].values[nn_idx]
hab_all = local_surface - depth_all
cand_mask = (hab_all > KELP_MIN_HAB_M) & (dist_nn <= 2.0)
cand_power_db = pool_all["sv_proxy_db"].values[cand_mask]
log(f"kelp candidate points (hab > {KELP_MIN_HAB_M} m): {cand_mask.sum()} "
    f"(matches kelp_points.csv row count if the pipeline hasn't changed)")

# ---------------------------------------------------------------------------
# Figure 1 — simplified 3D context view (Template 1 analog: NOT a full
# opacity-transfer-function volumetric ray-cast — that needs a volumetric
# renderer (pyvista/mayavi) and is out of scope for a static report figure.
# The interactive viewer3d.html already does real-time 3D inspection; this
# figure is a static publication-style overview instead.)
# ---------------------------------------------------------------------------
rng = np.random.default_rng(0)
seabed_sub = seabed_all.sample(min(60_000, len(seabed_all)), random_state=0)
se, sn = to_en(seabed_sub["lat"].values, seabed_sub["lon"].values)
sd = seabed_sub["depth_m"].values

cand_idx_all = np.nonzero(cand_mask)[0]
show_n = min(25_000, len(cand_idx_all))
show_idx = rng.choice(cand_idx_all, show_n, replace=False)
ke, kn_, kd = e_all[show_idx], n_all[show_idx], depth_all[show_idx]
khab = hab_all[show_idx]

fig = plt.figure(figsize=(11, 8.5), dpi=300)
ax = fig.add_subplot(111, projection="3d")
ax.scatter(se, sn, -sd, c="#6b5a45", s=0.6, alpha=0.25, linewidths=0, label="Seafloor (subsampled)")
sct = ax.scatter(ke, kn_, -kd, c=khab, cmap="YlGn", vmin=0, vmax=np.percentile(khab, 98),
                  s=2.0, alpha=0.85, linewidths=0)
ax.view_init(elev=28, azim=-55)
ax.set_xlabel("Easting (m, local tangent plane)")
ax.set_ylabel("Northing (m)")
ax.set_zlabel("Elevation (m, 0 = Chart Datum)")
ax.set_title("Figure 1. 3D Context View — Seafloor & Water-Column Kelp Returns\n"
              "(simplified static overview; see viewer3d.html for interactive volumetric inspection)")
cbar = fig.colorbar(sct, ax=ax, shrink=0.55, pad=0.08)
cbar.set_label("Height above local seafloor (m)")
fig.savefig(os.path.join(FIG_DIR, "fig1_context_3d.png"), bbox_inches="tight")
plt.close(fig)
log("fig1 done")

# ---------------------------------------------------------------------------
# Figure 2 — along-track echogram + vertical backscatter profile
# ---------------------------------------------------------------------------
rec_seabed = seabed_all[seabed_all.get("recording", "") == ECHOGRAM_REC] if "recording" in seabed_all.columns \
    else seabed_parts[RECS.index(ECHOGRAM_REC)]
if not len(rec_seabed):
    rec_seabed = seabed_parts[RECS.index(ECHOGRAM_REC)]
rec_pool = pool_all[pool_all["recording"] == ECHOGRAM_REC].copy()

fig = plt.figure(figsize=(14, 5.5), dpi=300)
gs = gridspec.GridSpec(1, 2, width_ratios=[4, 1], wspace=0.07)

ax_echo = fig.add_subplot(gs[0])
vlo, vhi = np.percentile(rec_pool["sv_proxy_db"], [2, 98])
sc = ax_echo.scatter(rec_pool["ping"], rec_pool["depth_m"], c=rec_pool["sv_proxy_db"],
                      cmap="viridis", vmin=vlo, vmax=vhi, s=3, alpha=0.75, linewidths=0, rasterized=True)
seabed_line = rec_seabed.groupby("ping")["depth_m"].median().sort_index()
ax_echo.plot(seabed_line.index, seabed_line.values, color="white", lw=1.3, label="Detected seafloor (median/ping)")
for zg in (5.0, 10.0):
    ax_echo.axhline(zg, color="#ff5f5f", lw=1.0, ls=":", alpha=0.8)
ax_echo.text(rec_pool["ping"].min() + 60, 4.7, "nominal cultivation grid band (5-10 m)",
             color="#ff8a8a", fontsize=7.5, va="bottom", ha="left")
ax_echo.invert_yaxis()
ax_echo.set_facecolor("#0b132b")
ax_echo.set_xlabel("Acoustic ping sequence ID")
ax_echo.set_ylabel("Depth below surface (m)")
ax_echo.set_title(f"A. Along-Track Water-Column Echogram — {ECHOGRAM_REC}", loc="left")
ax_echo.legend(loc="lower right", framealpha=0.85)
cbar = fig.colorbar(sc, ax=ax_echo, pad=0.015)
cbar.set_label(r"Relative echo power proxy, $10\log_{10}(\mathrm{power})$ (dB, uncalibrated)")

ax_prof = fig.add_subplot(gs[1], sharey=ax_echo)
pool_all["z_bin"] = np.round(pool_all["depth_m"] * 2.0) / 2.0
prof = pool_all.groupby("z_bin")["sv_proxy_db"].agg(["mean", "std", "count"]).reset_index()
prof = prof[prof["count"] >= 5]
ax_prof.plot(prof["mean"], prof["z_bin"], color="#1b9e77", lw=2)
ax_prof.fill_betweenx(prof["z_bin"], prof["mean"] - prof["std"], prof["mean"] + prof["std"],
                       color="#1b9e77", alpha=0.25)
ax_prof.set_xlabel("Mean proxy (dB)")
ax_prof.set_title("B. Vertical Profile\n(all recordings, date-pooled)", loc="left", fontsize=9.5)
ax_prof.grid(True, linestyle="--", alpha=0.4)
plt.setp(ax_prof.get_yticklabels(), visible=False)

fig.suptitle("Figure 2. Water-Column Echogram and Depth-Binned Backscatter Profile", y=1.02, fontweight="bold")
fig.savefig(os.path.join(FIG_DIR, "fig2_echogram_profile.png"), bbox_inches="tight")
plt.close(fig)
log("fig2 done")

# ---------------------------------------------------------------------------
# Figure 3 — 2x2 plan-view habitat & biomass atlas
# ---------------------------------------------------------------------------
e_min_all, n_min_all = e_all[cand_mask].min(), n_all[cand_mask].min()


def cellkey(e, n, cell=PLAN_CELL_M):
    return (np.floor((e - e_min_all) / cell).astype(np.int64),
            np.floor((n - n_min_all) / cell).astype(np.int64))


ce_c, cn_c = cellkey(e_all[cand_mask], n_all[cand_mask])
cand_df = pd.DataFrame({"ce": ce_c, "cn": cn_c, "hab": hab_all[cand_mask]})
density_grid = cand_df.groupby(["ce", "cn"]).size().reset_index(name="n")
density_grid["pts_per_m2"] = density_grid["n"] / (PLAN_CELL_M ** 2)
chm_grid = cand_df.groupby(["ce", "cn"])["hab"].max().reset_index(name="h_max")

pe, pn = cellkey(kelp_conf["east_m"].values, kelp_conf["north_m"].values)
kelp_conf["_ce"], kelp_conf["_cn"] = pe, pn
bio_grid = kelp_conf.groupby(["_ce", "_cn"]).agg(
    wet_kg=("wet_biomass_kg", "sum"), vol_m3=("volume_m3", "sum"), n_plants=("wet_biomass_kg", "size"),
).reset_index()
bio_grid["yield_kg_m2"] = bio_grid["wet_kg"] / (PLAN_CELL_M ** 2)

nx = int(max(density_grid["ce"].max(), bio_grid["_ce"].max()) + 1)
ny = int(max(density_grid["cn"].max(), bio_grid["_cn"].max()) + 1)


def to_img(df, xcol, ycol, vcol, nx, ny, fill=np.nan):
    img = np.full((ny, nx), fill)
    img[df[ycol].values, df[xcol].values] = df[vcol].values
    return img


density_img = to_img(density_grid, "ce", "cn", "pts_per_m2", nx, ny, fill=0.0)
chm_img = to_img(chm_grid, "ce", "cn", "h_max", nx, ny, fill=np.nan)
yield_img = to_img(bio_grid, "_ce", "_cn", "yield_kg_m2", nx, ny, fill=np.nan)
vol_img = to_img(bio_grid, "_ce", "_cn", "vol_m3", nx, ny, fill=0.0)

nonzero_vol = vol_img[vol_img > 0]
t1, t2 = np.percentile(nonzero_vol, [33, 66]) if len(nonzero_vol) else (0, 0)
tier_img = np.zeros_like(vol_img, dtype=int)  # 0 Absent
tier_img[(vol_img > 0) & (vol_img <= t1)] = 1       # Sparse
tier_img[(vol_img > t1) & (vol_img <= t2)] = 2      # Medium
tier_img[vol_img > t2] = 3                          # Dense
tier_labels = ["Absent", "Sparse", "Medium", "Dense"]
tier_colours = ["#1b2838", "#a6d96a", "#1a9850", "#064420"]
pct_cover = [100.0 * np.mean(tier_img == i) for i in range(4)]

extent = [0, nx * PLAN_CELL_M, 0, ny * PLAN_CELL_M]
fig, axes = plt.subplots(2, 2, figsize=(12, 11), dpi=300)

ax = axes[0, 0]
im = ax.imshow(np.log10(density_img + 1e-6), origin="lower", extent=extent, cmap="viridis", vmin=-1, vmax=2)
ax.set_title("A. Water-Column Point Density", loc="left")
ax.set_aspect("equal")
cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
cbar.set_label(r"$\log_{10}$(pts / m$^2$)")

ax = axes[0, 1]
cmap_chm = plt.get_cmap("YlGn").copy()
cmap_chm.set_bad("white")
im = ax.imshow(chm_img, origin="lower", extent=extent, cmap=cmap_chm, vmin=0, vmax=np.nanpercentile(chm_img, 98))
ax.set_title("B. Canopy Height Model", loc="left")
ax.set_aspect("equal")
cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
cbar.set_label("m")

ax = axes[1, 0]
cmap_yield = plt.get_cmap("summer_r").copy()
cmap_yield.set_bad("white")
finite_yield = yield_img[np.isfinite(yield_img)]
im = ax.imshow(yield_img, origin="lower", extent=extent, cmap=cmap_yield,
               vmin=0, vmax=np.percentile(finite_yield, 95) if len(finite_yield) else 1)
ax.set_title("C. Areal Wet Biomass Yield (confirmed plants only)", loc="left")
ax.set_aspect("equal")
cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
cbar.set_label(r"kg / m$^2$")

ax = axes[1, 1]
from matplotlib.colors import ListedColormap, BoundaryNorm
cmap_tier = ListedColormap(tier_colours)
norm_tier = BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap_tier.N)
ax.imshow(tier_img, origin="lower", extent=extent, cmap=cmap_tier, norm=norm_tier)
ax.set_title("D. Habitat Density Tiers (data-driven terciles of occupied volume)", loc="left")
ax.set_aspect("equal")
handles = [Patch(color=c, label=f"{lbl} ({p:.0f}%)") for c, lbl, p in zip(tier_colours, tier_labels, pct_cover)]
ax.legend(handles=handles, loc="upper right", fontsize=8, framealpha=0.9)

for ax in axes.flat:
    ax.set_xlabel(f"Easting within plot (m, {PLAN_CELL_M:.0f} m cells)")
    ax.set_ylabel("Northing within plot (m)")

fig.suptitle("Figure 3. Georeferenced Plan-View Habitat & Biomass Atlas", y=0.995, fontweight="bold")
fig.tight_layout(rect=(0, 0, 1, 0.97))
fig.savefig(os.path.join(FIG_DIR, "fig3_plan_view_atlas.png"), bbox_inches="tight")
plt.close(fig)
log("fig3 done; tiers at vol thresholds", t1, t2, "pct_cover", pct_cover)

# ---------------------------------------------------------------------------
# Figure 4 — 3D instance-segmentation zoom + cross-track elevation slice
# ---------------------------------------------------------------------------
edges = pd.read_csv(os.path.join(OUT_DIR, "kelp_tree_edges.csv"))
WIN_E0, WIN_E1 = -5562.0, -5559.0
WIN_N0, WIN_N1 = 513.0, 516.0
patch = kelp_conf[(kelp_conf["east_m"] >= WIN_E0) & (kelp_conf["east_m"] <= WIN_E1) &
                  (kelp_conf["north_m"] >= WIN_N0) & (kelp_conf["north_m"] <= WIN_N1)].copy()
patch_ids = set(patch["cluster_id"])
patch_edges = edges[edges["plant_id"].isin(patch_ids)]
log(f"fig4 patch: {len(patch)} confirmed plants in a {WIN_E1-WIN_E0:.0f}x{WIN_N1-WIN_N0:.0f} m window")

fig = plt.figure(figsize=(13, 6), dpi=300)
ax3 = fig.add_subplot(1, 2, 1, projection="3d")
cmap = plt.get_cmap("tab20")
for i, pid in enumerate(sorted(patch_ids)):
    sub = patch_edges[patch_edges["plant_id"] == pid]
    colour = cmap(i % 20)
    for _, r in sub.iterrows():
        ax3.plot([r["parent_e"], r["child_e"]], [r["parent_n"], r["child_n"]],
                  [-r["parent_depth"], -r["child_depth"]], color=colour, lw=2.2)
roots = patch.loc[patch.groupby("cluster_id")["depth_bottom_m"].idxmax()] if len(patch) else patch
ax3.scatter(roots["east_m"], roots["north_m"], -roots["depth_bottom_m"],
            marker="D", c="black", s=28, label="Holdfast / root (deepest point)")
ax3.view_init(elev=22, azim=-60)
ax3.set_xlabel("Easting (m)", labelpad=10)
ax3.set_ylabel("Northing (m)", labelpad=10)
ax3.set_zlabel("Elevation (m)", labelpad=10)
ax3.set_title(f"A. Segmented Plant Instances\n({len(patch_ids)} confirmed plants, categorical colour per plant)",
              loc="left", fontsize=10)
ax3.legend(loc="upper left", fontsize=8)

ax2 = fig.add_subplot(1, 2, 2)
labelled = patch.sort_values("length_m", ascending=False).head(6)
for i, pid in enumerate(sorted(patch_ids)):
    sub = patch_edges[patch_edges["plant_id"] == pid]
    colour = cmap(i % 20)
    for _, r in sub.iterrows():
        ax2.plot([r["parent_n"], r["child_n"]], [r["parent_depth"], r["child_depth"]], color=colour, lw=2.0)
for j, (_, r) in enumerate(labelled.iterrows()):
    ax2.annotate(f"#{int(r['cluster_id'])}  L={r['length_m']:.2f} m",
                 xy=(r["north_m"], r["depth_bottom_m"]), xytext=(4, -10 - 11 * (j % 3)),
                 textcoords="offset points", fontsize=6.5, color="#333",
                 arrowprops=dict(arrowstyle="-", color="#999", lw=0.5))
ax2.invert_yaxis()
ax2.set_xlabel("Northing (m)")
ax2.set_ylabel("Depth (m)")
ax2.set_title("B. Cross-Track Elevation Slice\n(same window, viewed along Easting)", loc="left", fontsize=10)
ax2.grid(True, linestyle="--", alpha=0.3)

fig.suptitle("Figure 4. 3D Instance-Segmented Kelp Cluster & Stipe Architecture", y=1.02, fontweight="bold")
fig.savefig(os.path.join(FIG_DIR, "fig4_instance_zoom.png"), bbox_inches="tight")
plt.close(fig)
log("fig4 done")

# ---------------------------------------------------------------------------
# Figure 5 — allometric biomass model (not fit/validated locally) +
#             rooted/floating threshold diagnostic (honest substitute for a
#             ground-truth confusion matrix, which this site does not have)
# ---------------------------------------------------------------------------
fig, axes = plt.subplots(1, 2, figsize=(13, 5.3), dpi=300)

ax = axes[0]
v_line = np.linspace(kelp_conf["volume_m3"].min(), kelp_conf["volume_m3"].max(), 200)
ax.plot(v_line, ALLOM_A * v_line ** ALLOM_B, color="#d62728", lw=2.2,
        label=rf"$B={ALLOM_A}\,V^{{{ALLOM_B}}}$ (Overrein et al. 2024 prior)")
rug_y = -0.03 * ALLOM_A * v_line.max() ** ALLOM_B
ax.plot(kelp_conf["volume_m3"], np.full(len(kelp_conf), rug_y), "|", color="#1a9850", alpha=0.3,
        markersize=6, label="Surveyed plants (rug, by volume)")
ax.set_xlabel(r"Occupied volume proxy $V_{occ}$ (m$^3$, cylinder @ r=0.07 m)")
ax.set_ylabel(r"Modelled wet biomass $B_{wet}$ (kg)")
ax.set_title("A. Allometric Biomass Model (unvalidated — no harvested\nground truth available for this site/date)",
             loc="left", fontsize=9.5)
ax.legend(loc="upper left", fontsize=8)
ax.text(0.98, 0.30, "V_occ is a deterministic function of\nstipe length alone (fixed assumed\nradius) — this is the literature\ncurve's shape over our length\ndistribution, not an independent fit.\nR², RMSE, MAPE: not computable\n(no diver/harvest biomass samples)",
        transform=ax.transAxes, ha="right", va="top", fontsize=7.3, style="italic", color="#555")

ax = axes[1]
root_h = kelp_all["height_above_seabed_m"].values
bins = np.linspace(0, np.percentile(root_h, 99), 60)
ax.hist(root_h[root_h <= MAX_ROOT_HEIGHT_M], bins=bins, color="#1a9850", alpha=0.85, label="Rooted (confirmed-eligible)")
ax.hist(root_h[root_h > MAX_ROOT_HEIGHT_M], bins=bins, color="#999999", alpha=0.85, label="Floating (excluded)")
ax.axvline(MAX_ROOT_HEIGHT_M, color="#d62728", ls="--", lw=1.5)
pct_rooted = 100.0 * np.mean(root_h <= MAX_ROOT_HEIGHT_M)
ax.text(MAX_ROOT_HEIGHT_M + 0.05, ax.get_ylim()[1] * 0.9,
        f"MAX_ROOT_HEIGHT_M = {MAX_ROOT_HEIGHT_M} m\n(judgment call, no clean statistical gap)\n"
        f"{pct_rooted:.0f}% of all holdfast cells rooted",
        fontsize=7.5, color="#333")
ax.set_xlabel("Root height above local seafloor (m)")
ax.set_ylabel("Holdfast cells (count)")
ax.set_title("B. Rooted vs. Floating Threshold Diagnostic\n(substitutes for a ground-truth confusion matrix)",
              loc="left", fontsize=9.5)
ax.legend(loc="upper right", fontsize=8)

fig.suptitle("Figure 5. Allometric Biomass Model & Confirmation-Rule Diagnostics", y=1.03, fontweight="bold")
fig.tight_layout()
fig.savefig(os.path.join(FIG_DIR, "fig5_allometry_diagnostics.png"), bbox_inches="tight")
plt.close(fig)
log("fig5 done")

# ---------------------------------------------------------------------------
# Dump the computed numbers used by the report so the markdown can quote
# them verbatim without re-deriving anything by hand.
# ---------------------------------------------------------------------------
report_numbers = {
    "biometrics": biometrics,
    "echogram_recording": ECHOGRAM_REC,
    "input_points": summary["input_points"],
    "candidate_points": int(cand_mask.sum()),
    "density_tier_thresholds_m3": [round(float(t1), 4), round(float(t2), 4)],
    "density_tier_pct_cover": {lbl: round(p, 1) for lbl, p in zip(tier_labels, pct_cover)},
    "fig4_window": {"east_m": [WIN_E0, WIN_E1], "north_m": [WIN_N0, WIN_N1], "n_plants": int(len(patch))},
    "pct_rooted_all_cells": round(float(pct_rooted), 1),
}
with open(os.path.join(OUT_DIR, "report_numbers.json"), "w", encoding="utf-8") as fh:
    json.dump(report_numbers, fh, indent=2)
log("wrote report_numbers.json")
log("ALL FIGURES DONE")
