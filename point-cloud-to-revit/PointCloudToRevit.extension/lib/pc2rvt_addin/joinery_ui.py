# -*- coding: utf-8 -*-
"""The questions that both joinery buttons ask."""
from __future__ import division

import os

from pyrevit import HOST_APP, forms, script

from pc2rvt_addin import jobs, joinery
from pc2rvt_addin.families import find_template
from pc2rvt_addin.joinery_plan import label

FAMILIES = os.path.join(jobs.HOME, "families")


def choose(units, title):
    """The units that are ticked in a list. Ends the script if there are none."""
    labels = [label(unit) for unit in units]
    items = [forms.TemplateListItem(text, checked=bool(unit["sure"])) for text, unit in zip(labels, units)]
    picked = forms.SelectFromList.show(
        items, title=title, multiselect=True, button_name="Make these", width=700
    )
    if not picked:
        script.exit()
    return [unit for text, unit in zip(labels, units) if text in picked]


def template_file(title):
    """Path of the family template, which is asked for if it is not installed."""
    template = find_template(HOST_APP.app, joinery.TEMPLATES)
    if not template:
        forms.alert(
            "Revit's casework template, Metric Casework.rft, was not found in the family template folder. "
            "Choose it in the next window. If it is not on this computer, install the family templates "
            "for this version from Autodesk first.",
            title=title,
        )
        template = forms.pick_file(file_ext="rft", title="Choose the casework family template")
        if not template:
            script.exit()
    return template


def make(doc, folder, units, notes, place, title, step=0.005):
    """Make the units and show the report, which is also saved in the job folder."""
    template = template_file(title)
    try:
        report = joinery.create_joinery(HOST_APP.app, doc, template, units, FAMILIES, place, step)
    except Exception as error:
        jobs.write_report(folder, ["The joinery could not be made. {}".format(error)])
        forms.alert("The joinery could not be made.\n\n{}".format(error), title=title, exitscript=True)
    report += notes
    jobs.write_report(folder, report)
    for line in report:
        print(line)
