# -*- coding: utf-8 -*-
"""Measure every door and window that Detect found, let the user check the list, and place them all."""
import os

from pyrevit import HOST_APP, forms, revit, script

from pc2rvt_addin import ENGINE, doors, jobs, schedule, windows
from pc2rvt_addin.closeup import look_closely
from pc2rvt_addin.families import find_template
from pc2rvt_addin.isolate import _choose_cloud
from pc2rvt_addin.plan import decimals
from pc2rvt_addin.schedule_plan import items_of, make_checklist, reading_box

SPACING = 0.005  # metres between the points read from Revit
TITLE = "Doors and windows"
FAMILIES = os.path.join(jobs.HOME, "families")

doc = revit.doc
output = script.get_output()

if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )
found = jobs.latest_result(doc.PathName or doc.Title)
if not found:
    forms.alert("Run Detect on this model first.", exitscript=True)
folder, result = found  # with the corrections from Mark up, if there are any
if result.get("engine") != ENGINE:
    forms.alert("The add-on has been updated. Run Detect again first.", exitscript=True)
LIST, CHECKED = os.path.join(folder, "checklist.json"), os.path.join(folder, "checked.json")
EDITED = os.path.join(folder, "edited.json")


def progress_in(bar):
    def progress(done, total):
        bar.update_progress(done, total)
        return not bar.cancelled

    return progress


def measure():
    """Look closely at every opening, and write the list."""
    items = items_of(decimals(result))
    if not items:
        forms.alert("Detect found no doors or windows. You can draw them with Mark up.", exitscript=True)
    cloud = _choose_cloud(doc)
    try:
        with forms.ProgressBar(title="Measuring: {value} of {max_value} doors and windows", cancellable=True) as bar:
            looks = look_closely(cloud, items, reading_box, folder, SPACING, progress_in(bar))
    except RuntimeError as error:
        forms.alert(str(error), title=TITLE, exitscript=True)
    if looks is None:
        if os.path.isfile(LIST):
            os.remove(LIST)  # its pictures are gone
        script.exit()
    for old in (CHECKED, os.path.join(folder, schedule.MADE)):
        if os.path.isfile(old):
            os.remove(old)
    jobs.write_json(LIST, make_checklist(decimals(result), items, decimals(looks)))


def show():
    """Open the list in the browser. Ends the script unless the user wants to place it."""
    try:
        jobs.open_markup(folder, "checklist")
    except RuntimeError as error:
        forms.alert("The list could not be opened.\n\n{}".format(error), title=TITLE, exitscript=True)
    PLACE, LATER = "Place them in the walls", "Later"
    if forms.alert(
        "The list is open in your browser. Check it there: leave out what is wrong, and correct sizes, "
        "hinges and types. It saves every change.\n\nPlace them when the list is right. If you choose Later, "
        "click this button again when you are ready.",
        title=TITLE,
        options=[PLACE, LATER],
    ) != PLACE:
        script.exit()


templates = {}


def template_of(kind):
    """Path of Revit's own template for a door or window family. Asks for it if it is not found."""
    if kind not in templates:
        names = doors.TEMPLATES if kind == "door" else windows.TEMPLATES
        templates[kind] = find_template(HOST_APP.app, names)
        if not templates[kind]:
            forms.alert(
                "Revit's {} template, {}, was not found in the family template folder. Choose it in the next "
                "window. If it is not on this computer, install the family templates for this version from "
                "Autodesk first.".format(kind, names[0]),
                title=TITLE,
            )
            templates[kind] = forms.pick_file(file_ext="rft", title="Choose the {} family template".format(kind))
            if not templates[kind]:
                script.exit()
    return templates[kind]


def place():
    checklist = decimals(jobs.read_json(CHECKED if os.path.isfile(CHECKED) else LIST))
    places = schedule.find_places(doc, checklist)
    if not places:
        forms.alert("Nothing is ticked in the list, so there is nothing to place.", title=TITLE, exitscript=True)
    if not any(wall for _, wall, _, _ in places):
        forms.alert(
            "There are no walls in the model where these doors and windows go. Click Create first, then this "
            "button again.",
            title=TITLE,
            exitscript=True,
        )
    replace = False
    count = sum(1 for _, _, ours, _ in places if ours)
    if count:
        REPLACE, KEEP = "Replace them", "Keep them, and add only the others"
        picked = forms.alert(
            "At {} of these {} places there is already a door, window or opening that this add-on made. Changes "
            "you made to them by hand are lost if they are replaced.".format(count, len(places)),
            title=TITLE,
            options=[REPLACE, KEEP],
        )
        if not picked:
            script.exit()
        replace = picked == REPLACE
    for kind in sorted(set(item["kind"] for item, _, _, _ in places if item["type"])):
        template_of(kind)
    looks = dict(
        (item["id"], decimals(jobs.read_json(os.path.join(folder, "closeups", item["id"] + ".json"))))
        for item in checklist["items"]
    )
    report = []
    with forms.ProgressBar(title="Making families: {value} of {max_value}", cancellable=True) as bar:
        families = schedule.make_families(
            HOST_APP.app, doc, folder, checklist, looks, template_of, FAMILIES, progress_in(bar), report
        )
        cancelled = bar.cancelled
    if cancelled:
        script.exit()
    counts = schedule.place_all(doc, checklist, places, families, replace, report)
    report.insert(
        0,
        "Placed {door} doors, {window} windows and {opening} plain openings, from {types} families.".format(
            types=len(families), **counts
        ),
    )
    jobs.write_report(folder, report)
    for line in report:
        print(line)
    output.print_md("One undo takes the doors and windows out again. The families stay in the model.")


if not os.path.isfile(LIST):
    measure()
    show()
else:
    PLACE, OPEN, AGAIN = "Place the list you checked", "Open the list again", "Measure everything again"
    changed = os.path.isfile(EDITED) and os.path.getmtime(EDITED) > os.path.getmtime(LIST)
    picked = forms.CommandSwitchWindow.show(
        [AGAIN, OPEN, PLACE] if changed else [PLACE, OPEN, AGAIN],
        message="You have marked up the plan since the list was made. Measure again to use that."
        if changed
        else "There is a list of doors and windows for this model.",
    )
    if not picked:
        script.exit()
    if picked == AGAIN:
        measure()
    if picked != PLACE:
        show()
place()
