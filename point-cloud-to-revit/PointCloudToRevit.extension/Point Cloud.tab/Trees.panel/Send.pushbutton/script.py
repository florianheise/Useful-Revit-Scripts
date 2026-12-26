# -*- coding: utf-8 -*-
"""Send the placed trees to the TreeID app."""
from pyrevit import HOST_APP

from pc2rvt_addin import trees

trees.load().ExportCommand.Run(HOST_APP.uiapp)
