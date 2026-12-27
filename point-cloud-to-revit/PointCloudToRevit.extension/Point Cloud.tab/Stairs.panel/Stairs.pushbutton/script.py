# -*- coding: utf-8 -*-
"""Find stairs in the point cloud and create them as Revit stairs."""
import os

from pyrevit import DB, forms, revit, script

from pc2rvt_addin import FEET, jobs, stairs
from pc2rvt_addin.isolate import discard_points, read_isolated
from pc2rvt_addin.plan import decimals
from pc2rvt_addin.stair_plan import stair_label

SPACING = 0.02  # metres between the points read from Revit
NO_RAILING = "No railing"

doc = revit.doc
types = stairs.stairs_types(doc)
if not types:
    forms.alert("This model has no stair type. Load one from a Revit template first.", exitscript=True)

folder = read_isolated("stairs", SPACING)
try:
    # A landing at a level of the model ends one stair and starts the next.
    path = os.path.join(folder, "job.json")
    levels = [level.ProjectElevation * FEET for level in DB.FilteredElementCollector(doc).OfClass(DB.Level)]
    jobs.write_json(path, dict(jobs.read_json(path), levels=levels))
    jobs.run_engine(folder, module="pc2rvt.stairs")
except RuntimeError as error:
    forms.alert(str(error), title="Stairs", exitscript=True)
finally:
    discard_points(folder)
result = decimals(jobs.read_json(os.path.join(folder, "stairs.json")))
if not result["stairs"]:
    forms.alert(
        "No stairs were found. Check that the section box takes in the whole stair, with the floors "
        "at its foot and top.",
        title="Stairs",
        exitscript=True,
    )
jobs.open_file(os.path.join(folder, "stairs.html"))

found = dict((stair_label(number, stair), stair) for number, stair in enumerate(result["stairs"], 1))
items = [forms.TemplateListItem(stair_label(n, stair), checked=True) for n, stair in enumerate(result["stairs"], 1)]
picked = forms.SelectFromList.show(
    items, title="Check the stairs in your browser, then tick those to create", multiselect=True, button_name="Next"
)
if not picked:
    script.exit()
type_name = forms.SelectFromList.show(sorted(types), title="Stair type", button_name="Next")
if not type_name:
    script.exit()
railings = stairs.railing_types(doc)
railing = forms.SelectFromList.show(
    [NO_RAILING] + sorted(railings), title="Railing on both sides of the stairs", button_name="Create"
)
if not railing:
    script.exit()

report = stairs.create_stairs(
    doc, dict((label, found[label]) for label in picked), types[type_name], railings.get(railing)
)
report += result["notes"]
jobs.write_report(folder, report)
for line in report:
    print(line)
