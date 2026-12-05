"""
Reaches of real cases that relocation has to keep getting right (see fixtures/relocation_cases/snapshot_reaches.py,
which snapshots them): the DEM around them, filled and with its D8 flow directions as the whole case's DEM gives them,
and the source lines near them, with which reaches have to move onto their river and which have to stay where they
are drawn.
"""
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import shapely

from nencarta.tasks.stream_relocation import relocate_misplaced_reaches

CASES = sorted((Path(__file__).parent / "fixtures" / "relocation_cases").glob("*.npz"))


def relocated(case: Path):
    data = np.load(case, allow_pickle=False)
    dem, gt, wkt = data["dem"], tuple(data["geotransform"]), str(data["wkt"])
    lines = gpd.GeoDataFrame({"id": data["ids"], "ds": data["ds"], "area": data["area_km2"]},
                             geometry=shapely.from_wkt(data["lines"]), crs=wkt)
    filled = (dem.astype(np.float64) + data["fill_depth"]).astype(np.float32)
    out = relocate_misplaced_reaches(lines, data["flowdir"], filled, dem, gt, wkt, "id", "ds", "area",
                                     valid_mask=np.isfinite(dem))
    return data, dem, gt, lines.set_index("id").geometry, out.set_index("id").geometry


def median_height(dem, gt, line) -> float:
    """The DEM's median height under ``line``, sampled about a cell apart."""
    points = shapely.get_coordinates(shapely.segmentize(line, abs(gt[1])))
    rows, cols = ((points[:, 1] - gt[3]) / gt[5]).astype(int), ((points[:, 0] - gt[0]) / gt[1]).astype(int)
    inside = (rows >= 0) & (rows < dem.shape[0]) & (cols >= 0) & (cols < dem.shape[1])
    return float(np.nanmedian(dem[rows[inside], cols[inside]]))


@pytest.mark.parametrize("case", CASES, ids=[c.stem for c in CASES])
def test_relocation_keeps_getting_these_reaches_right(case):
    data, dem, gt, drawn, out = relocated(case)
    # Half a cell, in the DEM's units: a line kept and carried on down to the reach it flows into is redrawn through
    # points about a cell apart along it, which round its corners off by up to a quarter of a cell
    near = 0.5 * abs(gt[1])
    for reach in data["moves"].tolist():
        # Off the line it was drawn on, onto lower ground: its river
        assert not out[reach].buffer(near).covers(drawn[reach]), f"{reach} stayed where it is drawn ({data['why']})"
        assert median_height(dem, gt, out[reach]) <= median_height(dem, gt, drawn[reach]), f"{reach} moved uphill"

    for reach in data["stays"].tolist():
        # Its line kept, though maybe carried on down D8 to the reach it flows into, which may have moved
        parts = shapely.get_parts(drawn[reach])
        assert any(out[reach].buffer(near).covers(p) for p in parts), f"{reach} moved ({data['why']})"
