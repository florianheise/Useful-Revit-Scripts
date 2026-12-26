# -*- coding: utf-8 -*-
"""Correct the latest detection in the browser before creating it."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import ENGINE, jobs

doc = revit.doc
found = jobs.latest_result(doc.PathName or doc.Title)
if not found:
    forms.alert("Run Detect on this model first.", exitscript=True)
folder, result = found
if result.get("engine") != ENGINE or not os.path.isfile(os.path.join(folder, "plans.json")):
    forms.alert("The add-on has been updated. Run Detect again first.", exitscript=True)
try:
    jobs.open_markup(folder)
except RuntimeError as error:
    forms.alert("The mark-up page could not be opened.\n\n{}".format(error), exitscript=True)
script.get_output().print_md(
    "The mark-up page is open in your browser. It saves every change. When it is right, click **Create**."
)
