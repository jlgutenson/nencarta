# Ecuador test case: Esmeraldas River, OCONUS / GEOGLOWS

This walkthrough maps flood extent and depth in the Esmeraldas River basin
in Ecuador using GEOGLOWS V2 daily reanalysis and six FABDEM tiles. It is
the OCONUS (outside the contiguous United States) example. 

The run is named `ECU_r1`. It uses ARC to estimate channel bathymetry and
rating curves, then `Curve2Flood-FLDPLNpy` to map the flows for
**November 28, 2026, in UTC**. This period in Ecuador conincided with a 
[powerful El Niño that caused water rescues, evacuations, and road closures](https://www.theguardian.com/world/2026/nov/28/rivers-overflow-peru-ecuador-powerful-el-nino-drenches-region).

| Item | This example |
| --- | --- |
| Terrain | Six FABDEM V1.2 GeoTIFFs, buffered using the adjacent supplied tiles |
| Stream network | Upstream-traced GEOGLOWS V2 Esmeraldas network |
| Flows to map | GEOGLOWS V2 daily reanalysis, `reanalysis_date: "20261128"` |
| Bathymetry flow | `rp2` |
| Rating-curve high flow | `rp100_premium` |
| Mapper | `Curve2Flood-FLDPLNpy`, with a separate library for each DEM |
| Outlet exchange | `pass1` for all six DEMs, followed by `pass2` to build the flood maps |
| Requested maps | Flood extent raster and GeoPackage, and flood depth raster |
| Building impacts and FIST | Disabled |

## 1. Understand the mapped flows

`floodmap_mode: "reanalysis"` selects the modeled daily mean discharge for
the requested day. GEOGLOWS reports interval-start dates in UTC, so this
example represents the daily average beginning at 00:00 UTC on November 28,
2026. Flows are in cubic metres per second. See the
[GEOGLOWS retrospective-data description](https://training.geoglows.org/rfs/datasets/retrospective/).

The date is an example scenario, rather than a forecast issue time or a
claim that the map reproduces a documented flood event. Independent flood
observations would be needed to evaluate the resulting inundation.

NenCarta writes the selected daily value into the `median`, `min`, and
`max` columns of its reanalysis flow CSV. Because there is only one streamflow
for each stream reach in the GEOGLOWS reanalysis data, all three columns contain the
same flow for a given reach. Leave `reanalysis_hour` unset for these daily GEOGLOWS flows. 

The flow statistics used to build the hydraulics have a different role:
`rp2` sets the bathymetry baseflow and `rp100_premium` sets the upper flow
covered by the rating curves. Neither changes the selected reanalysis
date into a return-period scenario. NenCarta retrieves the statistics
from GEOGLOWS and includes its flow duration curves because `include_fdc`
is true. 

## 2. Prepare the software

Follow [Installation](installation.md) to install NenCarta, ARC, and
Curve2Flood in the `nencarta_py312` environment. Use versions that support
reanalysis mode and DEM-specific FLDPLN library filenames.

```powershell
conda activate nencarta_py312
flood-mapping -h
```

Internet access is needed for GEOGLOWS flow statistics, the daily
reanalysis data, and ESA WorldCover land cover. This OCONUS example uses
downloaded FABDEM tiles instead of automatic USGS DEM downloads. It does
not invoke the CONUS-only NSI/Go-Consequences workflow:
`estimate_direct_economic_consequences`, `estimate_indirect_economic_consequences`,
and `make_fist_inputs` are false. Docker is not
required for this test case.

## 3. Download the inputs

Download the terrain and stream network from the
[Ecuador test dataset on HydroShare](https://www.hydroshare.org/resource/d451b91670fe4131a1b213b1d418fb80/).
Select the six `.tif` files in `DEM_FABDEM_subset` and the GeoPackage in
`StrmShp`:

| Input | Files in the resource |
| --- | --- |
| North of the equator | `N00W078_FABDEM_V1-2.tif`, `N00W079_FABDEM_V1-2.tif`, `N00W080_FABDEM_V1-2.tif` |
| South of the equator | `S01W078_FABDEM_V1-2.tif`, `S01W079_FABDEM_V1-2.tif`, `S01W080_FABDEM_V1-2.tif` |
| Esmeraldas upstream stream network | `StreamShapefile_GEOGLOWSv2_Esmeraldas_Upstream.gpkg` |

The resource also contains `.vrt` files. They are not needed for this
configuration: `dem_filter: "*.tif"` selects the GeoTIFFs, and NenCarta
creates its own buffered VRTs because `use_vrt` is true.

Download the **GeoParquet** inputs from both additional resources:

| Input | HydroShare resource | File to download |
| --- | --- | --- |
| Lakes | [Lake polygons](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/) | `all_lakes_filtered_trimmed_tiled.parquet` |
| Ocean | [Ocean polygons](https://www.hydroshare.org/resource/a0e5adfe6ccf4873a45ec3335125d578/) | `World_Seas_IHO_v3_tiled.parquet` |

Use the `.parquet` versions for this walkthrough. Place both in the shared
`data` directory shown below. The ocean mask matters at this coastal
location; it is explicitly supplied along with the lake mask.

The stream network needs GEOGLOWS V2 identifiers: `LINKNO` for each reach
and `DSLINKNO` for its downstream reach. This configuration also uses
`strmOrder` and the drainage area in `DSContArea` (square metres).
NenCarta derives the area in square kilometres for the configured channel
width power law. Keep the network's IDs and attributes intact.

## 4. Arrange the files

The paths below match the supplied configuration's directory layout:

```text
nencarta_libraries/
    data/
        all_lakes_filtered_trimmed_tiled.parquet
        World_Seas_IHO_v3_tiled.parquet
    Test_Cases/
        Ecuador/
            DEM_FABDEM_subset/
                N00W078_FABDEM_V1-2.tif
                N00W079_FABDEM_V1-2.tif
                N00W080_FABDEM_V1-2.tif
                S01W078_FABDEM_V1-2.tif
                S01W079_FABDEM_V1-2.tif
                S01W080_FABDEM_V1-2.tif
            StrmShp/
                StreamShapefile_GEOGLOWSv2_Esmeraldas_Upstream.gpkg
            Results/                         # Created during the run
```

The GUI entries below use this absolute prefix:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries
```

If your files are elsewhere, browse to your own locations for the DEM
folder, six source DEMs, stream network, lake and ocean polygons, and output
folder. Select the published network named
`StreamShapefile_GEOGLOWSv2_Esmeraldas_Upstream.gpkg`.

The [complete example JSON](examples/ecuador_reanalysis.json) is an
optional parameter reference for comparison with **Preview JSON**. The
reference configures the initial outlet-exchange `pass1`. The steps below
enter the parameters and run both passes in the GUI.

## 5. Enter the parameters in the GUI

In the tables below, **On** means check the box and **Off** means clear it.
Names in parentheses identify the setting behind the GUI control.

### Inputs tab

| GUI control | Entry |
| --- | --- |
| Watershed name (`name`) | `ECU_r1` |
| Output folder (`output_dir`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/Ecuador/Results` |
| Representative cross sections only (skip all mappers) | **Off** |
| Make representative cross sections | **Off** |
| DEM source | **A folder of DEMs** |
| DEM folder (`dem_dir`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/Ecuador/DEM_FABDEM_subset` |
| DEM file pattern (`dem_filter`) | `*.tif` |
| Buffer the DEM: cut a larger one from source DEMs | **On** |
| Buffer distance (degrees) | `0.1` |
| Source DEMs (`source_dems`) | Select **all six `.tif` files** listed in section 3, from `DEM_FABDEM_subset` |
| Project the cut DEM to its UTM zone | **Off** |
| Write the cut DEM as a VRT | **On** |
| Download USGS DEMs into the folder where GEOGLOWS forecasts flooding (CONUS) | **Off** |
| Stream network | **One stream network file** |
| Stream network file (`flowline`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/Ecuador/StrmShp/StreamShapefile_GEOGLOWSv2_Esmeraldas_Upstream.gpkg` |
| Streamflow source | **GEOGLOWS V2** |
| Reach ID field / Downstream reach ID field | Leave blank to use GEOGLOWS V2's `LINKNO` / `DSLINKNO` defaults |
| Reach length field (meters) | Leave empty |
| Write the stream networks as GeoParquet (`streams_as_parquet`) | **On** |
| Leave out reaches (`exclude`) | Leave empty |

NenCarta processes each tile in **DEM folder** individually. **Source
DEMs** supplies terrain for their buffers; it does not merge the six tiles
into one processing domain. 

Only the supplied source tiles can contribute terrain to a buffer.
Adjacent tiles provide overlap within this six-tile subset; add the
appropriate neighboring FABDEM tiles to `source_dems` if a complete buffer
is required along an outer boundary of the subset. The outlet-exchange
steps below use the overlapping buffers and ARC's standard step to share
boundary-water information between neighboring tiles.

### Preprocessing tab

In **Flow**, enter:

| GUI control | Entry |
| --- | --- |
| Flow for the bathymetry (`specified_bathyflow_field`) | `rp2` |
| Highest flow for the rating curves (`specified_highflow_field`) | `rp100_premium` |
| Flow statistics file (`reanalysis_file`) | Leave empty to download GEOGLOWS statistics |
| Add flow duration curve flows (`include_fdc`) | **On** |
| Flow duration curve file / Flow duration curve variable | Leave empty to use GEOGLOWS data |
| Stop if reaches are missing from the flow data | **On** |
| Remote dataset access (optional) | Leave the table empty |
| Flood maps of (`floodmap_mode`) | **Reanalysis** |
| Reanalysis date (UTC) (`reanalysis_date`) | `20261128` |

The date selects the daily flow to map. The forecast fields and the
NWM-only reanalysis-hour selector are hidden for this setup.

In **Hydrography**, enter:

| GUI control | Entry |
| --- | --- |
| Clean the DEM: smooth its stream channels first (`clean_dem`) | **Off** |
| Move the streams onto the DEM's flow paths (`move_stream_network_to_thalweg`) | **On** |
| Before moving them, redraw the reaches the DEM shows are off their river (`relocate_misplaced_streams`) | **On** |
| After moving them, delete the source and redrawn streams (`minimize_output_files`) | **Off** |
| Smallest drainage area of the flow paths to move onto (`new_strm_threshold_km2`) | `0.25` km² |
| Burn the streams into the DEM (`burn_streams`) | **On** |
| Find the channel the DEM shows (`use_dem_derived_channel_mask`) | **On** |
| The DEM flattens every river wide enough to show (`dem_flattens_rivers`) | `no`, as in the supplied configuration |
| Leave out reaches drawn in pieces (multilinestrings) | **Off** |
| Leave out reaches whose baseflow is below | Leave empty |
| Stream order field (`StrmOrder_Field`) | `strmOrder` |
| Drainage area field (m²) (`area_m2_field`) | `DSContArea` |
| Drainage area field (km²) (`area_km2_field`) | Leave empty |
| Process only some stream orders | **Off** |

In **Lakes and Ocean**, enter:

| GUI control | Entry |
| --- | --- |
| Lake filter JSON | Leave empty |
| Lake polygons (`lakes`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/data/all_lakes_filtered_trimmed_tiled.parquet` |
| Ocean polygons (`ocean`) | `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/data/World_Seas_IHO_v3_tiled.parquet` |

In **Land Cover**, leave **Use land cover tiles instead of downloading
them** off and set **Land cover value of water** to `80`.
In **Water Mask**, select **The streams and the water beside them at the
river's level**. This keeps `use_specified_depth_for_bathy_mask` false.

### ARC tab

Set **Cross Sections**, **Bathymetry**, **Slope**, and **Manning's n**:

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
| Size the channel's depth from its drainage area (power law) instead of from its flow | **Off** |
| Slope method (`Stream_Slope_Method`) | `local_average` |
| Cells either side the slope is measured over (`Gen_Slope_Dist`) | `120` |
| Manning's n of each land cover class | **NenCarta's table, for ESA WorldCover** |

The slope-percentile fields are hidden with `local_average`. No custom
Manning's n table or depth power-law coefficients are supplied for this case.

In **Advanced**, enter:

| GUI control | Entry |
| --- | --- |
| Link the water surfaces along the stream network by the standard step (`Standard_Step`) | **On** |
| Use a separate cross section orientation for overbank flow (`Valley_Sections`) | **On** |
| Channel widths along the stream either way for the valley's direction (`Valley_Dir_Widths`) | `13.9` |
| Cells either way, where a reach has no banks (`Valley_Dir_Dist`) | `120` |
| Drop rating curves whose water reaches the DEM's edge (`Drop_Edge_Sections`) | **On** |
| Distance from the edge that counts as reaching it (`Edge_Margin`) | `100` m |
| Start rivers leaving the DEM from the neighbouring DEMs' water (`outlet_exchange`) | `pass1` initially; change to `pass2` after all six DEMs finish `pass1`, as described in section 6 |
| Folder the DEMs' passes share (`outlet_exchange_dir`) | Leave empty to use `C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/Ecuador/Results/outlet_exchange` for both passes |

Keep **Buffer the DEM** on **Inputs** and **Link the water surfaces along
the stream network by the standard step** on **ARC** enabled. Both are
required for outlet exchange. Use the same shared folder for every tile
and both passes.

Under **More ARC settings**, use **Add argument** to enter each row in
the **Parameter** and **Value** columns. Edit an existing row if the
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

In **Outputs**, enter:

| GUI control | Entry |
| --- | --- |
| Make the curve file (`make_curvefile`) | **On** |
| One rating curve per reach, not per stream cell | **Off** |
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
| Model type | `Deterministic` |
| Make depth maps | **On** |
| Make velocity maps | **Off** |
| Make water surface elevation maps | **Off** |
| Also write the flood extents as GeoPackages (`Make_Output_GPKG`) | **On** |
| Text added to the flood maps' names | Leave empty |

In **More FLDPLN library arguments**, add:

| Parameter | Value |
| --- | --- |
| `max_profile_deviation` | `0.277` |

This is the bed-profile deviation in metres used when splitting stream
segments. Leave other additional library arguments empty; model defaults
apply, including `max_reach_length: 5000` m. Leave **More Curve2Flood
settings** empty after entering its dedicated fields. The solver, depth
step, spill-routing, library-process, and depth-limit entries above make
the model defaults explicit so that saved GUI settings do not change this
case.

Turning off **Write the FLDPLN stream info table as Parquet** produces a CSV
stream-info table. It is independent of the GeoParquet stream-network output
selected on **Inputs**. Each DEM still receives its own FLDPLN library.

### FIST and Go Consequences tabs

| Tab and GUI control | Entry |
| --- | --- |
| **FIST**: Make FIST inputs | **Off** |
| **Go Consequences**: Estimate direct economic consequences with Go-Consequences | **Off** |
| **Go Consequences**: Estimate indirect economic consequences with ECAM | **Off** |


### Run tab

| GUI control | Entry |
| --- | --- |
| Remake everything that already exists (`overwrite`) | **On** |
| Remake flood maps that already exist (`overwrite_floodmaps`) | **On** |
| Raster compression | `LZW` |
| Stop when a DEM has no streams or data | **On** |
| Process the DEMs in parallel (`parallel`) | **On** |
| Processes (`num_workers`) | `3` |
| Print how long each step took (`profile`) | **Off** |
| Hide ARC's and Curve2Flood's progress (`quiet`) | **Off** |
| Write ARC's and Curve2Flood's input files as YAML | **Off** |
| Short file names: drop the `<source>_<DEM>_` prefix | **Off** |
| Folders / File names tables | Leave empty to retain DEM-specific output names |

The three processes run DEMs concurrently; **Build the FLDPLN library with
several processes** remains off. Timing reports are disabled for this test
case. Turn **Process the DEMs in parallel** off to troubleshoot with one
DEM processed at a time.

See [Configuration](configuration.md) for individual settings and
[GUI usage](usage.md#gui) for general interface behaviour.

## 6. Validate and run both outlet-exchange passes

1. Select **Validate** and resolve any reported configuration errors.
2. Select **Preview JSON** to review the settings generated by the form.
   Confirm `name: "ECU_r1"`, the input paths, all six `source_dems`,
   `streamflow_source: "GEOGLOWS_V2"`, `floodmap_mode: "reanalysis"`, and
   `reanalysis_date: "20261128"`. Check the two GeoParquet mask paths,
   `DSContArea`, the default roughness table, and the ARC/FLDPLN arguments.
   Confirm depth maps are on, WSE and velocity maps are off, and parallel
   processing uses three workers. Confirm `outlet_exchange: "pass1"`.
   Hidden fields are omitted and some
   model defaults may appear explicitly; compare the effective settings
   with the reference JSON rather than expecting identical text.
3. Select **Start Simulation** to run `pass1` for all six DEMs. Watch the
   log for input preparation and the boundary ARC runs. This pass writes
   each tile's `<DEM>_boundary_wse.parquet` into the shared folder; it
   does **not** produce flood maps or FLDPLN libraries.
4. Wait until **all six DEMs** finish `pass1` successfully before proceeding.
   Check the log for errors and confirm that each tile has a boundary file
   in `Results/outlet_exchange`. A tile with no relevant crossing reaches
   can have an empty boundary table.
5. On **ARC**, under **Advanced**, change **Start rivers leaving the DEM
   from the neighbouring DEMs' water** to **`pass2`**. Keep the watershed
   name, input paths, output folder, shared folder, and hydraulic settings
   the same. On **Run**, keep both **Remake everything that already exists**
   and **Remake flood maps that already exist** **On** for this initial
   mapping run so any older hydraulic products and libraries are rebuilt
   with outlet exchange.
6. Select **Validate**, then **Preview JSON**, and confirm
   `outlet_exchange: "pass2"` and `reanalysis_date: "20261128"`. Select
   **Start Simulation** again. Watch the log for gathering neighboring
   boundary-water data, ARC, FLDPLN library creation, and flood mapping.
   Check for errors and confirm the expected maps were created. A completion
   message alone does not confirm that every stage succeeded.

### What happens during the run

NenCarta prepares each buffered DEM, reads the intersecting streams, and
retrieves GEOGLOWS flow statistics. It filters reaches without usable
required statistics before burning and moving the workspace stream
network. ESA WorldCover supplies the land-cover information used with
NenCarta's default roughness table; no custom Manning's n file is supplied.

Reanalysis retrieval occurs during each DEM's normal flow-file preparation,
alongside the forecast/user/return-period mode selection. It requests the
November 28 flows for that DEM's model stream IDs, rather than downloading
the whole Esmeraldas network ahead of the DEM pipeline. An unavailable
date or missing reach is reported as an error; this mode makes no forecast
request.

During `pass1`, ARC runs on the reaches needed by neighboring DEMs and
writes water levels across their rating-curve flow increments to the
shared boundary tables. It stops before the full hydraulic and flood-mapping
pipeline. During `pass2`, NenCarta gathers neighboring boundary data for
each DEM, and ARC uses it to set outlet water levels where matching points
are available. Outlets without a matching neighboring point retain normal
depth as their boundary condition.

The `pass2` run estimates bathymetry and rating curves, combines the
bathymetry with the terrain, builds a **separate FLDPLN library for each
DEM**, and maps the selected daily streamflow. The flood rasters are
cropped back to their original tile footprints during unbuffering. Check
the run log and any `ErrorSnapshot` messages, even if the GUI displays a
completion message.

After the November 28 `pass2` run finishes successfully, reuse its prepared
inputs and tile-specific FLDPLN libraries to map a new daily streamflow:

1. On **Preprocessing**, keep **Flood maps of** set to **Reanalysis** and
   change **Reanalysis date (UTC)** from `20261128` to **`20261129`**.
2. On **Run**, turn **Remake everything that already exists** **Off** and
   leave **Remake flood maps that already exist** **On**.
3. Keep the watershed name `ECU_r1`, output folder, input paths, and
   terrain, ARC, and FLDPLN library settings the same so NenCarta can find
   and reuse the completed inputs. Leave outlet exchange set to **`pass2`**
   and retain the same shared folder.
4. Select **Validate**, then **Preview JSON**. Confirm
   `reanalysis_date: "20261129"`, `outlet_exchange: "pass2"`,
   `overwrite: false`, and `overwrite_floodmaps: true`.
5. Select **Start Simulation** again. NenCarta retrieves the November 29
   reanalysis flows and maps them using the existing hydraulic inputs and
   FLDPLN libraries, avoiding their reconstruction.

The new flow and flood-map filenames contain `Reanalysis_20261129`.
Compare these maps with the November 28 outputs to see the effect of
changing streamflow while using the same terrain and hydraulic inputs.
The output examples below show the first run, dated `20261128`.

Changing only the mapped date does not require another `pass1`: its
boundary tables describe rating-curve flows rather than a single day's
reanalysis flow. If the terrain, stream network, buffer, or ARC hydraulic
settings change, repeat `pass1` for all tiles and then `pass2`, with
**Remake everything that already exists** on. Rebuild the FLDPLN libraries
when their terrain, hydraulic inputs, or build settings change.

## 7. Find the outputs

For the example paths, results are under:

```text
C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/Test_Cases/Ecuador/Results/ECU_r1
```

All tiles share this run directory, while their filenames identify the
tile. The default outlet-exchange folder is alongside `ECU_r1`, at
`Results/outlet_exchange`. It contains one boundary table per tile, such
as `N00W079_FABDEM_V1-2_buffered_boundary_wse.parquet`.
For `N00W079_FABDEM_V1-2.tif`, inspect:

| Folder | Products |
| --- | --- |
| `DEM` | The buffered working VRT, `N00W079_FABDEM_V1-2_buffered.vrt`. Keep its source GeoTIFFs available. |
| `DEM_Updated` | Burned and filled terrain, including `N00W079_FABDEM_V1-2_buffered_fixed.tif`. |
| `STRM` | The moved network and stream raster, including `N00W079_FABDEM_V1-2_buffered_matched.parquet`. Intermediate source/relocated networks may have been removed. |
| `FlowDirection` | `N00W079_FABDEM_V1-2_buffered_flowdir.tif`. |
| `LAND` | The processed ESA WorldCover raster and default Manning's n table. |
| `FLOW` | The reach flow statistics, bathymetry baseflows, and `GEOGLOWS_N00W079_FABDEM_V1-2_buffered_reanalysis_flow_Reanalysis_20261128.csv`. |
| `VDT` | `GEOGLOWS_N00W079_FABDEM_V1-2_buffered_VDT_Database_Bathy.txt` and the corresponding `CurveFile_Bathy.csv`. |
| `Bathymetry` | The water mask, ARC bathymetry, and combined terrain/bathymetry surface (`FS_Bathy`). |
| `FLDPLN` | `N00W079_FABDEM_V1-2_buffered_stream_info.csv` and `N00W079_FABDEM_V1-2_buffered_fldpln_library.parquet`. Every tile has its own library. |
| `ARC_InputFiles` | The generated ARC and Curve2Flood text configurations, including paths to that tile's flow directions and library, plus the outlet-water table gathered from neighboring tiles for `pass2` where available. |
| `FloodMap` | The extent raster and GeoPackage, plus the depth raster. |

After raster unbuffering, the flood raster names no longer contain
`_buffered`:

```text
GEOGLOWS_N00W079_FABDEM_V1-2_ARC_Flood_Reanalysis_20261128.tif
GEOGLOWS_N00W079_FABDEM_V1-2_ARC_FloodDepth_Reanalysis_20261128.tif
```

Unbuffering crops the rasters. Inspect the GeoPackage footprints separately
when combining tile outputs; vector extents need not have been cropped
by the raster-unbuffering stage.

## 8. Inspect the results in GIS

1. Add the original FABDEM tiles, the moved stream networks, and the flood
   rasters to QGIS or ArcGIS. Confirm their coordinate systems and overlap.
2. Check that the moved reaches follow the terrain's valleys, particularly
   around confluences, the coast, and tile boundaries.
3. Display positive flood depths with a graduated colour scale. Depths are
   in meters.
4. Zoom to **Quinindé (Quininde), Ecuador**, where this test case is
   expected to estimate flooding. This will be in the N00W080 DEM tile results.
   Inspect the flood-extent and depth maps along the nearby river corridors and 
   surrounding floodplain. Overlay them on the DEM and moved stream network 
   to check where inundation is predicted. Compare the `20261128` and `20261129` 
   maps to see how the changed daily streamflow affects the estimated extent and depth near
   the town.
5. Inspect the reanalysis CSV. For each `rivid`, `median`, `min`, and `max`
   should agree. These three identical columns are not three independent
   flood scenarios or a calibrated flood probability.
6. Check tile joins. Buffered processing supplies neighboring terrain where
   available, and outlet-exchange `pass2` uses neighboring water levels
   where a matching boundary point exists. Inspect the run log and shared
   boundary tables if a seam remains; outlets without matching neighboring
   data use normal depth.
7. If comparing with an observed flood, verify its date, location, and
   timing against the selected daily-average scenario. Document any
   independent observations used in that comparison.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Stream network not found | On **Inputs**, browse to the published file ending in `_Esmeraldas_Upstream.gpkg` using **Stream network file**. |
| Lake or ocean file not found | Download the `.parquet` files from the separate water-body resources. On **Preprocessing**, select them under **Lake polygons** and **Ocean polygons**. |
| No DEMs processed | On **Inputs**, select **A folder of DEMs**, browse to the six `.tif` inputs using **DEM folder**, and set **DEM file pattern** to `*.tif`. |
| No streams or usable flow data in a tile | Check the network coverage and IDs against the tile, `LINKNO`/`DSLINKNO`, `rp2`, and `rp100_premium`. `raise_errors_if_nothing_in_domain: true` stops an empty domain. |
| Retrospective date unavailable | Check that GEOGLOWS has published the requested day. Keep the date in `YYYYMMDD` format. There is no forecast fallback in reanalysis mode. |
| No flood maps after `pass1` | Expected: `pass1` only prepares inputs and boundary-water tables. After all six DEMs finish successfully, select `pass2` on **ARC** and start the simulation again. |
| No neighboring outlet-water data in `pass2` | Confirm all six DEMs completed `pass1`, both passes use the same shared folder, and buffers overlap. Check the boundary tables and log; outlets without a matching neighboring point use normal depth. |
| FLDPLN library and flow-direction grids cover different ground | Use current NenCarta with DEM-specific library names. Check that a tile's mapper config points to its own `_fldpln_library.parquet` and `_flowdir.tif`; regenerate stale configs and libraries. |
| Missing clipped or relocated stream files | This is expected after successful stream movement with `minimize_output_files: true`. Inspect the retained `_matched.parquet` network. |
| Memory pressure with three workers | On **Run**, turn **Process the DEMs in parallel** off or reduce **Processes** to `1`. Turn **Remake everything that already exists** off to reuse completed inputs only when they match the current inputs and settings. |

## Data and method references

* [Ecuador terrain and upstream Esmeraldas stream network](https://www.hydroshare.org/resource/d451b91670fe4131a1b213b1d418fb80/).
* [Lake polygons, GeoParquet](https://www.hydroshare.org/resource/8f26194f82a5443aad709da476b34f61/).
* [Ocean polygons, GeoParquet](https://www.hydroshare.org/resource/a0e5adfe6ccf4873a45ec3335125d578/).
* [GEOGLOWS V2 data catalog](https://training.geoglows.org/rfs/datasets/catalog/)
  and [retrospective simulation and time conventions](https://training.geoglows.org/rfs/datasets/retrospective/).
* NenCarta's [configuration reference](configuration.md) and
  [methods](methods.md).
