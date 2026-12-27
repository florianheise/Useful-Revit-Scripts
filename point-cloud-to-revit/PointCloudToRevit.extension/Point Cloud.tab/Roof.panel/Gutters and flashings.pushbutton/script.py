# -*- coding: utf-8 -*-
"""Find gutters, barges and flashings along the roofs of the model, and create them."""
import os

from pyrevit import DB, forms, revit, script

from pc2rvt_addin import isolate, jobs, roof_trim

doc = revit.doc
output = script.get_output()

if doc.IsFamilyDocument:
    forms.alert("Open the model with the roofs first.", exitscript=True)
if not os.path.isfile(jobs.PYTHON):
    forms.alert(
        "The detection engine is not installed yet. Run install_engine.bat in the "
        "point-cloud-to-revit folder, then try again.",
        exitscript=True,
    )
roofs = [e for e in revit.get_selection() if isinstance(e, DB.RoofBase)]
if not roofs:
    roofs = list(DB.FilteredElementCollector(doc).OfClass(DB.RoofBase))
edges, references, notes = roof_trim.read_edges(doc, roofs)
if not edges:
    forms.alert(
        "No roofs with flat surfaces were found. Run Create first, or draw the roofs.",
        sub_msg="\n".join(notes), exitscript=True,
    )
template = roof_trim.find_template(doc.Application) or jobs.read_settings().get("hosted_template")
if not template or not os.path.isfile(template):
    forms.alert("Revit's template for these profiles was not found. Pick Metric Profile-Hosted.rft in the next window.")
    template = forms.pick_file(file_ext="rft", title="Template for hosted profiles")
    if not template:
        script.exit()
    jobs.keep_settings(hosted_template=template)

cloud = isolate._choose_cloud(doc)
folder = jobs.new_job()
try:
    with forms.ProgressBar(title="Reading points: {value} of {max_value} roof edges", cancellable=True) as bar:

        def progress(done, total):
            bar.update_progress(done, total)
            return not bar.cancelled

        count = roof_trim.read_points(cloud, edges, folder, progress)
    if count is None:
        script.exit()
    output.print_md("Looking along {} roof edges.".format(len(edges)))
    print(jobs.run_engine(folder, module="pc2rvt.trim"))
except (RuntimeError, ValueError) as error:
    forms.alert(str(error), exitscript=True)
finally:
    isolate.discard_points(folder)
result = jobs.read_json(os.path.join(folder, "result.json"))
jobs.open_file(os.path.join(folder, "preview.html"))

TITLES = (
    ("gutter", "Gutters"),
    ("barge", "Barges"),
    ("wall flashing", "Flashings against walls"),
    ("ridge or hip capping", "Ridge and hip cappings"),
    ("valley flashing", "Valley flashings"),
)
SOURCES = (
    ("scan", "measured in the scan"),
    ("partly assumed", "partly measured"),
    ("assumed", "assumed, not visible in the scan"),
)
choices, order = {}, []
for trim, title in TITLES:
    for source, words in SOURCES:
        members = [k for k, e in enumerate(result["edges"]) if e["trim"] == trim and e["source"] == source]
        if members:
            label = "{}, {} ({} edge{})".format(title, words, len(members), "" if len(members) == 1 else "s")
            choices[label] = members
            order.append(label)
if not order:
    forms.alert("Nothing was found along the roofs. The page in your browser says why for each edge.", exitscript=True)
picked = forms.SelectFromList.show(
    order, title="Tick what to create. The page in your browser shows it", multiselect=True, button_name="Create"
)
if not picked:
    script.exit()
chosen = sorted(k for label in picked for k in choices[label])

replace = roof_trim.earlier(doc)
if replace:
    REPLACE, KEEP = "Replace them", "Keep them and add more"
    answer = forms.CommandSwitchWindow.show(
        [REPLACE, KEEP], message="This model has {} gutters, barges or flashings from an earlier run".format(len(replace))
    )
    if not answer:
        script.exit()
    if answer == KEEP:
        replace = []

try:
    report = roof_trim.create(doc, template, result, edges, references, chosen, folder, replace)
except Exception as error:
    jobs.write_report(folder, ["Nothing was created. {}".format(error)])
    raise
report += notes
jobs.write_report(folder, report)
for line in report:
    print(line)
