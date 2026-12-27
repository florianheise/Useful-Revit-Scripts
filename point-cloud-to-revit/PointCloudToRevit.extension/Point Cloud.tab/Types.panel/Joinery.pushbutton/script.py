# -*- coding: utf-8 -*-
"""Make families from fixed joinery that is isolated in the scan with a section box."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import jobs, joinery_ui
from pc2rvt_addin.isolate import discard_points, read_isolated
from pc2rvt_addin.plan import decimals

TITLE = "Joinery type"
SPACING = 0.004  # metres between the points read from Revit
LONGEST = 8.0  # metres that the section box may measure

folder = read_isolated("item or run of joinery", SPACING, LONGEST)
try:
    jobs.run_engine(folder, module="pc2rvt.joinery_item")
except RuntimeError as error:
    forms.alert(str(error), title=TITLE, exitscript=True)
finally:
    discard_points(folder)
found = decimals(jobs.read_json(os.path.join(folder, "joinery.json")))
jobs.open_file(os.path.join(folder, "joinery.html"))

units = joinery_ui.choose(found["units"], "Check the joinery in your browser, then choose what to make")
PLACE, ONLY = "Make it and place it where it was scanned", "Only make the types"
way = forms.CommandSwitchWindow.show([PLACE, ONLY], message="What should be made?")
if not way:
    script.exit()
joinery_ui.make(revit.doc, folder, units, found["notes"], way == PLACE, TITLE)
if way == ONLY:
    print("Place them with Architecture > Component. The insertion point is the middle of the back.")
