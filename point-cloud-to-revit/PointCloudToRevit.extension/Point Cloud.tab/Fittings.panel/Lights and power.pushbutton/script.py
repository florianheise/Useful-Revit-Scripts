# -*- coding: utf-8 -*-
"""Find lights, switches and power outlets in the scan and place them on the walls and ceilings."""
import os

from pyrevit import HOST_APP, forms, revit, script

from pc2rvt_addin import ENGINE, fittings, jobs
from pc2rvt_addin.families import find_template
from pc2rvt_addin.isolate import _choose_cloud
from pc2rvt_addin.patches import colours_of, read_patches, section_box
from pc2rvt_addin.plan import decimals
from pc2rvt_addin.services_plan import WORDS, ceiling_patches, clip, label, swapped, wall_patches

TITLE = "Lights and power"
FAMILIES = os.path.join(jobs.HOME, "families")

doc = revit.doc
if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )
found = jobs.latest_result(doc.PathName or doc.Title)
if not found or found[1].get("engine") != ENGINE:
    forms.alert(
        "Run Detect on this model first. The search follows the walls and ceilings that it finds.", exitscript=True
    )
result = decimals(found[1])
patches = wall_patches(result) + ceiling_patches(result)
inside = section_box(revit.active_view)
if inside:
    patches = clip(patches, inside)
elif not forms.alert(
    "This view has no active section box, so every wall and ceiling of the building will be read closely. "
    "That can take a long time.\n\nTo search one room, cancel, open a 3D view and set a section box around it.",
    ok=False,
    yes=True,
    no=True,
    title="Search the whole building?",
):
    script.exit()
if not patches:
    forms.alert("The last Detect found no walls or ceilings here.", exitscript=True)

cloud = _choose_cloud(doc)
folder = jobs.new_job()
points = os.path.join(folder, "patches.bin")
try:
    with forms.ProgressBar(title="Reading points: {value} of {max_value} tiles", cancellable=True) as bar:

        def progress(done, total):
            bar.update_progress(done, total)
            return not bar.cancelled

        transform = read_patches(cloud, patches, folder, progress)
    if transform is None:
        script.exit()
    colours, blue_first = colours_of(doc, cloud)
    storeys = [
        dict((key, storey[key]) for key in ("elevation", "walls", "ceilings")) for storey in result["storeys"]
    ]
    jobs.write_json(
        os.path.join(folder, "services.json"),
        {
            "transform": transform,
            "colours": colours,
            "swapped": blue_first,
            "patches": patches,
            "result": {"storeys": storeys},
        },
    )
    jobs.run_engine(folder, module="pc2rvt.services")
except (ValueError, RuntimeError) as error:
    forms.alert(str(error), title=TITLE, exitscript=True)
finally:
    # The points can be large and are not needed again.
    if os.path.isfile(points):
        os.remove(points)

answer = jobs.read_json(os.path.join(folder, "found.json"))
items = answer["items"]
jobs.open_file(os.path.join(folder, "services.html"))
if not items:
    forms.alert("\n\n".join(["No lights, switches or outlets were found."] + answer["notes"]), title=TITLE, exitscript=True)

labels = dict((label(item), item) for item in items)
picked = forms.SelectFromList.show(
    [forms.TemplateListItem(text, checked=labels[text]["sure"]) for text in sorted(labels)],
    title="Compare with the page in your browser, and tick the ones to place",
    multiselect=True,
    button_name="Place these",
)
if not picked:
    script.exit()
items = [labels[text] for text in picked]

plates = dict((label(item), item) for item in items if item["kind"] != "light")
if plates:
    wrong = forms.SelectFromList.show(
        [forms.TemplateListItem(text, checked=False) for text in sorted(plates)],
        title="Tick any switch that is really an outlet, or the other way round. Close if all are right",
        multiselect=True,
        button_name="Swap these",
    )
    numbers = [plates[text]["number"] for text in wrong or []]
    items = [swapped(item) if item["number"] in numbers else item for item in items]

chosen, make = {}, False
for kind in ("light", "switch", "outlet"):
    count = sum(item["kind"] == kind for item in items)
    if not count:
        continue
    loaded = fittings.loaded_types(doc, kind)
    MAKE = "Make simple families at the scanned size"
    answer_type = MAKE
    if loaded:
        answer_type = forms.SelectFromList.show(
            [MAKE] + sorted(loaded), title="Type for the {} {}".format(count, WORDS[kind][count != 1])
        )
        if not answer_type:
            script.exit()
    chosen[kind] = loaded.get(answer_type)
    make = make or chosen[kind] is None

template = None
if make:
    template = find_template(HOST_APP.app, fittings.TEMPLATES)
    if not template:
        forms.alert(
            "Revit's template Metric Generic Model face based.rft was not found in the family template folder. "
            "Choose it in the next window. If it is not on this computer, install the family templates "
            "for this version from Autodesk first.",
            title=TITLE,
        )
        template = forms.pick_file(file_ext="rft", title="Choose the face-based family template")
        if not template:
            script.exit()

try:
    report = fittings.place_all(HOST_APP.app, doc, items, chosen, template, FAMILIES)
except Exception as error:
    jobs.write_report(folder, ["Nothing was placed. {}".format(error)])
    forms.alert("Nothing was placed.\n\n{}".format(error), title=TITLE, exitscript=True)
report += answer["notes"]
jobs.write_report(folder, report)
for line in report:
    print(line)
