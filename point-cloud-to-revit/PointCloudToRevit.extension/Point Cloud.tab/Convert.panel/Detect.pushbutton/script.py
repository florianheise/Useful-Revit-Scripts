# -*- coding: utf-8 -*-
"""Find floors, walls, doors, windows, columns and roofs in a point cloud and show a preview."""
import os

from pyrevit import DB, forms, revit, script

from pc2rvt_addin import FEET
from pc2rvt_addin import cloud as reader
from pc2rvt_addin import jobs
from pc2rvt_addin import survey as drawing
from pc2rvt_addin.plan import ROOF_WORDS, WALL_WORDS, guess_layers

SPACING = 0.020  # metres between the points read from Revit

doc = revit.doc
output = script.get_output()

if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )

clouds = [e for e in revit.get_selection() if isinstance(e, DB.PointCloudInstance)]
if not clouds:
    clouds = list(DB.FilteredElementCollector(doc).OfClass(DB.PointCloudInstance))
if not clouds:
    forms.alert("Link a ReCap point cloud into this model first.", exitscript=True)
cloud = clouds[0]
if len(clouds) > 1:
    names = dict(("{} [{}]".format(c.Name, c.Id), c) for c in clouds)
    picked = forms.SelectFromList.show(sorted(names), title="Choose a point cloud")
    if not picked:
        script.exit()
    cloud = names[picked]

found = jobs.latest_result(doc.PathName or doc.Title)
if found and found[1].get("edited") and not forms.alert(
    "You have marked up the last detection of this model. A new detection starts again without "
    "those corrections. They stay in the old job folder, but Create will use the new detection.",
    ok=False,
    yes=True,
    no=True,
    title="Detect again?",
):
    script.exit()

low, high, frame, cropped = reader.region_of(revit.active_view, cloud)
if not cropped and not forms.alert(
    "This view has no active section box, so the whole point cloud will be read. That can "
    "take a long time on a large scan.\n\nTo read less, cancel, open a 3D view and set a "
    "section box around the area.",
    ok=False,
    yes=True,
    no=True,
    title="Read the whole point cloud?",
):
    script.exit()

levels = None
bottom, top = reader.height_range(low, high, frame)
in_region = dict(
    ("{} ({:.3f} m)".format(level.Name, level.ProjectElevation * FEET), level.ProjectElevation * FEET)
    for level in DB.FilteredElementCollector(doc).OfClass(DB.Level)
    if bottom - 0.4 / FEET <= level.ProjectElevation < top - 1.8 / FEET
)
if in_region:
    AUTOMATIC, FROM_MODEL = "Find the floor levels in the scan", "Use levels from this model"
    way = forms.CommandSwitchWindow.show([AUTOMATIC, FROM_MODEL], message="Which levels should be used?")
    if not way:
        script.exit()
    if way == FROM_MODEL:
        names = forms.SelectFromList.show(
            sorted(in_region, key=lambda name: in_region[name]),
            title="Levels to find floors and walls on",
            multiselect=True,
        )
        if not names:
            script.exit()
        levels = [in_region[name] for name in names]


def pick_layers(layers, title, before, words):
    """Layers ticked by the user. Starts with those of the last time, or a guess from their names."""
    names = sorted(layers)
    ticked = [name for name in names if name in before] or guess_layers(names, words)
    labels = dict(("{}  ({} lines)".format(name, len(layers[name])), name) for name in names)
    items = [
        forms.TemplateListItem(label, checked=labels[label] in ticked)
        for label in sorted(labels, key=lambda label: (labels[label] not in ticked, label.lower()))
    ]
    picked = forms.SelectFromList.show(items, title=title, multiselect=True, button_name="Use these layers")
    if picked is None:
        script.exit()
    return [labels[label] for label in picked]


survey = None
drawings = drawing.drawings(doc)
if drawings:
    WITHOUT = "No drawing, only the scan"
    name = forms.SelectFromList.show(
        sorted(drawings) + [WITHOUT], title="Survey drawing to help where the scan has gaps", button_name="Use this"
    )
    if not name:
        script.exit()
    if name != WITHOUT:
        layers = drawing.read_layers(doc, drawings[name])
        if not layers:
            forms.alert("No lines could be read from {}.".format(name), exitscript=True)
        chosen = jobs.read_settings().get("survey_layers", {})
        before = chosen.get(name, {})
        walls = pick_layers(layers, "Layers with the outline of the building or its walls", before.get("walls", ()), WALL_WORDS)
        roof = pick_layers(layers, "Layers with roof edges: gutters, ridges, hips, valleys", before.get("roof", ()), ROOF_WORDS)
        jobs.keep_settings(survey_layers=dict(chosen, **{name: {"walls": walls, "roof": roof}}))
        if walls or roof:
            survey = {
                "name": name,
                "walls": [line for layer in walls for line in layers[layer]],
                "roof": [line for layer in roof for line in layers[layer]],
            }

answer = forms.ask_for_string(
    default="200",
    prompt="Thickness in mm for walls scanned from one side only, such as external walls:",
    title="Assumed wall thickness",
)
if not answer:
    script.exit()
try:
    thickness = float(answer) / 1000
except ValueError:
    thickness = 0
if not 0.05 <= thickness <= 1.0:
    forms.alert("Enter a thickness between 50 and 1000 mm.", exitscript=True)

folder = jobs.new_job()
try:
    with forms.ProgressBar(title="Reading points: {value} of {max_value} tiles", cancellable=True) as bar:

        def progress(done, total):
            bar.update_progress(done, total)
            return not bar.cancelled

        extracted = reader.extract(cloud, (low, high, frame), folder, SPACING, progress)
    if extracted is None:
        script.exit()
    count, transform = extracted
    jobs.write_json(
        os.path.join(folder, "job.json"),
        {
            "document": doc.PathName or doc.Title,
            "transform": transform,
            "levels": levels,
            "settings": {"default_wall_thickness": thickness},
        },
    )
    if survey:
        jobs.write_json(os.path.join(folder, "survey.json"), survey)
    output.print_md("Read **{:,}** points. Finding floors, walls, openings and roofs.".format(count))
    print(jobs.run_engine(folder))
except (ValueError, RuntimeError) as error:
    forms.alert(str(error), exitscript=True)
finally:
    # The raw points can be large and are not needed again.
    points = os.path.join(folder, "points.f32")
    if os.path.isfile(points):
        os.remove(points)

output.print_md("Check the preview in your browser. Click **Mark up** to correct it, or **Create** to add the elements.")
jobs.open_file(os.path.join(folder, "preview.html"))
