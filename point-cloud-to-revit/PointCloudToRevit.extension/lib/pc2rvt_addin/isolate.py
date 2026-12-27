# -*- coding: utf-8 -*-
"""Reads one object, such as a door, that the user has isolated in the scan with a section box."""
from __future__ import division

import os

from pyrevit import DB, forms, revit, script

from pc2rvt_addin import FEET
from pc2rvt_addin import cloud as reader
from pc2rvt_addin import jobs


def _choose_cloud(doc):
    clouds = [e for e in revit.get_selection() if isinstance(e, DB.PointCloudInstance)]
    if not clouds:
        clouds = list(DB.FilteredElementCollector(doc).OfClass(DB.PointCloudInstance))
    if not clouds:
        forms.alert("Link a ReCap point cloud into this model first.", exitscript=True)
    if len(clouds) == 1:
        return clouds[0]
    names = dict(("{} [{}]".format(c.Name, c.Id), c) for c in clouds)
    picked = forms.SelectFromList.show(sorted(names), title="Choose a point cloud")
    if not picked:
        script.exit()
    return names[picked]


def read_isolated(what, spacing, longest=None):
    """Read the points in the section box into a new job folder, and return the folder.

    what names the object, such as "door". spacing is in metres between points, and longest
    is the longest side in metres that the section box may have. Without it, any size will do,
    and so will the whole point cloud if the user agrees. The folder then holds
    points.f32 and a job.json with "transform" and "kind". Call discard_points when done.
    Ends the script if something is missing or the user cancels.
    """
    if not os.path.isfile(jobs.PYTHON):
        forms.alert(
            "The detection engine is not installed yet. Run install_engine.bat in the "
            "point-cloud-to-revit folder, then try again.",
            exitscript=True,
        )
    cloud = _choose_cloud(revit.doc)
    low, high, frame, cropped = reader.region_of(revit.active_view, cloud)
    if not cropped and longest is None:
        if not forms.alert(
            "This view has no active section box, so the whole point cloud will be read. That can "
            "take a long time on a large scan.\n\nTo read less, cancel, open a 3D view and set a "
            "section box around the {}.".format(what),
            ok=False,
            yes=True,
            no=True,
            title="Read the whole point cloud?",
        ):
            script.exit()
    elif not cropped:
        forms.alert(
            "Open a 3D view and set its section box around one {0}, then click this button again.".format(what),
            exitscript=True,
        )
    size = max(b - a for a, b in zip(low, high)) * FEET
    if longest is not None and size > longest:
        forms.alert(
            "The section box is {:.1f} m long. Make it smaller, up to {:.0f} m, so that it holds "
            "only one {}.".format(size, longest, what),
            exitscript=True,
        )
    folder = jobs.new_job()
    try:
        with forms.ProgressBar(title="Reading points: {value} of {max_value} tiles", cancellable=True) as bar:

            def progress(done, total):
                bar.update_progress(done, total)
                return not bar.cancelled

            extracted = reader.extract(cloud, (low, high, frame), folder, spacing, progress)
    except ValueError as error:
        discard_points(folder)
        forms.alert(str(error), exitscript=True)
    if extracted is None:
        discard_points(folder)
        script.exit()
    # Without "document", so that Create never takes this for the detection of a building.
    jobs.write_json(os.path.join(folder, "job.json"), {"kind": what, "transform": extracted[1]})
    return folder


def discard_points(folder):
    """Delete the full points, which can be large and are not needed after the engine has run."""
    points = os.path.join(folder, "points.f32")
    if os.path.isfile(points):
        os.remove(points)
