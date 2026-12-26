# -*- coding: utf-8 -*-
"""Recognise an isolated handrail in the scan, draw its profile and make a railing type."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import isolate, jobs, railings
from pc2rvt_addin.railing_plan import describe, with_height

SPACING = 0.003  # metres between the points read from Revit
LONGEST = 6.0  # metres

doc = revit.doc
output = script.get_output()

if doc.IsFamilyDocument:
    forms.alert("Open the model with the point cloud first.", exitscript=True)
template = railings.find_template(doc.Application) or jobs.read_settings().get("rail_template")
if not template or not os.path.isfile(template):
    forms.alert("Revit's template for rail profiles was not found. Pick Metric Profile-Rail.rft in the next window.")
    template = forms.pick_file(file_ext="rft", title="Template for rail profiles")
    if not template:
        script.exit()
    jobs.keep_settings(rail_template=template)

folder = isolate.read_isolated("handrail", SPACING, LONGEST)
try:
    output.print_md("Looking for the handrail.")
    print(jobs.run_engine(folder, module="pc2rvt.handrail"))
except RuntimeError as error:
    forms.alert(str(error), exitscript=True)
finally:
    isolate.discard_points(folder)
result = jobs.read_json(os.path.join(folder, "result.json"))
jobs.open_file(os.path.join(folder, "preview.html"))

if not result["floor_found"]:
    answer = forms.ask_for_string(
        default="1000",
        prompt="The floor is not in the section box. Height in mm from the floor, or from the nosings of the "
        "stair, to the top of the highest rail:",
        title="Height of the handrail",
    )
    try:
        height = float(answer or 0) / 1000
    except ValueError:
        height = 0
    if not 0.2 <= height <= 3:
        forms.alert("Enter a height between 200 and 3000 mm.", exitscript=True)
    result = with_height(result, height)

if not forms.alert(
    "\n".join(describe(result)) + "\n\nThe preview is open in your browser. Create this railing type?",
    sub_msg="\n".join(result["notes"]),
    ok=False,
    yes=True,
    no=True,
    title="Handrail type",
):
    script.exit()

try:
    report = railings.create(doc, template, result, folder)
except Exception as error:
    jobs.write_report(folder, ["The handrail type could not be created. {}".format(error)])
    raise
jobs.write_report(folder, report)
for line in report:
    print(line)
