# Indiana test case: White River at Seymour / RFC Replace and Route

This walkthrough uses the original upstream White River stream network and
a 20 m DEM near Seymour, Indiana, to map peaks from currently available
River Forecast Center (RFC) discharge forecasts. The run is named `RnR_t1`.
ARC builds the hydraulic inputs, and `Curve2Flood-FLDPLNpy` produces flood
extent and depth maps. Building-impact estimation are disabled in this test case but
can be enabled if the Docker container has been created properly.

It follows a GUI-based workflow: download the inputs, enter
the settings, validate, run, and inspect the results in GIS. A complete
[JSON configuration](#10-reference-json) is also provided.

!!! note "What this forecast represents"
    **RFC Replace and Route** is NenCarta's approximation based on published
    RFC gage forecasts, network connections, and estimated travel times.
    Selecting it does not download the National Water Model's operational
    replace-and-route forecast or reproduce its full routing model.

    Each run uses the products available from NOAA's National Water
    Prediction Service (NWPS) API at execution time. There is no fixed
    historical date for this test. A successful run need not show overbank
    flooding, and the same inputs can produce different maps on another day.

| Item | This example |
| --- | --- |
| Terrain | `DEM_clipped_utm16n_20m.tif`, projected to UTM zone 16N, 20 m cells |
| Original stream network | `nhdflowlines_upstream_18455445.gpkg` |
| Network connections | Explicit `COMID` and `TOCOMID` fields |
| Reach travel duration | `TOTMA`, interpreted as days per reach |
| Flows to map | Per-reach peaks of routed current RFC discharge forecasts |
| Hydraulic statistics | Supplied NWM CSV, using `rp2` and `rp100_premium` |
| Channel-depth estimate | Drainage-area power law, coefficient `0.27`, exponent `0.21` |
| Mapper | `Curve2Flood-FLDPLNpy` |
| Buffer and outlet exchange | Both off |
| Requested maps | Flood extent raster and GeoPackage, and flood depth raster |

## 1. Prepare the software

Follow [Installation](installation.md) to install NenCarta, ARC,
Curve2Flood, and their FLDPLN dependencies in `nencarta_py312`. Use versions
that include the RFC source option and recognize the ARC and FLDPLN
arguments below.

```powershell
conda activate nencarta_py312
flood-mapping -h
flood-mapping gui
```

Internet access is required for current RFC forecasts and for ESA
WorldCover land cover when it has not already been prepared. The supplied
flow-statistics file avoids the NWM statistics download. Neither the NWPS
requests in this workflow nor reading the supplied CSV requires an NWM API
key. Docker is not required because consequences estimation is off.

## 2. Download and arrange the inputs

Download the following files. The filenames below were checked against
the linked HydroShare resources; use the GeoTIFF directly, rather than
the accompanying VRT.

| Input | Resource | File to download |
| --- | --- | --- |
| DEM and original stream network | [White River / Seymour test data](https://www.hydroshare.org/resource/00cf922365664e9aa034325faf2607a4/) | `DEM_clipped_utm16n_20m.tif` and `nhdflowlines_upstream_18455445.gpkg` |
| NWM flow statistics | [NWM return-period data](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/) | `NWM_return_period_data.csv` |
| Lake polygons | [Lake polygons](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/) | `all_lakes_filtered_trimmed_tiled.parquet` |

Arrange the files as follows:

```text
Test_Cases/IN_WhiteRiver_Seymour/
    DEM_USGS/
        DEM_clipped_utm16n_20m.tif
    StrmShp/
        nhdflowlines_upstream_18455445.gpkg
    Lakes/
        all_lakes_filtered_trimmed_tiled.parquet
    NWM_return_period_data.csv
    Results/                              # NenCarta writes here
```

The example root is:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour
```

Change the paths to match your machine. This walkthrough retains the
supplied modeling settings but puts the statistics CSV and lakes beside
the test data to make the downloads easier to arrange. If you already
have the statistics at
`D:/Gutenson_ERDC/2022_Microhydro/Streamflow_Data/NWM/NWM_return_period_data.csv`
or the lake file in `nencarta_libraries/data`, select those existing files
instead; no copy is necessary.

The [ocean GeoParquet resource](https://www.hydroshare.org/resource/a0e5adfe6ccf4873a45ec3335125d578/)
contains `World_Seas_IHO_v3_tiled.parquet`. It is optional and unnecessary
for this inland example. Leave **Ocean polygons** empty; the reference
JSON uses `"ocean": null` so that downloading this file is not required.

### Check the stream fields

Open the original GeoPackage's attribute table and retain these fields:

| Field | Meaning in this configuration |
| --- | --- |
| `COMID` | Unique positive integer reach ID |
| `TOCOMID` | The single downstream reach ID; an absent downstream reach ends routing within this file |
| `TOTMA` | Finite, nonnegative estimated travel duration for each reach, in days |
| `StreamOrde` | Stream order used in preprocessing |
| `TotDASqKM` | Drainage area in square kilometres, used by ARC's channel power laws |

Enter the ID fields explicitly even though they are familiar NWM names;
RFC mode requires them. `TOTMA` is used as a **per-reach travel time estimate**, not as
an absolute timestamp or a cumulative time from a headwater. Confirm that
interpretation before substituting another dataset. NenCarta multiplies
days by `86,400` to obtain seconds; it does not infer units from the values.

The network must contain valid, nonempty line geometries, a coordinate
reference system, unique reach IDs, and no directed cycles. Routing uses
the original complete file. Do not substitute the DEM-clipped, relocated,
or matched network generated later by NenCarta.

### Keep hydraulic statistics separate from forecast discharge

The NWM CSV must contain matching `COMID` values and the `rp2` and
`rp100_premium` columns, in cubic metres per second. These are hydraulic
preparation inputs. They do not provide RFC forecasts, fill ungaged
tributaries, or set a forecast issue date.

This configuration supplies depth power-law coefficients, so turn the
GUI's depth power-law option **on**. ARC estimates channel depth from
drainage area using `0.27` and `0.21`; do not describe this case as using
only `rp2` to determine channel depth. The configuration still supplies
`rp2` as its baseflow field, and NenCarta's stream-statistics filter
requires usable `rp2` and `rp100_premium` records. The latter sets the
high-flow input for the hydraulic tables.

Use NenCarta's built-in ESA
WorldCover table. Water is land-cover class `80`.

## 3. Enter the settings in the GUI

Launch `flood-mapping gui` from the activated environment. The GUI
remembers previous sessions, so review every tab and clear unrelated
additional arguments. Use **Browse...** for paths, without surrounding
quotes. **On** means check the box; **Off** means clear it. Setting names
in parentheses identify the underlying JSON key.

### Inputs tab

| GUI control | Entry |
| --- | --- |
| Watershed name (`name`) | `RnR_t1` |
| Output folder (`output_dir`) | `<case root>/Results` |
| Representative cross sections only (skip all mappers) | **Off** |
| Make representative cross sections | **Off** |
| DEM source | **A DEM file** |
| DEM file (`dem`) | `<case root>/DEM_USGS/DEM_clipped_utm16n_20m.tif` |
| Buffer the DEM: cut a larger one from source DEMs | **Off** |
| Stream network | **One stream network file** |
| Stream network file (`flowline`) | `<case root>/StrmShp/nhdflowlines_upstream_18455445.gpkg` |
| Streamflow source | **RFC Replace and Route** |
| Reach ID field | `COMID` |
| Downstream reach ID field | `TOCOMID` |
| Travel time field in flowline data (required for RFC) | `TOTMA` |
| Travel time units (required for RFC) | `days` |
| ARC statistics source (required for RFC) | **NWM** |
| NWM API key | Leave empty; this walkthrough supplies the statistics CSV |
| Write the stream networks as GeoParquet | **On** |
| Leave out reaches | Leave empty |

`<case root>` means the directory described above, not literal text to
enter in a path. Only one original network file is supported in RFC mode;
do not select the multiple-network option.

### Preprocessing tab

In **Flow**, enter:

| GUI control | Entry |
| --- | --- |
| Flow for the bathymetry (`specified_bathyflow_field`) | `rp2` |
| Highest flow for the rating curves (`specified_highflow_field`) | `rp100_premium` |
| Flow statistics file (`reanalysis_file`) | `<case root>/NWM_return_period_data.csv` |
| Flood maps of (`floodmap_mode`) | **Forecast** |
| Remove old forecast flood maps | **Off** |

Do not supply a forecast date or hour. Those controls are hidden for RFC
mode. Remove saved `forensic_forecast_date` and `forensic_forecast_hour`
entries if editing JSON; RFC mode rejects them. Historical, user-flow,
and return-period modes cannot be combined with this source option.

In **Hydrography**, enter:

| GUI control | Entry |
| --- | --- |
| Clean the DEM: smooth its stream channels first | **Off** |
| Move the streams onto the DEM's flow paths | **On** |
| Before moving them, redraw the reaches the DEM shows are off their river | **On** |
| After moving them, delete the source and redrawn streams (`minimize_output_files`) | **Off** |
| Smallest drainage area of the flow paths to move onto | `0.25` square kilometres |
| Burn the streams into the DEM | **On** |
| Find the channel the DEM shows | **On** |
| The DEM flattens every river wide enough to show | `no` |
| Leave out reaches drawn in pieces (multilinestrings) | **Off** |
| Leave out reaches whose baseflow is below | Leave empty |
| Stream order field | `StreamOrde` |
| Drainage area field (km²) | `TotDASqKM` |
| Process only some stream orders | **Off** |

In **Lakes and Ocean**, select
`<case root>/Lakes/all_lakes_filtered_trimmed_tiled.parquet` for **Lake
polygons**. Leave **Lake filter JSON** and **Ocean polygons** empty.
Lake polygons help cut the moved stream network at lakes and exclude
lakes from the FLDPLN library. They do not perform reservoir routing of
the RFC hydrographs.

In **Land Cover**, leave **Use land cover tiles instead of downloading
them** off and set **Land cover value of water** to `80`. In **Water
Mask**, choose **The streams and the water beside them at the river's
level**, keeping `use_specified_depth_for_bathy_mask` false.

### ARC tab

| GUI control / setting | Entry |
| --- | --- |
| Cells either side to fit the stream's direction to (`Gen_Dir_Dist`) | `13` |
| Angle range to search for the narrowest section (`Degree_Manip`) | `0` |
| Angle step (`Degree_Interval`) | `1` |
| Points either side to look for lower ground (`Low_Spot_Range`) | `0` |
| Carve bathymetry into the DEM | **On** (`disable_bathymetry: false`) |
| Share of the top width each sloping side takes (`Bathy_Trap_H`) | `0.012` |
| Find the banks where the land cover's water ends | **Off** |
| Rebuild the channel below its banks (bankfull), instead of below the DEM's water surface (`Bathy_Use_Banks`) | **On** |
| Width coefficient / exponent | `2.44` / `0.34` |
| Size the channel's depth from its drainage area (power law) instead of from its flow | **On** |
| Depth coefficient / exponent | `0.27` / `0.21` |
| Slope method | `local_average` |
| Cells either side the slope is measured over (`Gen_Slope_Dist`) | `120` |
| Manning's n of each land cover class | **NenCarta's table, for ESA WorldCover** |

In **Advanced**, enter:

| GUI control / setting | Entry |
| --- | --- |
| Link the water surfaces along the stream network by the standard step (`Standard_Step`) | **On** |
| Use a separate cross section orientation for overbank flow (`Valley_Sections`) | **On** |
| Channel widths along the stream either way for the valley's direction (`Valley_Dir_Widths`) | `13.9` |
| Cells either way, where a reach has no banks (`Valley_Dir_Dist`) | `120` |
| Drop rating curves whose water reaches the DEM's edge | **On** |
| Distance from the edge that counts as reaching it (`Edge_Margin`) | `100` m |
| Start rivers leaving the DEM from the neighbouring DEMs' water (`outlet_exchange`) | `off` |

In **More ARC settings**, add the following rows, editing existing rows
rather than creating duplicate keys:

| Parameter | Value |
| --- | --- |
| `Depth_Varying_N` | `true` |
| `shallow_factor` | `4.83` |
| `k_decay` | `12.9` |
| `deep_factor` | `1` |
| `Subcell_Channels` | `true` |
| `Standard_Step_Eddy_Length` | `943` |
| `Bathy_Smooth_Banks` | `false` |
| `Bathy_Smooth_Bed` | `true` |
| `Bathy_Bed_Cap` | `false` |

The standard-step eddy length is in metres. In **Outputs**, turn **Make
the curve file** and **Make the VDT database** on. Set **Flows in each
rating curve** to `15` and **VDT and AP database file type** to `txt`.
Turn **One rating curve per reach, not per stream cell**, **Make the AP
database**, and **Make the cross-section file** off. The mapper uses the
VDT database when both VDT and curve outputs are supplied.

### Mapping tab

| GUI control / setting | Entry |
| --- | --- |
| Mapper | `Curve2Flood-FLDPLNpy` |
| Write the FLDPLN stream info table as Parquet (`use_parquet`) | **Off** |
| FLDPLN solver | `iterative` |
| Depth step (`dh`) | `0.5` m |
| Keep routing water that spills over low divides (`iterative_spill`) | **Off** |
| Build the FLDPLN library with several processes | **Off** |
| Least depth a spill stops at (`fldmn`) | `0.1` m |
| Deepest flood the library covers (`fldmx`) | `25` m |
| Head a spill loses per cell (`spill_decay`) | `0.089` m |
| Shallowest water that floods a cell in the flood map (`FLDPLN_Min_Flood_Depth`) | `0.034` m |
| Flood the land cover's water and the stream cells (`Flood_WaterLC_and_STRM_Cells`) | **Off** |
| Flood the bathymetry water mask (`Flood_Bathy_Mask`) | **Off** |
| Model type | `Deterministic` |
| Make depth maps | **On** |
| Make velocity maps / Make water surface elevation maps | Both **Off** |
| Also write the flood extents as GeoPackages (`Make_Output_GPKG`) | **On** |
| Text added to the flood maps' names | Leave empty |

In **More FLDPLN library arguments**, add
`max_profile_deviation: 0.277` (metres). The solver, depth-step, depth-limit,
spill-routing, and library-process settings listed above make the model
defaults explicit so that saved GUI values do not change this case. Leave
other additional arguments empty. The water-cell, bathymetry-mask, and
deterministic-model entries above also make the model defaults explicit;
they prevent an earlier GUI session's selections from changing this run.

`use_parquet: false` controls the stream-info table, independently of
`streams_as_parquet: true` for the prepared stream geometries. The FLDPLN
library itself is still a Parquet file.

### FIST, Go Consequences, and Run tabs

Turn **Make FIST inputs**, **Estimate direct economic consequences with
Go-Consequences**, and **Estimate indirect economic consequences with ECAM** 
off. On **Run**, enter:

| GUI control | Entry |
| --- | --- |
| Remake everything that already exists (`overwrite`) | **On** for the first run |
| Remake flood maps that already exist (`overwrite_floodmaps`) | **On** |
| Raster compression | `LZW` |
| Stop when a DEM has no streams or data | **On** |
| Process the DEMs in parallel | **Off** |
| Print how long each step took (`profile`) | **Off** |
| Hide ARC's and Curve2Flood's progress | **Off** |
| Write ARC's and Curve2Flood's input files as YAML | **Off** |
| Short file names: drop the source and DEM prefix | **Off** |
| Folders / File names tables | Leave empty |

## 4. Validate and start the simulation

1. Select **Validate** and resolve reported configuration errors.
2. Select **Preview JSON**. Confirm `name: "RnR_t1"`, the original
   `flowline`, `streamflow_source: "RFC Replace and Route"`, `COMID`,
   `TOCOMID`, `TOTMA`, and travel units `days`. Confirm the separate
   statistics source is NWM, the CSV and lake paths exist, and ocean is
   empty. Keep `floodmap_mode: "forecast"` and omit historical date/hour
   inputs. Confirm the depth coefficients `0.27` and `0.21` are present.
   The GUI may make defaults explicit or normalize the source's text;
   compare effective settings with the reference JSON.
3. Select **Start Simulation**. RFC discovery, acquisition, matching, and
   routing run first, before any DEM preparation, land cover, stream
   geometry preparation, or ARC statistics processing.
4. Inspect the RFC log for the original network bounds, gage status
   counts, routed reach coverage, and partial-time-coverage warnings.
   Confirm the shared peak CSV and gage GeoPackage were written.
5. Watch the subsequent terrain preparation, ARC, FLDPLN library build,
   and mapping stages. Check errors and `ErrorSnapshot` messages even if
   the GUI displays a completion message.

The stream-statistics filter can remove model reaches with missing or
invalid statistics; `rp2` must be finite and nonnegative and
`rp100_premium` finite and positive. This happens after RFC routing, so
the forecast CSV can legitimately contain original-network reaches that
are absent from the final DEM-specific hydraulic network.

`clean_dem: false` disables the separate DEM cleaner, while stream
burning and movement remain enabled. Intermediate clipped and relocated
networks are retained because `minimize_output_files` is false.

## 5. How RFC forecasts are acquired

NenCarta reads the **complete original stream network**, transforms its
geometry to WGS84, and creates a rectangular bounding polygon enclosing
all reaches. That polygon supplies the NWPS gage-search bounds. A gage
does not have to fall inside this DEM or on one of its valid cells to
control a reach farther downstream.

The current implementation uses these
[NOAA NWPS API endpoints](https://api.water.noaa.gov/nwps/v1/docs/):

1. `GET /gauges`, with `bbox.xmin`, `bbox.ymin`, `bbox.xmax`,
   `bbox.ymax`, and `srid=EPSG_4326`, lists candidate gages.
2. For a candidate inside the rectangle with an RFC association,
   `GET /gauges/{lid}` obtains metadata and a possible NHD reach ID.
3. `GET /gauges/{lid}/stageflow` obtains its current products. NenCarta
   reads only the `forecast` product. The `observed` product is not a
   fallback. NOAA describes these services as exposing the latest gage
   observations and forecasts in its
   [NWPS API overview](https://www.weather.gov/media/owp/oh/docs/NWPS_API_Flyer_V6.pdf).

Recognized discharge can occur in either the primary or secondary
variable. NenCarta checks the reported units, converts discharge to
cubic metres per second, and excludes invalid or negative values. A
stage-only or pool-elevation forecast cannot be routed as discharge;
NenCarta does not convert it through a gage rating curve.

For `COMID` networks, a matching NWPS reach ID is preferred only if its
line is within `1,000` m of the gage. Otherwise the nearest line is tried.
Distances are measured in a projected metric CRS. Matches beyond
`1,000` m are rejected. This is automatic matching;
inspect the resulting locations and IDs. Multiple usable gages assigned
to the same reach cause an error rather than being silently combined.

The remaining settings are fixed inside the RFC function:

| Setting | Current behavior |
| --- | --- |
| Routing start | Current UTC time rounded up to an hourly boundary; an exact boundary remains unchanged |
| Routing duration | `120` hours from that start |
| Output sampling interval | `60` minutes, including the start and end (`121` sample times) |
| Maximum gage-to-reach snap distance | `1,000` m |
| Maximum forecast issue age | `72` hours relative to routing start; future issuances relative to that start are rejected |
| Maximum gap between source samples for holding a value | `12` hours; exact published sample times remain usable |

These are not additional user-configurable inputs. A source beginning
after the routing window is rejected; an earlier source can remain useful
if its delayed values arrive downstream during the window.

Acquisition and routing happen **once per watershed in the parent
process**. If a later configuration uses multiple DEMs, all tiles and
parallel workers reference the same resulting CSV. Gages are not fetched
again for each DEM. However, different gages can have different issue
times, and the API can update while the acquisition is running; this is
not a transaction selecting a common issuance time for every gage.

## 6. How the gage flows are routed

NenCarta builds a directed graph from each original `COMID` to its
`TOCOMID` and processes upstream reaches before downstream reaches.
Geometric proximity is used for gage matching, not for inferring the
network's connections. A downstream ID outside the supplied file ends
that path; routing cannot restore missing connections beyond the file.

At a reach with a usable forecast gage, the gage's published hydrograph
replaces upstream contributions. This controlling gage starts with zero
delay at its matched reach's outlet. Its own reach duration is therefore
not added to that replacement hydrograph. Every subsequent receiving
reach adds its own travel time that is provided by the user as 
the parameter `travel_time_field` and `travel_time_field_units`. 
`TOTMA` and `days` are what was used in this example.

At an ungaged confluence, the contributions from the upstream controlling
gages are added. At each hourly receiving time, NenCarta looks back by
each gage's cumulative travel time and selects the most recent original
published discharge value that has arrived. It holds that value until
the next source arrival, within the source's valid support and gap limit.
There is **no interpolation between reaches or between source samples**, only 
accumulation of streamflow from routing.

Consequently, a routed value is either an unchanged source-gage value or
a sum of source-gage values. A downstream gage replaces that inherited
sum, preventing its own forecast from being added to the upstream flows
it already represents. The procedure tracks controls from the directed
network; it does not reconcile independently issued RFC forecasts at
neighboring gages.

There is no background flow or added runoff from intervening drainage
area. An ungaged tributary contributes no additional modeled discharge.
If an active controlling gage is unavailable at a sample time, that
reach's sum is unavailable at that time; it is not a partial sum with the
missing source treated as zero. No values are extrapolated before the
first source sample or beyond its last sample after accounting for delay.

Finally, NenCarta takes each reach's largest available routed hourly
value in the window. This is the **peak of the routed sum**, rather than
the sum of the separate gage peaks. Different gage timing can make those
quantities differ. Reaches with no available routed sample are omitted
from the peak file, and partial coverage is reported in the log.

## 7. Find and inspect the outputs

For the example paths, results are under:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/Results/RnR_t1
```

The RFC function itself writes exactly two shared files:

```text
FLOW/
    RFC_RnR_RnR_t1_forecast_YYYYMMDD_HH.csv
    RFC_RnR_RnR_t1_forecast_gages_YYYYMMDD_HH.gpkg
```

`YYYYMMDD_HH` is the **UTC routing-window start**, not a common forecast
issue time. The CSV contains `COMID,Q_cms`; `Q_cms` is peak discharge in
cubic metres per second. The GeoPackage's `gages` layer uses WGS84 and
contains only gages accepted for routing. Its attributes include `lid`,
`reach_id`, match method, snap distance, issue time, and source valid-time
range. Rejected-gage counts appear in the log, not as extra output files.

These two files use the watershed name rather than a DEM name and are
shared through `output_dir/name/FLOW`, independently of per-DEM folder
overrides. The RFC function writes no response cache, full hydrographs,
timestep files, coverage tables, source-delay tables, or JSON report.
Normal NenCarta preparation can still create other files in `FLOW`.

| Folder | Products to inspect |
| --- | --- |
| `FLOW` | Shared RFC peaks and accepted gages; normal reach statistics and bathymetry baseflows |
| `STRM` | Clipped, relocated, and matched stream networks; the matched network ends in `_matched.parquet` |
| `FlowDirection` | `DEM_clipped_utm16n_20m_flowdir.tif` |
| `DEM_Updated` | Burned and prepared terrain products |
| `LAND` | Processed land cover and the default Manning's n table |
| `VDT` | `RFC_RnR_DEM_clipped_utm16n_20m_VDT_Database_Bathy.txt` and the corresponding `CurveFile_Bathy.csv` |
| `Bathymetry` | Water mask, estimated channel bathymetry, and combined terrain/bathymetry surface |
| `FLDPLN` | `DEM_clipped_utm16n_20m_stream_info.csv` and `DEM_clipped_utm16n_20m_fldpln_library.parquet` |
| `ARC_InputFiles` | Effective ARC and mapper text configurations, including the shared peak-file path |
| `FloodMap` | Forecast extent raster and GeoPackage, and the depth raster |

Forecast map filenames include the DEM name and a suffix such as
`RFC_RnR_ARC_FloodForecast_YYYYMMDD_HH`. These are expected products, not a
claim that a live run has completed or that particular gages are currently
forecasting flooding.

Open the results in QGIS or ArcGIS Pro:

1. Add the original DEM and stream network, the matched network, and the
   `gages` layer. Check each accepted gage's `reach_id`, match method,
   and snap distance against the original network. A gage outside the
   DEM can still be a valid upstream control.
2. Join the peak CSV to the original network by `COMID`. Distinguish
   omitted reaches from actual zero-discharge records. Compare coverage
   with the log and then with the model network; some original reaches
   lie outside the DEM or lack hydraulic statistics.
3. Add the extent raster or GeoPackage and the `ARC_FloodDepth` raster.
   Display positive depths with a graduated colour scale and make
   NoData transparent. Depths are in metres for this example.
4. Inspect the White River corridor near Seymour, confluences, lakes,
   gage transitions, and DEM edges. Relocation and edge-section filtering
   can affect where hydraulic information is available.
5. Review the generated mapper configuration to confirm it reads the
   shared peak CSV and this DEM's VDT database and FLDPLN library.
6. Compare peaks with the corresponding current NWPS gage hydrographs,
   checking units and timestamps. Do not assume the same product is still
   available later, or that every published peak lies on the hourly grid.
7. Evaluate inundation against independent observations before claiming
   accuracy. The output is one deterministic peak-discharge scenario;
   extent values must not be interpreted as calibrated flood probabilities.

## 8. Update the forecast while reusing prepared inputs

After a successful first run:

1. Keep the name, output directory, original inputs, and hydraulic and
   FLDPLN settings the same.
2. Turn **Remake everything that already exists** off (`overwrite: false`).
3. Keep **Remake flood maps that already exist** on
   (`overwrite_floodmaps: true`).
4. Validate and start again. NenCarta reacquires current RFC products and
   reroutes the original network once, while reusing compatible prepared
   terrain, ARC products, and the FLDPLN library.

RFC processing runs regardless of `overwrite`. A repeat within the same
UTC routing-start hour rewrites the same peak CSV and gage GeoPackage;
the map setting above ensures corresponding existing maps are regenerated.
A later routing-start hour uses new forecast filenames. Old maps are not
automatically deleted because `remove_old_forecast_files` is false.

Preserve a run's outputs and log separately before rerunning if you need
an audit trail. The function deliberately does not save the source API
responses or complete hydrographs. Rebuild prepared inputs with
`overwrite: true` after changing terrain, the source network, hydraulic
settings, or library settings. If no usable forecast is available on a
new run, NenCarta reports failure and skips that watershed's DEMs; it
does not silently reuse an older forecast file. Other watersheds in the
batch can continue.

## 9. Limitations and troubleshooting

| Limitation or symptom | Interpretation and check |
| --- | --- |
| No usable current discharge forecast | Some locations provide observations, stage, or pool elevation only, and not every RFC-associated gage has an active discharge forecast. Check the gage-status counts and current NWPS products. The run fails when none are usable. |
| Historical run requested | These NWPS requests retrieve current products and provide no issue-date archive selection. NenCarta's RFC mode cannot replay a requested past issuance; the supplied terrain dataset and NWM statistics are not an RFC forecast archive. |
| Less than 120 hours of forecast support | The routing window does not create missing forecast lead time. Source hydrographs can end sooner, and delays can push arrivals past the end. Peaks can be based on partial coverage and need not represent the full future event peak. |
| Sparse or inconsistent gage coverage | There is no intervening runoff or NWM background discharge. Tributaries without controlling gages add no flow; a downstream forecast replaces upstream controls and may have a different issue time. Peaks need not grow monotonically downstream. |
| Travel times appear wrong | Confirm `TOTMA` is a per-reach estimate in days, not an upstream cumulative attribute. Travel duration is constant, independent of discharge. This approximation has no hydraulic attenuation, diffusion, channel storage, backwater routing, or explicit reservoir operations. |
| Hydrograph gaps or timing artifacts | Values are held without interpolation only within valid source support and acceptable gaps. Hourly sampling can miss short-lived peaks; travel-time error affects confluence timing and the peak of the sum. |
| Wrong gage association or duplicate-gage error | Inspect original geometry, NWPS reach IDs, and snap distances. Nearest-line matching can be ambiguous near parallel channels or confluences. Competing usable gages on one reach stop the calculation. |
| Missing reaches in a map | Check forecast coverage, model statistics, lake exclusions, moved geometry, dropped edge sections, and the DEM footprint. An omitted forecast reach is not a prediction of zero flow or no flood risk. |
| Forecast exceeds the hydraulic tables or FLDPLN depth range | Compare peaks with the hydraulic high-flow input and inspect model warnings and library limits. A successful RFC calculation does not establish that downstream hydraulic tables cover every routed peak. |
| Results differ from an official NWM or NWS inundation product | Expected methods can differ. This workflow combines published RFC discharge, simplified travel delays, estimated bathymetry, and library-based mapping; it does not reproduce the operational NWM routing or an official inundation product. |
| Files exist but maps did not refresh | Check errors from the current run and set `overwrite_floodmaps: true`. Existing files can belong to an earlier forecast or an unsuccessful rerun. |

The maps apply each reach's own peak discharge, which may occur at a
different time from peaks elsewhere. They are not an instantaneous flood
map at a single timestamp, a routed flood-wave animation, or necessarily
the union of a fully simulated event's inundation. The 20 m terrain,
estimated channel geometry, roughness assumptions, and limited hydraulic
sampling add uncertainty beyond the RFC discharge forecasts themselves.
These example parameters have not been established here as a local
calibration or a validation against an observed Seymour flood.

## 10. Reference JSON

Save the following as `white_river_rfc.json`, edit the local paths, and
run `flood-mapping json white_river_rfc.json` from `nencarta_py312` if you
prefer a file-based run. The `watersheds` wrapper is required by that
command; its single entry is the same watershed dictionary used by the
GUI and Python API. All supplied modeling settings are retained. The
statistics and lake paths follow this walkthrough's download layout;
the unnecessary ocean input is cleared.

```json
{
  "watersheds": [
    {
      "output_dir": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/Results",
      "representative_cross_section_creation": false,
      "make_representative_cross_section_file": false,
      "dem": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/DEM_USGS/DEM_clipped_utm16n_20m.tif",
      "buffer": false,
      "flowline": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/StrmShp/nhdflowlines_upstream_18455445.gpkg",
      "streamflow_source": "RFC Replace and Route",
      "stream_id_field": "COMID",
      "downstream_id_field": "TOCOMID",
      "travel_time_field": "TOTMA",
      "travel_time_field_units": "days",
      "flow_statistics_source": "nwm",
      "streams_as_parquet": true,
      "specified_bathyflow_field": "rp2",
      "specified_highflow_field": "rp100_premium",
      "reanalysis_file": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/NWM_return_period_data.csv",
      "floodmap_mode": "forecast",
      "remove_old_forecast_files": false,
      "clean_dem": false,
      "move_stream_network_to_thalweg": true,
      "relocate_misplaced_streams": true,
      "minimize_output_files": false,
      "new_strm_threshold_km2": 0.25,
      "burn_streams": true,
      "use_dem_derived_channel_mask": true,
      "dem_flattens_rivers": "no",
      "drop_multilinestrings": false,
      "StrmOrder_Field": "StreamOrde",
      "area_km2_field": "TotDASqKM",
      "lakes": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/IN_WhiteRiver_Seymour/Lakes/all_lakes_filtered_trimmed_tiled.parquet",
      "ocean": null,
      "land_watervalue": 80,
      "use_specified_depth_for_bathy_mask": false,
      "disable_bathymetry": false,
      "outlet_exchange": "off",
      "arc_args": {
        "Depth_Varying_N": true,
        "shallow_factor": 4.83,
        "k_decay": 12.9,
        "deep_factor": 1,
        "Subcell_Channels": true,
        "Standard_Step_Eddy_Length": 943,
        "Bathy_Smooth_Banks": false,
        "Bathy_Smooth_Bed": true,
        "Bathy_Bed_Cap": false,
        "Gen_Dir_Dist": 13,
        "Degree_Manip": 0.0,
        "Degree_Interval": 1.0,
        "Low_Spot_Range": 0,
        "Bathy_Trap_H": 0.012,
        "FindBanksBasedOnLandCover": false,
        "Bathy_Use_Banks": true,
        "coefficient_width": 2.44,
        "exponent_width": 0.34,
        "coefficient_depth": 0.27,
        "exponent_depth": 0.21,
        "Stream_Slope_Method": "local_average",
        "Gen_Slope_Dist": 120,
        "Standard_Step": true,
        "Valley_Sections": true,
        "Valley_Dir_Widths": 13.9,
        "Valley_Dir_Dist": 120,
        "Drop_Edge_Sections": true,
        "Edge_Margin": 100.0,
        "VDT_Database_NumIterations": 15
      },
      "make_curvefile": true,
      "make_vdt": true,
      "make_ap_database": false,
      "vdt_file_extension": "txt",
      "make_cross_section_file": false,
      "mapper": "Curve2Flood-FLDPLNpy",
      "use_parquet": false,
      "fldpln_library_args": {
        "max_profile_deviation": 0.277,
        "spill_decay": 0.089
      },
      "curve2flood_args": {
        "FLDPLN_Min_Flood_Depth": 0.034,
        "Make_Output_GPKG": true
      },
      "make_depth_maps": true,
      "make_velocity_maps": false,
      "make_wse_maps": false,
      "make_fist_inputs": false,
      "estimate_direct_economic_consequences": false,
      "estimate_indirect_economic_consequences": false,
      "overwrite": true,
      "overwrite_floodmaps": true,
      "compression": "LZW",
      "raise_errors_if_nothing_in_domain": true,
      "parallel": false,
      "profile": false,
      "quiet": false,
      "use_yaml": false,
      "short_file_names": false,
      "name": "RnR_t1"
    }
  ]
}
```

See the [configuration reference](configuration.md) for individual
settings, [GUI usage](usage.md#gui) for the interface, and
[How it works](methods.md) for hydraulic preparation and mapping.
