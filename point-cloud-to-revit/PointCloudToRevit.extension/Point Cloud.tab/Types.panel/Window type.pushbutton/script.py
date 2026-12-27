# -*- coding: utf-8 -*-
"""Make a window family from one window that is isolated in the scan with a section box."""
import os

from pyrevit import DB, HOST_APP, forms, revit, script

from pc2rvt_addin import FEET, jobs, windows
from pc2rvt_addin.families import find_template
from pc2rvt_addin.isolate import discard_points, read_isolated
from pc2rvt_addin.plan import decimals, round_size, sill_above, turned_window

SPACING = 0.004  # metres between the points read from Revit
LONGEST = 6.0  # metres that the section box may measure
USUAL_SILL = 0.9
FAMILIES = os.path.join(jobs.HOME, "families")

doc = revit.doc
folder = read_isolated("window", SPACING, LONGEST)
try:
    jobs.run_engine(folder, module="pc2rvt.window")
except RuntimeError as error:
    forms.alert(str(error), title="Window type", exitscript=True)
finally:
    discard_points(folder)
window = decimals(jobs.read_json(os.path.join(folder, "window.json")))
jobs.open_file(os.path.join(folder, "window.html"))

if not window["measured"]["inside"]:
    INSIDE, OUTSIDE = "From inside the building", "From outside"
    side = forms.CommandSwitchWindow.show(
        [INSIDE, OUTSIDE], message="Check the window in your browser. From which side does its picture show it?"
    )
    if not side:
        script.exit()
    if (side == OUTSIDE) == (window["seen_from"] == "inside"):
        window = turned_window(window)


def words(size):
    return "{:.0f} x {:.0f} mm".format(size[0] * 1000, size[1] * 1000)


measured = round_size(window["width"], 0.005), round_size(window["height"], 0.005)
answer = forms.ask_for_string(
    default="{:.0f} x {:.0f}".format(measured[0] * 1000, measured[1] * 1000),
    prompt="Check the window in your browser. Width x height of the opening in mm:",
    title="Window type",
)
if not answer:
    script.exit()
try:
    width, height = [float(part) / 1000 for part in answer.lower().replace("mm", "").split("x")]
except ValueError:
    width = height = 0
# The bars are placed as measured, so a very different size would not be this window.
if abs(width - window["width"]) > 0.15 or abs(height - window["height"]) > 0.15:
    forms.alert(
        "Enter the size as width x height, such as 1810 x 1030, within 150 mm of what was measured.", exitscript=True
    )

name = forms.ask_for_string(
    default="Existing Window {}".format(words((width, height))), prompt="Name of the family:", title="Window type"
)
if not name:
    script.exit()
name = "".join(c for c in name if c not in '\\/:{}[]|;<>?`~*"').strip()
if not name:
    forms.alert("That name has no characters that a file name can have.", exitscript=True)

template = find_template(HOST_APP.app, windows.TEMPLATES)
if not template:
    forms.alert(
        "Revit's window template, Metric Window.rft, was not found in the family template folder. "
        "Choose it in the next window. If it is not on this computer, install the family templates "
        "for this version from Autodesk first.",
        title="Window type",
    )
    template = forms.pick_file(file_ext="rft", title="Choose the window family template")
    if not template:
        script.exit()

report = []
sill = window["sill"]
if sill is None:
    levels = [level.ProjectElevation * FEET for level in DB.FilteredElementCollector(doc).OfClass(DB.Level)]
    sill = sill_above(window["place"]["bottom"], levels)
    if sill is None:
        sill = USUAL_SILL
        report.append("No floor or level was found below the window, so the default sill height is 900 mm.")
    else:
        report.append("The default sill height counts from the nearest level below the window.")
sill = round_size(sill, 0.005)

try:
    report = windows.create_window(
        HOST_APP.app, doc, template, window, width, height, sill, name, words((width, height)), FAMILIES
    ) + report
except Exception as error:
    jobs.write_report(folder, ["The window family could not be made. {}".format(error)])
    forms.alert("The window family could not be made.\n\n{}".format(error), title="Window type", exitscript=True)
report += window["notes"]
jobs.write_report(folder, report)
for line in report:
    print(line)
print("Place it with Architecture > Window, or choose it for the windows when you click Create.")
