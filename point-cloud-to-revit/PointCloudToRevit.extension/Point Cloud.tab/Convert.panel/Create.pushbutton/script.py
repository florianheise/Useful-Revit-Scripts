# -*- coding: utf-8 -*-
"""Create Revit elements from the latest detection."""
from pyrevit import forms, revit, script

from pc2rvt_addin import ENGINE, build, inserts, jobs

doc = revit.doc
output = script.get_output()

found = jobs.latest_result(doc.PathName or doc.Title)
if not found:
    forms.alert("Run Detect on this model first.", exitscript=True)
folder, result = found
if result.get("engine") != ENGINE:
    forms.alert("The add-on has been updated. Run Detect again first.", exitscript=True)
if not result["storeys"] and not result["roofs"]:
    forms.alert("The latest detection found nothing, so there is nothing to create.", exitscript=True)

minimum = 0.0
walls = [w for storey in result["storeys"] for w in storey["walls"]]
if walls:
    choices = {}
    for label, limit in (("All", 0.0), ("Confidence 0.5 or more", 0.5), ("Confidence 0.75 or more", 0.75)):
        choices["{} ({} walls)".format(label, sum(w["confidence"] >= limit for w in walls))] = limit
    picked = forms.CommandSwitchWindow.show(sorted(choices), message="Which walls should be created?")
    if not picked:
        script.exit()
    minimum = choices[picked]

names, types, floor, floors = [], {}, None, {None: None}
if result["storeys"]:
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

openings = {}
kept = [w for w in walls if w["confidence"] >= minimum]
for kind, types_of in (("door", inserts.door_types), ("window", inserts.window_types)):
    count = sum(o["kind"] == kind for w in kept for o in w["openings"])
    if not count:
        continue
    CUT, LEAVE = "Cut plain openings, without a {}".format(kind), "Leave them out"
    loaded = types_of(doc)
    picked = forms.SelectFromList.show(
        [CUT, LEAVE] + sorted(loaded),
        title="Type for the {} {}s found. Sizes come from the scan".format(count, kind),
    )
    if not picked:
        script.exit()
    openings[kind] = inserts.PLAIN if picked == CUT else loaded.get(picked)

columns = False
count = sum(c["confidence"] >= minimum for storey in result["storeys"] for c in storey["columns"])
if count:
    ADD, LEAVE = "Create {} column(s)".format(count), "Leave them out"
    picked = forms.CommandSwitchWindow.show([ADD, LEAVE], message="Columns, modelled to the scanned size")
    if not picked:
        script.exit()
    columns = picked == ADD

ceiling = None
count = sum(len(storey["ceilings"]) for storey in result["storeys"])
if count:
    NO_CEILINGS = "Do not create ceilings"
    ceilings = dict((build.type_name(t), t) for t in build.ceiling_types(doc))
    picked = forms.SelectFromList.show(
        [NO_CEILINGS] + sorted(ceilings), title="Type for the {} ceilings found".format(count)
    )
    if not picked:
        script.exit()
    ceiling = ceilings.get(picked)

roof, roof_levels = None, False
if result["roofs"]:
    NO_ROOFS = "Do not create roofs"
    roofs = dict((build.type_name(t), t) for t in build.roof_types(doc))
    picked = forms.SelectFromList.show(
        [NO_ROOFS] + sorted(roofs), title="Type for the {} roof planes found".format(len(result["roofs"]))
    )
    if not picked:
        script.exit()
    roof = roofs.get(picked)
    ADD, LEAVE = "Add levels at the roof heights", "Use the levels already there"
    picked = forms.CommandSwitchWindow.show([ADD, LEAVE], message="Levels for the roofs")
    if not picked:
        script.exit()
    roof_levels = picked == ADD

NEW, EXISTING = "Create a level at each scanned floor", "Use the nearest existing level with an offset"
levels = EXISTING
if result["storeys"] and not result["levels_given"]:
    levels = forms.CommandSwitchWindow.show([EXISTING, NEW], message="Levels")
    if not levels:
        script.exit()

report = build.build(
    doc,
    result,
    [types[n] for n in names],
    floors[floor],
    roof,
    minimum,
    levels == NEW,
    openings,
    columns,
    ceiling,
    roof_levels,
)
jobs.write_report(folder, report)
for line in report:
    print(line)
