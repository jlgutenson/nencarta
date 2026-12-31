import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import requests
from osgeo import gdal, ogr, osr

from nencarta.core.floodmapper_output import FloodMapperBulkOutput
from nencarta.logger import LOG
from nencarta.workspace import Workspace

gdal.UseExceptions()

FEET_PER_METER = 1 / 0.3048
# The depth-only direct outputs do not contain duration. Match the fallback
# in go-consequences' StreamAbstractByFIPS_WithECAM.
ECAM_DURATION_MULTIPLIER = 0.5
CENSUS_COUNTY_QUERY = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query"

# What Go-Consequences prints, carrying on with fewer or no structures, when it can't get them all from the NSI API
_NSI_FAILED = re.compile(r'NSI API request failed|Error unmarshalling JSON record|^Get "', re.MULTILINE)

def _Create_Go_Consequence_GeoJSON(Consequences_JSON_Path, Container_Hazard_Path, Consequences_Output_GPKG_File):
    """
    Write a Go-Consequences config: damage to the National Structure Inventory's structures from a depth raster,
    written to a GeoPackage. The paths are inside the Docker container.
    """
    config = {
        "structure_provider_info": {
            "structure_provider_type": "NSIAPI"
        },
        "hazard_provider_info": {
            "hazards": [
                {
                    "hazard_parameter_type": "depth",
                    "hazard_provider_file_path": Container_Hazard_Path
                }
            ]
        },
        "results_writer_info": {
            "results_writer_type": "GPKG",
            "output_file_path": f"/data/Consequences/{Consequences_Output_GPKG_File}"
        }
    }

    with open(Consequences_JSON_Path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4)


def _hazard_raster(depth_file: Path, output_dir: Path) -> Path:
    """
    Write the depth map as Go-Consequences reads it, in output_dir: in WGS84, since it looks up the depth at each
    structure's longitude and latitude without reprojecting, and in feet, since it reads a config's depth raster as
    feet (the unit of its damage functions and of the NSI's foundation heights).
    """
    hazard_file = output_dir / f"{depth_file.stem}_WGS84_ft{depth_file.suffix}"
    LOG.info(f"Converting depth raster to WGS84 and feet: {depth_file} -> {hazard_file}")
    warp_options = gdal.WarpOptions(format="MEM", dstSRS="EPSG:4326", resampleAlg=gdal.GRA_Bilinear)
    ds: gdal.Dataset = gdal.Warp("", str(depth_file), options=warp_options)
    band: gdal.Band = ds.GetRasterBand(1)
    depth = band.ReadAsArray()
    nodata = band.GetNoDataValue()
    wet = slice(None) if nodata is None else depth != nodata
    depth[wet] *= FEET_PER_METER
    band.WriteArray(depth)
    gdal.GetDriverByName("GTiff").CreateCopy(str(hazard_file), ds, options=["COMPRESS=DEFLATE"])
    return hazard_file

def _get_consequences_tasks(floodmapper_bulk_output: FloodMapperBulkOutput, workspace: Workspace,
                            event_keys: dict | None = None) -> list:
    """
    The Docker commands that run Go-Consequences on each depth map, made WGS84 and feet first, each with the
    GeoPackage it writes.
    """
    if not workspace.configs.estimate_direct_economic_consequences:
        return []

    workspace.Consequences_Folder.mkdir(parents=True, exist_ok=True)

    tasks = []
    for floodmapper_output in floodmapper_bulk_output.outputs:
        depth_file = floodmapper_output.depth_map
        if depth_file is None:
            LOG.warning("No depth file found in floodmapper output, skipping consequences estimation")
            continue

        try:
            depth_file_wgs84 = _hazard_raster(depth_file, workspace.Consequences_Folder)
        except RuntimeError as e:
            LOG.error(f"Can't estimate the flood damage of {depth_file}: converting it to WGS84 and feet failed: {e}")
            continue

        # Prepared depth copies and direct results share the configured Consequences folder.
        Container_Hazard_Path = f"/data/Consequences/{depth_file_wgs84.name}"

        Forecast_Flood_Depth_Raster_Name = depth_file_wgs84.name
        Consequences_JSON_File = Forecast_Flood_Depth_Raster_Name.replace('.tif', '_consequences.json') 
        Consequences_JSON_Path = workspace.Consequences_Folder / Consequences_JSON_File
        Consequences_Output_GPKG_File = Consequences_JSON_File.replace('.json', '.gpkg')

        LOG.info(f"Creating consequences file {Consequences_JSON_Path}")
        _Create_Go_Consequence_GeoJSON(Consequences_JSON_Path, Container_Hazard_Path, Consequences_Output_GPKG_File)
        # run the go-consequences Docker container
        consequences_dir = workspace.Consequences_Folder.resolve().as_posix()

        docker_command = [
            "docker",
            "run",
            "--rm",
            "--mount",
            f"type=bind,source={consequences_dir},target=/data/Consequences",
            "go-consequences:latest",
            f"/data/Consequences/{Consequences_JSON_File}",
        ]
        output_path = workspace.Consequences_Folder / Consequences_Output_GPKG_File
        tasks.append((docker_command, output_path))
        if event_keys is not None:
            event_keys[output_path] = floodmapper_output.event_key

    return tasks

def _all_written(results: Path, stdout: str) -> bool:
    """Whether the GeoPackage holds every structure Go-Consequences says it wrote when it closed it."""
    written = re.search(r"Closing, wrote (\d+) features", stdout)
    if written is None or not results.exists():
        return False
    
    try:
        ds: gdal.Dataset = gdal.OpenEx(str(results), gdal.OF_VECTOR)
        layer: gdal.Layer = ds.GetLayerByName("results")
        return layer is not None and layer.GetFeatureCount() == int(written[1])
    except RuntimeError:
        return False

def run_direct_consequences(floodmapper_bulk_output: FloodMapperBulkOutput, workspace: Workspace) -> list[dict]:
    """Estimate direct economic consequences on each depth map with the go-consequences Docker image."""
    if workspace.configs.estimate_direct_economic_consequences and shutil.which("docker") is None:
        LOG.error("Can't estimate flood damage: Docker isn't installed or isn't on the PATH (see the installation docs).")
        return []
    
    event_keys = {}
    consequences_tasks = _get_consequences_tasks(floodmapper_bulk_output, workspace, event_keys)
    outputs = []
    for docker_command, results in consequences_tasks:
        if workspace.configs.estimate_indirect_economic_consequences and not event_keys[results]:
            raise ValueError(f"Cannot group {results} for indirect economics: simulation event metadata is missing.")
        # So that an earlier run's results can't pass for this one's
        results.unlink(missing_ok=True)
        LOG.info(f"Running consequences estimation with command: {' '.join(docker_command)}")
        result = subprocess.run(docker_command, capture_output=True, text=True, check=False)
        error = None
        if _NSI_FAILED.search(result.stdout):
            error = "Go-Consequences could not retrieve the complete NSI inventory"
            LOG.error(f"Go-Consequences couldn't get the structures from the NSI API, so {results} is missing some "
                      f"or all of them: {result.stdout}")
        elif result.returncode == 0:
            LOG.info(f"Consequences estimation completed successfully: {result.stdout}")
        elif _all_written(results, result.stdout):
            # Go-Consequences closes its results twice, and the second close can crash it after they're written
            LOG.warning(f"Go-Consequences exited with code {result.returncode} after writing all its results to "
                        f"{results}.")
        else:
            error = f"Go-Consequences failed with exit code {result.returncode}"
            LOG.error(f"Error running consequences estimation: {result.stderr}")
        if error is None and not results.is_file():
            error = "Go-Consequences did not create the direct-result GeoPackage"
        outputs.append({"event": event_keys[results], "path": str(results), "error": error})
    return outputs


def download_nsi_by_state_and_county_fips(state_fips: str, county_fips: str, output_dir: Path) -> Path:
    """Save a county's NSI GeoJSON to ``output_dir / '<state>_<county>.json'``.

    Supply the state code and the county's code within that state separately
    (e.g. ``"54", "069"``). Short codes are padded to two and three digits.
    Invalid codes/responses and HTTP or connection failures raise exceptions;
    an existing inventory is replaced only after a complete download is saved.
    Returns the downloaded inventory's path.
    """
    state_fips = str(state_fips).strip()
    county_fips = str(county_fips).strip()
    if re.fullmatch(r"[0-9]{1,2}", state_fips) is None:
        raise ValueError("state_fips must contain one or two digits")
    if re.fullmatch(r"[0-9]{1,3}", county_fips) is None:
        raise ValueError("county_fips must contain one to three digits (the county code within the state)")
    state_fips = state_fips.zfill(2)
    county_fips = county_fips.zfill(3)
    fips = state_fips + county_fips

    LOG.info(f"Downloading NSI structures for county FIPS {fips}")
    url = "https://nsi.sec.usace.army.mil/nsiapi/structures"
    with requests.get(url, params={"fips": fips, "fmt": "fc"}, timeout=(10, 300)) as response:
        response.raise_for_status()
        inventory = response.json()
    if (not isinstance(inventory, dict) or inventory.get("type") != "FeatureCollection"
            or not isinstance(inventory.get("features"), list)):
        raise ValueError(f"NSI returned an invalid GeoJSON FeatureCollection for county FIPS {fips}")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{state_fips}_{county_fips}.json"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_dir,
                                         prefix=f".{state_fips}_{county_fips}_", suffix=".tmp",
                                         delete=False) as destination:
            temporary = Path(destination.name)
            json.dump(inventory, destination)
        temporary.replace(output_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    LOG.info(f"Saved {len(inventory['features'])} NSI structures to {output_path}")
    return output_path


def _economic_value(value, field: str) -> float:
    """Require finite, nonnegative inventory values rather than inventing zeros."""
    try:
        number = float(value)
    except (ValueError, TypeError):
        raise ValueError(f"{field} must be a finite, nonnegative number; got {value!r}") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{field} must be a finite, nonnegative number; got {value!r}")
    return number


def _county_from_cbfips(value) -> str:
    """A county's five-digit FIPS from a direct/NSI record's census-block FIPS."""
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{15}", value) is None:
        raise ValueError(f"cbfips must be a 15-digit census-block FIPS string; got {value!r}")
    return value[:5]


def _direct_records(geopackage: Path):
    """Read the ECAM numerator fields from every direct result, including dry cells.

    Go's spatial writer truncates field names to ten characters, including in
    GeoPackages: 'structure damage' becomes 'structure', and 'content damage'
    becomes 'content da'. Accept full names as well.
    """
    with closing(sqlite3.connect(f"{geopackage.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        columns = {row[1] for row in connection.execute('PRAGMA table_info("results")')}
        if not columns:
            raise ValueError(f"{geopackage} has no results layer")
        if connection.execute('SELECT COUNT(*) FROM "results"').fetchone()[0] == 0:
            return
        fields = []
        for alternatives in (("fd_id",), ("cbfips",), ("structure damage", "structure"),
                             ("content damage", "content da"), ("pop2pmu65",)):
            field = next((name for name in alternatives if name in columns), None)
            if field is None:
                raise ValueError(f"{geopackage} is missing direct-result field {alternatives[0]!r}")
            fields.append(f'"{field}"')
        for identifier, cbfips, structure_damage, content_damage, population in connection.execute(
                f'SELECT {", ".join(fields)} FROM "results"'):
            county = _county_from_cbfips(cbfips)
            if identifier is None or not str(identifier).strip() or str(identifier) == "updateme":
                raise ValueError(f"{geopackage} contains a missing/placeholder fd_id")
            yield (county, str(identifier), _economic_value(structure_damage, "structure damage"),
                   _economic_value(content_damage, "content damage"), _economic_value(population, "pop2pmu65"))


def _pooled_county_losses(geopackages: list[Path]) -> dict:
    """Pool one event's DEMs, retaining the greatest combined loss per fd_id."""
    selected, counts = {}, {}
    for geopackage in sorted(set(geopackages)):
        for county, identifier, structure, contents, population in _direct_records(geopackage):
            counts[county] = counts.get(county, 0) + 1
            key = county, identifier
            previous = selected.get(key)
            if previous is None or structure + contents > previous[0] + previous[1]:
                selected[key] = structure, contents, population
    totals = {}
    for (county, _), (structure, contents, population) in selected.items():
        row = totals.setdefault(county, {"structure_count": 0, "direct_record_count": counts[county],
                                        "structure_damage": 0.0, "content_damage": 0.0,
                                        "affected_population": 0.0})
        row["structure_count"] += 1
        row["structure_damage"] += structure
        row["content_damage"] += contents
        row["affected_population"] += population
    for row in totals.values():
        row["capital_loss"] = row["structure_damage"] + row["content_damage"]
        row["labor_loss"] = row["affected_population"] * ECAM_DURATION_MULTIPLIER
    return totals


def _direct_county_losses(geopackage: Path) -> dict:
    return _pooled_county_losses([geopackage])


def _nsi_county_totals(inventory_path: Path, county_fips: str) -> dict:
    """County-wide capital and daytime population, matching the ECAM wrapper."""
    with inventory_path.open(encoding="utf-8") as source:
        inventory = json.load(source)
    if (not isinstance(inventory, dict) or inventory.get("type") != "FeatureCollection"
            or not isinstance(inventory.get("features"), list)):
        raise ValueError(f"{inventory_path} is not an NSI GeoJSON FeatureCollection")
    capital = labor = 0.0
    for feature in inventory["features"]:
        properties = feature.get("properties") if isinstance(feature, dict) else None
        if not isinstance(properties, dict) or _county_from_cbfips(properties.get("cbfips")) != county_fips:
            raise ValueError(f"{inventory_path} contains a structure outside county FIPS {county_fips}")
        capital += (_economic_value(properties.get("val_struct"), "val_struct")
                    + _economic_value(properties.get("val_cont"), "val_cont"))
        labor += _economic_value(properties.get("pop2pmu65"), "pop2pmu65")
    return {"baseline_structure_count": len(inventory["features"]),
            "baseline_capital": capital, "baseline_labor": labor}


def _county_boundary(county_fips: str) -> dict:
    """Download one county's polygon from the Census TIGERweb REST API."""
    if re.fullmatch(r"[0-9]{5}", county_fips) is None:
        raise ValueError("county_fips must be a five-digit state-and-county FIPS code")
    params = {"where": f"STATE = '{county_fips[:2]}' AND COUNTY = '{county_fips[2:]}'",
              "outFields": "GEOID,STATE,COUNTY,NAME", "outSR": "4326",
              "returnGeometry": "true", "f": "geojson"}
    with requests.get(CENSUS_COUNTY_QUERY, params=params, timeout=(10, 120)) as response:
        response.raise_for_status()
        data = response.json()
    features = data.get("features") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("type") != "FeatureCollection"
            or not isinstance(features, list) or len(features) != 1):
        raise ValueError(f"Census TIGERweb did not return exactly one county boundary for {county_fips}: "
                         f"{data.get('error', '') if isinstance(data, dict) else ''}")
    feature = features[0]
    if (not isinstance(feature, dict) or not isinstance(feature.get("properties"), dict)
            or feature["properties"].get("GEOID") != county_fips
            or not isinstance(feature.get("geometry"), dict)
            or feature["geometry"].get("type") not in {"Polygon", "MultiPolygon"}
            or not feature["geometry"].get("coordinates")):
        raise ValueError(f"Census TIGERweb returned an invalid county boundary for {county_fips}")
    return feature


def _calculate_ecam_changes(response: dict) -> None:
    """Calculate every sector's changes and rebuild Total rows from sector levels."""
    if response["status"] != "success":
        return
    for impacts in ("production_impacts", "employment_impacts"):
        rows = response[impacts]
        sectors = [row for row in rows if row["sector"] != "Total"]
        for sector in sectors:
            benchmark, post_shock = sector["benchmark"], sector["post_shock"]
            if any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in (benchmark, post_shock)):
                raise ValueError(f"Invalid ECAM {impacts} sector {sector['sector']} for {response['id']}")
        for row in rows:
            if row["sector"] == "Total":
                row["benchmark"] = math.fsum(sector["benchmark"] for sector in sectors)
                row["post_shock"] = math.fsum(sector["post_shock"] for sector in sectors)
            row["change"] = row["post_shock"] - row["benchmark"]
            row["percent_change"] = (row["change"] / row["benchmark"]) * 100 if row["benchmark"] != 0 else None


def _run_ecam_jobs(jobs: list[dict], output_dir: Path) -> dict:
    """Call the Go helper, calculate sector changes and totals, and save JSON."""
    request_path = output_dir / "ecam_requests.json"
    response_path = output_dir / "ecam_responses.json"
    request_path.write_text(json.dumps(jobs, indent=2, allow_nan=False), encoding="utf-8")
    response_path.unlink(missing_ok=True)
    mount = "/data/Consequences"
    command = ["docker", "run", "--rm", "--mount",
               f"type=bind,source={output_dir.resolve().as_posix()},target={mount}",
               "--entrypoint", "/usr/local/bin/nencarta-ecam", "go-consequences:latest",
               f"{mount}/{request_path.name}", f"{mount}/{response_path.name}"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    (output_dir / "ecam.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    if not response_path.is_file():
        raise RuntimeError("ECAM produced no response file. Rebuild go-consequences:latest using NenCarta's "
                           f"Dockerfile.prod to include nencarta-ecam. Docker reported: {result.stderr}")
    responses = json.loads(response_path.read_text(encoding="utf-8"))
    if not isinstance(responses, list) or any(not isinstance(row, dict) for row in responses):
        raise ValueError("The ECAM helper returned an invalid response array")
    indexed = {row.get("id"): row for row in responses}
    if len(indexed) != len(responses) or set(indexed) != {row["id"] for row in jobs}:
        raise ValueError("The ECAM helper did not return exactly one response per requested event and county")
    for job in jobs:
        row = indexed[job["id"]]
        if (row.get("statefips") != job["statefips"] or row.get("countyfips") != job["countyfips"]
                or row.get("clr") != job["clr"] or row.get("llr") != job["llr"]
                or row.get("status") not in {"success", "skipped", "error"}
                or not isinstance(row.get("production_impacts"), list)
                or not isinstance(row.get("employment_impacts"), list)):
            raise ValueError(f"The ECAM helper returned an invalid response for {job['id']}")
        if row["status"] == "success" and (
                type(row.get("ecam_exit_code")) is not int or row["ecam_exit_code"] != 0):
            raise ValueError(f"The ECAM helper returned a success without ECAM exit 0 for {job['id']}")
        if row["status"] == "skipped" and (
                type(row.get("ecam_exit_code")) is not int or row["ecam_exit_code"] == 0
                or not isinstance(row.get("error"), str) or not row["error"]
                or row["production_impacts"] or row["employment_impacts"]):
            raise ValueError(f"The ECAM helper returned an invalid skipped response for {job['id']}")
    if result.returncode and all(row["status"] in {"success", "skipped"} for row in responses):
        raise RuntimeError(f"ECAM exited with code {result.returncode}: {result.stderr}")
    for response in responses:
        _calculate_ecam_changes(response)
    response_path.write_text(json.dumps(responses, indent=2, allow_nan=False), encoding="utf-8")
    return indexed


def _ogr_layer(dataset, name: str, fields: list[tuple], spatial_reference=None):
    layer = dataset.CreateLayer(name, srs=spatial_reference,
                                geom_type=ogr.wkbMultiPolygon if spatial_reference else ogr.wkbNone)
    for field, kind in fields:
        if layer.CreateField(ogr.FieldDefn(field, kind)) != 0:
            raise RuntimeError(f"Could not create {name}.{field} in indirect results")
    return layer


def _ogr_row(layer, attributes: dict, geometry=None):
    feature = ogr.Feature(layer.GetLayerDefn())
    for key, value in attributes.items():
        if value is not None:
            feature.SetField(key, value)
    if geometry is not None:
        feature.SetGeometry(geometry)
    if layer.CreateFeature(feature) != 0:
        raise RuntimeError(f"Could not write an indirect-result row to {layer.GetName()}")


def _write_indirect_geopackage(path: Path, event: str, rows: list[dict], boundaries: dict,
                                source_files: list[Path]) -> None:
    """County polygons and complete ECAM sector tables in a single GeoPackage."""
    text_fields = ("statefips", "countyfips", "county_geoid", "county_name", "event", "status", "error",
                   "boundary_error")
    integer_fields = ("structure_count", "direct_record_count", "baseline_structure_count", "ecam_exit_code")
    numeric_fields = ("structure_damage", "content_damage", "capital_loss", "affected_population", "labor_loss",
                      "baseline_capital", "baseline_labor", "clr", "llr", "duration_multiplier",
                      "production_benchmark_million_usd", "production_change_million_usd",
                      "production_post_shock_million_usd", "production_percent_change", "employment_benchmark",
                      "employment_post_shock", "employment_change", "employment_percent_change")
    summary_fields = ([(field, ogr.OFTString) for field in text_fields]
                      + [(field, ogr.OFTInteger64) for field in integer_fields]
                      + [(field, ogr.OFTReal) for field in numeric_fields])
    sector_fields = ([(field, ogr.OFTString) for field in ("statefips", "countyfips", "county_geoid", "event", "sector")]
                     + [(field, ogr.OFTReal) for field in ("benchmark", "post_shock", "percent_change", "change")])
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(4326)
    reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".ecam_") as temporary:
        staged = Path(temporary) / path.name
        dataset = ogr.GetDriverByName("GPKG").CreateDataSource(str(staged))
        try:
            summary = _ogr_layer(dataset, "county_summary", summary_fields, reference)
            production = _ogr_layer(dataset, "production_impacts", sector_fields)
            employment = _ogr_layer(dataset, "employment_impacts", sector_fields)
            metadata = _ogr_layer(dataset, "analysis_metadata", [("name", ogr.OFTString), ("value", ogr.OFTString)])
            dataset.StartTransaction()
            for row in rows:
                county = row["county_geoid"]
                boundary = boundaries.get(county)
                attributes = {field: row.get(field) for field, _ in summary_fields}
                attributes["county_name"] = boundary["properties"].get("NAME") if boundary else None
                for key, prefix in (("production_impacts", "production"), ("employment_impacts", "employment")):
                    for sector in row.get(key, []):
                        target = production if prefix == "production" else employment
                        _ogr_row(target, {"statefips": county[:2], "countyfips": county[2:],
                                          "county_geoid": county, "event": event, **sector})
                        if sector["sector"] == "Total":
                            suffix = "_million_usd" if prefix == "production" else ""
                            attributes[f"{prefix}_benchmark{suffix}"] = sector["benchmark"]
                            attributes[f"{prefix}_change{suffix}"] = sector["change"]
                            attributes[f"{prefix}_percent_change"] = sector["percent_change"]
                            attributes[f"{prefix}_post_shock{suffix}"] = sector.get("post_shock")
                geometry = (ogr.ForceToMultiPolygon(ogr.CreateGeometryFromJson(json.dumps(boundary["geometry"])))
                            if boundary else None)
                _ogr_row(summary, attributes, geometry)
            for name, value in {
                "event": event, "direct_geopackages": json.dumps([str(source) for source in source_files]),
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "duplicate_policy": "maximum combined structure and contents damage per county/fd_id; first on ties",
                "duration_multiplier": str(ECAM_DURATION_MULTIPLIER),
                "nsi_source": "https://nsi.sec.usace.army.mil/nsiapi/structures",
                "county_boundary_source": CENSUS_COUNTY_QUERY,
                "production_units": "millions of USD, as reported by ECAM",
                "employment_units": "employment, as reported by ECAM",
                "ecam_client": "go-consequences indirecteconomics.ComputeEcam",
                "ecam_result_handling": "calculate every row's changes; rebuild Total levels from non-Total sectors",
                "ecam_total_levels": "sum non-Total sector benchmark and post_shock separately per county and impact type",
                "ecam_row_change": "post_shock - benchmark",
                "ecam_row_percent_change": "100 * change / benchmark; null when benchmark is zero",
                "ecam_nonzero_exit_policy": "skip county and event; retain ECAM exit code and error message",
            }.items():
                _ogr_row(metadata, {"name": name, "value": value})
            dataset.CommitTransaction()
        finally:
            # Release layers before closing the dataset and replacing the file on Windows.
            summary = production = employment = metadata = None
            dataset = None
        staged.replace(path)


def _event_output_path(directory: Path, event: str) -> Path:
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", event).strip("_.")[:70] or "event"
    digest = hashlib.sha256(event.encode("utf-8")).hexdigest()[:10]
    return directory / f"{label}_{digest}_indirect.gpkg"


def _indirect_watershed(groups: dict, output_dir: Path) -> tuple[list[Path], list[str]]:
    """Prepare every event's county inputs, fetch each baseline once, and run ECAM."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename in ("ecam_requests.json", "ecam_responses.json", "ecam.log"):
        (output_dir / filename).unlink(missing_ok=True)
    event_losses, failures = {}, []
    for event, entries in sorted(groups.items()):
        _event_output_path(output_dir, event).unlink(missing_ok=True)
        errors = [entry["error"] for entry in entries if entry.get("error")]
        if errors:
            failures.append(f"{event}: incomplete direct results: {'; '.join(errors)}")
            continue
        try:
            event_losses[event] = _pooled_county_losses([Path(entry["path"]) for entry in entries])
        except (OSError, ValueError, sqlite3.Error) as exc:
            failures.append(f"{event}: cannot read direct results: {exc}")

    baselines, boundaries, baseline_errors, boundary_errors = {}, {}, {}, {}
    counties = sorted({county for totals in event_losses.values() for county in totals})
    for county in counties:
        try:
            inventory = download_nsi_by_state_and_county_fips(county[:2], county[2:], output_dir / "NSI")
            baselines[county] = _nsi_county_totals(inventory, county)
        except (OSError, ValueError, requests.RequestException) as exc:
            baseline_errors[county] = str(exc)
        try:
            boundaries[county] = _county_boundary(county)
        except (OSError, ValueError, requests.RequestException) as exc:
            boundary_errors[county] = str(exc)

    event_rows, jobs = {}, []
    for event, totals in event_losses.items():
        rows = event_rows[event] = []
        for county, losses in sorted(totals.items()):
            identifier = f"{event}|{county}"
            row = {"id": identifier, "event": event, "statefips": county[:2], "countyfips": county[2:],
                   "county_geoid": county, "duration_multiplier": ECAM_DURATION_MULTIPLIER,
                   **losses, **baselines.get(county, {}), "status": "error",
                   "boundary_error": boundary_errors.get(county), "production_impacts": [], "employment_impacts": []}
            rows.append(row)
            if county in baseline_errors:
                row["error"] = baseline_errors[county]
                continue
            if row["baseline_capital"] <= 0 or row["baseline_labor"] <= 0:
                row["error"] = "County baseline capital and labor must both be positive; loss ratios are undefined"
                continue
            row["clr"] = row["capital_loss"] / row["baseline_capital"]
            row["llr"] = row["labor_loss"] / row["baseline_labor"]
            if not math.isfinite(row["clr"]) or not math.isfinite(row["llr"]):
                row["error"] = "County loss ratios are not finite"
                continue
            if row["clr"] <= 0 or row["llr"] <= 0:
                row["status"] = "skipped"
                row["error"] = "ECAM requires positive capital and labor losses in StreamAbstractByFIPS_WithECAM"
                continue
            row["status"] = "pending"
            jobs.append({key: row[key] for key in ("id", "statefips", "countyfips", "clr", "llr")})

    responses = {}
    if jobs:
        try:
            responses = _run_ecam_jobs(jobs, output_dir)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failures.append(f"ECAM batch failed: {exc}")
    outputs = []
    for event, rows in event_rows.items():
        for row in rows:
            if row["status"] == "pending":
                response = responses.get(row["id"])
                if response is None:
                    row.update(status="error", error="ECAM did not return a result for this county")
                else:
                    row.update(response)
            if row["status"] == "error":
                failures.append(f"{event}, county {row['county_geoid']}: {row.get('error', 'ECAM failed')}")
            elif row["status"] == "skipped":
                LOG.warning(f"{event}, county {row['county_geoid']}: skipped ECAM: {row.get('error', 'no result')}")
            if row["boundary_error"]:
                failures.append(f"County {row['county_geoid']} boundary download failed: {row['boundary_error']}")
        path = _event_output_path(output_dir, event)
        _write_indirect_geopackage(path, event, rows, boundaries,
                                  sorted({Path(entry["path"]) for entry in groups[event]}))
        LOG.info(f"Wrote indirect economic consequences for {event} to {path}")
        outputs.append(path)
    return outputs, failures


def run_indirect_consequences(direct_consequence_outputs, workspaces) -> list[Path]:
    """Reduce all DEM outputs into separate watershed/event/county assessments."""
    watersheds = {}
    for workspace, entries in zip(workspaces, direct_consequence_outputs, strict=True):
        configs = workspace.configs
        if not configs.estimate_indirect_economic_consequences or configs.representative_cross_section_creation:
            continue
        key = str(Path(configs.output_dir).resolve()), configs.watershed_name
        watershed = watersheds.setdefault(key, {"groups": {}, "empty": [], "directories": set()})
        watershed["directories"].add(workspace.Consequences_Folder.resolve())
        if not entries:
            watershed["empty"].append(workspace.FileName)
        for entry in entries:
            if not entry.get("event"):
                raise ValueError("Indirect economics requires explicit simulation event metadata")
            watershed["groups"].setdefault(entry["event"], []).append(entry)
    outputs, failures = [], []
    for (output_root, name), watershed in watersheds.items():
        if watershed["empty"]:
            failures.append(f"Watershed {name}: no direct outputs for DEMs {watershed['empty']}; "
                            "indirect estimation was not run on an incomplete watershed")
            continue
        # Share the configured direct-output folder whenever it is common to all
        # DEMs. Per-DEM overrides still pool into the watershed's Consequences.
        directories = watershed["directories"]
        destination = next(iter(directories)) if len(directories) == 1 else Path(output_root) / name / "Consequences"
        files, errors = _indirect_watershed(watershed["groups"], destination)
        outputs.extend(files)
        failures.extend(errors)
    if failures:
        for message in failures:
            LOG.error(message)
        raise RuntimeError(f"Indirect economic consequence assessment encountered {len(failures)} error(s); see the log")
    return outputs
