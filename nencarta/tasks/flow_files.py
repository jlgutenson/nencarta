import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor
import geopandas as gpd
import numpy as np
import xarray as xr
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from shapely.geometry import Point, box
from urllib3.util.retry import Retry

from nencarta import download_forecasts as ForecastFlows
from nencarta.core.configs import NencartaConfig
from nencarta.core.enumerations import FloodMapMode, StreamflowSource
from nencarta.core.vector import Vector
from nencarta.logger import LOG
from nencarta.tasks.configs import FlowEvent, flood_map_paths, forecast_postfix, reanalysis_postfix
from nencarta.workspace import Workspace
from nencarta.tasks.replace_and_route_rfc_forecast import (
    API as RFC_API, _flow_series, _integer_ids, _local_projections, _network_fields,
    _reach_travel_times, _topology, _utc, route_hydrographs,
)



# The date, and for NWM the hour, of the forecast a flood map's name says it was made for
_FORECAST_IN_NAME = re.compile(r"Forecast_(\d{8})(?:_([^._]+))?")
# What can't be in a flow event's name in file names
_NOT_IN_EVENT_NAME = re.compile(r"[^\w-]+")


def _is_parquet(path: Path) -> bool:
    return path.suffix.lower() in (".parquet", ".pq")


def event_names(columns: list) -> list[str]:
    """The names a flow file's events (its flow ``columns``) are given in file names: each column's name with
    anything but letters, digits, '_' and '-' made '_', or its number when that leaves nothing, and its number
    after it where two would be the same."""
    names = []
    for number, column in enumerate(columns, 1):
        name = _NOT_IN_EVENT_NAME.sub("_", str(column)).strip("_") or f"event{number}"
        names.append(f"{name}_{number}" if name in names else name)
    return names


def split_flow_events(workspace: Workspace, flow_file: Path) -> list[FlowEvent]:
    """
    With Model_Type Stochastic (curve2flood_args), which maps a single flow event many times, a flow file of each of
    ``flow_file``'s events, when it has several, such as a forecast's median, minimum and maximum: the reach IDs and
    that event's flows. Curve2Flood reads every column after the first as an event. They are written in FLOW_Folder,
    as CSV or Parquet as ``flow_file`` is, again on each run. Otherwise, or with a single event, there are none, and
    ``flow_file`` is mapped as it is.
    """
    configs = workspace.configs
    if not configs.stochastic:
        return []

    flow_file = Path(flow_file)
    if not flow_file.exists():
        raise FileNotFoundError(f"The flow file {flow_file} doesn't exist.")

    table = pd.read_parquet(flow_file) if _is_parquet(flow_file) else pd.read_csv(flow_file)
    if table.shape[1] <= 2:
        return []

    # A forecast's flow file is the DEM's own, in FLOW_Folder; a user flow file can be mapped on several DEMs, which
    # each write their own events
    in_flow_folder = flow_file.resolve().parent == workspace.FLOW_Folder.resolve()
    prefix = "" if in_flow_folder or configs.short_file_names else f"{workspace.FileName}_"
    workspace.FLOW_Folder.mkdir(parents=True, exist_ok=True)
    events = []
    for column, name in enumerate(event_names(list(table.columns[1:])), 1):
        event_file = workspace.FLOW_Folder / f"{prefix}{flow_file.stem}_{name}{flow_file.suffix}"
        flows = table.iloc[:, [0, column]]
        if _is_parquet(flow_file):
            flows.to_parquet(event_file, index=False)
        else:
            flows.to_csv(event_file, index=False)
        events.append(FlowEvent(name, event_file))

    LOG.info(f"Model_Type Stochastic maps a single flow event, so each of the {len(events)} events of {flow_file} is "
             f"mapped on its own.")
    return events

def _forecast_flow_file(workspace: Workspace, forecastdate, forecasthour) -> Path:
    """The forecast flow file of one forecast."""
    configs = workspace.configs
    when = f"_{forecastdate}_{forecasthour}" if configs.streamflow_source.is_nwm() else f"_{forecastdate}"
    return workspace.file_path(workspace.FLOW_Folder, 'forecast', 'csv', suffix=when,
                               legacy=f"{workspace.FileName}{when}_{configs.streamflow_source.file_prefix}_forecast.csv")

def _normalize_rivids(rivids):
    return pd.Index(pd.Series(rivids).dropna().astype(int).unique())

def _build_target_timestamp(forecastdate, forecasthour=None):
    timestamp_text = forecastdate
    timestamp_format = "%Y%m%d"

    if forecasthour not in (None, ""):
        timestamp_text = f"{forecastdate}{int(forecasthour):02d}"
        timestamp_format = "%Y%m%d%H"

    return pd.Timestamp(datetime.strptime(timestamp_text, timestamp_format))

def _get_dataset_time_range(ds):
    time_values = ds["time"].values
    return pd.Timestamp(time_values[0]), pd.Timestamp(time_values[-1])

def _finalize_single_value_forecast(flow_df, id_column, value_column, column_order):
    if flow_df.empty:
        raise ValueError("The retrospective selection returned no rows.")

    df_max = flow_df[[id_column, value_column]].dropna(subset=[value_column]).copy()
    if df_max.empty:
        raise ValueError("The retrospective selection returned only missing streamflow values.")

    df_max = df_max.rename(columns={id_column: "rivid"})
    df_max["rivid"] = df_max["rivid"].astype(int)
    df_max["median"] = df_max[value_column].astype(float).round(2)
    df_max["min"] = df_max["median"]
    df_max["max"] = df_max["median"]

    return df_max[column_order]

def _read_geoglows_retrospective_flow(forecastdate, rivids):
    """Read one day's reanalysis flows, fetching each requested storage chunk once."""
    target_time = _build_target_timestamp(forecastdate)
    normalized_rivids = _normalize_rivids(rivids)
    with xr.open_zarr(
        "s3://geoglows-v2/retrospective/daily.zarr",
        storage_options={"anon": True},
        # Avoid constructing a Dask graph for the entire global archive.
        chunks=None,
    ) as retro_ds:
        try:
            flow = retro_ds["Q"].sel(river_id=normalized_rivids, time=target_time)
            river_positions = retro_ds.indexes["river_id"].get_indexer(normalized_rivids)
            river_chunk_size = retro_ds["Q"].encoding["chunks"][
                retro_ds["Q"].get_axis_num("river_id")
            ]
            chunk_ids = river_positions // river_chunk_size
            order = np.argsort(chunk_ids, kind="stable")
            groups = np.split(order, np.flatnonzero(np.diff(chunk_ids[order])) + 1) if len(order) else []
            values = np.empty(len(normalized_rivids), dtype=flow.dtype)

            def read_chunk(group):
                return flow.isel(river_id=group).values

            # Bound simultaneous decoding and group rivers by source chunk to
            # avoid downloading the same decades-long chunk for several rivers.
            if groups:
                with ThreadPoolExecutor(max_workers=min(8, len(groups))) as executor:
                    for group, chunk_values in zip(groups, executor.map(read_chunk, groups)):
                        values[group] = chunk_values

            flow_df = pd.DataFrame({"river_id": normalized_rivids, "Q": values})
        except KeyError as exc:
            start_time, end_time = _get_dataset_time_range(retro_ds)
            raise ValueError(
                f"GEOGLOWS retrospective data are unavailable for {target_time:%Y-%m-%d}. "
                f"Available dates span {start_time:%Y-%m-%d} through {end_time:%Y-%m-%d}."
            ) from exc

    LOG.info("Using GEOGLOWS reanalysis daily streamflow for %s", target_time.strftime("%Y-%m-%d"))
    return _finalize_single_value_forecast(
        flow_df,
        id_column="river_id",
        value_column="Q",
        column_order=["rivid", "median", "min", "max"],
    )


def _read_nwm_retrospective_flow(forecastdate, forecasthour, rivids):
    if forecasthour in (None, ""):
        raise ValueError("forecasthour is required for NWM retrospective streamflow.")

    target_time = _build_target_timestamp(forecastdate, forecasthour)
    normalized_rivids = _normalize_rivids(rivids)
    retro_ds = xr.open_zarr(
        "s3://noaa-nwm-retrospective-3-0-pds/CONUS/zarr/chrtout.zarr",
        storage_options={"anon": True},
        consolidated=True,
    )

    try:
        flow_df = (
            retro_ds[["streamflow"]]
            .sel(feature_id=normalized_rivids, time=target_time)
            .to_dataframe()
            .reset_index()
        )
    except KeyError as exc:
        start_time, end_time = _get_dataset_time_range(retro_ds)
        raise ValueError(
            f"NWM retrospective data are unavailable for {target_time:%Y-%m-%d %H:%M:%S}. "
            f"Available times span {start_time:%Y-%m-%d %H:%M:%S} through "
            f"{end_time:%Y-%m-%d %H:%M:%S}."
        ) from exc

    LOG.info(
        "Using NWM reanalysis hourly streamflow for %s",
        target_time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    return _finalize_single_value_forecast(
        flow_df,
        id_column="feature_id",
        value_column="streamflow",
        column_order=["rivid", "min", "max", "median"],
    )

def make_flow_file_from_reanalysis(workspace: Workspace) -> list[Path]:
    """Download the requested retrospective flows for this DEM's model streams."""
    configs = workspace.configs
    if configs.floodmap_mode != FloodMapMode.REANALYSIS:
        raise ValueError("Reanalysis streamflow requires floodmap_mode='reanalysis'.")
    label = reanalysis_postfix(configs)
    flow_file = workspace.file_path(workspace.FLOW_Folder, "reanalysis_flow", "csv", "source", suffix=f"_{label}")
    if flow_file.exists() and not configs.overwrite:
        return [flow_file]

    streams = Vector(workspace.model_StrmShp, not configs.parallel).to_geopandas(columns=[configs.stream_id_field])
    rivids = _normalize_rivids(streams[configs.stream_id_field])
    LOG.info("Reading %s reanalysis for %s and %s streams of %s.",
             configs.streamflow_source, label, len(rivids), workspace.FileName)
    if configs.streamflow_source == StreamflowSource.GEOGLOWS_V2:
        flows = _read_geoglows_retrospective_flow(configs.reanalysis_date, rivids)
    elif configs.streamflow_source.is_nwm():
        flows = _read_nwm_retrospective_flow(configs.reanalysis_date, configs.reanalysis_hour, rivids)
    else:
        raise ValueError(f"Reanalysis mode does not support {configs.streamflow_source}.")
    if flows.empty:
        raise ValueError(f"No reanalysis streamflow values are available for the streams of {workspace.FileName}.")
    flow_file.parent.mkdir(parents=True, exist_ok=True)
    flows.to_csv(flow_file, index=False)
    return [flow_file]

def make_flow_file_from_forecast(workspace: Workspace) -> list[Path]:
    """
    Download the forecast flows of the domain's reaches: the forecast of forensic_forecast_date, or the newest one
    of the last 12 days. RFC Replace and Route returns the shared flow file
    already produced by the watershed preflight; DEM tasks never fetch it.
    """
    configs = workspace.configs
    if configs.streamflow_source == StreamflowSource.RFC_REPLACE_AND_ROUTE:
        # The parent process prepares one snapshot before dispatching DEMs.
        # Workers receive paths only and must never reacquire RFC products.
        if workspace.rfc_flow_files is None:
            raise RuntimeError('RFC forecasts must be prepared at watershed level before preparing DEM inputs.')
        return list(workspace.rfc_flow_files)
    if configs.streamflow_source == StreamflowSource.GEOGLOWS_V3:
        raise ValueError("GEOGLOWS V3 publishes no forecasts yet: map its return periods (floodmap_mode "
                         "'return_period'), or forecasts with 'streamflow_source' GEOGLOWS_V2 or NWM.")

    rivids = Vector(workspace.model_StrmShp, not workspace.configs.parallel).to_geopandas(columns=[configs.stream_id_field])[configs.stream_id_field].astype(int).tolist()
    
    forecastdate = configs.forensic_forecast_date
    forecasthour = configs.forensic_forecast_hour
    if forecastdate:
        LOG.info(f"Using forensic forecast date: {forecastdate}")
        if configs.streamflow_source.is_nwm():
            LOG.info(f"Using forensic forecast hour: {forecasthour}")
        else:
            forecasthour = None
        
        try:
            ForecastFlowFile = _forecast_flow_file(workspace, forecastdate, forecasthour)
            if not ForecastFlowFile.exists() or configs.overwrite:
                ForecastFlows.Process_and_Write_Forecast_Data(forecastdate, forecasthour, rivids, ForecastFlowFile, configs.streamflow_source, configs.nwm_api_key)
        except Exception:
            LOG.error('Could not process forensic forecast streamflow download, please check your date or try again later...')
            raise
    else:
        # cycle through today through 12 days ago to find the most recent day with a forecast
        found = False
        for fd in range(13):
            for fh in range(24):
                try:
                    forecastdate, forecasthour = ForecastFlows.Get_Date_For_Forecast(fd, fh, configs.streamflow_source) 
                    LOG.info(f"Attempting to download forecast for date: {forecastdate} and hour: {forecasthour}...")
                    # we only need the forecast date for GEOGLOWS, for NWM we need the forecast hour as well               
                    ForecastFlowFile = _forecast_flow_file(workspace, forecastdate, forecasthour)
                    if not ForecastFlowFile.exists() or configs.overwrite:
                        ForecastFlows.Process_and_Write_Forecast_Data(forecastdate, forecasthour, rivids, ForecastFlowFile, configs.streamflow_source, configs.nwm_api_key)

                    if configs:
                        configs.forecastdate = forecastdate
                        configs.forecasthour = forecasthour

                    found = True
                    break
                except Exception as e:  # noqa: BLE001
                    LOG.error(f'Could not process forecast, moving back another day.. ({e})')

            if found:
                break  # break outer
            else:
                LOG.error('We are sorry, the forecast could not be found within the bounds of our current logic.')

        if not found:
            raise RuntimeError(f"No {configs.streamflow_source} forecast could be read within the last 13 days.")

    LOG.info(f'Forecast data save here: {ForecastFlowFile}')    
    return [ForecastFlowFile]

class _RFCClient:
    """Current NOAA responses in memory; no response-cache or diagnostic files."""

    def __init__(self):
        self.session = requests.Session()
        retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504))
        self.session.mount('https://', HTTPAdapter(max_retries=retry))
        self.session.headers['User-Agent'] = 'experimental-rfc-replace-and-route/1.0'

    def get(self, key, endpoint, params=None):
        response = self.session.get(RFC_API + endpoint, params=params, timeout=(10, 45))
        response.raise_for_status()
        return response.json()

    def close(self):
        self.session.close()


def _rfc_forecast_start():
    """Use the next hourly UTC timestep of the current run."""
    return pd.Timestamp.now(tz='UTC').ceil(pd.Timedelta(minutes=60))


def _rfc_network_boundary(network):
    """A WGS84 rectangle enclosing every reach in the original source file."""
    bounds = network.to_crs(4326).total_bounds
    if not np.isfinite(bounds).all():
        raise ValueError('Cannot determine finite geographic bounds for the original network.')
    return box(*bounds)


def _rfc_output_paths(configs):
    """Use watershed names and a shared FLOW folder, independent of DEM paths."""
    folder = Path(configs.output_dir) / configs.watershed_name / 'FLOW'
    suffix = f'{configs.forecastdate}_{configs.forecasthour}'
    paths = []
    for blurb, extension in (('forecast', 'csv'), ('forecast_gages', 'gpkg')):
        renamed = (configs.file_names or {}).get(blurb, blurb)
        name = f'{renamed}_{suffix}' if renamed else suffix
        if not configs.short_file_names:
            name = f'{configs.streamflow_source.file_prefix}_{configs.watershed_name}_{name}'
        paths.append(folder / f'{name}.{extension}')
    return paths


@_local_projections()
def make_flow_file_from_rfc_replace_and_route(configs: NencartaConfig) -> list[Path]:
    """Write only peak discharge and used-gage locations, using original inputs.

    The full original network (configs.flowline) supplies topology and the
    discovery boundary. No DEM is opened or used to filter gages.
    All ID/travel fields and travel units are explicitly supplied by the user.
    The remaining routing settings retain the fixed standalone formulation.
    Every call obtains current RFC forecasts; no past issuance or disk cache is
    used, regardless of whether output files from an earlier call exist.
    """
    if configs.streamflow_source != StreamflowSource.RFC_REPLACE_AND_ROUTE:
        raise ValueError('RFC Replace and Route requires its streamflow source option.')
    if configs.floodmap_mode != FloodMapMode.FORECAST:
        raise ValueError("RFC Replace and Route requires floodmap_mode='forecast'.")
    if not configs.flowline or configs.source_flowlines:
        raise ValueError('RFC Replace and Route requires one original flowline file.')
    for field in ('stream_id_field', 'downstream_id_field', 'travel_time_field', 'travel_time_field_units'):
        if not getattr(configs, field, None):
            raise ValueError(f'RFC Replace and Route requires {field}.')
    stream_network = configs.flowline
    stream_id_field, downstream_id_field = configs.stream_id_field, configs.downstream_id_field
    travel_time_field, travel_time_field_units = configs.travel_time_field, configs.travel_time_field_units
    # User-approved fixed settings; the travel-time field is required, so the
    # standalone celerity fallback cannot supply any duration in this workflow.
    source = 'forecast'
    max_snap_distance_m, max_forecast_age_hours, max_interpolation_gap_hours = 1000, 72, 12
    start = _rfc_forecast_start()
    end = start + pd.Timedelta(hours=120)
    step = pd.Timedelta(minutes=60)
    times = pd.date_range(start, end, freq=step)
    configs.forecastdate, configs.forecasthour = start.strftime('%Y%m%d'), start.strftime('%H')
    peak_file, gage_file = _rfc_output_paths(configs)
    # Preserve all original network connections; do not use model_StrmShp or a
    # DEM-filtered subset. The numerical processing below matches the prototype.
    network = gpd.read_file(stream_network)
    if network.empty or network.crs is None:
        raise ValueError("The network must contain reaches and have a CRS.")
    if (network.geometry.is_empty.any() or network.geometry.isna().any()
            or not network.geom_type.isin(["LineString", "MultiLineString"]).all()
            or not network.is_valid.all()):
        raise ValueError("The network must contain valid, nonempty line geometries.")
    id_field, ds_field = _network_fields(network, stream_id_field, downstream_id_field)
    ids = _integer_ids(network[id_field], id_field).to_numpy()
    downstream = _integer_ids(network[ds_field], ds_field, allow_outlet=True).to_numpy()
    _topology(ids, downstream)
    # Metric geometry is used only for validating lengths and matching gages.
    # The explicitly supplied travel-time field supplies every reach's delay.
    metric_crs = network.estimate_utm_crs()
    if metric_crs is None:
        raise ValueError("Cannot choose a metric CRS for this network.")
    metric = network.to_crs(metric_crs).reset_index(drop=True)
    lengths = metric.length.to_numpy()
    if not np.isfinite(lengths).all() or (lengths <= 0).any():
        raise ValueError("All reaches need positive finite lengths.")
    travel, travel_time_field, travel_time_field_units = _reach_travel_times(
        network, lengths, travel_time_field, travel_time_field_units, None)
    rows, series_by_reach, points = [], {}, []
    # Query the geographic envelope of the original network's boundary, then
    # check each returned point against that polygon before requesting products.
    boundary = _rfc_network_boundary(network)
    bbox = boundary.bounds
    LOG.info('Discovering RFC gages within the original network bounds (WGS84): %s.', bbox)
    params = dict(zip(("bbox.xmin", "bbox.ymin", "bbox.xmax", "bbox.ymax"), bbox))
    params["srid"] = "EPSG_4326"
    client = _RFCClient()
    try:
        listing = client.get("gauges", "/gauges", params=params)
        for gauge in listing.get("gauges", []):
            lid = str(gauge["lid"]).upper()
            lon, lat = float(gauge["longitude"]), float(gauge["latitude"])
            point = Point(lon, lat)
            points.append(point)
            row = {"lid": lid, "name": gauge.get("name", ""),
                   "rfc": (gauge.get("rfc") or {}).get("abbreviation", ""),
                   "longitude": lon, "latitude": lat, "reach_id": None,
                   "match_method": "", "snap_distance_m": None,
                   "status": "", "detail": ""}
            rows.append(row)
            # DEM extents and NoData cells do not restrict discovery. A gage
            # elsewhere on this source network can still control a mapped tile.
            if not boundary.covers(point):
                row["status"] = "outside_network_boundary"
                continue
            if not row["rfc"]:
                row["status"] = "no_rfc"
                continue
            try:
                metadata = client.get(f"{lid}_metadata", f"/gauges/{lid}")
                stageflow = client.get(f"{lid}_stageflow", f"/gauges/{lid}/stageflow")
            except (requests.RequestException, OSError, ValueError) as error:
                row["status"], row["detail"] = "download_error", str(error)
                continue
            # Match priority: spatially checked NWPS reach ID for COMID
            # networks, then nearest line. NOAA reach IDs
            # are not interpreted as GEOGLOWS IDs merely because both are
            # integers. Every selected match must satisfy the snap limit.
            metric_point = gpd.GeoSeries([point], crs=4326).to_crs(metric_crs).iloc[0]
            distances = metric.distance(metric_point).to_numpy()
            match, method = None, "nearest_line"
            if id_field.upper() == "COMID":
                try:
                    target = int(metadata.get("reachId"))
                    candidates = np.flatnonzero(ids == target)
                    if len(candidates) and distances[candidates[0]] <= max_snap_distance_m:
                        match, method = int(candidates[0]), "nwps_reach_id"
                except (TypeError, ValueError):
                    pass
            if match is None:
                match = int(np.argmin(distances))
            row.update(reach_id=int(ids[match]), match_method=method,
                       snap_distance_m=float(distances[match]), nwps_reach_id=metadata.get("reachId"))
            if distances[match] > max_snap_distance_m:
                row["status"] = "beyond_snap_distance"
                continue
            # Read only the requested product. An absent forecast is never
            # filled from the observed hydrograph or from stage values.
            product = stageflow.get(source) or {}
            series, detail = _flow_series(product)
            row.update(issued_time_utc=product.get("issuedTime"), detail=detail,
                       source_points=len(series))
            if series.empty:
                row["status"] = "no_discharge"
                continue
            if source == "forecast":
                # Accept only current issuances within the fixed age limit.
                try:
                    age = (start - _utc(product["issuedTime"])).total_seconds() / 3600
                except (KeyError, ValueError, OverflowError):
                    row["status"] = "invalid_issue_time"
                    continue
                if age > max_forecast_age_hours or age < 0:
                    row["status"] = "stale_or_future_issue"
                    continue
            row.update(first_valid_utc=series.index[0].isoformat(), last_valid_utc=series.index[-1].isoformat())
            # An older source sample can still arrive downstream during
            # this window. Keep its original timestamps for delayed routing.
            if series.index[0] > end:
                row["status"] = "outside_requested_window"
                continue
            reach = int(ids[match])
            if reach in series_by_reach:
                # There is no basis here to combine competing forecasts on
                # one reach; record the conflict and stop after diagnostics.
                row["status"] = "duplicate_gage_reach"
            else:
                row["status"] = "used"
                series_by_reach[reach] = series
    finally:
        client.close()
    counts = pd.Series([row['status'] for row in rows], dtype=str).value_counts().to_dict()
    LOG.info('RFC Replace and Route gage availability: %s', counts)
    if not series_by_reach or any(row['status'] == 'duplicate_gage_reach' for row in rows):
        raise ValueError(f'RFC Replace and Route has no usable discharge or ambiguous matches: {counts}.')
    flows, covered = route_hydrographs(
        ids, downstream, series_by_reach, travel, step.total_seconds(),
        times=times, max_source_gap_hours=max_interpolation_gap_hours)
    finite = np.isfinite(flows)
    # A reach can be influenced by an RFC gage yet have no available samples in
    # this window because the signal has not arrived or its source has ended.
    available = covered & finite.any(axis=1)
    peaks = np.full(len(ids), np.nan)
    peaks[available] = np.nanmax(flows[available], axis=1)
    if not available.any():
        raise ValueError('RFC Replace and Route has no routed samples in the current window.')
    peak_file.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({'COMID': ids[available], 'Q_cms': peaks[available]}).sort_values('COMID').to_csv(peak_file, index=False)
    # These are the only two files produced by RFC processing. No cached JSON,
    # hydrographs, timestep, report, coverage, or source-delay files are written.
    gages = gpd.GeoDataFrame(rows, geometry=points, crs=4326)
    gages.loc[gages['status'].eq('used')].to_file(gage_file, driver='GPKG', layer='gages', index=False)
    if (~available).any():
        LOG.warning('RFC Replace and Route covers %s/%s original reaches; omitted reaches have no routed flow.',
                    int(available.sum()), len(ids))
    if (available & ~finite.all(axis=1)).any():
        LOG.warning('Some RFC peaks use partial temporal coverage; forecasts are not extrapolated.')
    LOG.info('Wrote RFC peak flows to %s and used gages to %s.', peak_file, gage_file)
    return [peak_file]


def assign_user_flow_files(configs: NencartaConfig,) -> list[Path]:
    """The user flow files, as paths."""
    flow_files = []
    if configs.user_flow_files:
        for file in configs.user_flow_files:
            flow_files.append(Path(file))
    return flow_files

def remove_old_forecast_files(workspace: Workspace) -> None:
    """
    Delete this DEM's forecast flood maps, and the files named after them (such as a depth map's WGS84 copy), whose
    forecast was issued at least age_of_forecast_days ago (UTC). The forecast being mapped is kept.
    """
    configs = workspace.configs
    if not workspace.flood_folder.is_dir():
        return
    current = configs.forensic_forecast_date or configs.forecastdate
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=configs.age_of_forecast_days)
    for path in sorted(workspace.flood_folder.iterdir()):
        match = _FORECAST_IN_NAME.search(path.name)
        if match is None or match[1] == current or not path.is_file():
            continue
        try:
            issued = datetime.strptime(match[1], "%Y%m%d").date()
        except ValueError:
            continue
        if issued > cutoff:
            continue
        # Only this DEM's maps of that forecast, named as the mapper configs name them, and the files named after them
        flood_maps = flood_map_paths(workspace, forecast_postfix(configs, match[1], match[2]))
        if any(path.name.startswith(f"{flood_map.stem}{separator}") for flood_map in flood_maps.values() for separator in "._"):
            path.unlink()
            LOG.info(f"Deleted the old forecast file {path}.")

def make_return_period_flow_file(workspace: Workspace) -> list[Path]:
    """Write a flow file for each of return_periods, from the rp<N> column of the flow statistics (rp2, rp1.5). GEOGLOWS
    or CUSTOM."""
    configs = workspace.configs
    if configs.streamflow_source.is_nwm():
        LOG.error("Return period flow file generation is not currently supported for NWM streamflow source.")
        raise NotImplementedError("Return period flow file generation is not currently supported for NWM streamflow source.")
    
    if not workspace.DEM_Reanalsyis_FlowFile.exists():
        if configs.raise_errors_if_nothing_in_domain:
            raise FileNotFoundError(f"Reanalysis flow file {workspace.DEM_Reanalsyis_FlowFile} does not exist. Cannot create return period flow files.")
        else:
            return []
    
    files = []
    for rp in configs.return_periods:
        return_period_flow_file = workspace.return_period_flow_file(rp)
        files.append(return_period_flow_file)

        if return_period_flow_file.exists() and not configs.overwrite:
            LOG.info(f"{return_period_flow_file} already exists and we aren't making it again...")
            continue

        column = f"rp{rp:g}"
        LOG.info(f"Creating return period flow file for {column} at {return_period_flow_file}...")
        statistics = pd.read_csv(workspace.DEM_Reanalsyis_FlowFile)
        if column not in statistics.columns:
            raise ValueError(f"The flow statistics {workspace.DEM_Reanalsyis_FlowFile} have no {column} flows to map: "
                             f"they have {[name for name in statistics.columns if name != 'COMID']}.")
        statistics[['COMID', column]].to_csv(return_period_flow_file, index=False)

    return files
