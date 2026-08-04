"""The economics: deflate → per capita → deseasonalise → benchmark → align.

Import order in this package mirrors the order operations must happen in. The one
sequencing rule that is easy to get wrong and impossible to see afterwards:
**deflate before deseasonalising**, because published GDP is seasonally adjusted
but CPI is not, and dividing one by the other reintroduces the CPI's own season.
"""

from realcast.econ.align import MomentMatch, align_to, moment_match
from realcast.econ.deflate import Deflator
from realcast.econ.deseason import deseasonalise, seasonal_strength
from realcast.econ.percapita import interpolate_population, to_per_capita
from realcast.econ.tempdisagg import (
    benchmark_error,
    boot_feibes_lisman,
    denton,
)

__all__ = [
    "Deflator",
    "MomentMatch",
    "align_to",
    "benchmark_error",
    "boot_feibes_lisman",
    "denton",
    "deseasonalise",
    "interpolate_population",
    "moment_match",
    "seasonal_strength",
    "to_per_capita",
]
