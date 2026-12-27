# -*- coding: utf-8 -*-
"""Run the whole conversion with one choice at the start, and report what came of it."""
import os

from pyrevit import HOST_APP, forms, revit, script

from pc2rvt_addin import automatic, jobs, trees
from pc2rvt_addin.auto_plan import FAILED, ONCE, STEPS
from pc2rvt_addin.isolate import _choose_cloud

TITLE = "Automatic conversion"
SLOW = ("inserts", "services", "finishes")

doc = revit.doc
output = script.get_output()

if doc.IsFamilyDocument or doc.IsReadOnly:
    forms.alert("Open the model that the point cloud is linked into, with the right to change it.", title=TITLE, exitscript=True)
if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )
cloud = _choose_cloud(doc)
there = automatic.already(doc)
latest = automatic.usable_result(doc.PathName or doc.Title)
edited = bool(latest) and latest[1].get("edited", False)

labels, items = {}, []
for key, title, _ in STEPS:
    before = key in there and key in ONCE
    if before:
        title += "  (in the model already)"
    elif key in SLOW:
        title += "  (slow)"
    labels[title] = key
    items.append(forms.TemplateListItem(title, checked=not before))
DOUBTFUL = "Option: make doubtful finds too"
OWN_LEVELS = "Option: use only the levels that are in the model"
EDITED = "Option: use the plan that you corrected with Mark up"
items.append(forms.TemplateListItem(DOUBTFUL, checked=False))
items.append(forms.TemplateListItem(OWN_LEVELS, checked=False))
if edited:
    items.append(forms.TemplateListItem(EDITED, checked=True))
picked = forms.SelectFromList.show(
    items, title="Tick what to make from the scan", multiselect=True, button_name="Next", width=600
)
if not picked:
    script.exit()
keys = [labels[text] for text in picked if text in labels]
if not keys:
    forms.alert("Tick at least one thing to make.", title=TITLE, exitscript=True)

# Go on from the last Detect if its building is what stands in the model, or if the user corrected it.
reuse = latest if (edited and EDITED in picked) or ("building" not in keys and not edited) else None
try:
    conversion = automatic.Conversion(
        doc, HOST_APP.app, cloud, revit.active_view, OWN_LEVELS in picked, reuse,
        trees.load() if "trees" in keys else None, DOUBTFUL in picked,
    )
    missing = automatic.missing(doc, HOST_APP.app, cloud, keys)
except Exception as error:
    forms.alert("The conversion could not be started.\n\n{}".format(error), title=TITLE, exitscript=True)

titles = dict((key, title) for key, title, _ in STEPS)
left_out = ["{}: {}".format(titles[key], missing[key]) for key in keys if key in missing]
keys = [key for key in keys if key not in missing]
if not keys:
    forms.alert("None of this can be made.\n\n" + "\n".join(left_out), title=TITLE, exitscript=True)
text = "Only the section box of this view will be converted." if conversion.cropped else (
    "This view has no active section box, so the whole point cloud will be converted. "
    "To do less, cancel, open a 3D view and set a section box."
)
text += (
    "\n\nNothing more is asked until the end. Revit cannot be used while it runs, which can take a long time. "
    "Each step is one or more undo steps, so save the model first, or use a copy."
)
if doc.IsModified:
    text += " It has changes that are not saved."
if left_out:
    text += "\n\nThis has to be left out:\n" + "\n".join(left_out)
START, CANCEL = "Start", "Cancel"
if forms.alert(text, title=TITLE, options=[START, CANCEL]) != START:
    script.exit()


def go_on(outcome):
    """After a cancelled step."""
    SKIP, STOP = "Skip this step and go on", "Stop here"
    return forms.alert(
        "{} was cancelled. What was made before stays in the model.".format(outcome.title),
        title=TITLE,
        options=[SKIP, STOP],
    ) == SKIP


page, outcomes = automatic.run(conversion, keys, go_on, ["Left out. " + line for line in left_out])
jobs.open_file(page)
for outcome in outcomes:
    print("{}: {}".format(outcome.title, outcome.status))
    if outcome.lines:
        print("    " + outcome.lines[-1 if outcome.status == FAILED else 0])
output.print_md("The report is open in your browser. It lists what was made and what to check.")
