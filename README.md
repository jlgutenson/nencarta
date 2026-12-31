# About NenCarta
NenCarta makes riverine flood inundation maps from a DEM and a stream network, using the Automated Rating Curve (ARC) tool, Curve2Flood, and streamflow from the GEOGLOWS ECMWF Streamflow Service or the National Water Model. For the coterminous United States, NenCarta can then estimate direct flood consequences from the flood maps using Go-Consequences and the National Structure Inventory (NSI).

Here is a video overview of how NenCarta conducts flood inundation mapping.

[![Watch the NenCarta flood inundation mapping overview](https://img.youtube.com/vi/CmzpO5k4In4/hqdefault.jpg)](https://www.youtube.com/watch?v=CmzpO5k4In4)

Here is an overview of how NenCarta produces flood inundation maps and performs consequence assessment.

![NenCarta Overview](docs/figures/workflow.png)

# Documentation

The full documentation is on our [Read the Docs page](https://nencarta.readthedocs.io/en/latest/index.html), including [how it works](https://nencarta.readthedocs.io/en/latest/methods.html), [every setting](https://nencarta.readthedocs.io/en/latest/configuration.html) and [the Python API](https://nencarta.readthedocs.io/en/latest/api.html).

## Test cases

These test cases use the NenCarta GUI and provide downloadable input data.

* [Eastern Kentucky: CONUS / National Water Model](https://nencarta.readthedocs.io/en/latest/test_case_conus.html) uses NWM forecasts to map floods and estimate building impacts.
* [White River at Seymour, Indiana: RFC Replace and Route](https://nencarta.readthedocs.io/en/latest/test_case_rfc.html) routes current RFC gage forecasts using reach travel times, maps peak discharge, and shows how to refresh forecasts while reusing hydraulic inputs.
* [Esmeraldas River, Ecuador: OCONUS / GEOGLOWS](https://nencarta.readthedocs.io/en/latest/test_case_oconus.html) maps GEOGLOWS V2 daily reanalysis across six buffered FABDEM tiles using two-pass outlet exchange. Reuse the hydraulic inputs for the next day's flows and inspect estimated flooding near Quinindé.

# Setting up NenCarta

With [conda](https://github.com/conda-forge/miniforge), in the folder this repository was cloned to:

```bash
conda env create -f environment.yaml
conda activate nencarta_py312
pip install --no-deps "git+https://github.com/MikeFHS/automated-rating-curve.git"
pip install --no-deps "git+https://github.com/MikeFHS/curve2flood.git"
pip install --no-deps .
flood-mapping -h
```

The two `git+` lines install ARC and Curve2Flood, in the versions NenCarta is tested with.

To compute direct economic consequences from the flood maps, install Docker (e.g. [Docker Desktop](https://www.docker.com/products/docker-desktop/)) and build from the NenCarta repository folder. The Dockerfile retrieves Go-Consequences from GitHub:

```bash
docker build --progress=plain --file Dockerfile.prod -t go-consequences:latest .
```

Enable it with `"estimate_direct_economic_consequences": true` in a watershed's JSON
settings or Python dictionary, or `--estimate_direct_economic_consequences` on the
CLI. It defaults to false and estimates building and contents damage using the
existing Go-Consequences workflow.

For county-level indirect impacts, also set `"estimate_indirect_economic_consequences": true`.
NenCarta pools direct outputs for the same event within each watershed, downloads
county-wide NSI totals and Census county polygons, and calls ECAM through the Go
helper built by `Dockerfile.prod`. Each event gets a GeoPackage containing county
summaries and production/employment attribute tables under
`<output_dir>/<name>/Consequences`. Rebuild an older Docker image
to include the helper. See [the calculation method](docs/methods.md#indirect-economic-consequences).

You should be set up now. Have fun you dirty animals!

# How to Run NenCarta

There are four ways to run NenCarta, which all take the same settings: the GUI, a JSON file, the command line, or Python.

## Graphical User Interface (GUI)

```bash
flood-mapping gui
```

The **Configuration Preview** panel accepts pasted JSON. Paste one watershed's settings
directly, or a `{"watersheds": [{...}]}` object containing exactly one watershed, then
click **Apply JSON** to populate the form. Applying JSON replaces the form; omitted or
`null` settings use NenCarta's defaults. The form selects the matching input modes and
shows the relevant fields. Use **Validate** to check the configuration before running.

Unapplied JSON edits stay in the panel during automatic preview refreshes. **Validate**
and **Start Simulation** apply pending edits first; invalid JSON leaves the form unchanged.
**Preview JSON** replaces the panel's text with the current form's settings.

## JSON file

```json
{
    "watersheds": [
        {
            "name": "example",
            "dem_dir": "C:/data/dems",
            "flowline": "C:/data/streams.gpkg",
            "output_dir": "C:/data/results",
            "floodmap_mode": "return_period",
            "return_periods": [2, 100]
        }
    ]
}
```

```bash
flood-mapping json "/path/to/your.json"
```

Add `--parallel --num_workers 8` to map several DEMs at once.

## Command line

Every JSON setting is also an option of the same name:

```bash
flood-mapping cli --name example --output_dir C:/data/results --dem_dir C:/data/dems --flowline C:/data/streams.gpkg --floodmap_mode return_period --return_periods 2 100
```

Run `flood-mapping cli -h` to see them all.

## Python

```python
from nencarta import process_watershed

process_watershed({
    "name": "example",
    "dem_dir": r"C:\data\dems",
    "flowline": r"C:\data\streams.gpkg",
    "output_dir": r"C:\data\results",
})
```
