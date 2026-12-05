"""
Snapshot reaches of a real case for tests/test_conflation_cases.py: the flow directions and filled DEM around them, and
the source lines near them, with what has to hold of them once conflation has matched them onto the D8 network.

    python tests/fixtures/conflation_cases/snapshot_conflation.py NAME --config WATERSHEDS.json --work-dir DIR
        [--watershed 0] --joins 710974401 --drains-as-source 710950598 --fed 710902981 --keeps 780061727
        [--margin-m 3000] [--why "..."]

The watershed (the --watershed'th of the JSON's "watersheds") is run through nencarta in --work-dir, which a run of
the same watershed can share, up to where its streams are matched onto its flow directions; what that is given -- the
source reaches, the flow directions and the filled DEM they run down, the lakes -- is cut to the reaches named, the
reaches the source network has them between, and --margin-m around them. A river flowing into the window across its
edge comes in there, as at the edge of a tile. Every source line that crosses the window is kept whole.

Each of --joins has to drain into the first cell of the reach below it, each of --drains-as-source into the reach the
source network sends it into, each of --fed must have a reach draining into it, and each of --keeps a line at least half
as long as the source network's (see test_conflation_cases). They are checked both on the whole watershed and in the
window, and nothing is written unless they hold in both. It is written as NAME.npz beside this script.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from osgeo import osr

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # tests/, for test_conflation_cases

from test_conflation_cases import broken, conflate_case, reach_topology  # noqa: E402

from nencarta.tasks.stream_conflation import conflate_to_flow_directions  # noqa: E402


class _Captured(Exception):
    pass


def capture(config: str, watershed: int, work_dir: str) -> tuple[tuple, dict]:
    """The arguments nencarta gives conflate_to_flow_directions for the watershed, run in ``work_dir``."""
    import nencarta.tasks.move_streams as move_streams
    from nencarta import NencartaConfig, Workspace, run_pipeline

    item = dict(json.loads(Path(config).read_text())["watersheds"][watershed])
    item.update(output_dir=str(work_dir), parallel=False, overwrite=True)
    given = {}

    def stop(*args, **kwargs):
        given["args"] = (args, kwargs)
        raise _Captured()

    move_streams.conflate_to_flow_directions = stop
    try:
        run_pipeline([Workspace(NencartaConfig(item), Path(item["dem"]))])
    finally:
        move_streams.conflate_to_flow_directions = conflate_to_flow_directions
    if "args" not in given:
        raise RuntimeError(f"nencarta never got as far as matching the streams of {config}'s watershed {watershed}")
    return given["args"]


def _metres_per_unit(wkt: str, latitude: float) -> tuple[float, float]:
    srs = osr.SpatialReference(wkt=wkt)
    if srs.IsGeographic():
        return 111_320.0 * np.cos(np.radians(latitude)), 110_574.0
    return srs.GetLinearUnits(), srs.GetLinearUnits()


def snapshot(name: str, args: tuple, kwargs: dict, joins: list[int] = (), drains_as_source: list[int] = (),
             fed: list[int] = (), why: str = "", margin_m: float = 3000.0, source: str = "",
             keeps: list[int] = ()) -> Path:
    named = dict(zip(["source_gdf", "flowdir", "geotransform", "projection", "id_col", "ds_col"], args), **kwargs)
    gdf, flowdir, gt, wkt = named["source_gdf"], named["flowdir"], tuple(named["geotransform"]), named["projection"]
    id_col, ds_col = named["id_col"], named["ds_col"]
    area_col, order_col = named.get("area_col"), named.get("order_col")
    if area_col is None:
        raise ValueError("the case has no drainage areas: conflation's topology repairs need them")
    settings = named.get("settings")
    min_channel_area_km2 = settings.min_channel_area_km2 if settings is not None else 0.25
    dem, lake, valid = named.get("dem"), named.get("lake_mask"), named.get("valid_mask")
    if dem is None:
        raise ValueError("the case has no filled DEM")
    if valid is None:
        valid = np.isfinite(dem)

    ids = gdf[id_col].astype(np.int64).to_numpy()
    ds = gdf[ds_col].fillna(-1).astype(np.int64).to_numpy()
    named_reaches = set(joins) | set(drains_as_source) | set(fed) | set(keeps)
    missing = named_reaches - set(ids.tolist())
    if missing:
        raise ValueError(f"not among the case's source reaches: {sorted(missing)}")

    def arrays(rows: np.ndarray, window: tuple | None, window_gt: tuple) -> dict:
        part = gdf[rows]
        cut = (lambda a: np.asarray(a)) if window is None else (lambda a: np.asarray(a)[window])
        return dict(
            dem=cut(dem).astype(np.float32), flowdir=cut(flowdir), valid=cut(valid).astype(bool),
            lake_mask=np.zeros(0, bool) if lake is None else cut(lake).astype(bool),
            geotransform=np.asarray(window_gt), wkt=np.asarray(wkt),
            ids=part[id_col].astype(np.int64).to_numpy(), ds=part[ds_col].fillna(-1).astype(np.int64).to_numpy(),
            area_km2=part[area_col].astype(np.float64).to_numpy(),
            order=np.zeros(0, np.int64) if order_col is None else part[order_col].fillna(0).astype(np.int64).to_numpy(),
            lines=np.array(shapely.to_wkt(shapely.force_2d(part.geometry.to_numpy()), rounding_precision=-1).tolist(),
                           str),
            min_channel_area_km2=np.asarray(min_channel_area_km2),
            joins=np.asarray(joins, np.int64), drains_as_source=np.asarray(drains_as_source, np.int64),
            fed=np.asarray(fed, np.int64), keeps=np.asarray(keeps, np.int64), why=np.asarray(why),
            source=np.asarray(source),
        )

    # The whole case, as nencarta matched it
    whole = arrays(np.ones(len(gdf), bool), None, gt)
    src, streams, flow = conflate_case(whole)
    problems = broken(whole, reach_topology(src, streams, flow))
    if problems:
        raise ValueError("doesn't hold on the whole case, so there's nothing to snapshot:\n" + "\n".join(problems))

    # The window: the named reaches and the reaches the source network has them between, as drawn and as matched
    framing = set(named_reaches) | set(ds[np.isin(ids, list(named_reaches))].tolist())
    framing |= set(ids[np.isin(ds, list(named_reaches))].tolist())
    matched = streams[streams["id"].astype(np.int64).isin(framing)].geometry.to_numpy()
    drawn = gdf[np.isin(ids, list(framing))].geometry.to_numpy()
    x0, y0, x1, y1 = shapely.total_bounds(np.concatenate([matched, drawn]))
    mx, my = _metres_per_unit(wkt, (y0 + y1) / 2)
    x0, x1, y0, y1 = x0 - margin_m / mx, x1 + margin_m / mx, y0 - margin_m / my, y1 + margin_m / my
    nrows, ncols = flowdir.shape
    c0, c1 = max(int(np.floor((x0 - gt[0]) / gt[1])), 0), min(int(np.ceil((x1 - gt[0]) / gt[1])), ncols)
    r0, r1 = max(int(np.floor((y1 - gt[3]) / gt[5])), 0), min(int(np.ceil((y0 - gt[3]) / gt[5])), nrows)
    window = (slice(r0, r1), slice(c0, c1))
    window_gt = (gt[0] + c0 * gt[1], gt[1], 0.0, gt[3] + r0 * gt[5], 0.0, gt[5])
    box = shapely.box(window_gt[0], window_gt[3] + (r1 - r0) * gt[5], window_gt[0] + (c1 - c0) * gt[1], window_gt[3])
    near = gdf.intersects(box).to_numpy()

    cut = arrays(near, window, window_gt)
    src, cut_streams, cut_flow = conflate_case(cut)
    problems = broken(cut, reach_topology(src, cut_streams, cut_flow))
    if problems:
        raise ValueError(f"holds on the whole case but not in a window {margin_m:g} m around the reaches; try a larger "
                         f"--margin-m:\n" + "\n".join(problems))

    def cells(lines: gpd.GeoDataFrame, r: int) -> list[tuple[int, int]]:
        # the whole case's rows and columns of the reach's cells
        xy = shapely.get_coordinates(lines.geometry[lines["id"].astype(np.int64) == r].iloc[0])
        return list(zip(np.floor((xy[:, 1] - gt[3]) / gt[5]).astype(int).tolist(),
                        np.floor((xy[:, 0] - gt[0]) / gt[1]).astype(int).tolist()))

    print("; ".join(f"{r} {'on the same cells as' if cells(streams, r) == cells(cut_streams, r) else 'moved from'} "
                    f"the whole case's" for r in sorted(named_reaches)))

    out = HERE / f"{name}.npz"
    np.savez_compressed(out, **cut)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    parser.add_argument("--config", required=True, help='a nencarta JSON with a "watersheds" list')
    parser.add_argument("--watershed", type=int, default=0)
    parser.add_argument("--work-dir", required=True, help="where nencarta runs the watershed (its output_dir)")
    parser.add_argument("--joins", type=int, nargs="*", default=[])
    parser.add_argument("--drains-as-source", type=int, nargs="*", default=[])
    parser.add_argument("--fed", type=int, nargs="*", default=[])
    parser.add_argument("--keeps", type=int, nargs="*", default=[])
    parser.add_argument("--margin-m", type=float, default=3000.0)
    parser.add_argument("--why", default="")
    a = parser.parse_args()
    args, kwargs = capture(a.config, a.watershed, a.work_dir)
    item = json.loads(Path(a.config).read_text())["watersheds"][a.watershed]
    out = snapshot(a.name, args, kwargs, a.joins, a.drains_as_source, a.fed, a.why, a.margin_m,
                   f"{Path(item['dem']).name}; {Path(str(item.get('flowline', ''))).name}", a.keeps)
    print(f"{out} ({out.stat().st_size / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
