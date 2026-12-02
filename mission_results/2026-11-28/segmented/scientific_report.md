# Underwater Sonar Point-Cloud Segmentation, Biometrics & Scientific Visualization — 2026-11-28 Shearwater Bay Survey

**Target system:** Cerulean Sonar Omniscan 3D (450 kHz), ASKET 2.0 ASV
**Target species & site:** Giant kelp (*Macrocystis pyrifera*), Shearwater Bay, Lüderitz, Namibia
**Survey date / recordings:** 2026-11-28 — 4 recordings, ~16.6 minutes combined bottom time, 3,884,861 seabed returns
**Measured seabed depth at this site:** 9.61–12.64 m (median 11.31 m) — not the 6–16 m assumed in the general specification this report follows; see §1.
**Document purpose:** Reports the actual methodology, calculations and figures produced for this survey date, mapped explicitly onto the structure of `underwater_sonar_point_cloud_segmentation_biometrics_scientific_visualization_specification.md` (the reference pipeline: TVG/MSR/dual-threshold filtering → voxelization → `GrowCut` instance segmentation → allometric biomass → a 6-figure publication suite). Every stage below states what was actually run, with real numbers from this date, and is explicit about where the implementation matches that specification and where it substitutes a different method — and why.

---

## Executive summary

| Metric | Value |
|---|---:|
| Confirmed individual kelp plants | **3,331** |
| All holdfast cells (incl. unconfirmed / floating) | 27,104 |
| Confirmed-plant stipe length — median (p5–p95) | 1.11 m (0.37–3.55 m) |
| Confirmed-plant stipe length — max | 10.75 m |
| Survey footprint (convex hull of confirmed plants) | 1.033 ha (10,331 m²) |
| Plant density | 0.322 plants/m² ≈ 3,224 plants/ha |
| Modelled total wet biomass | 1,433 kg |
| Modelled total dry biomass | 172.0 kg |
| Modelled carbon stock | 51.6 kg C |
| Areal wet-biomass yield | 0.139 kg/m² = 1.39 t/ha |
| Cement block (candidate) detections | 7 (mostly single-point; see §4) |
| Mooring/net grid | **Not detected** — see `README.md` and §4 |

Every biomass figure in this table rests on an **unvalidated literature allometric prior** (Overrein et al., 2024) applied to a **geometric volume proxy**, not a measured one (fixed assumed stem radius — sonar cannot resolve stem diameter at this range). Treat biomass/carbon numbers as an order-of-magnitude illustration of the method, not a calibrated yield estimate — see §5 and Figure 5A.

---

## 1. Data contract — what we actually have, vs. what the specification assumes

The specification's Stage-1 input schema assumes `backscatter_db`, `slant_range`, and `beam_angle` per point, enabling a fully calibrated TVG/absorption correction (§2.1 of the spec). **Our actual exported schema does not carry these fields.** Every `_seabed.csv.gz` / `_water.csv.gz` / `_filtered_out.csv.gz` file produced by `process_mission.py` has exactly:

| Column | Units | Present here? |
|---|---|---|
| `lat`, `lon` | deg (WGS84) | yes |
| `depth_m` | m, positive down | yes |
| `power` | raw/processed echo magnitude (linear, instrument units) | yes — **not calibrated dB, no TVG/absorption applied** |
| `ping` | int, ping sequence ID | yes |
| `utc_ms` | GNSS-disciplined UTC | yes |
| `backscatter_db` | calibrated $S_v$ | **not available** |
| `slant_range`, `beam_angle` | m, deg | **not available** |

Consequence: Stage 1's slant-range TVG/absorption compensation (spec §2.1) and Minimum-Slant-Range sidelobe masking by beam geometry (spec §2.2) **cannot be computed as specified** — there is no stored slant range or beam angle to do it with. Everywhere below that the spec calls for calibrated $S_v$ (dB re 1 m⁻¹), this report instead uses a **relative echo-power proxy**:

$$S_{v,\text{proxy}} = 10\log_{10}(\text{power})$$

which is monotonic with true backscatter strength but carries no absolute reference, no range compensation, and is not comparable across different sonar gain settings. It is used only for relative within-survey comparisons (echogram texture, vertical profile shape, Figure 1/2) — never as an input to geometry, segmentation, or biomass, which are depth/position-only and unaffected by this.

Coordinates are carried in a local tangent-plane projection (metres East/North from a fixed home point at `HOME_LAT=-26.6405465, HOME_LON=15.1588228`, scaled by `cos(HOME_LAT)` for longitude) rather than formal UTM — equivalent to UTM Zone 33S at this location to well under 1% distortion over the ~150 m extent of this survey, but not literally re-projected.

---

## 2. Stage 1 analog: what filtering was actually applied

The spec's Stage 1 is four ordered filters: TVG/absorption normalization, MSR sidelobe masking, dual statistical amplitude thresholding ($T_s$, $T_p$), and a 3D neighborhood speckle filter. The pipeline that actually produced this date's data (`process_mission.py`, run earlier in this project, not re-run for this report) uses one combined filter, `seabed_filter()`:

1. **Per-ping statistics.** For each ping, the median depth and inter-quartile spread of its returns are computed; a ping whose returns fill the water column (IQR > 2.0 m — aeration, turns, the sonar head breaking the surface) is dropped outright.
2. **Running seabed estimate.** The seabed at each ping is the running median of the surviving per-ping medians over a ±25-ping window.
3. **Band retention.** A point is kept as *seabed* only if it is within `band_m = 1.0 m` of that running seabed estimate **and** deeper than `min_depth_m = 1.0 m`. Everything else — surface, kelp canopy, fish, and deeper multipath ghosts — becomes `filtered_out`.

This plays the same role as the spec's MSR + dual-threshold stages (separating seafloor from water-column-and-clutter) but with one band-width parameter instead of four, and it does not distinguish biological returns (kelp) from clutter at this stage — that separation happens later, geometrically, in §4.

**What this date's numbers show about that filter:**

| Pool | Points (date-wide, 4 recordings) |
|---|---:|
| `seabed` (kept) | 3,884,861 |
| `water_column` (clearly above the 1 m seabed band) | 1,480 |
| `filtered_out` (rejected, either side of the band) | 239,415 |

`filtered_out` is **162× larger** than `water_column`. This is expected, not a bug: `water_column` only catches points far enough from the seabed that the ±1 m band filter is confident they are not seafloor, while most real kelp — especially the lower stipe, within a metre or two of the holdfast — sits close enough to the seabed's own noise band that the filter rejects it as "seabed-adjacent clutter" rather than confidently calling it seabed. That is precisely why kelp segmentation (§4) pools **both** `water_column` and `filtered_out` rather than trusting this filter's seabed/not-seabed label as a kelp/not-kelp label — see Figure 2A, where a visible band of returns sits a few metres *below* the detected seafloor line in places: those are `filtered_out` multipath ghosts, and the candidate-selection step in §4 re-checks every point's actual height above the local seabed surface, independently of which pool it came from, so none of that sub-seabed material can be miscounted as a plant.

---

## 3. Stage 2 analog: vertical normalization (no formal voxel grid)

**Height above seafloor.** Rather than a single 1 m regular-grid seabed DEM (spec §3.1), the local seabed surface is built at two resolutions from the combined seabed cloud: a fine 0.3 m median-depth grid (`FINE_CELL_M`) used for the actual height-above-seafloor lookup, and a coarse 3 m grid used only to find cement-block/seabed-texture relief (§4's non-kelp classes). For every water-column/filtered-out candidate point:

$$H_{\text{ASF}} = Z_{\text{seafloor,fine}}(E, N) - Z$$

via nearest-neighbour lookup against the fine grid (capped at 2 m lookup distance — points farther than that from any seabed sample are dropped rather than extrapolated). A point only becomes a kelp *candidate* if $H_{\text{ASF}} > 0.4\,\text{m}$ (`KELP_MIN_HAB_M`).

**Voxelization.** The spec's isotropic 0.15 m voxel grid with per-voxel density/backscatter/energy-weight fields (§3.2) — feeding its `GrowCut` seed detection — was **not implemented**. Instead:
- A **fixed 0.5 m horizontal holdfast grid** (`KELP_CELL_M`) bins candidates into assumed-planting-spacing cells — deliberately *not* density-based (see §4 for why).
- Within each cell, candidates are binned into **0.3 m depth layers** (`DEPTH_LAYER_M`) from the seabed upward, and within a layer, points within 0.15 m of each other (`BRANCH_RADIUS_M`) are treated as one stipe position.

This is a coarser, cheaper substitute for the spec's dense 3D voxel field — it carries no acoustic-energy weighting and no Gaussian-smoothed density field — but it is what actually drives segmentation below.

---

## 4. Stage 3 analog: instance segmentation (grid + depth-layered tree, not `GrowCut`)

`GrowCut` region propagation (spec §4.2) was **not implemented**. What was used instead, and why, is a 3-step method arrived at after two failed attempts on this exact data:

1. **A horizontal grid, one cluster per cell** over-counted (14,507 "plants") and could not represent a slanted frond, since a flat cell has no way to tell one slanted blade from two unrelated echoes at different heights.
2. **A 3D proximity graph** (connected components by radius in (E, N, depth)) fixed the slant problem, but the densest canopy **percolated into single blobs of thousands of points** regardless of radius choice — the same failure mode DBSCAN has at this point density. Recursively re-splitting those blobs to a radius floor under-counted *length* instead: sparse sonar sampling leaves real gaps along a frond, so a plant with no detections for a stretch of its height came back as several disconnected stubs.
3. **This date's actual method — holdfast-grid + depth-layered tree:** candidates are binned onto the fixed 0.5 m grid (immune to percolation by construction, since a fixed grid cannot merge regardless of density), then within each cell, built into an explicit tree: each 0.3 m depth layer's stipe-position cluster(s) connect to the **nearest cluster in the nearest non-empty layer below**, bridging real sonar-sampling gaps — but **only up to 0.75 m** (`MAX_BRIDGE_GAP_M`). A gap wider than that is not bridged, splitting one cell into separate reported plants instead of drawing one tube across a distance the data does not support. (Measured on this date: without this cap, 11.6% of edges already exceeded 1 m, with one single edge spanning 10.6 m — effectively claiming one unbroken detection across a plant's entire height.) A union-find pass over the accepted edges then separates each cell into its connected sub-trees.

A tree only counts as a **confirmed plant** if it clears $\geq 3$ points, $\geq 2$ pings, $\geq 0.3\,\text{m}$ base-to-tip length, **and** its own deepest point ("root") sits within 1.5 m of the local seabed (`MAX_ROOT_HEIGHT_M`). That last rule exists because the gap-cap above has a side effect: the *upper* half of a split cell is its own tree, rooted at whatever its own lowest point happens to be — which can be well clear of the seabed, i.e. a fragment with nothing detected below it, not a plant. Height-above-seabed has **no clean statistical gap** between "rooted" and "floating" on this date (Figure 5B) — it decays smoothly — so 1.5 m is a documented judgment call, not a measured threshold; **~40% of all 27,104 holdfast cells pass this rooted test**, and only rooted cells that also clear the point/ping/length rules above count toward the headline 3,331.

Branching (a cell reporting more than one root) is treated as plausible biology, not an artifact: giant kelp has a single holdfast with 3–7 stipes typically branching off it close to the base, each then rising mostly unbranched — consistent with what Figure 4A shows for several of the 25 plants in its zoomed window. A cell with multiple roots is not distinguishable here from two separate plants that happen to share a holdfast cell.

**Non-kelp classes (cement block / seabed texture / mooring grid)** use the coarse-vs-fine seabed relief described in §3, clustered by DBSCAN on footprint — this part does loosely resemble a density-based segmentation step, applied only to the (much smaller, static) seabed relief cloud rather than the dense water column. Result on this date: **7 cement-block candidates**, 5 of which are single-point detections (footprint defaulted to 0.3 m) and only 2 have more than one supporting point — treat these as weak leads, not confirmed structures. **No net or mooring grid was detected** under either of two tested hypotheses (a net lying on the seabed, and a net suspended at the farm's nominal 5–10 m cultivation depth) — both checked against real evidence (seabed relief statistics and raw echograms) and rejected; see the companion `README.md` for the full evidence trail. The 3D viewer (`viewer3d.html`) draws an explicitly-labelled *inferred* line between detected anchors, never presented as a detection.

**2.5D cross-validation (spec §4.4)** — comparing the 3D segmentation against an independent drone-derived canopy mask via IoU — was **not performed**: no classified drone canopy mask exists for this plot (only raw orthophotos, used as a visual overlay in the 3D viewer, not as ground truth).

---

## 5. Stage 4 analog: biometrics & allometric biomass

Per confirmed plant, from `classified_structures.csv`:

| Quantity | Formula used | Source of each term |
|---|---|---|
| Stipe length $L_m$ | `depth_bottom_m − depth_top_m` (already stored) | real: bottom/top of the plant's own gap-capped tree |
| Occupied volume proxy $V_{occ,m}$ | $\pi\, r_{\text{stem}}^2\, L_m$, $r_{\text{stem}}=0.07\,\text{m}$ | **assumed** cylinder — sonar cannot resolve stem diameter; 0.07 m is the midpoint of the 5–10 cm range given for this farm, matching the 3D viewer's tube default |
| Wet biomass $B_{wet,m}$ | $14.5\, V_{occ,m}^{0.92}$ | **literature prior** (Overrein et al., 2024) — not locally calibrated |
| Dry biomass $B_{dry,m}$ | $0.12\, B_{wet,m}$ | literature ratio |
| Carbon $C_{seq,m}$ | $0.30\, B_{dry,m}$ | literature fraction |

**Because $V_{occ}$ is a deterministic function of $L_m$ alone** (fixed assumed radius), every plant's modelled biomass is just a monotonic re-expression of its measured length — Figure 5A's curve is the literature formula's *shape* applied across this survey's real length distribution, not an independent calibration; there is no data-fit scatter to show, and labelling it as a "fit" would be misleading. **No harvested or diver-measured biomass exists for this site/date**, so $R^2$ / RMSE / MAPE (spec §5.3) cannot be computed — that validation step is honestly reported as not performed, not fabricated or skipped silently.

**Aggregate results** (3,331 confirmed plants):

| Quantity | Value |
|---|---:|
| Survey footprint (2D convex hull of confirmed-plant positions) | 10,331.4 m² = 1.0331 ha |
| Plant density | 0.3224 plants/m² (3,224/ha) |
| Stipe length — mean / median / p5–p95 | 1.45 / 1.11 / 0.37–3.55 m |
| Occupied volume — mean / median | 0.0223 / 0.0171 m³ |
| Wet biomass per plant — mean / median | 0.430 / 0.343 kg |
| **Total wet biomass** | **1,433.1 kg** |
| Total dry biomass | 172.0 kg |
| Total carbon | 51.6 kg C |
| Areal wet-biomass yield | 0.139 kg/m² = **1.39 t/ha** |

The spec's multi-variate acoustic-morphometric model (§5.2.2, adding calibrated backscatter as a biomass predictor) was not attempted, since no calibrated $S_v$ exists here (§1).

---

## 6. Stage 5 analog: the figure suite actually produced

All five figures below are generated directly from this run's saved outputs (`classified_structures.csv`, `kelp_tree_edges.csv`, and the raw per-recording CSVs) by `scripts/build_scientific_report.py`, at 300 DPI. They map onto the specification's six templates as follows — two are simplified or substituted, with the reason stated plainly rather than silently matching the spec's description.

### Figure 1 — 3D context view
*(substitutes for spec Template 1: non-uniform volumetric ray-cast render)*

![Figure 1](report_figures/fig1_context_3d.png)

A **full opacity-transfer-function volumetric render** (spec §6.2) needs a true volumetric renderer (e.g. `pyvista`/VTK) and was out of scope for a static report figure — this is a static isometric scatter instead (25,000 of the 156,611 kelp-candidate points, subsampled for render speed; seafloor subsampled to 60,000 points), coloured by height above the local seafloor. The site's **interactive** `viewer3d.html` already provides real-time, occlusion-aware 3D inspection of the full point set and is the better tool for that task — this figure is a publication-style static overview, not a replacement for it.

### Figure 2 — along-track echogram & vertical backscatter profile
*(matches spec Template 2, with the uncalibrated power proxy of §1 in place of calibrated $S_v$)*

![Figure 2](report_figures/fig2_echogram_profile.png)

Recording `2026-11-28-06-20` (by far the busiest of the four, 181,072 combined water+filtered-out points) shown along-track; the right-hand profile pools all four recordings for better bin statistics. The detected-seafloor line (white) sits consistently at 10–11 m; note the scattered returns several metres *below* it in places — these are `filtered_out` multipath ghosts (§2), not real sub-seabed targets, and are excluded from candidate selection by the independent height-above-seabed check in §3/§4 regardless.

### Figure 3 — plan-view habitat & biomass atlas
*(matches spec Template 3, at 2 m cells as specified)*

![Figure 3](report_figures/fig3_plan_view_atlas.png)

Panel D's four density tiers are **data-driven terciles of per-cell occupied-volume proxy among cells with any detection** (33rd/66th percentile), not literature-calibrated density-class thresholds — none exist for this site, so an invented absolute cutoff would be a false precision. Reported cover: Absent 86.3%, Sparse 4.5%, Medium 4.5%, Dense 4.7% of the gridded survey extent.

### Figure 4 — 3D instance-segmented cluster & stipe architecture
*(matches spec Template 4, on a representative 3 m × 3 m sub-window)*

![Figure 4](report_figures/fig4_instance_zoom.png)

Shown at full site scale, 3,331 individually-coloured plants would be illegible; this figure zooms to a 3 m × 3 m window (east −5562 to −5559 m, north 513 to 516 m) containing 25 confirmed plants, each drawn as its own gap-capped tree with its holdfast (deepest point) marked. Several plants visibly branch near their base, consistent with the biology discussed in §4.

### Figure 5 — allometric biomass model & confirmation-rule diagnostics
*(substitutes for spec Template 5: ground-truth regression/confusion-matrix validation)*

![Figure 5](report_figures/fig5_allometry_diagnostics.png)

Panel A is the biomass model's shape over this survey's real length distribution (see the determinism caveat in §5), not a fitted regression against independent measurements. Panel B replaces the spec's ROV/diver-validated confusion matrix — which would need ground-truth density-class labels this site does not have — with the actual distribution the 1.5 m rooted/floating rule in §4 was chosen against, making that judgment call auditable from the real data rather than asserted.

### Template 6 — interactive web octree export

**Not produced this round.** Formal `.copc.laz` / Potree export was not generated; the existing `viewer3d.html` already serves the same practical purpose this project needs (interactive, in-browser 3D inspection with click-to-inspect plant info), built and verified earlier in this project. A dedicated COPC/Potree export remains straightforward to add later if a dedicated point-cloud viewer (CloudCompare, Potree Desktop, etc.) is specifically required.

---

## 7. Summary of deviations from the specification, and why

| Spec stage | Spec method | What this date's pipeline actually did | Why |
|---|---|---|---|
| 1. TVG/absorption | Slant-range calibrated $S_v$ | Not computed — no `slant_range`/`beam_angle` in the export schema | Field not captured by `process_mission.py`'s export |
| 1. MSR sidelobe mask | Per-ping geometric cutoff | A combined per-ping IQR + running-seabed band filter (`seabed_filter`) | Built for this project before this spec existed; does the same job with fewer required fields |
| 1. Dual threshold $T_s$/$T_p$ | Range-bin & ping statistical thresholds on calibrated $S_v$ | Same band filter as above; no amplitude threshold at all — geometry only | No calibrated $S_v$ to threshold |
| 2. Voxelization | Dense 0.15 m 3D voxel grid w/ acoustic weighting | Fixed 0.5 m horizontal grid + 0.3 m depth layers, no acoustic weighting | Cheaper; built iteratively to solve this date's specific percolation failure (§4) |
| 3. Instance segmentation | Unsupervised `GrowCut` + NMS seeding | Grid-cell depth-layered tree, gap-capped at 0.75 m, root-height gated at 1.5 m | `GrowCut` not implemented; this method was arrived at empirically after two failed simpler approaches, see §4 |
| 3. 2.5D IoU cross-validation | Compare 3D mask vs. drone canopy mask | Not performed | No classified drone canopy mask available for this plot |
| 4. Biomass model | Power-law allometry on measured $V_{occ}$, optionally + calibrated $S_v$ | Power-law allometry on a **geometric cylinder proxy** of $V_{occ}$ (length-derived, fixed assumed radius) | No true volume measurement or calibrated backscatter available |
| 4. Model validation | $R^2$ / RMSE / MAPE vs. harvested biomass | **Not computable** | No harvested/diver biomass ground truth for this site/date |
| 5. Template 1 (volumetric ray-cast) | Opacity-transfer-function volume render | Static isometric scatter overview | No volumetric renderer in this pipeline; `viewer3d.html` covers interactive inspection |
| 5. Template 6 (octree export) | `.copc.laz` / Potree export | Not produced | `viewer3d.html` already serves the practical need |

---

## 8. References

Methods cited above follow the same literature basis the specification was built from:

1. Cao, W., Fang, S., Zhu, C., et al. (2025). Three-dimensional non-uniform sampled data visualization from multibeam echosounder systems. *Remote Sensing*, 17(2), 294.
2. Fang, K., Xu, K., Wu, Z., Huang, T., & Yang, Y. (2023). Three-dimensional point cloud segmentation algorithm based on depth camera. *Sensors*, 24(1), 112.
3. Nau, A. W., Lucieer, V., Schimel, A. C. G., et al. (2025). Advanced detection and classification of kelp habitats using multibeam echosounder water column point cloud data. *Remote Sensing*, 17(3), 449.
4. Overrein, M. M., Tinn, P., Aldridge, D., Johnsen, G., & Fragoso, G. M. (2024). Biomass estimations of cultivated kelp using underwater RGB images. *Frontiers in Marine Science*, 11.
5. Praet, N., Collart, T., Ollevier, A., et al. (2023). The potential of multibeam sonars as 3D turbidity and SPM monitoring tool. *Remote Sensing*, 15(20), 4918.
6. Runyan, H., Petrovic, V., Edwards, C. B., et al. (2022). Automated 2D, 2.5D, and 3D segmentation of coral reef pointclouds. *Frontiers in Robotics and AI*, 9.
7. Schimel, A. C. G., Brown, C. J., & Ierodiaconou, D. (2020). Automated filtering of multibeam water-column data to detect relative abundance of giant kelp. *Remote Sensing*, 12(9), 1371.

---

## Appendix: reproducing this report

```
python3 scripts/segment_structures.py --date 2026-11-28            # already run; outputs trusted as-is
python3 scripts/build_scientific_report.py                          # recomputes biometrics, writes figures + report_numbers.json
```

Outputs: `report_figures/fig1..5_*.png` (this folder) and `report_numbers.json` (every number quoted above, machine-readable). See `README.md` in this same folder for the full engineering narrative behind the segmentation pipeline itself (percolation failures, the gap-bridging fix, the rooted/floating fix, the viewer bugs found and fixed) — this report only covers what that pipeline produced and how it maps to the external specification.
