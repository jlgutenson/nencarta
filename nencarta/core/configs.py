import os
from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime

from nencarta.core.defaults import (
    CONFIG_OPTIONS,
    DEFAULT_ARC_ARGS,
    DEFAULT_CONFIG,
    DEFAULT_CURVE2FLOOD_ARGS,
    DEFAULT_FLDPLN_LIBRARY_ARGS,
    GEOGLOWS_V3_RETURN_PERIODS,
    MOVED_KEYS,
    VALID_RETURN_PERIODS,
)
from nencarta.core.enumerations import FloodMapMode, FlowStatisticsSource, Mapper, StreamflowSource, TravelTimeUnit
from nencarta.core.model_args import (
    check_arc_args,
    check_curve2flood_args,
    check_curve2flood_run,
    check_fldpln_library_args,
    merge_args,
)
from nencarta.logger import LOG

# The reach ID and downstream reach ID attributes of each source's stream networks; a custom network's must be given
STREAM_ID_FIELDS = {"GEOGLOWS_V3": ("riverId", "nextRiverId"), "GEOGLOWS": ("LINKNO", "DSLINKNO"),
                    "NWM": ("COMID", "TOCOMID"), "CUSTOM": (None, None)}

# The hours each NWM forecast is issued at
NWM_FORECAST_HOURS = {
    StreamflowSource.NWM_SHORT_RANGE: tuple(f"{hour:02d}" for hour in range(24)),
    StreamflowSource.NWM_MEDIUM_RANGE: ("00", "06", "12", "18"),
    StreamflowSource.NWM_LONG_RANGE: ("00",),
}

# The old names of arc_args and curve2flood_args
RENAMED_KEYS = {"bathy_args": "arc_args", "floodmap_args": "curve2flood_args"}
# bathy_args replaced nencarta's whole set of these ARC settings, but for two it fell back on, and held three of
# Curve2Flood's keys besides: TopWidthPlausibleLimit, the set-depth floods' (now depth_mask_distance), and two that
# changed nothing
_OLD_BATHY_ARC_KEYS = {"vdt_database_numiterations", "bathy_trap_h", "degree_manip", "degree_interval",
                       "low_spot_range", "gen_dir_dist", "gen_slope_dist", "stream_slope_method"}
_OLD_BATHY_FALLBACKS = {"VDT_Database_NumIterations": 30, "Bathy_Trap_H": 0.2}
_OLD_BATHY_UNUSED = {"tw_multfact", "make_output_gpkg"}

def strip_quotes(text):
    """``text`` without the quotes around it, as a path copied from a file browser has; other values as they are."""
    if not isinstance(text, str):
        return text
    
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()

    return text

def norm_or_none(path: str):
    path = strip_quotes(path)
    return os.path.normpath(path) if path else None


class NencartaConfig:
    """
    One watershed's settings, checked, with the defaults filled in.

    Making one checks the settings as a run does, without running anything. Each setting is then an attribute of
    the same name, typed, with its default where the key was left out or set to None (``name`` is
    ``watershed_name``). A key NenCarta doesn't know is ignored with a warning.

    Parameters
    ----------
    config_dict : dict
        The watershed's settings, by their keys in the configuration reference (`CONFIG_OPTIONS`).

    Raises
    ------
    KeyError
        When ``name``, ``output_dir``, a DEM or the streams are missing.
    ValueError
        When a setting is invalid, or two settings conflict.
    """

    def __init__(self, config_dict: dict):
        self.config_dict = config_dict
        self.setup()

    def validate_forecast_hour(self):
        """Return forensic_forecast_hour as two digits, e.g. '06', or None."""
        hour = self.get("forensic_forecast_hour")
        if hour is None or hour == "":
            return None
        
        try:
            hour = int(hour)
        except (TypeError, ValueError):
            raise ValueError(f"Invalid forensic_forecast_hour: {hour}")
        
        if hour not in range(24):
            raise ValueError(f"Invalid forensic_forecast_hour: {hour}. It must be between 0 and 23.")
        
        return f"{hour:02d}"

    def validate_forecast_hours(self):
        """Check forensic_forecast_hour is an hour the selected NWM forecast is issued at."""
        allowed = NWM_FORECAST_HOURS.get(self.streamflow_source)
        if self.forensic_forecast_hour and allowed and self.forensic_forecast_hour not in allowed:
            raise ValueError(
                f"Watershed '{self.watershed_name}' requires 'forensic_forecast_hour' to be one of "
                f"{', '.join(allowed)} when 'streamflow_source' is '{self.streamflow_source}'."
            )

    def validate_nwm_api_key(self):
        """Require an NWM API key unless flow statistics are supplied locally."""
        if (not self.representative_cross_section_creation and self.statistics_source.is_nwm()
                and not self.reanalysis_file and not self.nwm_api_key):
            raise ValueError(f"Watershed '{self.watershed_name}' requires 'nwm_api_key' (or the NWM_API_KEY "
                             "environment variable) for NWM flow statistics when no 'reanalysis_file' is supplied.")

    @property
    def statistics_source(self):
        """Keep ARC's statistics source separate from RFC scenario forecasts."""
        if self.streamflow_source == StreamflowSource.RFC_REPLACE_AND_ROUTE:
            return self.flow_statistics_source
        return self.streamflow_source

    def validate_rfc_source(self):
        """RFC uses explicit fields and one original network for the watershed."""
        if self.streamflow_source != StreamflowSource.RFC_REPLACE_AND_ROUTE:
            return
        name = f"Watershed '{self.watershed_name}': RFC Replace and Route"
        for key in ('stream_id_field', 'downstream_id_field', 'travel_time_field'):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} requires '{key}'.")
            setattr(self, key, value.strip())
        units = self.travel_time_field_units
        if not isinstance(units, str) or not units.strip():
            raise ValueError(f"{name} requires explicit 'travel_time_field_units'.")
        try:
            self.travel_time_field_units = TravelTimeUnit.from_string(units.strip()).value
        except ValueError as error:
            raise ValueError(f"{name}: invalid travel_time_field_units; use seconds, minutes, hours or days.") from error
        statistics = self.get('flow_statistics_source')
        if not isinstance(statistics, str) or not statistics.strip():
            raise ValueError(f"{name} requires 'flow_statistics_source': NWM, GEOGLOWS_V2 or GEOGLOWS_V3.")
        self.flow_statistics_source = FlowStatisticsSource.from_string(statistics.strip())
        if not self.get_path('flowline') or self.get('source_flowlines'):
            raise ValueError(f"{name} requires one original 'flowline' file; 'source_flowlines' is unsupported.")
        if FloodMapMode.from_string(self.get('floodmap_mode')) != FloodMapMode.FORECAST:
            raise ValueError(f"{name} requires floodmap_mode='forecast'.")
        if self.forensic_forecast_date or self.forensic_forecast_hour:
            raise ValueError(f"{name} only supports current API forecasts; omit forensic_forecast_date/hour.")

    def validate_reanalysis(self):
        """Require an explicit retrospective time and a source with a supported reader."""
        self.reanalysis_date = None
        self.reanalysis_hour = None
        if self.floodmap_mode != FloodMapMode.REANALYSIS or self.representative_cross_section_creation:
            return

        if self.streamflow_source != StreamflowSource.GEOGLOWS_V2 and not self.streamflow_source.is_nwm():
            raise ValueError("Reanalysis mode supports GEOGLOWS_V2 (or GEOGLOWS) and NWM sources. "
                             "Select the source matching the supplied stream network IDs.")
        date = self.get("reanalysis_date")
        try:
            if not isinstance(date, str) or len(date) != 8 or not date.isdigit():
                raise ValueError
            datetime.strptime(date, "%Y%m%d")
        except ValueError:
            raise ValueError("Reanalysis mode requires 'reanalysis_date' as a valid YYYYMMDD date (UTC).") from None
        self.reanalysis_date = date

        hour = self.get("reanalysis_hour")
        if self.streamflow_source.is_nwm():
            text = str(hour).strip()
            if not text.isdigit() or len(text) > 2 or int(text) not in range(24):
                raise ValueError("NWM reanalysis requires 'reanalysis_hour' between 00 and 23 (UTC).")
            self.reanalysis_hour = f"{int(text):02d}"
        elif hour not in (None, ""):
            raise ValueError("GEOGLOWS V2 reanalysis uses daily flows; omit 'reanalysis_hour'.")

    def validate_custom_source(self):
        """
        A custom source downloads nothing: it needs the stream network's ID fields, and the flow statistics from
        reanalysis_file, or return_period_file (with fdc_file for p_exceed flows). Its maps are made from user flow
        files or return periods; there are no forecasts.
        """
        if self.streamflow_source != StreamflowSource.CUSTOM:
            return
        
        name = f"Watershed '{self.watershed_name}'"
        if not self.stream_id_field or not self.downstream_id_field:
            raise ValueError(f"{name}: a custom 'streamflow_source' needs 'stream_id_field' and 'downstream_id_field'.")
        if self.representative_cross_section_creation and (self.disable_bathymetry or self.uses_depth_power_law or self.reanalysis_file):
            return  # No forecast or scenario flow source is used by this mode.
        
        if self.floodmap_mode == FloodMapMode.FORECAST:
            raise ValueError(f"{name}: forecasts come from GEOGLOWS or NWM; with a custom 'streamflow_source', map "
                             "'user_flow_files' or 'return_periods' instead.")
        
        if self.reanalysis_file:
            return
        
        if not self.return_period_file:
            raise ValueError(f"{name}: a custom 'streamflow_source' takes its flow statistics from 'reanalysis_file', "
                             "or from 'return_period_file' (and 'fdc_file' for p_exceed flows).")
        
        fdc_fields = [field for field in (self.specified_bathyflow_field, self.specified_highflow_field)
                      if str(field).startswith("p_exceed")]
        if fdc_fields and not (self.fdc_file and self.include_fdc):
            raise ValueError(f"{name}: {', '.join(fdc_fields)} come from a flow duration curve, so a custom "
                             "'streamflow_source' needs 'fdc_file' (and 'include_fdc') for them.")

    def validate_specified_depths(self):
        """Check there are as many bathymetry mask depths as the run uses: two with clean_dem, otherwise one."""
        if self.use_specified_depth_for_bathy_mask:
            if not self.specify_depths_for_bathy_mask or not isinstance(self.specify_depths_for_bathy_mask, list) or len(self.specify_depths_for_bathy_mask) not in {1, 2}:
                raise ValueError(f"Watershed '{self.watershed_name}' requires 'specify_depths_for_bathy_mask' as a list of 1-2 floats when 'use_specified_depth_for_bathy_mask' is True.")
            elif len(self.specify_depths_for_bathy_mask) != 2 and self.clean_dem:
                raise ValueError(f"Watershed '{self.watershed_name}' requires 'specify_depths_for_bathy_mask' as a list of two floats when 'clean_dem' is True.")
            elif len(self.specify_depths_for_bathy_mask) != 1 and not self.clean_dem:
                raise ValueError(f"Watershed '{self.watershed_name}' requires 'specify_depths_for_bathy_mask' as a list of one float when 'clean_dem' is False.")

    def validate_forecast_date(self):
        """Return forensic_forecast_date (YYYYMMDD) or None."""
        date = self.get("forensic_forecast_date")
        if not date:
            return None
        
        for date_format in ('%Y%m%d', '%Y-%m-%d %H:%M:%S %Z'):
            try:
                datetime.strptime(date, date_format)
                return date
            except ValueError:
                pass

        raise ValueError(f"Invalid forensic_forecast_date format: {date}")

    def verify_required_keys(self):
        """Check for a name, an output folder, a DEM source and a stream network."""
        required_keys = ["name", "output_dir",]
        for key in required_keys:
            if key not in self.config_dict:
                raise KeyError(f"Missing required key in watershed {self.get('name', 'unknown')}: {key}")
            
        if not any(key in self.config_dict for key in ["dem", "source_dems", "dem_dir"]):
            raise KeyError(f"Watershed '{self.get('name', 'unknown')}' must have at least one of the following keys: 'dem', 'source_dems', or 'dem_dir'.")
        
        if not any(key in self.config_dict for key in ["flowline", "source_flowlines"]):
            raise KeyError(f"Watershed '{self.get('name', 'unknown')}' must have at least one of the following keys: 'flowline', or 'source_flowlines'.")

    def warn_about_unknown_keys(self):
        """Warn about keys nencarta doesn't use, such as misspelt or retired ones."""
        unknown = sorted(set(self.config_dict) - set(DEFAULT_CONFIG) - set(MOVED_KEYS) - set(RENAMED_KEYS))
        if unknown:
            LOG.warning(f"Watershed '{self.watershed_name}': ignoring unknown keys {unknown}.")

    def reject_moved_keys(self):
        """Stop at the options that are now the models' own settings, naming where each went."""
        moved = [key for key in MOVED_KEYS if self.config_dict.get(key) is not None]
        if moved:
            raise ValueError(f"Watershed '{self.watershed_name}': these settings are now ARC's and Curve2Flood's "
                             "own, given in arc_args, curve2flood_args and fldpln_library_args: "
                             + "; ".join(f"'{key}' is {MOVED_KEYS[key]}" for key in moved) + ".")

    def _given_dict(self, key: str) -> dict:
        given = self.config_dict.get(key)
        if given is None:
            return {}
        
        if not isinstance(given, dict):
            raise TypeError(f"Watershed '{self.watershed_name}': '{key}' must be a dictionary of settings.")
        
        return given

    def set_model_args(self):
        """
        Set arc_args, curve2flood_args and fldpln_library_args, each given set merged over nencarta's starting values
        and checked by its model, and the few of their settings nencarta reads itself. bathy_args and floodmap_args
        are their old names, which the new ones are merged over when both are given: bathy_args keeps its old meaning,
        the whole set but for VDT_Database_NumIterations and Bathy_Trap_H.
        """
        name = self.watershed_name
        arc_given, arc_start = self._given_dict("arc_args"), DEFAULT_ARC_ARGS
        if self.config_dict.get("bathy_args") is not None:
            LOG.warning(f"Watershed '{name}': 'bathy_args' is now 'arc_args', with ARC's settings alone.")
            old = {}
            for key, value in self._given_dict("bathy_args").items():
                if key.lower() == "topwidthplausiblelimit":
                    if self.config_dict.get("depth_mask_distance") is None:
                        self.depth_mask_distance = float(value)
                elif key.lower() in _OLD_BATHY_UNUSED:
                    LOG.warning(f"Watershed '{name}': {key} in bathy_args changed nothing; leaving it out.")
                else:
                    old[key] = value
            arc_given = merge_args(old, arc_given)
            arc_start = {**{key: value for key, value in DEFAULT_ARC_ARGS.items()
                            if key.lower() not in _OLD_BATHY_ARC_KEYS}, **_OLD_BATHY_FALLBACKS}

        curve2flood_given = self._given_dict("curve2flood_args")
        if self.config_dict.get("floodmap_args") is not None:
            LOG.warning(f"Watershed '{name}': 'floodmap_args' is now 'curve2flood_args'.")
            curve2flood_given = merge_args(self._given_dict("floodmap_args"), curve2flood_given)
        fldpln_given = self._given_dict("fldpln_library_args")

        self.arc_args: dict = merge_args(arc_start, arc_given)
        self.curve2flood_args: dict = merge_args(DEFAULT_CURVE2FLOOD_ARGS, curve2flood_given)
        self.fldpln_library_args: dict = merge_args(DEFAULT_FLDPLN_LIBRARY_ARGS, fldpln_given)
        try:
            arc = check_arc_args(self.arc_args, arc_given)
            curve2flood = check_curve2flood_args(self.curve2flood_args, curve2flood_given)
            check_fldpln_library_args(self.fldpln_library_args)
        except ValueError as exc:
            raise ValueError(f"Watershed '{name}': {exc}") from None

        # The settings nencarta reads itself
        self.standard_step: bool = arc.get("standard_step", False)
        self.bathy_use_banks: bool = arc.get("bathy_use_banks", False)
        self.uses_depth_power_law: bool = arc.get("coefficient_depth") is not None
        self.uses_width_power_law: bool = arc.get("coefficient_width") is not None
        self.flood_waterlc_and_strm_cells: bool = curve2flood.get("flood_waterlc_and_strm_cells", False)
        self.flood_bathy_mask: bool = curve2flood.get("flood_bathy_mask", False)
        # A stochastic run maps a single flow event many times, so each of a flow file's events gets a run of its own
        # (tasks.flow_files.split_flow_events)
        self.stochastic: bool = curve2flood.get("model_type") == "Stochastic"
        # As Curve2Flood checked them, for validate_flood_map_runs
        self._curve2flood_settings = curve2flood

    def validate_flood_map_runs(self):
        """
        Check curve2flood_args as the flood maps' runs have them, with Curve2Flood's own rules (check_curve2flood_run),
        so that a setting it would stop at, such as Model_Type Stochastic with LocalFloodOption, stops nencarta before
        anything runs. Model_Type Stochastic is Curve2Flood's, so not with FloodSpreader.
        """
        if self.representative_cross_section_creation:
            return  # No flood maps

        name = f"Watershed '{self.watershed_name}'"
        if not self.mapper.is_curve2flood_mapper():
            if self.stochastic:
                raise ValueError(f"{name}: Model_Type Stochastic (curve2flood_args) is Curve2Flood's, so it needs one "
                                 f"of the Curve2Flood mappers, not {self.mapper.value}.")
            return

        try:
            check_curve2flood_run(self._curve2flood_settings, self.mapper.value)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from None

        if self.stochastic and self.estimate_direct_economic_consequences:
            LOG.warning(f"{name}: with Model_Type Stochastic the depth maps are the deepest of the simulations, so "
                        "estimate_direct_economic_consequences estimates the damage of that upper envelope, "
                        "not of the median flood.")

    def warn_if_multiple_primary_dems(self):
        """Warn when both dem and dem_dir are given."""
        if self.get_path("dem") and self.get_path("dem_dir"):
            LOG.warning(
                f"Watershed '{self.watershed_name}' has both 'dem' and 'dem_dir'. "
                "'dem_dir' takes precedence in process_watershed; provide only one "
                "to avoid ambiguity."
            )

    def validate_user_floodmaps(self):
        """Return the flood map mode and the user flow files, as a list of paths."""
        floodmap_mode = self.get("floodmap_mode", "forecast")
        floodmap_mode = FloodMapMode.from_string(floodmap_mode)

        user_flow_files = self.get("user_flow_files", [])
        if isinstance(user_flow_files, str):
            user_flow_files = [user_flow_files]

        if floodmap_mode == FloodMapMode.USER and not isinstance(user_flow_files, list):
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}' requires 'user_flow_files' as either a filepath string or a list of file paths when 'floodmap_mode' is 'user'.")

        if user_flow_files:
            user_flow_files = [os.path.normpath(f) for f in user_flow_files]

        return floodmap_mode, user_flow_files

    def validate_bbox(self):
        """Return bbox as four floats, or None."""
        bbox = self.get("bbox")
        if bbox:
            if not isinstance(bbox, Sequence) or len(bbox) != 4:
                raise ValueError(f"Watershed '{self.get('name', 'unknown')}' has invalid 'bbox': {bbox}. Must be a sequence of four floats [minx, miny, maxx, maxy].")
           
            try:
                bbox = [float(coord) for coord in bbox]
            except ValueError:
                raise ValueError(f"Watershed '{self.get('name', 'unknown')}' has non-numeric values in 'bbox': {bbox}. All coordinates must be convertible to float.")
        
        return bbox

    def _flow_numbers(self, key: str) -> list[int | float]:
        """``key``'s numbers as a list, whole ones as ints, so that they name their flows as they always have: rp2, not
        rp2.0."""
        values = self.get(key)
        if isinstance(values, str) or not isinstance(values, Sequence):
            values = [values]

        try:
            numbers = [float(value) for value in values]
        except (TypeError, ValueError):
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}' has non-numeric values in '{key}': "
                             f"{values}.") from None
        return [int(number) if number.is_integer() else number for number in numbers]

    def validate_return_periods(self):
        """
        Return the return periods to map, whole ones as ints: GEOGLOWS V2's and NWM's (VALID_RETURN_PERIODS), GEOGLOWS
        V3's (GEOGLOWS_V3_RETURN_PERIODS, 1.5 among them: rp1.5), or, from your own return_period_file or
        reanalysis_file, any of theirs, which the file is checked for when the flows to map are written.
        """
        return_periods = self.get("return_periods")
        if return_periods and self.floodmap_mode == FloodMapMode.RETURN_PERIOD:
            return_periods = self._flow_numbers("return_periods")
            own_flows = self.get("reanalysis_file") or (self.get("return_period_file")
                                                        and not self.streamflow_source.is_nwm())
            if own_flows:
                invalid = [rp for rp in return_periods if not rp > 0]
                must = "Return periods must be above 0"
            else:
                valid = GEOGLOWS_V3_RETURN_PERIODS if self.streamflow_source == StreamflowSource.GEOGLOWS_V3 \
                    else VALID_RETURN_PERIODS
                invalid = [rp for rp in return_periods if rp not in valid]
                must = (f"{self.streamflow_source}'s are {', '.join(f'{rp:g}' for rp in valid)}, unless your own "
                        f"'return_period_file' has others")
            if invalid:
                raise ValueError(f"Invalid return periods {invalid}. {must}.")

        return return_periods

    def validate_outlet_exchange(self) -> str:
        """Return outlet_exchange, checked to be off, pass1 or pass2, with buffer and ARC's standard step for the
        passes."""
        mode = str(self.get("outlet_exchange") or "off").lower()
        if mode not in CONFIG_OPTIONS["outlet_exchange"].choices:
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}': 'outlet_exchange' must be one of "
                             f"{list(CONFIG_OPTIONS['outlet_exchange'].choices)}, not {mode!r}.")

        if mode != "off" and not (self.get("buffer") and self.standard_step):
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}': 'outlet_exchange' {mode} needs 'buffer' (the "
                             "neighbouring DEMs' water is where their buffers overlap this DEM) and Standard_Step in "
                             "'arc_args' (which starts the outlets from it).")
        
        return mode

    def validate_dem_flattens_rivers(self) -> bool | None:
        """Return dem_flattens_rivers as True (yes), False (no) or None (auto); true and false are taken too."""
        value = self.get("dem_flattens_rivers")
        if isinstance(value, bool):
            return value

        choice = str(value).strip().lower()
        if choice not in CONFIG_OPTIONS["dem_flattens_rivers"].choices:
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}': 'dem_flattens_rivers' must be one of "
                             f"{list(CONFIG_OPTIONS['dem_flattens_rivers'].choices)}, true or false, not {value!r}.")

        return {"auto": None, "yes": True, "no": False}[choice]

    def get(self, key: str, default=None):
        """Return a copy of a config value, or its default when it is missing or None."""
        if default is None and key in DEFAULT_CONFIG:
            default = DEFAULT_CONFIG[key]

        value = self.config_dict.get(key, default)
        if value is None and default is not None:
            return deepcopy(default)
        
        return deepcopy(value)

    def get_path(self, key: str, default=None):
        """Return a normalized path string or None."""
        value = self.get(key, default)
        return norm_or_none(value)

    def get_num_workers(self):
        """Return num_workers as a positive int, or None."""
        num_workers = self.get("num_workers")
        if num_workers is None:
            return None
        
        try:
            num_workers = int(num_workers)
            if num_workers < 1:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"Invalid 'num_workers' value: {num_workers}. Must be a positive integer.")
        
        return num_workers

    def setup(self):
        """Check the config and set its values as attributes."""
        self.verify_required_keys()
        self.representative_cross_section_creation: bool = self.get("representative_cross_section_creation")
        if not isinstance(self.representative_cross_section_creation, bool):
            raise ValueError("representative_cross_section_creation must be true or false.")
        self.stream_length_field: str | None = self.get("stream_length_field")
        if self.representative_cross_section_creation or self.get("make_representative_cross_section_file"):
            if not isinstance(self.stream_length_field, str) or not self.stream_length_field.strip():
                raise ValueError("Representative cross sections require stream_length_field, the flowline length column in meters.")
            self.stream_length_field = self.stream_length_field.strip()
        self.watershed_name: str = self.get("name")
        self.reject_moved_keys()
        self.warn_about_unknown_keys()
        self.warn_if_multiple_primary_dems()

        self.streamflow_source: StreamflowSource = StreamflowSource.from_string(self.get("streamflow_source"))
        source_id_fields = STREAM_ID_FIELDS["NWM" if self.streamflow_source.is_nwm() else
                                            "CUSTOM" if self.streamflow_source in {StreamflowSource.CUSTOM,
                                                                                 StreamflowSource.RFC_REPLACE_AND_ROUTE} else
                                            "GEOGLOWS_V3" if self.streamflow_source == StreamflowSource.GEOGLOWS_V3 else
                                            "GEOGLOWS"]
        self.stream_id_field: str = self.get("stream_id_field") or source_id_fields[0]
        self.downstream_id_field: str = self.get("downstream_id_field") or source_id_fields[1]
        self.forensic_forecast_date: str | None = self.validate_forecast_date()
        self.forensic_forecast_hour: str | None = self.validate_forecast_hour()
        self.validate_forecast_hours()
        self.travel_time_field: str | None = self.get('travel_time_field')
        self.travel_time_field_units: str | None = self.get('travel_time_field_units')
        self.flow_statistics_source: FlowStatisticsSource | None = None
        self.validate_rfc_source()

        self.reanalysis_file: str = self.get_path("reanalysis_file")
        self.nwm_api_key: str = self.get("nwm_api_key") or os.getenv("NWM_API_KEY")
        self.validate_nwm_api_key()

        self.use_specified_depth_for_bathy_mask: bool = self.get("use_specified_depth_for_bathy_mask")
        self.specify_depths_for_bathy_mask: list[float] = self.get("specify_depths_for_bathy_mask")
        self.depth_mask_distance: float = float(self.get("depth_mask_distance"))
        # Both the cleaner and set-depth masks invoke a mapper. Representative-
        # only mode uses the local uncleaned DEM and raster-derived water mask.
        self.clean_dem: bool = self.get("clean_dem") and not self.representative_cross_section_creation
        self.use_specified_depth_for_bathy_mask &= not self.representative_cross_section_creation
        self.validate_specified_depths()
        self.set_model_args()

        self.floodmap_mode, self.user_flow_files = self.validate_user_floodmaps()
        self.validate_reanalysis()
        self.return_periods = self.validate_return_periods()

        if not self.get("make_depth_maps") and self.get("estimate_direct_economic_consequences"):
            LOG.warning(f"Watershed '{self.get('name', 'unknown')}': 'make_depth_maps' is False but "
                        "'estimate_direct_economic_consequences' is True. Setting 'make_depth_maps' to True.")
            self.config_dict['make_depth_maps'] = True

        self.dem_filter: str = self.get("dem_filter")
        if not self.dem_filter:
            self.dem_filter = "*"

        self.move_stream_network_to_thalweg: bool = self.get("move_stream_network_to_thalweg")
        try:
            self.new_strm_threshold_km2: float = float(self.get("new_strm_threshold_km2"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Watershed '{self.watershed_name}': 'new_strm_threshold_km2' must be a number, "
                             f"not {self.get('new_strm_threshold_km2')!r}.") from exc

        self.mapper: Mapper = Mapper.from_string(self.get('mapper'))

        self.streams_as_parquet: bool = self.get("streams_as_parquet")

        # Flood map names end with '_<floodmap_identifier>'
        self.floodmap_identifier: str = self.get("floodmap_identifier")
        self.floodmap_id: str = self.floodmap_identifier
        if self.floodmap_id:
            self.floodmap_id = f"_{self.floodmap_id}" if not self.floodmap_id.startswith("_") else self.floodmap_id

        self.bbox: tuple[float, ...] = self.validate_bbox()
        self.flowline: str = self.get_path("flowline")
        self.source_flowlines: list[str] = self.get("source_flowlines")
        self.dem: str = self.get_path("dem")
        self.dem_dir: str = self.get_path("dem_dir")
        self.output_dir: str = self.get_path("output_dir")
        self.folder_paths: dict[str, str] | None = self.get("folder_paths")
        if self.folder_paths is not None and not isinstance(self.folder_paths, dict):
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}': 'folder_paths' must be a dictionary of folder name to path template.")
        self.short_file_names: bool = self.get("short_file_names")
        self.file_names: dict[str, str] | None = self.get("file_names")
        if self.file_names is not None and not isinstance(self.file_names, dict):
            raise ValueError(f"Watershed '{self.get('name', 'unknown')}': 'file_names' must be a dictionary of file to name.")
        self.disable_bathymetry: bool = self.get("disable_bathymetry")
        self.land_watervalue: int = self.get("land_watervalue")
        self.overwrite: bool = self.get("overwrite")
        self.age_of_forecast_days: int = self.get("age_of_forecast_days")
        self.outlet_exchange: str = "off" if self.representative_cross_section_creation else self.validate_outlet_exchange()
        self.outlet_exchange_dir: str = self.get_path("outlet_exchange_dir")
        self.use_warning_flags_to_download_dem: bool = self.get("use_warning_flags_to_download_dem")
        self.geoglows_vpu: str = self.get("geoglows_vpu")
        self.specified_bathyflow_field: str = self.get("specified_bathyflow_field")
        self.specified_highflow_field: str = self.get("specified_highflow_field")
        self.StrmOrder_Field: str = self.get("StrmOrder_Field")
        self.StrmOrder_Lower: int = self.get("StrmOrder_Lower")
        self.StrmOrder_Upper: int = self.get("StrmOrder_Upper")
        self.q_baseflow_threshold: float = self.get("q_baseflow_threshold")
        self.lake_filter_json: str = self.get_path("lake_filter_json")
        self.lakes: str = self.get_path("lakes")
        self.ocean: str = self.get_path("ocean")
        self.estimate_direct_economic_consequences: bool = self.get("estimate_direct_economic_consequences")
        self.estimate_indirect_economic_consequences: bool = self.get("estimate_indirect_economic_consequences")
        if self.estimate_indirect_economic_consequences and not self.estimate_direct_economic_consequences:
            raise ValueError("estimate_indirect_economic_consequences requires "
                             "estimate_direct_economic_consequences to be true.")
        self.overwrite_floodmaps: bool = self.get("overwrite_floodmaps")
        self.remove_old_forecast_files: bool = self.get("remove_old_forecast_files")
        self.make_fist_inputs: bool = self.get("make_fist_inputs")
        self.make_vdt: bool = self.get("make_vdt")
        self.make_curvefile: bool = self.get("make_curvefile")
        self.make_ap_database: bool = self.get("make_ap_database")
        self.make_cross_section_file: bool = self.get("make_cross_section_file")
        self.make_representative_cross_section_file: bool = self.get("make_representative_cross_section_file")
        self.vdt_file_extension: str = self.get("vdt_file_extension")
        self.mannings_text_file: str = self.get("mannings_text_file")
        self.make_depth_maps: bool = self.get("make_depth_maps")
        self.make_velocity_maps: bool = self.get("make_velocity_maps")
        self.make_wse_maps: bool = self.get("make_wse_maps")
        self.quiet: bool = self.get("quiet")
        self.source_dems: list = self.get("source_dems")
        self.buffer: bool = self.get("buffer")
        self.buffer_distance: float = self.get("buffer_distance")
        self.use_vrt: bool = self.get("use_vrt")
        self.raise_errors_if_nothing_in_domain: bool = self.get("raise_errors_if_nothing_in_domain")
        self.land_cover_cache: list[str] = self.get("land_cover_cache")
        self.use_parquet: bool = self.get("use_parquet")
        self.use_yaml: bool = self.get("use_yaml")
        # The date and hour of the newest forecast, once it has been found
        self.forecastdate: str = None
        self.forecasthour: str = None
        self.profile: bool = self.get("profile")
        self.parallel: bool = self.get("parallel")
        self.compression: str = self.get("compression")
        self.exclude: list[int] = self.get("exclude")
        self.return_period_file: str | None = strip_quotes(self.get("return_period_file"))
        self.return_period_variables: list[str] | None = self.get("return_period_variables")
        if isinstance(self.return_period_variables, str):
            self.return_period_variables = [self.return_period_variables]
        self.include_fdc: bool = self.get("include_fdc")
        self.fdc_file: str | None = strip_quotes(self.get("fdc_file"))
        self.fdc_variable: str | None = self.get("fdc_variable")
        self.reanalysis_storage_options: dict | None = self.get("reanalysis_storage_options")
        self.raise_errors_if_river_ids_missing: bool = self.get("raise_errors_if_river_ids_missing")
        self.project_to_utm: bool = self.get("project_to_utm")
        self.burn_streams: bool = self.get("burn_streams")
        if self.ocean and not self.burn_streams:
            LOG.warning(f"Watershed '{self.watershed_name}': 'ocean' is used only with 'burn_streams'; ignoring it.")
        self.relocate_misplaced_streams: bool = self.get("relocate_misplaced_streams")
        self.area_m2_field: str = self.get("area_m2_field")
        self.area_km2_field: str = self.get("area_km2_field")
        self.num_workers = self.get_num_workers()
        self.use_dem_derived_channel_mask: bool = self.get("use_dem_derived_channel_mask")
        self.dem_flattens_rivers: bool | None = self.validate_dem_flattens_rivers()
        self.drop_multilinestrings: bool = self.get("drop_multilinestrings")
        self.minimize_output_files: bool = self.get("minimize_output_files")

        self.validate_custom_source()

        if self.parallel and self.fldpln_library_args.get("parallel"):
            raise ValueError(f"Watershed '{self.watershed_name}': 'parallel' maps the DEMs in processes of their own, "
                             "so fldpln_library_args can't build the FLDPLN library in parallel too.")

        if not self.representative_cross_section_creation and not self.make_vdt and not self.make_curvefile:
            raise ValueError(f"Watershed '{self.watershed_name}': the flood maps need ARC's VDT database or curve file, "
                             "so 'make_vdt' and 'make_curvefile' can't both be False.")
        if not self.representative_cross_section_creation and not self.make_vdt and self.mapper.is_curve2flood_fldpln_mapper():
            raise ValueError(f"Watershed '{self.watershed_name}': the Curve2Flood-FLDPLNpy mapper needs ARC's VDT "
                             "database, so 'make_vdt' must be True.")
        self.validate_flood_map_runs()

    def __repr__(self):
        return f"NencartaConfig(name={self.watershed_name}, output_dir={self.output_dir})"
