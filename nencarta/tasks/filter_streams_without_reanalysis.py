from pathlib import Path

import numpy as np
import pandas as pd

from nencarta.core.vector import Vector
from nencarta.exceptions import NoStreamsFoundException
from nencarta.logger import LOG
from nencarta.workspace import Workspace


def filter_streams_without_reanalysis(workspace: Workspace) -> Path | None:
    """Keep domain streams with usable flow statistics before rasterizing, burning or moving them.

    Match the network's configured reach ID to COMID in the flow statistics. Rating curves need a finite,
    positive maximum flow; bathymetry also needs a finite, nonnegative baseflow. Representative-only runs
    using baseflow bathymetry need only that baseflow. Neither original input file is changed.
    """
    configs = workspace.configs
    network_path = workspace.DEM_StrmShp
    if not network_path.exists():
        if configs.raise_errors_if_nothing_in_domain:
            raise NoStreamsFoundException("No domain stream geometry is available to check against flow statistics.")
        return None

    streams = Vector(network_path, not configs.parallel).to_geopandas()
    fields = []
    if not configs.disable_bathymetry:
        fields.append(configs.specified_bathyflow_field)
    if not configs.representative_cross_section_creation:
        fields.append(configs.specified_highflow_field)
    fields = list(dict.fromkeys(fields))
    columns = ["COMID", *fields]
    flow_path = workspace.DEM_Reanalsyis_FlowFile
    if flow_path.suffix.lower() in (".parquet", ".geoparquet"):
        flows = pd.read_parquet(flow_path, columns=columns)
    else:
        # National statistics can contain millions of rows; read only the columns needed here.
        flows = pd.read_csv(flow_path, usecols=columns)

    reach_ids = pd.to_numeric(streams[configs.stream_id_field], errors="coerce")
    flows["COMID"] = pd.to_numeric(flows["COMID"], errors="coerce")
    flows = flows.loc[flows["COMID"].isin(reach_ids)].copy()
    if flows["COMID"].duplicated().any():
        repeated = flows.loc[flows["COMID"].duplicated(), "COMID"].tolist()
        raise ValueError(f"Flow statistics {flow_path} repeat domain COMIDs: {repeated[:10]}.")

    valid = pd.Series(True, index=flows.index)
    for field in fields:
        values = pd.to_numeric(flows[field], errors="coerce")
        valid &= np.isfinite(values)
        if not configs.disable_bathymetry and field == configs.specified_bathyflow_field:
            valid &= values >= 0
        if not configs.representative_cross_section_creation and field == configs.specified_highflow_field:
            valid &= values > 0
    keep = reach_ids.isin(flows.loc[valid, "COMID"])
    removed = streams.loc[~keep, configs.stream_id_field].drop_duplicates().tolist()
    if not removed:
        if streams.empty:
            if configs.raise_errors_if_nothing_in_domain:
                raise NoStreamsFoundException("No streams remain in the domain to check against flow statistics.")
            return None
        return network_path

    missing = int((~reach_ids.isin(flows["COMID"])).sum())
    LOG.warning("Removing %d domain stream geometries without usable flow statistics (%d absent IDs, %d invalid "
                "flow records). Reach IDs: %s%s", int((~keep).sum()), missing, int((~keep).sum()) - missing,
                removed[:20], " ..." if len(removed) > 20 else "")
    filtered = streams.loc[keep].copy()
    if filtered.empty:
        if configs.raise_errors_if_nothing_in_domain:
            raise NoStreamsFoundException(f"No streams remain after checking flow statistics in {flow_path}.")
        # Use the existing absent-domain convention; empty GeoArrow networks cannot be written or rasterized.
        Vector.delete_any_geom(network_path)
        return None

    # Cached rasters and moved streams can still contain dropped IDs. Stop before changing the network if those
    # products would be reused; overwrite rebuilds them through the normal preparation steps.
    cached = (workspace.STRM_File_Clean, workspace.new_stream_raster, workspace.new_StrmShp_matched,
              workspace.fixed_dem, workspace.VDT_File_Bathy, workspace.Curve_File_Bathy)
    if not configs.overwrite and any(path.exists() for path in cached):
        raise ValueError("Removing streams without flow statistics requires rebuilding cached stream/model inputs. "
                         "Set overwrite=true or use a new output directory.")

    retained_ids = set(pd.to_numeric(filtered[configs.stream_id_field], errors="coerce"))
    downstream = pd.to_numeric(filtered[configs.downstream_id_field], errors="coerce")
    filtered.loc[~downstream.isin(retained_ids), configs.downstream_id_field] = -1
    kwargs = {"index": False}
    if network_path.suffix.lower() in (".parquet", ".geoparquet"):
        kwargs.update(compression="brotli", write_covering_bbox=True, geometry_encoding="geoarrow")
    Vector.save_any_geom(filtered, network_path, **kwargs)
    return network_path
