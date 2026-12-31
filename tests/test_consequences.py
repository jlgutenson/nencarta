import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
from osgeo import gdal, osr
from shapely.geometry import Point

from nencarta.core.configs import NencartaConfig
from nencarta.core.floodmapper_output import FloodMapperBulkOutput, FloodMapperOutput
from nencarta.tasks import consequences
from nencarta.workspace import Workspace

NODATA = -9999.0


def make_workspace(workspace_tmp, **overrides):
    dem = workspace_tmp / "dems" / "fabdem.tif"
    dem.parent.mkdir()
    dem.touch()
    config = {"name": "example", "dem": str(dem), "flowline": str(workspace_tmp / "streams.gpkg"),
              "output_dir": str(workspace_tmp / "out"), "floodmap_mode": "user",
              "user_flow_files": [str(workspace_tmp / "flows.csv")], "make_depth_maps": False,
              "estimate_direct_economic_consequences": True}
    config.update(overrides)
    return Workspace(NencartaConfig(config), dem)


def write_depth_map(path, depth, epsg=4326, geotransform=(-93.0, 0.001, 0, 45.0, 0, -0.001)):
    path.parent.mkdir(parents=True, exist_ok=True)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), depth.shape[1], depth.shape[0], 1, gdal.GDT_Float32)
    ds.SetGeoTransform(geotransform)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(NODATA)
    ds.GetRasterBand(1).WriteArray(depth)
    ds = None
    return path


def mapper_output(depth_map):
    output = FloodMapperBulkOutput([])
    output.outputs = [FloodMapperOutput(depth_map=depth_map)]
    return output


@pytest.mark.parametrize("custom_folder", [False, True])
def test_go_consequences_is_given_the_depth_map_in_feet(workspace_tmp, custom_folder):
    overrides = {"folder_paths": {"Consequences": str(workspace_tmp / "custom" / "Consequences")}} if custom_folder else {}
    workspace = make_workspace(workspace_tmp, **overrides)
    assert workspace.configs.make_depth_maps is True
    depth = np.array([[NODATA, 0.5, 1.0], [2.0, 3.25, NODATA]], dtype=np.float32)
    depth_map = write_depth_map(workspace_tmp / "FloodMap" / "depth.tif", depth)

    [(command, results)] = consequences._get_consequences_tasks(mapper_output(depth_map), workspace)

    hazard = gdal.Open(str(workspace.Consequences_Folder / "depth_WGS84_ft.tif"))
    feet = hazard.GetRasterBand(1).ReadAsArray()
    assert hazard.GetSpatialRef().GetAuthorityCode(None) == "4326"
    assert np.array_equal(feet == NODATA, depth == NODATA)
    assert np.allclose(feet[depth != NODATA], depth[depth != NODATA] / 0.3048)
    config = json.loads((workspace.Consequences_Folder / Path(command[-1]).name).read_text())
    assert config["hazard_provider_info"]["hazards"] == [
        {"hazard_parameter_type": "depth", "hazard_provider_file_path": "/data/Consequences/depth_WGS84_ft.tif"}]
    assert results == workspace.Consequences_Folder / "depth_WGS84_ft_consequences.gpkg"
    assert f"type=bind,source={workspace.Consequences_Folder.resolve().as_posix()},target=/data/Consequences" in command
    assert not depth_map.with_name("depth_WGS84_ft.tif").exists()


def test_a_projected_depth_map_is_given_in_wgs84(workspace_tmp):
    workspace = make_workspace(workspace_tmp)
    depth = np.full((20, 20), 2.0, dtype=np.float32)
    depth_map = write_depth_map(workspace_tmp / "FloodMap" / "depth.tif", depth, epsg=26915,
                                geotransform=(500000.0, 10.0, 0, 5000000.0, 0, -10.0))

    consequences._get_consequences_tasks(mapper_output(depth_map), workspace)

    hazard = gdal.Open(str(workspace.Consequences_Folder / "depth_WGS84_ft.tif"))
    feet = hazard.GetRasterBand(1).ReadAsArray()
    assert hazard.GetSpatialRef().GetAuthorityCode(None) == "4326"
    assert np.allclose(feet[feet != NODATA], 2.0 / 0.3048)


def run_with(workspace_tmp, monkeypatch, caplog, returncode, stdout, structures_written):
    """Run run_direct_consequences with a stand-in for Docker that writes this many structures and prints stdout."""
    workspace = make_workspace(workspace_tmp)
    depth_map = write_depth_map(workspace_tmp / "FloodMap" / "depth.tif", np.ones((3, 3), dtype=np.float32))

    def docker(command, **kwargs):
        results = workspace.Consequences_Folder / Path(command[-1]).name.replace(".json", ".gpkg")
        points = [Point(-93.0 + i * 0.001, 45.0) for i in range(structures_written)]
        gpd.GeoDataFrame({"depth": [1.0] * len(points)}, geometry=points, crs=4326).to_file(
            results, layer="results", driver="GPKG")
        return subprocess.CompletedProcess(command, returncode, stdout, "a stack trace")
    monkeypatch.setattr(consequences.shutil, "which", lambda name: name)
    monkeypatch.setattr(consequences.subprocess, "run", docker)
    with caplog.at_level("INFO", logger="nencarta"):
        consequences.run_direct_consequences(mapper_output(depth_map), workspace)
    return [record.levelname for record in caplog.records if "Go-Consequences" in record.message
            or "consequences estimation" in record.message.lower()]


def test_results_written_before_go_consequences_crashes_on_closing_are_kept(workspace_tmp, monkeypatch, caplog):
    levels = run_with(workspace_tmp, monkeypatch, caplog, returncode=2, stdout="Closing, wrote 2 features\n",
                      structures_written=2)

    assert "WARNING" in levels and "ERROR" not in levels


def test_go_consequences_failing_is_an_error(workspace_tmp, monkeypatch, caplog):
    levels = run_with(workspace_tmp, monkeypatch, caplog, returncode=2, stdout="Closing, wrote 5 features\n",
                      structures_written=2)

    assert "ERROR" in levels


@pytest.mark.parametrize("failure", [
    'Get "https://nsi.sec.usace.army.mil/nsiapi/structures?bbox=": dial tcp: lookup nsi.sec.usace.army.mil: no such host',
    "NSI API request failed with status 503 Service Unavailable: ",
])
def test_structures_missing_from_the_nsi_are_an_error(workspace_tmp, monkeypatch, caplog, failure):
    stdout = f"https://nsi.sec.usace.army.mil/nsiapi/structures?bbox=\n{failure}\nClosing, wrote 0 features\n"

    levels = run_with(workspace_tmp, monkeypatch, caplog, returncode=0, stdout=stdout, structures_written=0)

    assert "ERROR" in levels


def test_without_docker_the_damage_is_skipped_with_an_error(workspace_tmp, monkeypatch, caplog):
    workspace = make_workspace(workspace_tmp)
    depth_map = write_depth_map(workspace_tmp / "FloodMap" / "depth.tif", np.ones((3, 3), dtype=np.float32))
    monkeypatch.setattr(consequences.shutil, "which", lambda name: None)

    with caplog.at_level("INFO", logger="nencarta"):
        consequences.run_direct_consequences(mapper_output(depth_map), workspace)

    assert "Docker isn't installed" in caplog.text
    assert not depth_map.with_name("depth_WGS84_ft.tif").exists()
    assert not (workspace.Consequences_Folder / "depth_WGS84_ft.tif").exists()


def nsi_response(payload, status=200):
    response = consequences.requests.Response()
    response.status_code = status
    response.url = "https://nsi.sec.usace.army.mil/nsiapi/structures"
    response._content = json.dumps(payload).encode("utf-8")
    response._content_consumed = True
    return response


@pytest.mark.parametrize("state,county,fips,filename", [
    ("54", "069", "54069", "54_069.json"),
    ("1", "3", "01003", "01_003.json"),
])
def test_download_nsi_queries_the_requested_county(workspace_tmp, monkeypatch, state, county, fips, filename):
    inventory = {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [-87.7, 30.7]},
        "properties": {"cbfips": fips + "0001001001", "val_struct": 100000, "pop2pmu65": 2},
    }]}
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return nsi_response(inventory)

    monkeypatch.setattr(consequences.requests, "get", get)
    output = workspace_tmp / "inventory"

    consequences.download_nsi_by_state_and_county_fips(state, county, output)

    assert calls == [("https://nsi.sec.usace.army.mil/nsiapi/structures", {
        "params": {"fips": fips, "fmt": "fc"}, "timeout": (10, 300),
    })]
    assert json.loads((output / filename).read_text(encoding="utf-8")) == inventory


@pytest.mark.parametrize("state,county", [
    ("", "069"), ("540", "069"), ("WV", "069"),
    ("54", ""), ("54", "54069"), ("54", "../069"), ("54", "-1"),
])
def test_download_nsi_rejects_invalid_fips_before_request(workspace_tmp, monkeypatch, state, county):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Invalid FIPS must not make an NSI request")

    monkeypatch.setattr(consequences.requests, "get", unexpected_request)

    with pytest.raises(ValueError, match="fips must contain"):
        consequences.download_nsi_by_state_and_county_fips(state, county, workspace_tmp)
    assert not list(workspace_tmp.iterdir())


@pytest.mark.parametrize("failure", ["http", "timeout", "invalid_geojson", "invalid_json"])
def test_download_nsi_failure_preserves_existing_inventory(workspace_tmp, monkeypatch, failure):
    existing = workspace_tmp / "54_069.json"
    existing.write_text("previous inventory", encoding="utf-8")

    def get(*args, **kwargs):
        if failure == "timeout":
            raise consequences.requests.Timeout("NSI timed out")
        if failure == "http":
            return nsi_response({"error": "unavailable"}, status=503)
        if failure == "invalid_json":
            response = nsi_response({})
            response._content = b"not JSON"
            return response
        return nsi_response({"error": "invalid county"})

    monkeypatch.setattr(consequences.requests, "get", get)
    expected = {
        "http": consequences.requests.HTTPError,
        "timeout": consequences.requests.Timeout,
        "invalid_geojson": ValueError,
        "invalid_json": ValueError,
    }[failure]

    with pytest.raises(expected):
        consequences.download_nsi_by_state_and_county_fips("54", "069", workspace_tmp)
    assert existing.read_text(encoding="utf-8") == "previous inventory"


def test_download_nsi_accepts_an_empty_county_inventory(workspace_tmp, monkeypatch):
    inventory = {"type": "FeatureCollection", "features": []}
    monkeypatch.setattr(consequences.requests, "get", lambda *args, **kwargs: nsi_response(inventory))

    consequences.download_nsi_by_state_and_county_fips("54", "069", workspace_tmp)

    assert json.loads((workspace_tmp / "54_069.json").read_text(encoding="utf-8")) == inventory


def write_direct_results(path, records, full_names=False):
    names = ["fd_id", "cbfips", "structure damage" if full_names else "structure",
             "content damage" if full_names else "content da", "pop2pmu65", "depth"]
    rows = [dict(zip(names, record)) for record in records]
    gpd.GeoDataFrame(rows, geometry=[Point(-80, 40)] * len(rows), crs=4326).to_file(
        path, layer="results", driver="GPKG")
    return path


@pytest.mark.parametrize("full_names", [False, True])
def test_direct_county_loss_numerators_include_zero_damage_records(workspace_tmp, full_names):
    path = write_direct_results(workspace_tmp / "direct.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
        ("b", "010030001001002", 0, 0, 4, "0.0"),
        ("c", "540690001001001", 20, 5, 1, "2.0"),
    ], full_names)

    totals = consequences._direct_county_losses(path)

    assert set(totals) == {"01003", "54069"}
    assert totals["01003"] == {"structure_count": 2, "direct_record_count": 2,
                               "structure_damage": 10, "content_damage": 5,
                               "affected_population": 6, "capital_loss": 15, "labor_loss": 3}
    assert totals["54069"]["capital_loss"] == 25
    assert totals["54069"]["labor_loss"] == 0.5


@pytest.mark.parametrize("cbfips", [None, "54069", "CENSUSBLOCKFIPS", 540690001001001])
def test_invalid_census_block_fips_is_not_guessed(cbfips):
    with pytest.raises(ValueError, match="15-digit"):
        consequences._county_from_cbfips(cbfips)


def test_county_nsi_denominators_include_residential_and_nonresidential_capital(workspace_tmp):
    inventory = {"type": "FeatureCollection", "features": [
        {"properties": {"cbfips": "010030001001001", "st_damcat": "RES", "val_struct": 100,
                        "val_cont": 50, "pop2pmu65": 2}},
        {"properties": {"cbfips": "010030001001002", "st_damcat": "COM", "val_struct": 300,
                        "val_cont": 150, "pop2pmu65": 8}},
    ]}
    path = workspace_tmp / "01_003.json"
    path.write_text(json.dumps(inventory), encoding="utf-8")

    assert consequences._nsi_county_totals(path, "01003") == {
        "baseline_structure_count": 2, "baseline_capital": 600, "baseline_labor": 10}


def test_nsi_denominators_reject_missing_values_and_wrong_counties(workspace_tmp):
    path = workspace_tmp / "01_003.json"
    for properties in [
        {"cbfips": "540690001001001", "val_struct": 100, "val_cont": 50, "pop2pmu65": 2},
        {"cbfips": "010030001001001", "val_cont": 50, "pop2pmu65": 2},
        {"cbfips": "010030001001001", "val_struct": 100, "val_cont": 50, "pop2pmu65": None},
    ]:
        path.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"properties": properties}]}), encoding="utf-8")
        with pytest.raises(ValueError):
            consequences._nsi_county_totals(path, "01003")


def county_boundary(fips="01003"):
    return {"type": "Feature", "properties": {"GEOID": fips, "STATE": fips[:2],
            "COUNTY": fips[2:], "NAME": "Example County"}, "geometry": {"type": "Polygon",
            "coordinates": [[[-81, 40], [-80, 40], [-80, 41], [-81, 41], [-81, 40]]]}}


def test_census_boundary_request_uses_county_fips_and_wgs84(monkeypatch):
    feature = county_boundary()
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return nsi_response({"type": "FeatureCollection", "features": [feature]})

    monkeypatch.setattr(consequences.requests, "get", get)

    assert consequences._county_boundary("01003") == feature
    assert calls == [(consequences.CENSUS_COUNTY_QUERY, {
        "params": {"where": "STATE = '01' AND COUNTY = '003'", "outFields": "GEOID,STATE,COUNTY,NAME",
                   "outSR": "4326", "returnGeometry": "true", "f": "geojson"}, "timeout": (10, 120)})]


@pytest.mark.parametrize("payload", [
    {"error": {"message": "unavailable"}},
    {"type": "FeatureCollection", "features": []},
    {"type": "FeatureCollection", "features": [county_boundary("54069")]},
])
def test_census_failure_does_not_invent_a_county_polygon(monkeypatch, payload):
    monkeypatch.setattr(consequences.requests, "get", lambda *args, **kwargs: nsi_response(payload))
    with pytest.raises(ValueError, match="Census TIGERweb"):
        consequences._county_boundary("01003")


def test_overlapping_tiles_keep_a_whole_maximum_damage_record_once(workspace_tmp):
    first = write_direct_results(workspace_tmp / "a.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
        ("b", "010030001001002", 0, 0, 4, "0.0"),
    ])
    second = write_direct_results(workspace_tmp / "b.gpkg", [
        ("a", "010030001001001", 8, 12, 3, "2.0"),
    ])

    row = consequences._pooled_county_losses([first, second, first])["01003"]

    assert row["direct_record_count"] == 3
    assert row["structure_count"] == 2
    assert row["structure_damage"] == 8  # Not the maximum of each damage component.
    assert row["content_damage"] == 12
    assert row["capital_loss"] == 20
    assert row["labor_loss"] == 3.5  # Population of the selected record plus the dry structure, once each.


def fake_ecam_response(job, status="success"):
    return {**job, "status": status, "ecam_exit_code": 0 if status == "success" else None, "production_impacts": [
        {"sector": "Finance", "benchmark": 1000.0, "post_shock": 950.0, "percent_change": -5.0, "change": None},
        {"sector": "Total", "benchmark": 1000.0, "post_shock": 950.0, "percent_change": -5.0, "change": None}],
        "employment_impacts": [
        {"sector": "Finance", "benchmark": 200.0, "post_shock": 180.0, "percent_change": None, "change": -20.0},
        {"sector": "Total", "benchmark": 200.0, "post_shock": 180.0, "percent_change": None, "change": -20.0}]}


def install_county_services(monkeypatch):
    downloads, boundaries = [], []

    def download(state, county, directory):
        fips = state + county
        downloads.append(fips)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{state}_{county}.json"
        inventory = {"type": "FeatureCollection", "features": [{"properties": {
            "cbfips": fips + "0001001001", "val_struct": 400, "val_cont": 200, "pop2pmu65": 10}}]}
        path.write_text(json.dumps(inventory), encoding="utf-8")
        return path

    def boundary(fips):
        boundaries.append(fips)
        return county_boundary(fips)

    monkeypatch.setattr(consequences, "download_nsi_by_state_and_county_fips", download)
    monkeypatch.setattr(consequences, "_county_boundary", boundary)
    return downloads, boundaries


def test_event_pooling_downloads_baselines_once_and_writes_spatial_sector_results(workspace_tmp, monkeypatch):
    tile_a = write_direct_results(workspace_tmp / "tile_a.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
        ("b", "010030001001002", 0, 0, 4, "0.0"),
    ])
    tile_b = write_direct_results(workspace_tmp / "tile_b.gpkg", [
        ("a", "010030001001001", 8, 12, 3, "2.0"),
    ])
    other_event = write_direct_results(workspace_tmp / "other.gpkg", [
        ("a", "010030001001001", 100, 50, 2, "5.0"),
        ("c", "540690001001001", 20, 10, 1, "1.0"),
    ])
    downloads, boundaries = install_county_services(monkeypatch)
    captured = []

    def compute(jobs, directory):
        captured.extend(jobs)
        return {job["id"]: fake_ecam_response(job) for job in jobs}

    monkeypatch.setattr(consequences, "_run_ecam_jobs", compute)
    groups = {"return_period:_rp2": [{"path": str(path), "error": None} for path in (tile_a, tile_b)],
              "return_period:_rp100": [{"path": str(other_event), "error": None}]}

    outputs, errors = consequences._indirect_watershed(groups, workspace_tmp / "indirect")

    assert errors == []
    assert len(outputs) == 2
    assert downloads == boundaries == ["01003", "54069"]
    assert len(captured) == 3
    low = next(job for job in captured if job["id"] == "return_period:_rp2|01003")
    high = next(job for job in captured if job["id"] == "return_period:_rp100|01003")
    assert low["clr"] == pytest.approx(20 / 600)
    assert low["llr"] == pytest.approx(3.5 / 10)
    assert high["clr"] == pytest.approx(150 / 600)
    low_path = consequences._event_output_path(workspace_tmp / "indirect", "return_period:_rp2")
    counties = gpd.read_file(low_path, layer="county_summary")
    assert counties.crs.to_epsg() == 4326
    assert len(counties) == 1 and counties.geometry.iloc[0].geom_type == "MultiPolygon"
    assert counties.iloc[0]["statefips"] == "01" and counties.iloc[0]["countyfips"] == "003"
    assert counties.iloc[0]["structure_count"] == 2
    assert counties.iloc[0]["production_post_shock_million_usd"] == 950
    assert np.isnan(counties.iloc[0]["production_change_million_usd"])
    assert counties.iloc[0]["employment_change"] == -20
    with consequences.closing(consequences.sqlite3.connect(low_path)) as connection:
        registered = dict(connection.execute("SELECT table_name, data_type FROM gpkg_contents"))
        assert registered["production_impacts"] == registered["employment_impacts"] == "attributes"
        assert connection.execute('SELECT benchmark, post_shock, percent_change, change FROM employment_impacts').fetchone() == (
            200, 180, None, -20)


def test_ecam_docker_bridge_preserves_loss_ratios_and_checks_counties(workspace_tmp, monkeypatch):
    jobs = [{"id": "event|01003", "statefips": "01", "countyfips": "003", "clr": 0.1, "llr": 0.2}]
    calls = []

    def docker(command, **kwargs):
        calls.append(command)
        assert json.loads((workspace_tmp / "ecam_requests.json").read_text(encoding="utf-8")) == jobs
        (workspace_tmp / "ecam_responses.json").write_text(json.dumps([fake_ecam_response(jobs[0])]), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "ECAM diagnostics", "")

    monkeypatch.setattr(consequences.subprocess, "run", docker)

    result = consequences._run_ecam_jobs(jobs, workspace_tmp)

    assert result[jobs[0]["id"]]["clr"] == 0.1
    response = result[jobs[0]["id"]]
    assert response["production_impacts"][0]["change"] == -50
    assert response["production_impacts"][0]["percent_change"] == -5
    assert response["employment_impacts"][0]["change"] == -20
    assert response["employment_impacts"][0]["percent_change"] == -10
    assert json.loads((workspace_tmp / "ecam_responses.json").read_text(encoding="utf-8")) == [response]
    assert "--entrypoint" in calls[0] and "/usr/local/bin/nencarta-ecam" in calls[0]
    assert "go-consequences:latest" in calls[0]
    assert calls[0][-2:] == ["/data/Consequences/ecam_requests.json", "/data/Consequences/ecam_responses.json"]
    assert (workspace_tmp / "ecam.log").read_text(encoding="utf-8") == "ECAM diagnostics"


@pytest.mark.parametrize("impacts", ["production_impacts", "employment_impacts"])
@pytest.mark.parametrize("benchmark,post_shock,change,percent_change", [
    (100, 95, -5, -5),
    (200, 180, -20, -10),
    (100, 110, 10, 10),
    (923.08, 0, -923.08, -100),
    (0, 0, 0, None),
    (0, 5, 5, None),
])
def test_ecam_changes_use_individual_sector_levels(impacts, benchmark, post_shock, change, percent_change):
    sector = {"sector": "Finance", "benchmark": benchmark, "post_shock": post_shock,
              "change": None, "percent_change": -4.99}
    total = {"sector": "Total", "benchmark": 999, "post_shock": 0,
             "change": 999, "percent_change": 999}
    response = {"id": "event|21133", "status": "success", "production_impacts": [], "employment_impacts": []}
    response[impacts] = [sector, total]

    consequences._calculate_ecam_changes(response)

    for row in (sector, total):
        assert row["change"] == pytest.approx(change)
        if percent_change is None:
            assert row["percent_change"] is None
        else:
            assert row["percent_change"] == pytest.approx(percent_change)
        assert row["benchmark"] == benchmark and row["post_shock"] == post_shock


@pytest.mark.parametrize("impacts", ["production_impacts", "employment_impacts"])
def test_ecam_totals_sum_sectors_before_calculating_changes(impacts):
    response = {"id": "event|21133", "status": "success", "production_impacts": [], "employment_impacts": []}
    response[impacts] = [
        {"sector": "Total", "benchmark": 9999, "post_shock": 0},
        {"sector": "Finance", "benchmark": 100, "post_shock": 90},
        {"sector": "Agriculture", "benchmark": 300, "post_shock": 330},
        {"sector": "Inventory adjustment", "benchmark": -20, "post_shock": -21},
    ]

    consequences._calculate_ecam_changes(response)

    total, finance, agriculture, adjustment = response[impacts]
    assert total["benchmark"] == 380 and total["post_shock"] == 399
    assert total["change"] == 19 and total["percent_change"] == pytest.approx(5)
    assert finance["change"] == -10 and finance["percent_change"] == pytest.approx(-10)
    assert agriculture["change"] == 30 and agriculture["percent_change"] == pytest.approx(10)
    assert adjustment["change"] == -1 and adjustment["percent_change"] == pytest.approx(5)
    # Reprocessing cannot count the rebuilt Total as a sector.
    consequences._calculate_ecam_changes(response)
    assert total["benchmark"] == 380 and total["post_shock"] == 399


def test_ecam_missing_total_is_not_created_from_sectors():
    response = {"id": "event|21133", "status": "success", "employment_impacts": [], "production_impacts": [
        {"sector": "Finance", "benchmark": 100, "post_shock": 95, "change": None, "percent_change": -4.99}]}

    consequences._calculate_ecam_changes(response)

    assert response["production_impacts"] == [
        {"sector": "Finance", "benchmark": 100, "post_shock": 95, "change": -5, "percent_change": -5}]


@pytest.mark.parametrize("invalid", [None, "100", True, float("nan"), float("inf")])
def test_ecam_invalid_sector_cannot_produce_changes(invalid):
    response = {"id": "event|21133", "status": "success", "employment_impacts": [], "production_impacts": [
        {"sector": "Finance", "benchmark": invalid, "post_shock": 95, "change": None, "percent_change": None}]}

    with pytest.raises(ValueError, match="Invalid ECAM production_impacts sector Finance"):
        consequences._calculate_ecam_changes(response)


@pytest.mark.parametrize("library_error", [False, True])
def test_ecam_exports_calculated_total_changes_or_library_error(workspace_tmp, monkeypatch, library_error):
    path = write_direct_results(workspace_tmp / "direct.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
    ])
    install_county_services(monkeypatch)
    error = "could not parse benchmark output"

    def docker(command, **kwargs):
        directory = workspace_tmp / "Consequences"
        jobs = json.loads((directory / "ecam_requests.json").read_text(encoding="utf-8"))
        response = {**jobs[0], "status": "success", "ecam_exit_code": 0,
                    "production_impacts": [
                        {"sector": "Finance", "benchmark": 1000, "post_shock": 950, "percent_change": -5, "change": None},
                        {"sector": "Total", "benchmark": 1000, "post_shock": 0, "percent_change": 0, "change": None}],
                    "employment_impacts": [
                        {"sector": "Finance", "benchmark": 200, "post_shock": 180, "percent_change": None, "change": -20},
                        {"sector": "Total", "benchmark": 200, "post_shock": 180, "percent_change": None, "change": -20}]}
        if library_error:
            response.update(status="error", ecam_exit_code=None, error=error, production_impacts=[], employment_impacts=[])
        (directory / "ecam_responses.json").write_text(json.dumps([response]), encoding="utf-8")
        return subprocess.CompletedProcess(command, int(library_error), "library response", "")

    monkeypatch.setattr(consequences.subprocess, "run", docker)
    outputs, errors = consequences._indirect_watershed({"event": [{"path": str(path), "error": None}]},
                                                     workspace_tmp / "Consequences")

    row = gpd.read_file(outputs[0], layer="county_summary").iloc[0]
    if library_error:
        assert len(errors) == 1 and error in errors[0]
        assert row["status"] == "error" and row["error"] == error
        assert np.isnan(row["production_change_million_usd"])
        assert np.isnan(row["employment_change"])
    else:
        assert errors == [] and row["status"] == "success"
        assert row["production_benchmark_million_usd"] == 1000
        assert row["production_post_shock_million_usd"] == 950
        assert row["production_change_million_usd"] == -50
        assert row["production_percent_change"] == -5
        assert row["employment_change"] == -20 and row["employment_post_shock"] == 180
        assert row["employment_percent_change"] == -10
    with consequences.closing(consequences.sqlite3.connect(outputs[0])) as connection:
        assert connection.execute(
            "SELECT benchmark, post_shock, percent_change, change FROM production_impacts WHERE sector='Finance'"
        ).fetchone() == (None if library_error else (1000, 950, -5, -50))
        assert connection.execute(
            "SELECT benchmark, post_shock, percent_change, change FROM production_impacts WHERE sector='Total'"
        ).fetchone() == (None if library_error else (1000, 950, -5, -50))
    saved = json.loads((workspace_tmp / "Consequences/ecam_responses.json").read_text(encoding="utf-8"))[0]
    if not library_error:
        assert saved["production_impacts"] == [
            {"sector": sector, "benchmark": 1000, "post_shock": 950, "percent_change": -5, "change": -50}
            for sector in ("Finance", "Total")]


def test_partial_direct_results_do_not_produce_partial_county_economics(workspace_tmp, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("An incomplete event must not fetch baselines or call ECAM")

    monkeypatch.setattr(consequences, "download_nsi_by_state_and_county_fips", unexpected)
    monkeypatch.setattr(consequences, "_run_ecam_jobs", unexpected)
    groups = {"event": [{"path": "missing.gpkg", "error": "NSI request failed"}]}
    output_path = consequences._event_output_path(workspace_tmp, "event")
    output_path.write_text("stale results", encoding="utf-8")

    outputs, failures = consequences._indirect_watershed(groups, workspace_tmp)

    assert outputs == [] and "incomplete direct results" in failures[0]
    assert not output_path.exists()


@pytest.mark.parametrize("exit_code", [512, 768])
@pytest.mark.parametrize("all_skipped", [False, True])
def test_nonzero_ecam_counties_are_noted_and_do_not_fail_reduction(
        workspace_tmp, monkeypatch, caplog, exit_code, all_skipped):
    path = write_direct_results(workspace_tmp / "direct.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
        ("b", "540690001001001", 20, 10, 3, "2.0"),
    ])
    install_county_services(monkeypatch)
    destination = workspace_tmp / "Consequences"
    error = f"ECAM server returned Error Code {exit_code}"

    def docker(command, **kwargs):
        jobs = json.loads((destination / "ecam_requests.json").read_text(encoding="utf-8"))
        responses = []
        for job in jobs:
            if job["statefips"] == "01" or all_skipped:
                responses.append({**job, "status": "skipped", "ecam_exit_code": exit_code, "error": error,
                                  "production_impacts": [], "employment_impacts": []})
            else:
                responses.append(fake_ecam_response(job))
        (destination / "ecam_responses.json").write_text(json.dumps(responses), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "Skipping ECAM county 01003: " + error, "")

    monkeypatch.setattr(consequences.subprocess, "run", docker)
    workspace = SimpleNamespace(FileName="dem", Consequences_Folder=destination, configs=SimpleNamespace(
        output_dir=str(workspace_tmp), watershed_name="one", estimate_indirect_economic_consequences=True,
        representative_cross_section_creation=False))
    outputs = consequences.run_indirect_consequences(
        [[{"event": "event", "path": str(path), "error": None}]], [workspace])

    assert len(outputs) == 1
    rows = gpd.read_file(outputs[0], layer="county_summary").set_index("county_geoid")
    skipped = rows.loc["01003"]
    assert skipped["status"] == "skipped" and skipped["error"] == error
    assert skipped["ecam_exit_code"] == exit_code and skipped["capital_loss"] == 15
    assert np.isnan(skipped["production_change_million_usd"]) and np.isnan(skipped["employment_change"])
    assert skipped.geometry is not None
    assert "county 01003: skipped ECAM" in caplog.text and error in caplog.text
    assert error in (destination / "ecam.log").read_text(encoding="utf-8")
    if all_skipped:
        assert set(rows["status"]) == {"skipped"}
        assert rows["employment_change"].isna().all()
    else:
        assert rows.loc["54069", "status"] == "success" and rows.loc["54069", "ecam_exit_code"] == 0
        assert rows.loc["54069", "production_post_shock_million_usd"] == 950
        assert rows.loc["54069", "production_change_million_usd"] == -50
    with consequences.closing(consequences.sqlite3.connect(outputs[0])) as connection:
        assert connection.execute(
            "SELECT count(*) FROM production_impacts WHERE county_geoid='01003'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT count(*) FROM employment_impacts"
        ).fetchone()[0] == (0 if all_skipped else 2)


@pytest.mark.parametrize("problem", ["exit_zero", "missing_exit", "economic_outputs", "helper_failure"])
def test_ecam_skipped_response_requires_nonzero_exit_without_economic_outputs(workspace_tmp, monkeypatch, problem):
    jobs = [{"id": "event|01003", "statefips": "01", "countyfips": "003", "clr": 0.1, "llr": 0.2}]

    def docker(command, **kwargs):
        response = {**jobs[0], "status": "skipped", "ecam_exit_code": 768,
                    "error": "ECAM server returned Error Code 768", "production_impacts": [], "employment_impacts": []}
        if problem == "exit_zero":
            response["ecam_exit_code"] = 0
        elif problem == "missing_exit":
            response.pop("ecam_exit_code")
        elif problem == "economic_outputs":
            response["production_impacts"] = fake_ecam_response(jobs[0])["production_impacts"]
        (workspace_tmp / "ecam_responses.json").write_text(json.dumps([response]), encoding="utf-8")
        return subprocess.CompletedProcess(command, int(problem == "helper_failure"), "", "helper failure")

    monkeypatch.setattr(consequences.subprocess, "run", docker)
    with pytest.raises(RuntimeError if problem == "helper_failure" else ValueError):
        consequences._run_ecam_jobs(jobs, workspace_tmp)


@pytest.mark.parametrize("failure", ["zero_baseline", "nsi", "ecam", "boundary"])
def test_indirect_failures_are_explicit_county_attributes(workspace_tmp, monkeypatch, failure):
    path = write_direct_results(workspace_tmp / "direct.gpkg", [
        ("a", "010030001001001", 10, 5, 2, "1.0"),
    ])
    install_county_services(monkeypatch)
    monkeypatch.setattr(consequences, "_run_ecam_jobs",
                        lambda jobs, directory: {job["id"]: fake_ecam_response(job) for job in jobs})

    def unavailable(*args, **kwargs):
        raise consequences.requests.Timeout("service unavailable")

    if failure == "zero_baseline":
        monkeypatch.setattr(consequences, "_nsi_county_totals", lambda *args: {
            "baseline_structure_count": 0, "baseline_capital": 0, "baseline_labor": 0})
    elif failure == "nsi":
        monkeypatch.setattr(consequences, "download_nsi_by_state_and_county_fips", unavailable)
    elif failure == "boundary":
        monkeypatch.setattr(consequences, "_county_boundary", unavailable)
    else:
        monkeypatch.setattr(consequences, "_run_ecam_jobs", unavailable)

    outputs, failures = consequences._indirect_watershed({"event": [{"path": str(path), "error": None}]},
                                                       workspace_tmp / "indirect")

    assert failures
    frame = gpd.read_file(outputs[0], layer="county_summary")
    if failure == "boundary":
        assert frame.iloc[0]["status"] == "success"
        assert frame.geometry.isna().all()
        assert frame.iloc[0]["boundary_error"] == "service unavailable"
    else:
        assert frame.iloc[0]["status"] == "error"
        assert frame["production_change_million_usd"].isna().all()


@pytest.mark.parametrize("layout", ["default", "shared_override", "per_dem_override"])
def test_indirect_reduction_waits_for_tiles_and_separates_watersheds(workspace_tmp, monkeypatch, layout):
    from pipefunc import PipeFunc, Pipeline

    captured = []

    def indirect(groups, directory):
        captured.append((groups, directory))
        return [], []

    monkeypatch.setattr(consequences, "_indirect_watershed", indirect)
    workspaces = [SimpleNamespace(FileName=name, Consequences_Folder=(
        workspace_tmp / watershed / "Consequences" if layout == "default" else
        workspace_tmp / watershed / "custom" / "Consequences" if layout == "shared_override" else
        workspace_tmp / watershed / name / "Consequences"), configs=SimpleNamespace(
        output_dir=str(workspace_tmp), watershed_name=watershed, estimate_indirect_economic_consequences=True,
        representative_cross_section_creation=False)) for name, watershed in [("a", "one"), ("b", "one"), ("c", "two")]]

    def direct(workspace):
        return [{"event": "rp2", "path": workspace.FileName + ".gpkg", "error": None}]

    pipeline = Pipeline([
        PipeFunc(direct, "direct_consequence_outputs", mapspec="workspace[i] -> direct_consequence_outputs[i]"),
        PipeFunc(consequences.run_indirect_consequences, "indirect_outputs", renames={"workspaces": "workspace"}),
    ])
    pipeline.map({"workspace": workspaces}, parallel=False, show_progress=False)

    assert len(captured) == 2
    expected_one = workspace_tmp / "one" / ("custom" if layout == "shared_override" else "") / "Consequences"
    expected_two = workspaces[2].Consequences_Folder  # One DEM: use its configured folder directly.
    assert captured[0][1] == expected_one
    assert captured[1][1] == expected_two
    assert [entry["path"] for entry in captured[0][0]["rp2"]] == ["a.gpkg", "b.gpkg"]
    assert [entry["path"] for entry in captured[1][0]["rp2"]] == ["c.gpkg"]


@pytest.mark.parametrize("mode", ["user", "return_period", "reanalysis", "forecast"])
def test_simulation_event_registry_matches_dems_and_separates_flow_events(workspace_tmp, mode):
    from nencarta.core.enumerations import FloodMapMode
    from nencarta.tasks.configs import FlowEvent, define_mapper_configs

    first = make_workspace(workspace_tmp)
    first.configs.floodmap_mode = FloodMapMode.from_string(mode)
    first.configs.reanalysis_date = "20260101"
    first.configs.forecastdate = "20260101"
    first.configs.forecasthour = None
    second = Workspace(first.configs, workspace_tmp / "dems" / "second.tif")
    registry = {}
    keys = []
    for workspace in (first, second):
        flows = workspace.return_period_flow_file(2) if mode == "return_period" else workspace_tmp / "flows.csv"
        flows.parent.mkdir(parents=True, exist_ok=True)
        flows.write_text("COMID,median\n1,10\n", encoding="utf-8")
        path = define_mapper_configs(workspace, flows, FlowEvent("median", flows), registry)
        keys.append(registry[path])
    assert keys[0] == keys[1]
    alternate = define_mapper_configs(second, flows, FlowEvent("maximum", flows), registry)
    assert registry[alternate] != keys[0]


def test_direct_runner_returns_event_metadata_for_the_pooled_stage(workspace_tmp, monkeypatch):
    workspace = make_workspace(workspace_tmp)
    workspace.configs.estimate_indirect_economic_consequences = True
    depth_map = write_depth_map(workspace_tmp / "depth.tif", np.ones((3, 3), dtype=np.float32))
    maps = mapper_output(depth_map)
    maps.outputs[0].event_key = "user:_event"

    def docker(command, **kwargs):
        path = workspace.Consequences_Folder / Path(command[-1]).name.replace(".json", ".gpkg")
        write_direct_results(path, [("a", "010030001001001", 10, 5, 2, "1.0")])
        return subprocess.CompletedProcess(command, 0, "Closing, wrote 1 features\n", "")

    monkeypatch.setattr(consequences.shutil, "which", lambda name: name)
    monkeypatch.setattr(consequences.subprocess, "run", docker)

    outputs = consequences.run_direct_consequences(maps, workspace)

    assert len(outputs) == 1
    assert outputs[0]["event"] == "user:_event"
    assert outputs[0]["error"] is None and Path(outputs[0]["path"]).is_file()
