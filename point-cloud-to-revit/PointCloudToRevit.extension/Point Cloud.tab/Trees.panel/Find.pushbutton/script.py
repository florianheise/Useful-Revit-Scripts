# -*- coding: utf-8 -*-
"""Find the trees in a point cloud and place the chosen ones."""
from pyrevit import HOST_APP

from pc2rvt_addin import trees

trees.load().FindTreesCommand.Run(HOST_APP.uiapp)
