# -*- coding: utf-8 -*-
"""Find the finishes of the faces of the model in the scan, let the user check them, and paint the faces."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import finishes, jobs
from pc2rvt_addin.finishes_plan import COARSE, FINE, make_patches
from pc2rvt_addin.isolate import _choose_cloud
from pc2rvt_addin.patches import colours_of, read_patches, section_box
from pc2rvt_addin.plan import decimals

TITLE = "Scanned finishes"
STORE = os.path.join(jobs.HOME, "textures")
JOB, LIST, CHECKED = "finishes.json", "finish-list.json", "finish-checked.json"

doc = revit.doc
key = doc.PathName or doc.Title
if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )


def last_list():
    """The folder of the newest list of finishes for this model, or None."""
    if not os.path.isdir(jobs.JOBS):
        return None
    for name in sorted(os.listdir(jobs.JOBS), reverse=True):
        folder = os.path.join(jobs.JOBS, name)
        if os.path.isfile(os.path.join(folder, LIST)):
            if jobs.read_json(os.path.join(folder, JOB)).get("document") == key:
                return folder
    return None


def read_finely(cloud, patches, folder, title):
    """Read the points of the patches. Returns the transform, and ends the script if the user cancels."""
    with forms.ProgressBar(title=title + ": {value} of {max_value} tiles", cancellable=True) as bar:

        def progress(done, total):
            bar.update_progress(done, total)
            return not bar.cancelled

        transform = read_patches(cloud, patches, folder, progress)
    if transform is None:
        script.exit()
    return transform


def find():
    """Read the scan and write the list. Returns the job folder."""
    selected = finishes.paintable(doc, list(revit.get_selection()))
    cloud = _choose_cloud(doc)
    colours, blue_first = colours_of(doc, cloud)
    if not colours:
        forms.alert(
            "This point cloud has no colour, so there are no finishes to read. Scans get their colour from the "
            "photos of the scanner. If it took any, index the scans in ReCap again with colour.",
            title=TITLE,
            exitscript=True,
        )
    inside = section_box(revit.active_view)
    if not selected and not inside and not forms.alert(
        "Nothing is selected and this view has no active section box, so the whole model will be read. "
        "That can take a long time.\n\nTo do one part, cancel, then select walls, floors, ceilings or roofs, "
        "or open a 3D view and set a section box around it.",
        title="Read the whole model?",
        ok=False,
        yes=True,
        no=True,
    ):
        script.exit()
    surfaces, _ = finishes.list_surfaces(doc, selected or finishes.paintable(doc))
    patches = make_patches(surfaces, COARSE, contains=inside)
    if not patches:
        forms.alert("There are no walls, floors, ceilings or roofs here. Run Create first.", title=TITLE, exitscript=True)
    # Only what is in the section box counts from here on.
    kept = sorted(set(patch["surface"] for patch in patches))
    surfaces = [surfaces[k] for k in kept]
    for patch in patches:
        patch["surface"] = kept.index(patch["surface"])

    folder = jobs.new_job()
    points = os.path.join(folder, "patches.bin")
    job = {
        "document": key,
        "stage": "look",
        "swapped": blue_first,
        "surfaces": surfaces,
        "materials": sorted(material.Name for material in finishes.others(doc)),
    }
    try:
        for stage, title in (("look", "Reading colours"), ("sort", "Reading patterns")):
            if stage == "sort":
                windows = jobs.read_json(os.path.join(folder, "looked.json"))["windows"]
                fine = make_patches(surfaces, FINE, windows=windows, contains=inside)
                if not fine:
                    raise ValueError("The scan shows too little of these faces to tell their finishes.")
                patches = fine
            job.update(stage=stage, transform=read_finely(cloud, patches, folder, title), patches=patches)
            jobs.write_json(os.path.join(folder, JOB), job)
            jobs.run_engine(folder, module="pc2rvt.finishes")
    except (ValueError, RuntimeError) as error:
        forms.alert(str(error), title=TITLE, exitscript=True)
    finally:
        # The points can be large and are not needed again.
        if os.path.isfile(points):
            os.remove(points)
    return folder


def show(folder):
    """Open the list in the browser. Ends the script unless the user wants to paint now."""
    try:
        jobs.open_markup(folder, "finish_page")
    except RuntimeError as error:
        forms.alert("The list could not be opened.\n\n{}".format(error), title=TITLE, exitscript=True)
    PAINT, LATER = "Paint the model", "Later"
    if forms.alert(
        "The list is open in your browser. Check it there: names, colours, patterns, and which faces to paint. "
        "It saves every change.\n\nPaint when the list is right. If you choose Later, click this button again "
        "when you are ready.",
        title=TITLE,
        options=[PAINT, LATER],
    ) != PAINT:
        script.exit()


def paint(folder):
    path = os.path.join(folder, CHECKED)
    checked = decimals(jobs.read_json(path if os.path.isfile(path) else os.path.join(folder, LIST)))
    if not any(face["use"] for face in checked["faces"]):
        forms.alert("No face is ticked in the list, so there is nothing to paint.", title=TITLE, exitscript=True)
    surfaces = decimals(jobs.read_json(os.path.join(folder, JOB))["surfaces"])
    try:
        report = finishes.paint_all(doc, folder, checked, surfaces, STORE)
    except Exception as error:
        jobs.write_report(folder, ["Nothing was painted. {}".format(error)])
        forms.alert("Nothing was painted.\n\n{}".format(error), title=TITLE, exitscript=True)
    jobs.write_report(folder, report)
    for line in report:
        print(line)
    script.get_output().print_md("One undo takes the paint and the new materials out again.")


folder = last_list()
if folder:
    PAINT, OPEN, AGAIN = "Paint the list you checked", "Open the list again", "Read the scan again"
    picked = forms.CommandSwitchWindow.show(
        [PAINT, OPEN, AGAIN], message="There is a list of finishes for this model."
    )
    if not picked:
        script.exit()
    if picked == AGAIN:
        folder = None
    elif picked == OPEN:
        show(folder)
if not folder:
    folder = find()
    show(folder)
paint(folder)
