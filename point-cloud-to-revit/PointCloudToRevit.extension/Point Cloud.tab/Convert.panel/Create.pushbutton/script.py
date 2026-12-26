# -*- coding: utf-8 -*-
"""Create Revit elements from the latest detection."""
from pyrevit import forms, revit, script

from pc2rvt_addin import build, jobs

doc = revit.doc
output = script.get_output()

found = jobs.latest_result(doc.PathName or doc.Title)
if not found:
    forms.alert("Run Detect on this model first.", exitscript=True)
folder, result = found
if not result["storeys"]:
    forms.alert("The latest detection found no floors, so there is nothing to create.", exitscript=True)

walls = [w for storey in result["storeys"] for w in storey["walls"]]
choices = {}
for label, limit in (("All", 0.0), ("Confidence 0.5 or more", 0.5), ("Confidence 0.75 or more", 0.75)):
    choices["{} ({} walls)".format(label, sum(w["confidence"] >= limit for w in walls))] = limit
picked = forms.CommandSwitchWindow.show(sorted(choices), message="Which walls should be created?")
if not picked:
    script.exit()
minimum = choices[picked]

types = dict(
    ("{} ({:.0f} mm)".format(build.type_name(t), t.Width * 304.8), t) for t in build.basic_wall_types(doc)
)
names = forms.SelectFromList.show(
    sorted(types),
    title="Wall types to use (closest thickness wins)",
    multiselect=True,
)
if not names:
    script.exit()

floors = dict((build.type_name(t), t) for t in build.floor_types(doc))
floor = forms.SelectFromList.show(sorted(floors), title="Floor type")
if not floor:
    script.exit()

NEW, EXISTING = "Create a level at each scanned floor", "Use the nearest existing level with an offset"
levels = forms.CommandSwitchWindow.show([EXISTING, NEW], message="Levels")
if not levels:
    script.exit()

report = build.build(doc, result, [types[n] for n in names], floors[floor], minimum, levels == NEW)
for line in report:
    print(line)
