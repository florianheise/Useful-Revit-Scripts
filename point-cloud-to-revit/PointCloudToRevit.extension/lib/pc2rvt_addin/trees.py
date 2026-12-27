"""Loads the tree finder, which is compiled from the C# in the trees folder."""
import os

import clr
from System.IO import File
from System.Reflection import Assembly

EXTENSION = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join(EXTENSION, "bin", "PointCloudTrees.dll")


def load():
    """The namespace that holds the commands."""
    # Loaded from its bytes, so that the file can be replaced while Revit is open.
    clr.AddReference(Assembly.Load(File.ReadAllBytes(LIBRARY)))
    import TreeID.Revit

    return TreeID.Revit
