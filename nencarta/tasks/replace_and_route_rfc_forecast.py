"""RFC forecast routing primitives, preserving the standalone formulation.

These helpers accept their inputs explicitly. Configuration selection and the
peak/gage output writer belong in tasks.flow_files. The routing uses original
published gage values, cumulative reach delays, confluence sums, and downstream
gage replacement. It performs no interpolation and writes no output files.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager

import numpy as np
import pandas as pd
from pyproj import network as proj_network

API = "https://api.water.noaa.gov/nwps/v1"


FIELD_PAIRS = (("COMID", "TOCOMID"), ("LINKNO", "DSLINKNO"),
               ("riverId", "nextRiverId"), ("ID", "toID"))


TIME_UNIT_SECONDS = {"seconds": 1.0, "minutes": 60.0, "hours": 3600.0, "days": 86400.0}


TIME_UNIT_ALIASES = {"s": "seconds", "sec": "seconds", "secs": "seconds", "second": "seconds",
                     "min": "minutes", "mins": "minutes", "minute": "minutes",
                     "h": "hours", "hr": "hours", "hrs": "hours", "hour": "hours",
                     "d": "days", "day": "days"}


FLOW_UNITS = {"cfs": 0.028316846592, "kcfs": 28.316846592,
              "ft3/s": 0.028316846592, "ft^3/s": 0.028316846592,
              "cms": 1.0, "m3/s": 1.0, "m^3/s": 1.0,
              "m\u00b3/s": 1.0, "cumecs": 1.0}


@contextmanager
def _local_projections():
    # Conda activation can enable PROJ's automatic grid downloads. Use the best
    # transformations supported by installed data so even offline forecast
    # replay works without fetching optional datum-shift grids. Restore the
    # caller's setting when processing finishes or raises an exception.
    was_enabled = proj_network.is_network_enabled()
    proj_network.set_network_enabled(False)
    try:
        yield
    finally:
        proj_network.set_network_enabled(was_enabled)


def _utc(value):
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp):
        raise ValueError("A valid UTC time is required.")
    return timestamp.tz_localize("UTC") if timestamp.tzinfo is None else timestamp.tz_convert("UTC")


def _integer_ids(values, label, allow_outlet=False):
    numeric = pd.to_numeric(values, errors="raise")
    if allow_outlet:
        # A missing downstream ID becomes an outlet sentinel. Missing reach IDs
        # remain invalid because they cannot identify a node in the graph.
        numeric = numeric.fillna(0)
    array = numeric.to_numpy()
    if not np.isfinite(array).all() or (array != np.floor(array)).any():
        raise ValueError(f"{label} must contain finite integer IDs.")
    if not allow_outlet and (array <= 0).any():
        raise ValueError(f"{label} must contain positive IDs.")
    return numeric.astype("int64")


def _network_fields(network, stream_id_field, downstream_id_field):
    lookup = {name.lower(): name for name in network.columns}
    if stream_id_field or downstream_id_field:
        if not stream_id_field or not downstream_id_field:
            raise ValueError("Supply both stream_id_field and downstream_id_field.")
        return lookup[stream_id_field.lower()], lookup[downstream_id_field.lower()]
    for stream, downstream in FIELD_PAIRS:
        if stream.lower() in lookup and downstream.lower() in lookup:
            return lookup[stream.lower()], lookup[downstream.lower()]
    raise ValueError("Cannot infer stream/downstream IDs; supply both field names.")


def _reach_travel_times(network, lengths, travel_time_field, travel_time_field_units, celerity_m_s):
    """Choose one travel-time source for all reaches and return seconds in row order."""
    if travel_time_field is None:
        if travel_time_field_units is not None:
            raise ValueError("travel_time_field_units requires travel_time_field.")
        if celerity_m_s is None or not np.isfinite(celerity_m_s) or celerity_m_s <= 0:
            raise ValueError("celerity_m_s must be positive when no travel_time_field is supplied.")
        return np.asarray(lengths, dtype=float) / celerity_m_s, None, None

    if not isinstance(travel_time_field, str) or not travel_time_field.strip():
        raise ValueError("travel_time_field must name a numeric network field.")
    lookup = {name.lower(): name for name in network.columns}
    field = lookup.get(travel_time_field.strip().lower())
    if field is None:
        raise ValueError(f"Travel-time field {travel_time_field!r} is absent from stream_network.")
    unit = str(travel_time_field_units).strip().lower()
    unit = TIME_UNIT_ALIASES.get(unit, unit)
    if unit not in TIME_UNIT_SECONDS:
        raise ValueError("travel_time_field_units must be seconds, minutes, hours, or days "
                         "when travel_time_field is supplied.")
    column = network[field]
    if (not pd.api.types.is_numeric_dtype(column.dtype)
            or pd.api.types.is_bool_dtype(column.dtype)
            or pd.api.types.is_complex_dtype(column.dtype)):
        raise ValueError(f"Travel-time field {field!r} must be numeric.")
    # A selected field supplies EVERY reach's delay. Reject missing/NoData
    # sentinels rather than silently mixing field values with celerity estimates.
    # Zero is allowed and represents instantaneous travel through that reach.
    values = column.to_numpy(dtype=float, na_value=np.nan)
    with np.errstate(over="ignore", invalid="ignore"):
        seconds = values * TIME_UNIT_SECONDS[unit]
    if not np.isfinite(seconds).all() or (seconds < 0).any():
        raise ValueError(f"Travel-time field {field!r} must contain finite, nonnegative values "
                         "for every reach, convertible to seconds.")
    return seconds, field, unit


def _topology(ids, downstream):
    """Single downstream link per reach; reject cycles rather than dropping them."""
    position = {int(reach): i for i, reach in enumerate(ids)}
    if len(position) != len(ids):
        raise ValueError("Duplicate stream IDs; dissolve/repair the network first.")
    # Reverse the downstream links into immediate-upstream lists. Links to IDs
    # outside this supplied network terminate routing at the local boundary.
    parents = [[] for _ in ids]
    for i, target in enumerate(downstream):
        if int(target) in position:
            parents[position[int(target)]].append(i)
    # Kahn's topological sort starts at headwaters. A reach becomes eligible
    # only after every upstream parent has been processed, allowing confluence
    # sums to use completed hydrographs rather than depend on file row order.
    remaining = np.array([len(upstream) for upstream in parents])
    queue = deque(np.flatnonzero(remaining == 0).tolist())
    order = []
    while queue:
        i = queue.popleft()
        order.append(i)
        target = position.get(int(downstream[i]))
        if target is not None:
            remaining[target] -= 1
            if remaining[target] == 0:
                queue.append(target)
    if len(order) != len(ids):
        # Unprocessed nodes indicate a cycle or nodes downstream of a cycle;
        # proceeding would leave some inflows undefined.
        bad = np.asarray(ids)[remaining > 0][:10].tolist()
        raise ValueError(f"Network contains a cycle (including affected reaches): {bad}")
    return parents, order


def _flow_series(product):
    """Read primary or secondary discharge, explicitly honoring the API units."""
    if not product.get("data"):
        return pd.Series(dtype=float), "no hydrograph points"
    # Stage is often primary and discharge secondary. Select by recognized flow
    # units, never by assuming that the primary numeric value is discharge.
    for field in ("primary", "secondary"):
        unit = str(product.get(f"{field}Units", "")).lower().replace(" ", "")
        factor = FLOW_UNITS.get(unit)
        if factor is None:
            continue
        rows = []
        for datum in product.get("data", []):
            try:
                value = float(datum[field])
                timestamp = _utc(datum["validTime"])
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            # NOAA uses negative sentinel values; zero is a valid discharge.
            if np.isfinite(value) and value >= 0:
                rows.append((timestamp, value * factor))
        if rows:
            table = pd.DataFrame(rows, columns=["time", "flow"])
            # Keep the last supplied value at a repeated valid time, then sort
            # chronologically for selecting the latest arrived published value.
            series = table.drop_duplicates("time", keep="last").set_index("time")["flow"].sort_index()
            return series, f"{field} discharge ({unit}) converted to m3/s"
    return pd.Series(dtype=float), "no valid discharge; stage/pool values cannot be routed"


def _sample_gage_values(series, times, max_gap_hours):
    """Select the previous published value, without blending or extrapolating."""
    if series.empty:
        return np.full(len(times), np.nan)
    # pandas 3 can use microseconds for one index and nanoseconds for another.
    # Integer nanoseconds give consistent, exact timestamp comparisons.
    x = series.index.as_unit("ns").asi8
    t = times.as_unit("ns").asi8
    previous = np.searchsorted(x, t, side="right") - 1
    values = np.full(len(times), np.nan)
    valid = (previous >= 0) & (t <= x[-1])
    at = np.flatnonzero(valid)
    values[at] = series.to_numpy(float)[previous[at]]
    # Hold only within the published support and acceptable source gaps. Exact
    # source points remain valid even when neighboring points are far apart.
    between = at[previous[at] < len(x) - 1]
    source = previous[between]
    gaps = x[source + 1] - x[source]
    missing = (gaps > max_gap_hours * 3600 * 1e9) & (t[between] != x[source])
    values[between[missing]] = np.nan
    return values


def _lag(values, delay_seconds, step_seconds):
    """Select unchanged source-array values at one cumulative delay."""
    if delay_seconds == 0:
        return values.copy()
    delay_steps = delay_seconds / step_seconds
    # Avoid moving an exact whole-step arrival because floating-point addition
    # produced a cumulative delay a few machine digits above that step.
    nearest = round(delay_steps)
    if abs(delay_steps - nearest) <= 1e-10:
        delay_steps = float(nearest)
    source = np.arange(len(values), dtype=float) - delay_steps
    valid = (source >= 0) & (source <= len(values) - 1)
    routed = np.full(len(values), np.nan)
    routed[valid] = np.asarray(values)[np.floor(source[valid]).astype(int)]
    return routed


def route_hydrographs(ids, downstream, gauge_flows, travel_seconds, step_seconds,
                      *, times=None, max_source_gap_hours=12,
                      return_source_delays=False):
    """Route published gage values with cumulative source-to-reach delays.

    With ``times`` supplied, ``gauge_flows`` maps integer reach IDs to pandas
    Series at their original published UTC timestamps. ``times`` is the output
    grid. Each output selects the latest published value at t minus cumulative
    travel time, holding it until the next arrival without interpolation.
    The final source value is not extended beyond the published support.

    Without ``times``, equal-length arrays on a regular ``step_seconds`` grid
    are also accepted. They use the same previous-value selection rule.
    A gage resets its controlling-source map to itself with zero delay. Other
    reaches inherit each parent's gages and add their own ``travel_seconds``.
    Gage contributions are sampled independently from the original sources
    and then summed; routed output arrays are never shifted again downstream.

    Output values are unchanged gage values or sums of those values, and
    unforced reaches remain uncovered. Missing active contributions stay NaN.
    Returns (flow_matrix, covered_reaches). With return_source_delays=True,
    also returns one {gage_reach_id: cumulative_seconds} mapping per reach.
    """
    ids = np.asarray(ids, dtype=np.int64)
    downstream = np.asarray(downstream, dtype=np.int64)
    if len(ids) != len(downstream) or not len(ids):
        raise ValueError("Stream IDs and downstream IDs must have equal nonzero lengths.")
    parents, order = _topology(ids, downstream)
    if not gauge_flows or set(gauge_flows) - set(ids.tolist()):
        raise ValueError("At least one gage is required, and all gage reach IDs must exist.")
    if times is not None:
        times = pd.DatetimeIndex(times)
        if times.tz is None:
            times = times.tz_localize("UTC")
        else:
            times = times.tz_convert("UTC")
        if times.hasnans or not times.is_monotonic_increasing or times.has_duplicates:
            raise ValueError("Output times must be valid, unique and increasing.")
    ntime = len(times) if times is not None else len(next(iter(gauge_flows.values())))
    if ntime == 0:
        raise ValueError("Hydrographs must not be empty.")
    for values in gauge_flows.values():
        array = np.asarray(values, dtype=float)
        if (array.ndim != 1 or not len(array) or np.isinf(array).any() or (array < 0).any()
                or (times is None and len(array) != ntime)):
            raise ValueError("Gage flows must be nonempty and nonnegative (NaN is allowed); "
                             "array mode requires equal lengths.")
        if times is not None:
            if not isinstance(values, pd.Series) or not isinstance(values.index, pd.DatetimeIndex):
                raise ValueError("With times supplied, gage flows must be timestamped pandas Series.")
            if (values.index.tz is None or values.index.hasnans
                    or not values.index.is_monotonic_increasing or values.index.has_duplicates):
                raise ValueError("Source timestamps must be timezone-aware, unique and increasing.")
    if not np.isfinite(max_source_gap_hours) or max_source_gap_hours <= 0:
        raise ValueError("max_source_gap_hours must be positive.")
    travel_seconds = np.asarray(travel_seconds, dtype=float)
    if (travel_seconds.shape != ids.shape or not np.isfinite(travel_seconds).all()
            or (travel_seconds < 0).any() or not np.isfinite(step_seconds) or step_seconds <= 0):
        raise ValueError("Travel times must be finite and nonnegative; timestep must be positive.")
    sources = {reach: values if isinstance(values, pd.Series)
               else np.asarray(values, dtype=float)
               for reach, values in gauge_flows.items()}
    source_delays = [{} for _ in ids]
    flows = np.zeros((len(ids), ntime), dtype=float)
    influenced = np.zeros(len(ids), dtype=bool)
    for i in order:
        if int(ids[i]) in gauge_flows:
            # REPLACE: a gage is represented at its reach outlet. Remove all
            # upstream controls and start this source's cumulative clock at zero.
            source_delays[i] = {int(ids[i]): 0.0}
        else:
            # ROUTE: inherit controlling gages, carrying exact cumulative travel
            # times through each reach. No hydrograph is resampled at this step.
            for parent in parents[i]:
                for gage, delay in source_delays[parent].items():
                    source_delays[i][gage] = delay + float(travel_seconds[i])
        influenced[i] = bool(source_delays[i])
        for gage, delay in source_delays[i].items():
            # Select each gage's original value exactly once at this receiving
            # reach. At confluences each gage keeps its own cumulative delay.
            if times is None:
                contribution = _lag(np.asarray(sources[gage]), delay, step_seconds)
            else:
                query_times = times - pd.Timedelta(seconds=delay)
                contribution = _sample_gage_values(sources[gage], query_times, max_source_gap_hours)
            flows[i] += contribution
    # Only controlling-gage values contribute discharge. Reaches without a
    # controlling gage remain unknown; no extra flow is assigned to them.
    covered = influenced
    flows[~covered] = np.nan
    if return_source_delays:
        return flows, covered, source_delays
    return flows, covered
