# NenCarta

NenCarta makes riverine flood maps from a DEM and a stream network. It takes
flows from GEOGLOWS or the National Water Model, builds rating curves and
estimates channel bathymetry with ARC, and maps flood extent, depth, water
surface elevation and velocity with Curve2Flood. In the coterminous United
States it can also estimate flood damage with Go-Consequences and the National
Structure Inventory.

![NenCarta workflow overview](figures/workflow.png)

## Test cases

These walkthroughs use the NenCarta GUI and include downloadable input data.
Each has its own entry in the documentation navigation.

| Test case | Streamflows | What you will do |
| --- | --- | --- |
| [CONUS: Eastern Kentucky / National Water Model](test_case_conus.md) | NWM medium-range forecast issued February 14, 2025, at 00 UTC | Map flood extent, depth, and water surface elevation, then estimate building impacts with Go-Consequences and NSI. |
| [RFC: White River at Seymour, Indiana](test_case_rfc.md) | Current RFC gage discharge forecasts, routed using per-reach travel times | Map routed peak flows, inspect accepted gages and coverage, and refresh forecasts while reusing hydraulic inputs. |
| [OCONUS: Esmeraldas River, Ecuador / GEOGLOWS](test_case_oconus.md) | GEOGLOWS V2 daily reanalysis for November 28 and 29, 2026 | Process six buffered FABDEM tiles with outlet exchange (`pass1`, then `pass2`), reuse the hydraulic inputs for the next day's flows, and inspect estimated flooding near Quinindé. |

## Highlights

* Run it from the GUI, a JSON file, the command line or Python.
* Map GEOGLOWS or National Water Model forecasts, historical reanalysis,
  return period flows or your own flows.
* Estimate channel bathymetry, or map on the DEM as it is.
* Move a stream network onto the DEM's flow paths, so the streams follow the
  DEM.
* Map neighbouring DEMs whose flood maps meet with fewer seams.
* Optionally estimate flood damage with Go-Consequences.
* Estimate indirect county production and employment impacts with ECAM, using
  direct damage results and county-wide NSI inventories (for the United States only).

## Where to start

* [Installation](installation.md) sets NenCarta up.
* [Usage](usage.md) runs it, and [Configuration](configuration.md) describes
  every setting.
* [Python API](api.md) runs it from Python.
* [How it works](methods.md) explains what it does to the streams, how it
  estimates the river bed, and how the flood maps are made.
