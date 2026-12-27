# -*- coding: utf-8 -*-
"""Bring what was recorded in the TreeID app into the model."""
from pyrevit import HOST_APP

from pc2rvt_addin import trees

trees.load().UpdateCommand.Run(HOST_APP.uiapp)
