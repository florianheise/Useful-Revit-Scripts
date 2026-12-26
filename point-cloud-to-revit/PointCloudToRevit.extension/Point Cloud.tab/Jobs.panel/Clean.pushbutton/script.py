# -*- coding: utf-8 -*-
"""Delete the files of earlier Detect runs, except the latest result of each model."""
from pyrevit import forms, script

from pc2rvt_addin import jobs

old = jobs.old_jobs()
if not old:
    forms.alert(
        "There are no old jobs to delete. The latest result of each model is kept, as Create uses it.",
        title="Delete old jobs",
        exitscript=True,
    )
size = sum(jobs.folder_size(folder) for folder in old) / 1e6
if not forms.alert(
    "Delete {} old job{} ({:.0f} MB)?\n\nThe latest result of each model is kept, as Create uses it. "
    "Your Revit models are not changed. This cannot be undone.".format(
        len(old), "" if len(old) == 1 else "s", size
    ),
    title="Delete old jobs",
    ok=False,
    yes=True,
    no=True,
):
    script.exit()

failed = jobs.delete_jobs(old)
if failed:
    forms.alert(
        "Deleted {} of {}. These could not be deleted, perhaps because a file in them is open:\n\n{}".format(
            len(old) - len(failed), len(old), "\n".join(failed)
        ),
        title="Delete old jobs",
    )
