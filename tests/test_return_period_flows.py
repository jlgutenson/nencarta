"""Return periods that aren't whole years (1.5, as the River Forecast System v3 has) are read and mapped as the whole
ones are: from their own column of the flow statistics (rp1.5), to their own flow file and flood map."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from nencarta.core.configs import NencartaConfig
from nencarta.core.inspect_config import inspect_config
from nencarta.tasks.configs import define_mapper_configs
from nencarta.tasks.flow_files import make_return_period_flow_file
from nencarta.tasks.make_reanalysis_flowfile import _get_custom_rp
from nencarta.workspace import Workspace

RIVERS = np.array([11, 12, 13])


def config(workspace_tmp: Path, **overrides) -> dict:
    """A CUSTOM source's return period mode, as the River Forecast System v3's files are mapped."""
    settings = {"name": "example", "dem": str(workspace_tmp / "dem.tif"),
                "flowline": str(workspace_tmp / "streams.parquet"), "output_dir": str(workspace_tmp / "out"),
                "streamflow_source": "custom", "stream_id_field": "riverId", "downstream_id_field": "nextRiverId",
                "floodmap_mode": "return_period", "return_periods": [1.5, 2.0, 100],
                "return_period_file": str(workspace_tmp / "rp.nc"), "fdc_file": str(workspace_tmp / "fdc.nc"),
                "short_file_names": True, "file_names": {"ARC_Flood": ""}}
    return {**settings, **overrides}


def test_whole_return_periods_stay_whole(workspace_tmp):
    configs = NencartaConfig(config(workspace_tmp))

    assert configs.return_periods == [1.5, 2, 100]
    assert [type(rp) for rp in configs.return_periods] == [float, int, int]


def test_other_return_periods_need_a_return_period_file_of_your_own(workspace_tmp):
    geoglows = {"streamflow_source": "GEOGLOWS", "stream_id_field": None, "downstream_id_field": None,
                "return_period_file": None, "fdc_file": None}

    with pytest.raises(ValueError, match=r"Invalid return periods \[1.5\]"):
        NencartaConfig(config(workspace_tmp, **geoglows))
    NencartaConfig(config(workspace_tmp, **{**geoglows, "return_periods": [2, 100]}))
    NencartaConfig(config(workspace_tmp, **{**geoglows, "return_period_file": str(workspace_tmp / "rp.nc")}))
    with pytest.raises(ValueError, match="above 0"):
        NencartaConfig(config(workspace_tmp, return_periods=[0, 2]))


def test_rp1_5_and_the_flow_duration_curve_go_in_the_flow_statistics(workspace_tmp):
    periods = np.array([1.5, 2, 5, 10, 25, 50, 100])
    xr.Dataset({"logpearson3_hourly": (("river_id", "return_period"), RIVERS[:, None] * periods[None, :])},
               coords={"river_id": RIVERS, "return_period": periods}).to_netcdf(workspace_tmp / "rp.nc")
    # As the River Forecast System v3's curves are: by riverId and whole percents
    exceedances = np.arange(101, dtype=np.int32)
    xr.Dataset({"hourly_annual": (("riverId", "p_exceed"), RIVERS[:, None] * 1000.0 - exceedances[None, :])},
               coords={"riverId": RIVERS, "p_exceed": exceedances}).to_netcdf(workspace_tmp / "fdc.nc")

    flows = _get_custom_rp(RIVERS, NencartaConfig(config(workspace_tmp)))

    assert "rp1" not in flows
    np.testing.assert_allclose(flows["rp1.5"], RIVERS * 1.5)
    np.testing.assert_allclose(flows["rp2"], RIVERS * 2.0)
    np.testing.assert_allclose(flows["p_exceed_45"], RIVERS * 1000.0 - 45)
    assert {"rp100_premium", "p_exceed_0_premium"} <= set(flows)


def write_flow_statistics(workspace: Workspace) -> None:
    workspace.DEM_Reanalsyis_FlowFile.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"COMID": RIVERS, "p_exceed_45": [1.0, 2.0, 3.0], "rp1.5": [4.0, 5.0, 6.0], "rp2": [7.0, 8.0, 9.0],
                  "rp100": [10.0, 11.0, 12.0]}).to_csv(workspace.DEM_Reanalsyis_FlowFile, index=False)


def test_each_return_period_gets_its_own_flow_file_and_flood_map(workspace_tmp):
    workspace = Workspace(NencartaConfig(config(workspace_tmp)), workspace_tmp / "dem.tif")
    write_flow_statistics(workspace)

    flow_files = make_return_period_flow_file(workspace)

    # Only the return periods are mapped; the flow duration curve's flows stay in the flow statistics
    assert [path.name for path in flow_files] == ["rp1.5.csv", "rp2.csv", "rp100.csv"]
    assert pd.read_csv(flow_files[0]).columns.tolist() == ["COMID", "rp1.5"]
    assert pd.read_csv(flow_files[0])["rp1.5"].tolist() == [4.0, 5.0, 6.0]

    mapper_configs = [define_mapper_configs(workspace, flow_file) for flow_file in flow_files]

    assert [Path(inspect_config(path, "OutFLD")).name for path in mapper_configs] == \
        ["rp1.5.tif", "rp2.tif", "rp100.tif"]
    assert [Path(inspect_config(path, "Comid_Flow_File")) for path in mapper_configs] == flow_files
    assert len({Path(path) for path in mapper_configs}) == 3


def test_return_periods_the_statistics_lack_are_named(workspace_tmp):
    workspace = Workspace(NencartaConfig(config(workspace_tmp, return_periods=[1.5, 3])), workspace_tmp / "dem.tif")
    write_flow_statistics(workspace)

    with pytest.raises(ValueError, match="no rp3 flows to map"):
        make_return_period_flow_file(workspace)
