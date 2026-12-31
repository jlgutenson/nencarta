# Kentucky test case: CONUS flood mapping with the National Water Model

This is the CONUS (contiguous United States) example, using NWM forecasts
and U.S. building-impact data. For an OCONUS example using GEOGLOWS daily
reanalysis, see the [Esmeraldas River, Ecuador test case](test_case_oconus.md).

This walkthrough is adapted from the eastern Kentucky demo from the May 27, 2026
CIROH DevCon workshop to make flood maps and estimate building damage with
the current NenCarta workflow. It follows the workshop's sequence: prepare
the data, enter parameters in NenCarta's GUI, run the models, and inspect the
results in GIS.
The settings below replace those in the workshop screenshots.

The run is named `KY_Demo`. It requests the National Water Model (NWM)
medium-range forecast issued on **February 14, 2025, at 00 UTC**, maps it with
`Curve2Flood-FLDPLNpy`, and estimates impacts with Go-Consequences and the
National Structure Inventory (NSI). Both the VDT database and rating curves
are written; the flood mapper uses the VDT database when both are supplied.

!!! note "Which flows does this test case represent?"
    The date and hour select a forecast's **issue time**, rather than the
    maximum flooding over the February 2025 Kentucky event. For the NWM
    medium-range ensemble, NenCarta finds each member's peak flow for each
    reach, then maps the minimum, median, and maximum of those peaks. These
    three scenarios summarize the forecast ensemble; their flood-map
    agreement percentages are not calibrated flood probabilities.

    With an NWM API key, NenCarta first tries the NWM forecast API, then the
    public Google Storage forecast archive. Without a key, it starts with
    the public archive; supply the flow-statistics CSV described below to
    use this option. If no forecast is available, the forecast request fails.

## 1. Prepare the software

Follow [Installation](installation.md) to install NenCarta, ARC, and
Curve2Flood into the `nencarta_py312` conda environment. Use current versions
of all three packages so the ARC and FLDPLN arguments below are recognized.

This walkthrough enables flood-damage estimation, so also install Docker
Desktop and build the Go-Consequences image. From the NenCarta
repository folder, run the following commands. The Dockerfile retrieves
Go-Consequences from GitHub:

```powershell
conda activate nencarta_py312
flood-mapping -h
docker build --progress=plain --file Dockerfile.prod -t go-consequences:latest .
docker info
```

Keep Docker Desktop running when you run the test case. NenCarta needs
internet access to retrieve land cover, forecast data, and NSI structures
for the impact calculation. NWM flow statistics are also downloaded unless
you supply the CSV described below.

## 2. Download and arrange the inputs

Download the DEM, stream network, and Manning's n table from the
[Kentucky test dataset on HydroShare](https://www.hydroshare.org/resource/ed41fdba26604fb895a448a0b8d373b6/).
Use `DEM.tif`, `StreamShapefile_NHDPlusv21.gpkg`, and
`Rickys_FLDPLN_AR_Manning_n_MED.txt`. This configuration uses `DEM.tif`
directly; `DEM.vrt` is not needed.

Download these additional inputs from their separate HydroShare resources:

| Input | HydroShare resource | File to download |
| --- | --- | --- |
| Flow statistics, if you have no NWM API key | [NWM return-period data](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/) | `NWM_return_period_data.csv` |
| Lake polygons, required for this test case with either flow option | [Lake polygons](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/) | `all_lakes_filtered_trimmed_tiled.parquet` |

Use the flow-statistics CSV from the linked NWM return-period resource for
this walkthrough. For lakes, download the GeoParquet file (about 446 MB);
the GeoPackage in the same resource is an alternative format and is not
needed when using the GeoParquet file. Arrange the downloaded files as follows:

```text
Test_Cases/KY_Devcon/
    DEM_projected_clipped_NHDPlus/
        DEM.tif
    StrmShp/
        StreamShapefile_NHDPlusv21.gpkg
    Lakes/
        all_lakes_filtered_trimmed_tiled.parquet
    Rickys_FLDPLN_AR_Manning_n_MED.txt
    NWM_return_period_data.csv             # Use if you have no NWM API key
    Results/                              # NenCarta writes here
```

The example uses this root directory:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon
```

If your data is elsewhere, select your local files and output folder in
the GUI. Enter paths for the DEM, stream network, Manning's n table, lake
polygons, and output folder. Without an NWM API key, also select the
flow-statistics CSV.

The stream network must retain `COMID` and `TOCOMID`, the default reach
and downstream reach IDs for NWM. This example also uses `StreamOrde` for
stream order and `TotDASqKM` for drainage area in square kilometres. Use
the projected, clipped DEM named above.

### Download the Manning's n table

Download
[`Rickys_FLDPLN_AR_Manning_n_MED.txt`](https://www.hydroshare.org/resource/ed41fdba26604fb895a448a0b8d373b6/data/contents/Rickys_FLDPLN_AR_Manning_n_MED.txt)
from the same HydroShare resource and place it directly in `KY_Devcon`.
Use this supplied file for the walkthrough. Its tab-separated contents
are shown below for reference; you do not need to create the table manually.

```text
LC_ID	Description	Manning_n
10	Tree Cover	0.090
20	Shrubland	0.050
30	Grassland	0.066
40	Cropland	0.060
50	Builtup	0.075
60	Bare	0.030
70	SnowIce	0.030
80	Water	0.041
90	Emergent_Herb_Wet	0.100
95	Mangroves	0.100
100	MossLichen	0.100
```

These class IDs match ESA WorldCover. `land_watervalue: 80` identifies
water. NenCarta retrieves the land-cover raster; it is not one of the
files you need to download manually for this example.

NenCarta's default ESA WorldCover Manning's n table uses **a priori**
roughness values: values assigned by land-cover class before local
calibration, following the modeling approach in the studies on
[synthetic rating curves and flood inundation maps](https://onlinelibrary.wiley.com/doi/full/10.1111/jfr3.70135)
and
[riverine topobathymetric surfaces](https://www.sciencedirect.com/science/article/pii/S1364815225001719).
The built-in values match Table 3 of the first article. They provide a
starting point when a custom roughness table is not supplied.

This test case overrides that default with the supplied custom table.
The four changed classes are:

| ESA WorldCover class | NenCarta default n | HydroShare test-case n |
| --- | --- | --- |
| Tree cover (10) | 0.120 | 0.090 |
| Grassland (30) | 0.030 | 0.066 |
| Cropland (40) | 0.035 | 0.060 |
| Water (80) | 0.030 | 0.041 |

The other classes retain the default values. On the **ARC** tab, select
**My own table** and browse to the downloaded file, as specified below.
To use the default a priori table in a separate comparison run, select
**NenCarta's table, for ESA WorldCover** instead. Keep **My own table**
selected to reproduce this walkthrough.

### Download the lake polygons

Download
[`all_lakes_filtered_trimmed_tiled.parquet`](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/data/contents/all_lakes_filtered_trimmed_tiled.parquet)
from the lake-polygons resource and place it in `KY_Devcon/Lakes`.
On **Preprocessing**, under **Lakes and Ocean**, use **Browse...** beside
**Lake polygons** (`lakes`) to select the file. Leave **Lake filter JSON**
empty; this walkthrough uses the polygons with `Curve2Flood-FLDPLNpy`.

The polygons let NenCarta cut the moved stream network at lakes and keep
lakes out of the FLDPLN library. NenCarta reads the polygons overlapping
the DEM. Use this lake input whether you supply an API key or the
flow-statistics CSV. Keep **Remake everything that already exists** on
when rebuilding a previous run with this lake input.

There is also an option to filter oceans (`ocean`) but since we're testing in Kentucky,
we won't need that filter. That is, unless we can sell you some ocean front 
property in Kentucky...

### Choose an NWM API key or the supplied flow-statistics file

**If you have an NWM API key, please provide it** in **NWM API key** on
the GUI's **Inputs** tab. Leave **Flow statistics file** on
**Preprocessing** empty so NenCarta retrieves the NWM statistics. If you
already supply the key through the `NWM_API_KEY` environment variable,
launch the GUI from that terminal and leave the key field blank. See the
[NWM API key setting](configuration.md#json-nwm_api_key) for the key-request
link.

**If you do not have a key**, download
[`NWM_return_period_data.csv`](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/data/contents/NWM_return_period_data.csv)
from the [NWM return-period resource](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/)
and place it directly in `KY_Devcon`. Leave
**NWM API key** blank. On **Preprocessing**, use **Browse...** beside
**Flow statistics file** (`reanalysis_file`) to select:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/NWM_return_period_data.csv
```

This CSV includes `COMID`, `rp2`, and `rp100_premium`, along with the other
return-period flows. NenCarta uses it directly for bathymetry and
hydraulic-library flow statistics, bypassing their download and allowing
you to omit the API key. Keep **Streamflow source** set to **NWM Medium
Range** and **Flood maps of** set to **Forecast**. The CSV does not contain
the requested forecast; without a key, NenCarta retrieves forecast flows
from the public NWM archive. If no forecast is available, the forecast
request fails.

## 3. Open the NenCarta GUI

Open a terminal or command prompt window, activate the environment, and start the graphical interface:

```powershell
conda activate nencarta_py312
flood-mapping gui
```

Keep Docker Desktop running. Enter the parameters in the tabs below. Use
**Browse...** to select files and folders; enter paths without surrounding
quotes. The GUI remembers previous sessions, so review every tab and remove
old entries from the additional-argument tables before entering this case.
Fields appear when the selections that use them are enabled. Select the
FLDPLN mapper on **Mapping** before entering its library settings.

## 4. Enter the parameters

In the tables below, **On** means check the box and **Off** means clear it.
Names in parentheses identify the setting behind the GUI control.

### Inputs tab

| GUI control | Entry |
| --- | --- |
| Watershed name (`name`) | `KY_Demo` |
| Output folder (`output_dir`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/Results` |
| Representative cross sections only (skip all mappers) | **Off** |
| Make representative cross sections | **Off** |
| DEM source | **A DEM file** |
| DEM file (`dem`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/DEM_projected_clipped_NHDPlus/DEM.tif` |
| Buffer the DEM: cut a larger one from source DEMs | **Off** |
| Stream network | **One stream network file** |
| Stream network file (`flowline`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/StrmShp/StreamShapefile_NHDPlusv21.gpkg` |
| Streamflow source | **NWM Medium Range** |
| NWM API key | If you have a key, enter it here (or supply `NWM_API_KEY` through the environment). Otherwise leave blank and select the supplied flow-statistics CSV on **Preprocessing**. |
| Reach ID field / Downstream reach ID field | Leave blank to use NWM's `COMID` / `TOCOMID` defaults |
| Write the stream networks as GeoParquet (`streams_as_parquet`) | **On** |
| Leave out reaches (`exclude`) | Leave empty |

### Preprocessing tab

In **Flows**, enter:

| GUI control | Entry |
| --- | --- |
| Flow for the bathymetry (`specified_bathyflow_field`) | `rp2` |
| Highest flow for the rating curves (`specified_highflow_field`) | `rp100_premium` |
| Flow statistics file (`reanalysis_file`) | With an API key, leave empty to retrieve NWM statistics. Without a key, browse to `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/NWM_return_period_data.csv`. |
| Flood maps of (`floodmap_mode`) | **Forecast** |
| Forecast date (`forensic_forecast_date`) | `20250214` |
| Forecast hour (UTC) (`forensic_forecast_hour`) | `00` |
| Remove old forecast flood maps | **Off** |

`rp2` supplies the flow used to size channel depth below the banks.
`rp100_premium` supplies the upper flow for building the hydraulic library.
The flood maps use the selected forecast's flows.

In **Hydrography**, enter:

| GUI control | Entry |
| --- | --- |
| Clean the DEM: smooth its stream channels first (`clean_dem`) | **Off** |
| Move the streams onto the DEM's flow paths (`move_stream_network_to_thalweg`) | **On** |
| Before moving them, redraw the reaches the DEM shows are off their river (`relocate_misplaced_streams`) | **On** |
| After moving them, delete the source and redrawn streams (`minimize_output_files`) | **On** |
| Smallest drainage area of the flow paths to move onto (`new_strm_threshold_km2`) | `0.25` km² |
| Burn the streams into the DEM (`burn_streams`) | **On** |
| Find the channel the DEM shows (`use_dem_derived_channel_mask`) | **On** |
| The DEM flattens every river wide enough to show (`dem_flattens_rivers`) | `no` |
| Leave out reaches drawn in pieces (multilinestrings) | **Off** |
| Leave out reaches whose baseflow is below | Leave empty |
| Stream order field (`StrmOrder_Field`) | `StreamOrde` |
| Drainage area field (km²) (`area_km2_field`) | `TotDASqKM` |
| Process only some stream orders | **Off** |

In **Lakes and Ocean**, enter:

| GUI control | Entry |
| --- | --- |
| Lake filter JSON (`lake_filter_json`) | Leave empty |
| Lake polygons (`lakes`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/Lakes/all_lakes_filtered_trimmed_tiled.parquet` |
| Ocean polygons (`ocean`) | Leave empty |

In **Land Cover**, leave **Use land cover tiles
instead of downloading them** off and set **Land cover value of water** to
`80`. In **Water Mask**, choose **The streams and the water beside them at
the river's level**. This keeps `use_specified_depth_for_bathy_mask` false.

### ARC tab

Set the fields in **Cross Sections**, **Bathymetry**, **Slope**, and
**Manning's n** as follows:

| GUI control | Entry |
| --- | --- |
| Cells either side to fit the stream's direction to (`Gen_Dir_Dist`) | `13` |
| Angle range to search for the narrowest section (`Degree_Manip`) | `0` |
| Angle step (`Degree_Interval`) | `1` |
| Points either side to look for lower ground (`Low_Spot_Range`) | `0` |
| Carve bathymetry into the DEM | **On**; this sets `disable_bathymetry` to false |
| Share of the top width each sloping side takes (`Bathy_Trap_H`) | `0.012` |
| Find the banks where the land cover's water ends (`FindBanksBasedOnLandCover`) | **Off** |
| Rebuild the channel below its banks (bankfull), instead of below the DEM's water surface (`Bathy_Use_Banks`) | **On** |
| Width coefficient (`coefficient_width`) | `2.44` |
| Width exponent (`exponent_width`) | `0.34` |
| Size the channel's depth from its drainage area (power law) instead of from its flow | **Off**; omit `coefficient_depth` and `exponent_depth` |
| Slope method (`Stream_Slope_Method`) | `local_average` |
| Cells either side the slope is measured over (`Gen_Slope_Dist`) | `120` |
| Manning's n of each land cover class | **My own table** |
| Manning's n table (`mannings_text_file`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/Rickys_FLDPLN_AR_Manning_n_MED.txt` |

The slope-percentile fields are hidden with `local_average`; they are not
used by this slope method.

In **Advanced**, enter:

| GUI control | Entry |
| --- | --- |
| Link the water surfaces along the stream network by the standard step (`Standard_Step`) | **On** |
| Use a separate cross section orientation for overbank flow (`Valley_Sections`) | **On** |
| Channel widths along the stream either way for the valley's direction (`Valley_Dir_Widths`) | `13.9` |
| Cells either way, where a reach has no banks (`Valley_Dir_Dist`) | `120` |
| Drop rating curves whose water reaches the DEM's edge (`Drop_Edge_Sections`) | **On** |
| Distance from the edge that counts as reaching it (`Edge_Margin`) | `100` m |
| Start rivers leaving the DEM from the neighbouring DEMs' water (`outlet_exchange`) | `off` |

Under **More ARC settings**, use **Add argument** to enter each row below
in the **Parameter** and **Value** columns. Edit an existing row if the
parameter is already present, and remove unrelated saved arguments.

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

This leaves bank smoothing off, bed smoothing on, and the bed-grade cap off.
The standard-step eddy length is in metres.

In **Outputs**, enter:

| GUI control | Entry |
| --- | --- |
| Make the curve file (`make_curvefile`) | **On** |
| One rating curve per reach, not per stream cell (`Reach_Average_Curve_File`) | **Off** |
| Make the VDT database (`make_vdt`) | **On** |
| Flows in each rating curve (`VDT_Database_NumIterations`) | `15` |
| Make the AP database (`make_ap_database`) | **Off** |
| VDT and AP database file type (`vdt_file_extension`) | `txt` |
| Make the cross-section file (`make_cross_section_file`) | **Off** |

### Mapping tab

| GUI control | Entry |
| --- | --- |
| Mapper | `Curve2Flood-FLDPLNpy` |
| Write the FLDPLN stream info table as Parquet (`use_parquet`) | **Off** |
| FLDPLN solver | `iterative` |
| Depth step (`dh`) | `0.5` m |
| Keep routing water that spills over low divides (`iterative_spill`) | **Off** |
| Build the FLDPLN library with several processes | **Off** |
| Least depth a spill stops at (`fldmn`) | `0.1` m |
| Shallowest water that floods a cell in the flood map (`FLDPLN_Min_Flood_Depth`) | `0.034` m |
| Deepest flood the library covers (`fldmx`) | `25` m |
| Head a spill loses per cell (`spill_decay`) | `0.089` m |
| Flood the land cover's water and the stream cells (`Flood_WaterLC_and_STRM_Cells`) | **On** |
| Flood the bathymetry water mask (`Flood_Bathy_Mask`) | **Off** |
| Make depth maps | **On** |
| Make velocity maps | **Off** |
| Make water surface elevation maps | **On** |
| Also write the flood extents as GeoPackages (`Make_Output_GPKG`) | **On** |
| Text added to the flood maps' names | Leave empty |

In **More FLDPLN library arguments**, add:

| Parameter | Value |
| --- | --- |
| `max_profile_deviation` | `0.277` |

This is the bed-profile deviation in metres used when splitting the
library's stream segments. Leave other additional library arguments empty;
the model defaults apply, including `max_reach_length: 5000` m. Leave
**More Curve2Flood settings** empty after entering its dedicated fields.

### FIST and Go Consequences tabs

| Tab and GUI control | Entry |
| --- | --- |
| **FIST**: Make FIST inputs | **Off** |
| **Go Consequences**: Estimate direct economic consequences with Go-Consequences | **On** |
| **Go Consequences**: Estimate indirect economic consequences with ECAM | **Off** |

### Run tab

| GUI control | Entry |
| --- | --- |
| Remake everything that already exists (`overwrite`) | **On** |
| Remake flood maps that already exist (`overwrite_floodmaps`) | **On** |
| Raster compression | `LZW` |
| Stop when a DEM has no streams or data | **On** |
| Process the DEMs in parallel | **Off** |
| Print how long each step took | **On** |
| Hide ARC's and Curve2Flood's progress | **Off** |
| Write ARC's and Curve2Flood's input files as YAML | **Off** |
| Short file names: drop the source and DEM prefix | **Off** |
| Folders / File names tables | Leave empty |

See [Configuration](configuration.md) for explanations of individual
settings and [GUI usage](usage.md#gui) for general interface behaviour.

## 5. Validate and start the simulation

1. Select **Validate** and resolve any reported configuration errors.
2. Select **Preview JSON** to review the settings generated by the form.
   Confirm the watershed name, input paths, `NWM_medium_range`, forecast
   date `20250214`, and hour `00`. If no API key is supplied, confirm
   `reanalysis_file` points to the downloaded `NWM_return_period_data.csv`.
   Confirm `lakes` points to `all_lakes_filtered_trimmed_tiled.parquet` in
   your `Lakes` folder. Check that the depth power-law coefficients
   are absent, `Bathy_Use_Banks` and `Standard_Step` are true, and depth and
   WSE maps are enabled. The preview is a review of the GUI entries; parameter
   entry and execution stay in the GUI.
3. Confirm Docker Desktop is running, then select **Start Simulation**.
4. Watch the log for input preparation, ARC, FLDPLN mapping, and
   Go-Consequences. Check for errors and forecast fallback messages before
   inspecting the output files. A completion message alone does not confirm
   that every stage succeeded.

### What happens during the run

NenCarta processes this single DEM without a buffer. It relocates and
moves the streams onto DEM flow paths, prepares the stream raster and
land cover, and either downloads flow statistics using the API key or
reads the supplied `reanalysis_file`. Stream burning remains
enabled even though the separate DEM-cleaning step is off.
The supplied lake polygons cut the moved stream network at lakes and
exclude lakes from the FLDPLN library.

Before rasterization, burning, or stream movement, NenCarta checks that each
domain reach has usable flow statistics. Reaches missing from the table or
with invalid `rp2` or `rp100_premium` values are removed from the workspace
network and reported in the log. Zero `rp2` is allowed; `rp100_premium` must
be positive. The original input files are unchanged. Rebuild cached inputs
with **Remake everything that already exists** on if this filter removes
reaches from a previously processed domain.

ARC estimates channel bathymetry and hydraulic tables using the supplied
roughness, depth-varying n, standard-step, valley-section, and subcell
settings. The bathymetry is combined with the DEM. NenCarta builds the
FLDPLN library, retrieves the requested flows, and maps inundation, depth,
and water surface elevation. Go-Consequences then uses the depth map and NSI structures to
estimate building impacts. [How it works](methods.md) explains these stages.

Both **Remake everything that already exists** and **Remake flood maps
that already exist** are on for this walkthrough. For a later run that
reuses completed inputs, turn the first off and leave the second on to
regenerate only the maps. Rebuild the inputs after changing ARC or FLDPLN
library settings so that the updated parameters take effect. Old forecast
maps are retained because their removal is off. Turning **Remake everything that already exists**
off is akin to using the pre-processing data in an operational setting. 



## 6. Find the outputs

For the example paths, the workspace is:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/KY_Devcon/Results/KY_Demo
```

| Folder | What to inspect |
| --- | --- |
| `ARC_InputFiles` | Text input files written for ARC and the mapper. These record the model inputs and effective model settings. |
| `DEM_Updated` | DEM products from stream burning and other terrain preparation. Turning off `clean_dem` does not make this folder necessarily empty. |
| `STRM` | Stream rasters and the moved network, `DEM_matched.parquet`. The clipped source and relocated networks are deleted after moving because `minimize_output_files` is true. |
| `FlowDirection` | `DEM_flowdir.tif`, used by the FLDPLN workflow. |
| `LAND` | The processed land-cover raster. The custom Manning's n table remains at its configured input path. |
| `FLOW` | Downloaded flow statistics and the selected forecast's flow CSV. If `reanalysis_file` is supplied, the statistics remain at the configured input path. Inspect the forecast CSV's `rivid`, `min`, `median`, and `max` fields alongside the log to understand the mapped flows. |
| `VDT` | `NWM_DEM_VDT_Database_Bathy.txt` and `NWM_DEM_CurveFile_Bathy.csv`. |
| `Bathymetry` | The water mask, `NWM_DEM_ARC_Bathy.tif`, and the combined terrain and bathymetry surface, `NWM_DEM_FS_Bathy.tif`. |
| `FLDPLN` | `DEM_stream_info.csv` and the FLDPLN library. `use_parquet: false` controls the stream-info table, independently of GeoParquet stream-network output. |
| `FloodMap` | Forecast flood-extent raster and GeoPackage, depth and water surface elevation rasters. |
| `Consequences` | The WGS84 depth copy in feet, Go-Consequences JSON input, and the building-results GeoPackage. Indirect results and supporting files also go here when enabled. |

Forecast products include the source, DEM name, issue date, and NWM hour.
With this configuration, the current naming scheme gives:

```text
FloodMap/
    NWM_medium_range_DEM_ARC_Flood_NWM_medium_range_ARC_FloodForecast_20250214_00.tif
    NWM_medium_range_DEM_ARC_Flood_NWM_medium_range_ARC_FloodForecast_20250214_00.gpkg
    NWM_medium_range_DEM_ARC_FloodDepth_NWM_medium_range_ARC_FloodForecast_20250214_00.tif
    NWM_medium_range_DEM_ARC_FloodWSE_NWM_medium_range_ARC_FloodForecast_20250214_00.tif
Consequences/
    NWM_medium_range_DEM_ARC_FloodDepth_NWM_medium_range_ARC_FloodForecast_20250214_00_WGS84_ft.tif
    NWM_medium_range_DEM_ARC_FloodDepth_NWM_medium_range_ARC_FloodForecast_20250214_00_WGS84_ft_consequences.json
    NWM_medium_range_DEM_ARC_FloodDepth_NWM_medium_range_ARC_FloodForecast_20250214_00_WGS84_ft_consequences.gpkg
```

The repeated source text is part of the current NWM naming scheme.
These are expected filenames, rather than evidence that a run completed.
See [Output folders](configuration.md#output-folders) for the full layout.

## 7. Inspect the maps and building impacts

Open QGIS, ArcGIS Pro, or another GIS application:

1. Add the original DEM, the moved stream network, and the forecast extent
   GeoPackage or raster. Check that the moved network follows the valleys
   and that the flood map covers the intended domain.
2. Add the `ARC_FloodDepth` raster without the `_WGS84_ft` suffix. Display
   positive depths with a graduated colour scale and make NoData
   transparent. The model depth raster is in metres for this test case.
3. Inspect the extent raster's values. With distinct ensemble peak flows,
   values near `33`, `66`, and `100` indicate agreement among the three
   mapped minimum, median, and maximum peak scenarios. They are scenario
   agreement percentages, rather than calibrated flood probabilities.
   For this medium-range forecast, the three scenarios can have different
   extents. Water and stream cells are also included by
   `Flood_WaterLC_and_STRM_Cells`.
4. Add the `ARC_FloodWSE` raster. It gives water surface elevation in metres
   relative to the model DEM's vertical reference, rather than depth above
   the ground. Inspect the longitudinal water surface along the moved
   network and investigate abrupt jumps or unexpectedly high stages.
5. Add the `results` layer from the consequences GeoPackage and inspect
   individual structures. The consequences calculation reads the
   `_WGS84_ft` depth copy: its depths and the damage calculation's depth
   values are in **feet**. Do not compare them directly with the metre
   depth raster without conversion.
6. Symbolize structures by estimated structure or content damage, and
   inspect their occupancy types and depth values. Confirm the log
   reports successful NSI retrieval and consequences processing before
   treating an empty layer as an absence of impacts.

The building table includes fields such as `fd_id` (structure identifier),
`depth`, damage category, occupancy, structure damage, content damage,
and day/night population counts. Field labels can vary with the installed
Go-Consequences version. Population counts describe exposure; they are
not casualty estimates.

Go-Consequences accounts for foundation height when converting flood
depth to depth above the finished floor. It applies occupancy-specific
depth-damage relationships to structure and content values. Damage
estimates describe replacement costs in 2025 dollars when using the 
2026 version of the NSI.

The beginning of [this video](https://www.youtube.com/watch?v=Wv5BsC5Lyjk)
contains drone footage of flooding in downtown Hazard, Kentucky. How does
your forecasted flood map compare to what you see in these videos?  

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Input file not found | Download the DEM, stream network, and roughness table from the Kentucky resource; the lake GeoParquet from the lake-polygons resource; and, without an API key, the CSV from the NWM return-period resource linked above. Use the GUI's **Browse...** buttons to select the local files and output folder. For roughness, select **My own table** on the **ARC** tab. |
| Missing NWM API key | If you have a key, enter it on **Inputs** or set `NWM_API_KEY` before starting the GUI. Otherwise, download `NWM_return_period_data.csv` from the [NWM return-period resource](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/) and select it under **Preprocessing → Flow statistics file** (`reanalysis_file`). Use a current NenCarta version with the key bypass. |
| Unknown ARC or FLDPLN argument | Confirm the active environment has current ARC and Curve2Flood installations. Check argument names in the **More ARC settings** and **More FLDPLN library arguments** tables against [Configuration](configuration.md). |
| Forecast download fails | Inspect the API/archive error and the flow-source messages. The requested historic forecast may be unavailable. To map retrospective streamflow explicitly, select Reanalysis mode and set its date and hour. |
| No streams or flow data in the domain | Check the DEM footprint and projection, network overlap, and the `COMID`, `TOCOMID`, and `TotDASqKM` fields. This configuration stops on an empty domain. |
| Expected intermediate stream files are missing | `minimize_output_files: true` deletes the source and relocated stream outputs after moving them. Inspect `DEM_matched.parquet`. |
| Flood maps exist but consequences are missing or incomplete | Check Docker is running, the `go-consequences:latest` image exists, and NSI requests succeeded. Read the consequences log; a flood map alone does not establish successful damage estimation. |

## Walkthrough sources

The teaching sequence is adapted from *Using Streamflow Forecasts to
Produce Flood Impact Forecasts*, Joseph Gutenson and Mike Follum,
CIROH DevCon, May 27, 2026. The terrain, stream network, and roughness
table come from the
[Kentucky HydroShare resource](https://www.hydroshare.org/resource/ed41fdba26604fb895a448a0b8d373b6/),
replacing the workshop's original Google Drive download. Additional inputs
come from the
[NWM return-period resource](https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324/)
for users without an API key and the
[lake-polygons resource](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/)
for both flow options.

The default a priori roughness values and their modeling context are
described in these journal articles:

- Gutenson et al. (2025), [synthetic rating curves and flood inundation maps](https://onlinelibrary.wiley.com/doi/full/10.1111/jfr3.70135), *Journal of Flood Risk Management*, 18(4), e70135. See Table 3 for the default ESA WorldCover Manning's n values.
- Gutenson et al. (2025), [riverine topobathymetric surface estimation](https://www.sciencedirect.com/science/article/pii/S1364815225001719), *Environmental Modelling & Software*, 191, 106487. DOI: `10.1016/j.envsoft.2025.106487`.
