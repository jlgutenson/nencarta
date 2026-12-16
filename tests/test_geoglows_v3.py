"""GEOGLOWS V3, the River Forecast System v3, is the default source: its stream network's IDs (riverId, nextRiverId),
and the return periods and flow duration curves it publishes, as published (by riverId and recurrence_interval, and
by riverId and p_exceed), of which its Gumbel fit to the hourly maxima is mapped. It has no forecasts."""
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from nencarta.core.configs import NencartaConfig
from nencarta.core.defaults import DEFAULT_CONFIG
from nencarta.core.enumerations import StreamflowSource
from nencarta.tasks import make_reanalysis_flowfile
from nencarta.tasks.flow_files import make_flow_file_from_forecast
from nencarta.workspace import Workspace

RIVERS = np.array([11, 12, 13])
PERIODS = np.array([1.5, 2, 5, 10, 25, 50, 100])


def config(workspace_tmp: Path, **overrides) -> dict:
    settings = {"name": "example", "dem": str(workspace_tmp / "dem.tif"),
                "flowline": str(workspace_tmp / "streams.parquet"), "output_dir": str(workspace_tmp / "out"),
                "floodmap_mode": "return_period", "return_periods": [1.5, 2, 100]}
    return {**settings, **overrides}


@pytest.fixture
def published(workspace_tmp, monkeypatch):
    """GEOGLOWS V3's return periods and flow duration curves, laid out as published, in place of the bucket's."""
    distributions = {"gumbel_hourly": 1.0, "gumbel_daily": 0.5, "logpearson3_hourly": 3.0, "weibull_daily": 0.25}
    xr.Dataset({name: (("riverId", "recurrence_interval"), factor * RIVERS[:, None] * PERIODS[None, :])
                for name, factor in distributions.items()},
               coords={"riverId": RIVERS, "recurrence_interval": PERIODS}).to_netcdf(workspace_tmp / "rp.nc")
    exceedances = np.arange(101, dtype=np.int32)
    xr.Dataset({name: (("riverId", "p_exceed"), factor * RIVERS[:, None] * 1000.0 - exceedances[None, :])
                for name, factor in (("hourly_annual", 1.0), ("daily_annual", 0.5))},
               coords={"riverId": RIVERS, "p_exceed": exceedances}).to_netcdf(workspace_tmp / "fdc.nc")
    monkeypatch.setattr(make_reanalysis_flowfile, "GEOGLOWS_V3_RETURN_PERIODS_URL", str(workspace_tmp / "rp.nc"))
    monkeypatch.setattr(make_reanalysis_flowfile, "GEOGLOWS_V3_FDC_URL", str(workspace_tmp / "fdc.nc"))


def test_geoglows_v3_is_the_default_with_its_own_ids(workspace_tmp):
    configs = NencartaConfig(config(workspace_tmp))

    assert DEFAULT_CONFIG["streamflow_source"] == "GEOGLOWS_V3"
    assert configs.streamflow_source == StreamflowSource.GEOGLOWS_V3
    assert (configs.stream_id_field, configs.downstream_id_field) == ("riverId", "nextRiverId")
    assert Workspace(configs, workspace_tmp / "dem.tif").DEM_StrmShp.name == "GEOGLOWS_V3_dem_StrmShp.gpkg"
    # GEOGLOWS is still V2
    v2 = NencartaConfig(config(workspace_tmp, streamflow_source="GEOGLOWS", return_periods=[2, 100]))
    assert v2.streamflow_source == StreamflowSource.GEOGLOWS_V2
    assert (v2.stream_id_field, v2.downstream_id_field) == ("LINKNO", "DSLINKNO")


def test_its_published_return_periods_are_mapped(workspace_tmp):
    assert NencartaConfig(config(workspace_tmp, return_periods=[1.5, 2, 5, 10, 25, 50, 100])).return_periods == \
        [1.5, 2, 5, 10, 25, 50, 100]
    with pytest.raises(ValueError, match=r"Invalid return periods \[3\]"):
        NencartaConfig(config(workspace_tmp, return_periods=[2, 3]))
    with pytest.raises(ValueError, match=r"Invalid return periods \[1.5\]"):
        NencartaConfig(config(workspace_tmp, streamflow_source="GEOGLOWS_V2"))


def test_its_gumbel_fit_to_the_hourly_maxima_and_its_hourly_curves_are_read(workspace_tmp, published):
    flows = make_reanalysis_flowfile._get_geoglows_rp(RIVERS, NencartaConfig(config(workspace_tmp)))

    # gumbel_hourly's, not the highest of the published distributions (logpearson3_hourly's here)
    np.testing.assert_allclose(flows["rp1.5"], RIVERS * 1.5)
    np.testing.assert_allclose(flows["rp100"], RIVERS * 100.0)
    np.testing.assert_allclose(flows["p_exceed_45"], RIVERS * 1000.0 - 45)
    np.testing.assert_allclose(flows["rp100_premium"], RIVERS * 150.0 + 50)


def test_a_copy_of_its_return_periods_is_read_the_same_but_a_custom_source_takes_the_highest(workspace_tmp, published):
    copy = str(workspace_tmp / "rp.nc")
    v3 = make_reanalysis_flowfile._get_geoglows_rp(RIVERS, NencartaConfig(config(workspace_tmp,
                                                                                 return_period_file=copy)))
    custom = make_reanalysis_flowfile._get_custom_rp(RIVERS, NencartaConfig(config(
        workspace_tmp, streamflow_source="CUSTOM", stream_id_field="riverId", downstream_id_field="nextRiverId",
        return_period_file=copy, include_fdc=False)))

    np.testing.assert_allclose(v3["rp2"], RIVERS * 2.0)
    np.testing.assert_allclose(custom["rp2"], RIVERS * 2.0 * 3.0)  # logpearson3_hourly's


def test_a_return_period_of_no_flow_on_any_river_is_kept_to_map_as_none(workspace_tmp, published):
    # Along a desert's dry washes the published 1.5-year flow is 0 on every river
    ds = xr.open_dataset(workspace_tmp / "rp.nc").load()
    ds["gumbel_hourly"].loc[{"recurrence_interval": 1.5}] = 0.0
    ds.to_netcdf(workspace_tmp / "dry.nc")
    configs = NencartaConfig(config(workspace_tmp, return_period_file=str(workspace_tmp / "dry.nc")))

    flows = make_reanalysis_flowfile._get_geoglows_rp(RIVERS, configs)

    assert list(flows.filter(regex=r"^rp[\d.]+$").columns) == [f"rp{period:g}" for period in PERIODS]
    assert flows["rp1.5"].isna().all()
    np.testing.assert_allclose(flows["rp2"], RIVERS * 2.0)


def test_return_period_variables_choose_others(workspace_tmp, published):
    configs = NencartaConfig(config(workspace_tmp, return_period_variables=["weibull_daily", "gumbel_daily"]))

    flows = make_reanalysis_flowfile._get_geoglows_rp(RIVERS, configs)

    np.testing.assert_allclose(flows["rp2"], RIVERS * 2.0 * 0.5)


def test_it_has_no_forecasts(workspace_tmp):
    workspace = Workspace(NencartaConfig(config(workspace_tmp, floodmap_mode="forecast")), workspace_tmp / "dem.tif")

    with pytest.raises(ValueError, match="GEOGLOWS V3 publishes no forecasts"):
        make_flow_file_from_forecast(workspace)
