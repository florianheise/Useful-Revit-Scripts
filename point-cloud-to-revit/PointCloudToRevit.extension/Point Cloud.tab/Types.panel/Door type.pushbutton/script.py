# -*- coding: utf-8 -*-
"""Make a door family from one door that is isolated in the scan with a section box."""
import os

from pyrevit import HOST_APP, forms, revit, script

from pc2rvt_addin import doors, jobs
from pc2rvt_addin.families import find_template
from pc2rvt_addin.isolate import discard_points, read_isolated
from pc2rvt_addin.plan import decimals, round_size, standard_door

SPACING = 0.004  # metres between the points read from Revit
LONGEST = 5.0  # metres that the section box may measure
FAMILIES = os.path.join(jobs.HOME, "families")

doc = revit.doc
folder = read_isolated("door", SPACING, LONGEST)
try:
    jobs.run_engine(folder, module="pc2rvt.door")
except RuntimeError as error:
    forms.alert(str(error), title="Door type", exitscript=True)
finally:
    discard_points(folder)
door = decimals(jobs.read_json(os.path.join(folder, "door.json")))
jobs.open_file(os.path.join(folder, "door.html"))


def words(size):
    return "{:.0f} x {:.0f} mm".format(size[0] * 1000, size[1] * 1000)


measured = round_size(door["width"], 0.005), round_size(door["height"], 0.005)
standard = standard_door(door["width"], door["height"], door["leaves"])
sizes = {"As measured: {}".format(words(measured)): measured}
if standard and words(standard) != words(measured):
    sizes["Nearest standard leaf: {}".format(words(standard))] = standard
picked = forms.CommandSwitchWindow.show(
    sorted(sizes), message="Check the door in your browser. Which size should the family have?"
)
if not picked:
    script.exit()
width, height = sizes[picked]

name = forms.ask_for_string(
    default="Existing Door {}".format(words((width, height))), prompt="Name of the family:", title="Door type"
)
if not name:
    script.exit()
name = "".join(c for c in name if c not in '\\/:{}[]|;<>?`~*"').strip()
if not name:
    forms.alert("That name has no characters that a file name can have.", exitscript=True)

template = find_template(HOST_APP.app, doors.TEMPLATES)
if not template:
    forms.alert(
        "Revit's door template, Metric Door.rft, was not found in the family template folder. "
        "Choose it in the next window. If it is not on this computer, install the family templates "
        "for this version from Autodesk first.",
        title="Door type",
    )
    template = forms.pick_file(file_ext="rft", title="Choose the door family template")
    if not template:
        script.exit()

try:
    report = doors.create_door(
        HOST_APP.app, doc, template, door, width, height, name, words((width, height)), FAMILIES
    )
except Exception as error:
    jobs.write_report(folder, ["The door family could not be made. {}".format(error)])
    forms.alert("The door family could not be made.\n\n{}".format(error), title="Door type", exitscript=True)
report += door["notes"]
jobs.write_report(folder, report)
for line in report:
    print(line)
print("Place it with Architecture > Door, or choose it for the doors when you click Create.")
