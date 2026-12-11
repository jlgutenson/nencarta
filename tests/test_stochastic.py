"""Model_Type Stochastic in curve2flood_args: checked before anything runs, and a run of its own for each flow event."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from nencarta.core.configs import NencartaConfig
from nencarta.core.inspect_config import inspect_config
from nencarta.core.model_args import check_curve2flood_run
from nencarta.tasks.configs import FlowEvent, define_mapper_configs
from nencarta.tasks.flow_files import (
    event_names,
    remove_old_forecast_files,
    split_flow_events,
)
from nencarta.workspace import Workspace

STOCHASTIC = {"Model_Type": "Stochastic"}


def make_config(workspace_tmp, **overrides) -> dict:
    config = {"name": "example", "dem": str(workspace_tmp / "dem.tif"), "flowline": str(workspace_tmp / "streams.gpkg"),
              "output_dir": str(workspace_tmp / "out")}
    config.update(overrides)
    return config


def make_workspace(workspace_tmp, **overrides) -> Workspace:
    return Workspace(NencartaConfig(make_config(workspace_tmp, **overrides)), workspace_tmp / "dem.tif")


def flow_file(workspace_tmp, text: str, name: str = "flows.csv") -> Path:
    path = workspace_tmp / name
    path.write_text(text)
    return path


def test_stochastic_curve2flood_args_pass_the_key_check(workspace_tmp):
    configs = NencartaConfig(make_config(workspace_tmp, curve2flood_args={
        "model_type": "stochastic", "Stochastic_Simulations": 50, "Stochastic_Flow_Sigma": 0.1}))

    assert configs.stochastic
    assert not NencartaConfig(make_config(workspace_tmp)).stochastic


@pytest.mark.parametrize("overrides, message", [
    ({"curve2flood_args": {**STOCHASTIC, "LocalFloodOption": True}}, "not supported with LocalFloodOption"),
    ({"curve2flood_args": {**STOCHASTIC, "FloodLocalOnly": True}}, "not supported with LocalFloodOption"),
    ({"curve2flood_args": {**STOCHASTIC, "Stochastic_Simulations": 1000}}, "Stochastic_Simulations must be 1 to 655"),
    ({"curve2flood_args": {**STOCHASTIC, "Stochastic_Reach_Sigma": -0.2}}, "Stochastic_Reach_Sigma must be finite"),
    ({"curve2flood_args": {"Model_Type": "Stochastik"}}, "did you mean 'Stochastic'"),
    ({"curve2flood_args": STOCHASTIC, "mapper": "FloodSpreader"}, "needs one of the Curve2Flood mappers"),
])
def test_what_curve2flood_would_stop_at_stops_nencarta_at_once(workspace_tmp, overrides, message):
    with pytest.raises(ValueError, match=f"Watershed 'example': .*{message}"):
        NencartaConfig(make_config(workspace_tmp, **overrides))


def test_the_run_is_checked_as_curve2flood_checks_it():
    """LocalFloodOption is the kernel-weighted mapper's alone, so Curve2Flood allows it beside a stochastic FLDPLN
    run; the water mask Flood_Bathy_Mask floods is made later, so it needn't exist yet."""
    check_curve2flood_run({**STOCHASTIC, "LocalFloodOption": True}, "Curve2Flood-FLDPLNpy")
    check_curve2flood_run({**STOCHASTIC, "Flood_Bathy_Mask": True}, "Curve2Flood-Kernel Weighted")
    with pytest.raises(ValueError, match="^curve2flood_args: .*LocalFloodOption"):
        check_curve2flood_run({**STOCHASTIC, "LocalFloodOption": True}, "Curve2Flood-Kernel Weighted")
    with pytest.raises(ValueError, match="TW_MultFact must be finite and positive"):
        check_curve2flood_run({"TW_MultFact": 0}, "Curve2Flood-Kernel Weighted")


def test_event_names_are_safe_in_file_names_and_distinct():
    assert event_names(["median", "min", "max"]) == ["median", "min", "max"]
    assert event_names(["Q 100", "Q_100", " ", "a/b", "2024-05-01 00:00"]) == \
        ["Q_100", "Q_100_2", "event3", "a_b", "2024-05-01_00_00"]


def test_a_deterministic_run_maps_the_flow_file_as_it_is(workspace_tmp):
    workspace = make_workspace(workspace_tmp)
    assert split_flow_events(workspace, workspace_tmp / "missing.csv") == []


def test_a_stochastic_run_maps_each_event_of_a_flow_file_on_its_own(workspace_tmp):
    from curve2flood.core import check_flow_file

    flows = flow_file(workspace_tmp, "COMID,median,min,max\n11,10.5,2.0,30.25\n12,1.0,,3.0\n")
    workspace = make_workspace(workspace_tmp, curve2flood_args=STOCHASTIC)

    events = split_flow_events(workspace, flows)

    assert [event.name for event in events] == ["median", "min", "max"]
    for event, column in zip(events, ["median", "min", "max"]):
        # A user flow file can be mapped on several DEMs, so each DEM writes its own
        assert event.flow_file == workspace.FLOW_Folder / f"{workspace.FileName}_flows_{event.name}.csv"
        pd.testing.assert_frame_equal(pd.read_csv(event.flow_file), pd.read_csv(flows)[["COMID", column]])
        assert check_flow_file(str(event.flow_file)) == 1


def test_a_forecast_s_events_are_written_beside_it(workspace_tmp):
    workspace = make_workspace(workspace_tmp, curve2flood_args=STOCHASTIC)
    workspace.FLOW_Folder.mkdir(parents=True)
    forecast = workspace.FLOW_Folder / "dem_forecast_20261203.csv"
    forecast.write_text("rivid,median,min,max\n11,10.5,2.0,30.25\n")

    events = split_flow_events(workspace, forecast)

    assert [event.flow_file.name for event in events] == \
        ["dem_forecast_20261203_median.csv", "dem_forecast_20261203_min.csv", "dem_forecast_20261203_max.csv"]


def test_a_parquet_flow_file_s_events_are_parquet(workspace_tmp):
    flows = workspace_tmp / "flows.parquet"
    pd.DataFrame({"COMID": [11, 12], "a": [1.0, 2.0], "b": [3.0, 4.0]}).to_parquet(flows, index=False)
    workspace = make_workspace(workspace_tmp, curve2flood_args=STOCHASTIC)

    events = split_flow_events(workspace, flows)

    assert [event.flow_file.suffix for event in events] == [".parquet", ".parquet"]
    assert pd.read_parquet(events[1].flow_file).to_dict("list") == {"COMID": [11, 12], "b": [3.0, 4.0]}


def test_a_single_event_is_mapped_as_it_is(workspace_tmp):
    workspace = make_workspace(workspace_tmp, curve2flood_args=STOCHASTIC)
    assert split_flow_events(workspace, flow_file(workspace_tmp, "COMID,rp100\n11,10.0\n")) == []
    with pytest.raises(FileNotFoundError, match="missing.csv"):
        split_flow_events(workspace, workspace_tmp / "missing.csv")


def test_an_event_s_config_maps_its_own_flows_into_maps_named_after_it(workspace_tmp):
    from curve2flood.config import Config

    flows = flow_file(workspace_tmp, "COMID,median,max\n11,10.0,20.0\n")
    workspace = make_workspace(workspace_tmp, floodmap_mode="user", user_flow_files=[str(flows)],
                               curve2flood_args=STOCHASTIC)
    events = split_flow_events(workspace, flows)

    configs = [define_mapper_configs(workspace, flows, event) for event in events]

    assert len(set(configs)) == 2
    for config, event in zip(configs, events):
        assert Path(inspect_config(config, "Comid_Flow_File")) == event.flow_file
        assert Path(inspect_config(config, "OutFLD")).stem.endswith(f"_ARC_Flood_flows_{event.name}")
        assert Config.from_file(config).stochastic


def test_a_forecast_event_s_maps_are_named_after_the_forecast_and_the_event(workspace_tmp):
    workspace = make_workspace(workspace_tmp, curve2flood_args=STOCHASTIC, streamflow_source="GEOGLOWS_V2")
    workspace.configs.forecastdate = "20261203"
    event = FlowEvent("median", workspace_tmp / "median.csv")

    config = define_mapper_configs(workspace, workspace_tmp / "forecast.csv", event)

    assert config.stem.endswith("_FloodForecast_median")
    assert Path(inspect_config(config, "OutFLD")).name == "GEOGLOWS_dem_ARC_FloodForecast_20261203_median.tif"
    assert Path(inspect_config(config, "OutDEP")).name == "GEOGLOWS_dem_ARC_FloodDepthForecast_20261203_median.tif"


@pytest.mark.parametrize("source, hour", [("geoglows", None), ("nwm_short_range", "06")])
def test_old_forecast_events_maps_are_deleted_too(workspace_tmp, source, hour):
    old = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y%m%d")
    workspace = make_workspace(workspace_tmp, streamflow_source=source, nwm_api_key="key",
                               remove_old_forecast_files=True, curve2flood_args=STOCHASTIC)
    workspace.configs.forecastdate, workspace.configs.forecasthour = "20991231", hour
    workspace.flood_folder.mkdir(parents=True)
    kept = []
    for name in ("median", "max"):
        config = define_mapper_configs(workspace, workspace_tmp / "forecast.csv", FlowEvent(name, workspace_tmp / "f.csv"))
        flood_map = Path(inspect_config(config, "OutFLD"))
        flood_map.touch()
        flood_map.with_name(flood_map.name.replace("20991231", old)).touch()
        kept.append(flood_map.name)

    remove_old_forecast_files(workspace)

    assert sorted(path.name for path in workspace.flood_folder.iterdir()) == sorted(kept)


def test_set_depth_floods_never_get_curve2flood_args(workspace_tmp, monkeypatch):
    """The depth mask and the DEM cleaner's first flood are Set_Depth runs, which can't be stochastic."""
    from nencarta.tasks import make_bathy_water_mask

    monkeypatch.setattr(make_bathy_water_mask, "Curve2Flood_MainFunction", lambda *args, **kwargs: None)
    workspace = make_workspace(workspace_tmp, curve2flood_args={**STOCHASTIC, "Stochastic_Simulations": 20})
    config = workspace_tmp / "depth_mask.txt"

    make_bathy_water_mask.flood_streams_to_depth(workspace, workspace_tmp / "dem.tif", 0.3,
                                                 workspace_tmp / "mask.tif", config)

    settings = inspect_config(config)
    assert float(settings["Set_Depth"]) == 0.3
    assert not {"Model_Type", "Stochastic_Simulations"} & set(settings)
