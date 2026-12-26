# -*- coding: utf-8 -*-
"""Make and place all the fixed joinery that Detect finds in the building."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import jobs, joinery_ui
from pc2rvt_addin.plan import decimals

TITLE = "All joinery"
STEP = 0.010  # sizes are rounded to this, as the scan is read more coarsely than for one item

doc = revit.doc
output = script.get_output()
latest = jobs.latest_result(doc.PathName or doc.Title)
if not latest:
    forms.alert("Run Detect on this model first. This button uses the scan that Detect has read.", title=TITLE, exitscript=True)
folder = latest[0]
if not os.path.isfile(os.path.join(folder, "scan.npz")):
    forms.alert("The scan of the latest detection is missing. Run Detect again first.", title=TITLE, exitscript=True)

output.print_md("Looking for joinery on the plan of the latest detection. This can take a minute.")
try:
    jobs.run_engine(folder, module="pc2rvt.joinery")
except RuntimeError as error:
    forms.alert(str(error), title=TITLE, exitscript=True)
found = decimals(jobs.read_json(os.path.join(folder, "joinery.json")))
if not found["units"]:
    forms.alert(
        "No fixed joinery was found. You can still isolate an item with a section box and click Joinery type.",
        title=TITLE,
        exitscript=True,
    )
jobs.open_file(os.path.join(folder, "joinery.html"))

units = joinery_ui.choose(found["units"], "Check the numbered plan in your browser, then choose what to make")
joinery_ui.make(doc, folder, units, found["notes"], True, TITLE, STEP)
