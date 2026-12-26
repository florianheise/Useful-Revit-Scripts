"""Revit side of the point cloud converter.

Works in pyRevit's IronPython 2.7 and 3.4, so no f-strings or numpy here.
"""

ENGINE = "0.6.0"  # version of the engine whose results Create can read
FEET = 0.3048  # metres in one Revit internal unit
