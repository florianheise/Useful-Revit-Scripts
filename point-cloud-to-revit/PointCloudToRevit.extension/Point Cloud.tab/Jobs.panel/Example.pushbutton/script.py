# -*- coding: utf-8 -*-
"""Save the scan and its finished model as a training example."""
import os

from pyrevit import forms, revit, script

from pc2rvt_addin import ENGINE, export, jobs

doc = revit.doc
output = script.get_output()

found = jobs.latest_result(doc.PathName or doc.Title)
if not found:
    forms.alert("Run Detect on this model first. An example needs the scan as well.", exitscript=True)
folder, result = found
if result.get("engine") != ENGINE or not os.path.isfile(os.path.join(folder, "scan.npz")):
    forms.alert("The add-on has been updated. Run Detect again first.", exitscript=True)

settings = jobs.read_settings()
library = settings.get("examples")
if library and os.path.isdir(library):
    KEEP, OTHER = "Save to {}".format(library), "Choose another folder"
    picked = forms.CommandSwitchWindow.show([KEEP, OTHER], message="Folder for training examples")
    if not picked:
        script.exit()
    if picked == OTHER:
        library = None
else:
    library = None
if not library:
    library = forms.pick_folder(title="Folder for training examples. Pick a shared one to use it from every computer")
    if not library:
        script.exit()
    jobs.write_json(os.path.join(jobs.HOME, "settings.json"), dict(settings, examples=library))

answer = os.path.join(folder, "model.json")
use_model = True
if result.get("edited"):
    MODEL, MARKUP = "The finished Revit model", "My marked-up version"
    picked = forms.CommandSwitchWindow.show([MODEL, MARKUP], message="What is the right answer for this scan?")
    if not picked:
        script.exit()
    use_model = picked == MODEL
notes = []
if use_model:
    if not forms.alert(
        "Is this model finished? Everything in it that lies inside the scan counts as right, and "
        "everything missing counts as not there.",
        ok=False,
        yes=True,
        no=True,
        title="Save example",
    ):
        script.exit()
    model, notes = export.describe(doc)
    jobs.write_json(answer, model)
elif os.path.isfile(answer):
    os.remove(answer)
try:
    target = jobs.run_engine(folder, library, module="pc2rvt.example")
except RuntimeError as error:
    forms.alert(str(error), exitscript=True)
output.print_md("Saved the example. It holds the thinned scan and the shapes, not the name of the model.")
print(target)
if notes:
    print("Not used, because their shape could not be read: " + ", ".join(notes))
