"""stimgrid: fit stimulation pulses to what a stimulator can actually produce.

Rounds a planned pulse to a device's amplitude and timing steps, reports the pulse
after that rounding, and finds the nearest exactly charge-balanced pulse.
For research use; check results on your own hardware.
"""

from .check import CheckError, CheckReport, check_file, check_text
from .design import DesignReport, Option, design
from .devices import (PRESETS, Device, am_systems_4100, blackrock_cerestim_r96, cortical_labs_cl, intan_rhs2116,
                      mcs_stg4000, mcs_stg5, plexon_plexstim, preset, tdt_iz2)
from .electrode import Density, Electrode, charge_density
from .formats import ExportError, export
from .fit import Delivered, FitReport, Issue, Pulse, RateFit, Rates, fit
from .fix import Change, FixResult, fix_text
from .loader import InputError, from_dict, load
from .plot import pulse_svg
from .protocol import Protocol, ProtocolReport, Ramp, Step, fit_protocol, load_protocol, protocol_from_dict

__version__ = "0.8.0"
__all__ = [
    "PRESETS", "am_systems_4100", "blackrock_cerestim_r96", "plexon_plexstim",
    "DesignReport", "Option", "design", "pulse_svg", "Change", "FixResult", "fix_text",
    "CheckError", "CheckReport", "Delivered", "Density", "Device", "Electrode", "ExportError",
    "FitReport", "InputError", "Issue", "Pulse", "RateFit", "Rates", "charge_density", "check_file", "check_text",
    "cortical_labs_cl", "export", "fit", "Protocol", "ProtocolReport", "Ramp", "Step", "fit_protocol", "load_protocol",
    "protocol_from_dict",
    "from_dict", "intan_rhs2116", "load", "mcs_stg4000", "mcs_stg5", "preset", "tdt_iz2", "__version__",
]
