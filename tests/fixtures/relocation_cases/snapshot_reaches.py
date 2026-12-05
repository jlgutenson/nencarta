"""
Snapshot reaches of a real case for tests/test_relocation_cases.py: the DEM around them and the source lines near them,
with which of the reaches relocation has to move onto their river and which it has to leave where they are drawn.

    python tests/fixtures/relocation_cases/snapshot_reaches.py NAME --dem DEM.tif --streams STREAMS.parquet
        --id-field COMID --ds-field TOCOMID --area-field TotDASqKM --moves 456544 456546 --stays 441245661
        [--margin-m 500] [--why "..."]

The whole DEM is prepared as relocate_misplaced_streams prepares it -- the source lines burned through where it dams
their river, then filled, with its D8 flow directions -- and then cut to the reaches' extent and as far again around
them as relocation looks for their rivers (see RelocationSettings.search_radius_m), plus --margin-m. The DEM, how far
the fill raised it and its flow directions are kept for that window: filled on its own, a window drains differently, as
where a reservoir runs off it. Every source line that crosses the window is kept whole, with its id, downstream id and
drainage area (km2). It is written as NAME.npz beside this script.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from osgeo import gdal, osr

from nencarta.tasks.move_streams import fill_and_flow_directions
from nencarta.tasks.stream_relocation import RelocationSettings, breach_dammed_rivers

HERE = Path(__file__).resolve().parent


def _metres_per_unit(srs: osr.SpatialReference, latitude: float) -> tuple[float, float]:
    """Metres per unit of the DEM's x and y."""
    if srs.IsGeographic():
        return 111_320.0 * np.cos(np.radians(latitude)), 110_574.0
    return srs.GetLinearUnits(), srs.GetLinearUnits()


def snapshot(name: str, dem_path: str, streams_path: str, id_field: str, ds_field: str, area_field: str,
             moves: list[int], stays: list[int], why: str = "", margin_m: float = 500.0) -> Path:
    ds = gdal.Open(dem_path)
    gt, wkt = ds.GetGeoTransform(), ds.GetProjection()
    srs = osr.SpatialReference(wkt=wkt)
    band = ds.GetRasterBand(1)
    dem = band.ReadAsArray().astype(np.float32)
    valid = np.isfinite(dem)
    if band.GetNoDataValue() is not None:
        valid &= dem != band.GetNoDataValue()
    dem[~valid] = np.nan

    streams = gpd.read_parquet(streams_path) if str(streams_path).endswith(".parquet") else gpd.read_file(streams_path)
    streams = streams.to_crs(wkt)
    ids = streams[id_field].astype(np.int64).to_numpy()
    targets = streams[np.isin(ids, list(moves) + list(stays))]
    missing = (set(moves) | set(stays)) - set(targets[id_field].astype(np.int64))
    if missing:
        raise ValueError(f"not in {streams_path}: {sorted(missing)}")

    breached, _ = breach_dammed_rivers(streams, dem, gt, wkt, id_field, ds_field, valid_mask=valid)
    ground = dem if breached is None else breached
    filled, flowdir = fill_and_flow_directions(ground, valid, gt, wkt)

    s = RelocationSettings()
    area = targets[area_field].astype(float).clip(lower=0).to_numpy()
    pad_m = float(np.minimum(s.search_radius_m + s.search_radius_per_sqrt_km2 * np.sqrt(area),
                             s.max_search_radius_m).max()) + margin_m
    x0, y0, x1, y1 = targets.total_bounds
    mx, my = _metres_per_unit(srs, (y0 + y1) / 2)
    x0, x1, y0, y1 = x0 - pad_m / mx, x1 + pad_m / mx, y0 - pad_m / my, y1 + pad_m / my
    c0, c1 = max(int(np.floor((x0 - gt[0]) / gt[1])), 0), min(int(np.ceil((x1 - gt[0]) / gt[1])), ds.RasterXSize)
    r0, r1 = max(int(np.floor((y1 - gt[3]) / gt[5])), 0), min(int(np.ceil((y0 - gt[3]) / gt[5])), ds.RasterYSize)
    window = (slice(r0, r1), slice(c0, c1))
    window_gt = (gt[0] + c0 * gt[1], gt[1], 0.0, gt[3] + r0 * gt[5], 0.0, gt[5])
    box = shapely.box(window_gt[0], window_gt[3] + (r1 - r0) * gt[5], window_gt[0] + (c1 - c0) * gt[1], window_gt[3])
    near = streams[streams.intersects(box)]
    out = HERE / f"{name}.npz"
    np.savez_compressed(
        # The filled heights as how far the fill raised each cell: nothing but in the pits, so little to store
        out, dem=np.asarray(ground[window], np.float32),
        fill_depth=np.asarray(filled[window], np.float32).astype(np.float64) - np.asarray(ground[window], np.float32),
        flowdir=np.asarray(flowdir[window]), geotransform=np.asarray(window_gt), wkt=np.asarray(wkt),
        ids=near[id_field].astype(np.int64).to_numpy(), ds=near[ds_field].fillna(-1).astype(np.int64).to_numpy(),
        area_km2=near[area_field].astype(np.float64).to_numpy(),
        lines=np.array(shapely.to_wkt(shapely.force_2d(near.geometry.to_numpy()), rounding_precision=-1).tolist(), str),
        moves=np.asarray(moves, np.int64), stays=np.asarray(stays, np.int64), why=np.asarray(why),
        source=np.asarray(f"{Path(dem_path).name}; {Path(streams_path).name}"),
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    parser.add_argument("--dem", required=True)
    parser.add_argument("--streams", required=True)
    parser.add_argument("--id-field", required=True)
    parser.add_argument("--ds-field", required=True)
    parser.add_argument("--area-field", required=True, help="drainage area in km2")
    parser.add_argument("--moves", type=int, nargs="*", default=[])
    parser.add_argument("--stays", type=int, nargs="*", default=[])
    parser.add_argument("--margin-m", type=float, default=500.0)
    parser.add_argument("--why", default="")
    args = parser.parse_args()
    out = snapshot(args.name, args.dem, args.streams, args.id_field, args.ds_field, args.area_field, args.moves,
                   args.stays, args.why, args.margin_m)
    print(f"{out} ({out.stat().st_size / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
