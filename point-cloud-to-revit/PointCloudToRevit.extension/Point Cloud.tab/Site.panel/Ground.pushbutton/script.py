# -*- coding: utf-8 -*-
"""Find the ground in the point cloud and create a toposolid from it."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import jobs, toposolids
from pc2rvt_addin.isolate import discard_points, read_isolated
from pc2rvt_addin.plan import decimals

SPACING = 0.05  # metres between the points read from Revit

doc = revit.doc
types = toposolids.toposolid_types(doc)
if not types:
    forms.alert("This model has no toposolid type. Load one from a Revit template first.", exitscript=True)

folder = read_isolated("ground", SPACING)
try:
    # The floors of the latest Detect tell where the building is.
    found = jobs.latest_result(doc.PathName or doc.Title)
    if found:
        path = os.path.join(folder, "job.json")
        floors = [
            {"elevation": storey["elevation"], "outline": area}
            for storey in found[1]["storeys"]
            for area in storey["floors"]
        ]
        jobs.write_json(path, dict(jobs.read_json(path), floors=floors))
    jobs.run_engine(folder, module="pc2rvt.ground")
except RuntimeError as error:
    forms.alert(str(error), title="Ground", exitscript=True)
finally:
    discard_points(folder)
ground = decimals(jobs.read_json(os.path.join(folder, "ground.json")))
jobs.open_file(os.path.join(folder, "ground.html"))

picked = forms.SelectFromList.show(
    sorted(types), title="Check the ground in your browser, then choose a toposolid type", button_name="Create"
)
if not picked:
    script.exit()
try:
    report = toposolids.create_toposolids(doc, ground, types[picked])
except Exception as error:
    jobs.write_report(folder, ["The ground could not be created. {}".format(error)])
    forms.alert("The ground could not be created.\n\n{}".format(error), title="Ground", exitscript=True)
report += ground["notes"]
jobs.write_report(folder, report)
for line in report:
    print(line)
