"""
Reaches of real cases that conflation has to keep putting where they make sense in the network (see
fixtures/conflation_cases/snapshot_conflation.py, which snapshots them): the flow directions and filled DEM around
them, as nencarta derived them for the whole case, and the source lines near them, with what has to hold of which
reaches once they are matched onto the D8 network:

- ``joins``: the reach drains into the first cell of the reach it drains into -- they meet at a junction, not partway
  down the one below;
- ``drains_as_source``: the reach drains into the reach the source network sends it into;
- ``fed``: some reach drains into it -- a river the source network has reaches above isn't left a headwater;
- ``keeps``: its line is at least half as long as the source network's -- its river isn't handed to another reach.
"""
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import shapely

from nencarta.tasks.stream_conflation import ConflationSettings, FlowNetwork, conflate_to_flow_directions

CASES = sorted((Path(__file__).parent / "fixtures" / "conflation_cases").glob("*.npz"))


def conflate_case(data) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, FlowNetwork]:
    """The case's source reaches, the reaches conflation makes of them, and the D8 network they are on."""
    gt, wkt, valid = tuple(data["geotransform"]), str(data["wkt"]), data["valid"]
    columns = {"id": data["ids"], "ds": data["ds"], "area": data["area_km2"]}
    if data["order"].size:
        columns["order"] = data["order"]
    source = gpd.GeoDataFrame(columns, geometry=shapely.from_wkt(data["lines"]), crs=wkt)
    lake = data["lake_mask"] if data["lake_mask"].size else None
    result = conflate_to_flow_directions(
        source, data["flowdir"], gt, wkt, "id", "ds", order_col="order" if "order" in columns else None,
        area_col="area", lake_mask=lake, valid_mask=valid,
        settings=ConflationSettings(min_channel_area_km2=float(data["min_channel_area_km2"])), dem=data["dem"],
    )
    return source, result.streams, FlowNetwork(data["flowdir"], gt, wkt, valid)


def reach_topology(source: gpd.GeoDataFrame, streams: gpd.GeoDataFrame, flow: FlowNetwork,
                   id_col: str = "id", ds_col: str = "ds") -> dict:
    """
    For each conflated reach: the reach it drains into, as the source network has it and as conflation made it; the
    reaches conflation drains into it; and whether it drains into the first cell of the reach it drains into.
    """
    gt = flow.geotransform

    def cell(xy) -> int:
        return int(np.floor((xy[1] - gt[3]) / gt[5])) * flow.ncols + int(np.floor((xy[0] - gt[0]) / gt[1]))

    ids = streams[id_col].astype(np.int64).tolist()
    ends = {r: (cell(xy[0]), cell(xy[-1])) for r, xy in zip(ids, map(shapely.get_coordinates, streams.geometry))}
    ds_new = dict(zip(ids, streams[ds_col].fillna(-1).astype(np.int64).tolist()))
    ds_source = dict(zip(source[id_col].astype(np.int64).tolist(), source[ds_col].fillna(-1).astype(np.int64).tolist()))
    fed_by = {}
    for r, d in ds_new.items():
        fed_by.setdefault(d, []).append(r)

    length = dict(zip(ids, shapely.length(streams.geometry.to_numpy())))  # in the CRS's units: only compared
    source_length = dict(zip(source[id_col].astype(np.int64).tolist(), shapely.length(source.geometry.to_numpy())))
    return {r: {"ds_source": ds_source.get(r, -1), "ds": d, "fed_by": sorted(fed_by.get(r, [])),
                "joins": d in ends and int(flow.down[ends[r][1]]) == ends[d][0],
                "length_share": round(float(length[r] / source_length[r]), 2) if source_length.get(r) else 1.0}
            for r, d in ds_new.items()}


def broken(data, topology: dict) -> list[str]:
    """What doesn't hold of the case's reaches."""
    why = []
    for r in data["joins"].tolist():
        if r not in topology or not topology[r]["joins"]:
            why.append(f"{r} doesn't drain into the first cell of the reach below it ({topology.get(r)})")
    for r in data["drains_as_source"].tolist():
        if r not in topology or topology[r]["ds"] != topology[r]["ds_source"]:
            why.append(f"{r} doesn't drain where the source network sends it ({topology.get(r)})")
    for r in data["fed"].tolist():
        if r not in topology or not topology[r]["fed_by"]:
            why.append(f"{r} is left a headwater ({topology.get(r)})")
    for r in (data["keeps"].tolist() if "keeps" in data else []):
        if r not in topology or topology[r]["length_share"] < 0.5:
            why.append(f"{r} lost most of its river ({topology.get(r)})")
    return why


@pytest.mark.parametrize("case", CASES, ids=[c.stem for c in CASES])
def test_conflation_keeps_putting_these_reaches_where_they_make_sense_in_the_network(case):
    data = np.load(case, allow_pickle=False)
    source, streams, flow = conflate_case(data)
    assert not broken(data, reach_topology(source, streams, flow)), str(data["why"])
