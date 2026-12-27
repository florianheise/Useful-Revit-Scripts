# -*- coding: utf-8 -*-
"""Runs all the tools one after another without asking, for the Automatic button.

Each step does what its own button does, with the choices that the button would ask for made here:
types are the defaults of the model, and only what is likely is made, unless the user wants the
doubtful finds as well.
"""
from __future__ import division

import os
import time

from Autodesk.Revit import DB
from Autodesk.Revit.DB.Architecture import Stairs
from Autodesk.Revit.DB.Events import FailuresProcessingEventArgs
from System import EventHandler
from System.IO import File
from pyrevit import forms

from pc2rvt_addin import (
    ENGINE, FEET, build, doors, finishes, fittings, inserts, jobs, joinery, roof_trim, schedule, stairs, survey,
    toposolids, windows,
)
from pc2rvt_addin import cloud as reader
from pc2rvt_addin.auto_plan import (
    LIKELY, STEPS, Cancelled, Outcome, as_text, choose_layers, choose_survey, counted, likely, make_page, run_steps,
)
from pc2rvt_addin.closeup import look_closely
from pc2rvt_addin.families import find_template
from pc2rvt_addin.finishes_plan import COARSE, FINE, make_patches
from pc2rvt_addin.patches import colours_of, read_patches, section_box
from pc2rvt_addin.plan import decimals
from pc2rvt_addin.schedule_plan import items_of, make_checklist, reading_box
from pc2rvt_addin.services_plan import ceiling_patches, clip, wall_patches
from pc2rvt_addin.stair_plan import stair_label

FAMILIES = os.path.join(jobs.HOME, "families")
TEXTURES = os.path.join(jobs.HOME, "textures")
WALL = 0.200  # metres, for walls that were scanned from one side only
DETECT, CLOSE, GROUND, STAIRS = 0.020, 0.005, 0.050, 0.020  # metres between the points read from Revit
JOINERY_STEP = 0.010  # sizes are rounded to this
MARK = "Point cloud"  # how the comments of everything that this add-on makes start
BUILDING = "Create from point cloud"  # name of the transaction of Create
TRIES = 5


class Quiet(object):
    """Keeps Revit from stopping the run with a message about warnings, or about errors in the building.

    The other tools handle errors in their own transactions. Create does not, so there Revit's own
    first remedy is used, which mostly deletes the element in question. messages tells about these.
    """

    def __init__(self, app):
        self.app, self.messages, self.tries = app, [], 0
        self.handler = EventHandler[FailuresProcessingEventArgs](self._handle)

    def __enter__(self):
        self.app.FailuresProcessing += self.handler
        return self

    def __exit__(self, *error):
        self.app.FailuresProcessing -= self.handler

    def _handle(self, sender, args):
        accessor = args.GetFailuresAccessor()
        accessor.DeleteAllWarnings()
        if accessor.GetTransactionName() != BUILDING or not accessor.IsTransactionBeingCommitted():
            return
        errors = [m for m in accessor.GetFailureMessages() if m.GetSeverity() != DB.FailureSeverity.Warning]
        if not errors:
            return
        self.messages += [m.GetDescriptionText() for m in errors if self.tries == 0]
        self.tries += 1
        if self.tries <= TRIES and all(m.HasResolutions() for m in errors):
            for message in errors:
                accessor.ResolveFailure(message)
            args.SetProcessingResult(DB.FailureProcessingResult.ProceedWithCommit)
        else:
            options = accessor.GetFailureHandlingOptions()
            options.SetClearAfterRollback(True)
            accessor.SetFailureHandlingOptions(options)
            args.SetProcessingResult(DB.FailureProcessingResult.ProceedWithRollBack)


def _comment_of(element):
    parameter = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    return (parameter.AsString() if parameter is not None else None) or ""


def _ours(doc, kind):
    return [e for e in DB.FilteredElementCollector(doc).OfClass(kind) if _comment_of(e).startswith(MARK)]


def already(doc):
    """Keys of the steps whose elements are in the model from an earlier run."""
    found = set(key for key, kind in (("building", DB.Wall), ("stairs", Stairs), ("ground", DB.Toposolid)) if _ours(doc, kind))
    if roof_trim.earlier(doc):
        found.add("trim")
    return found


def usable_result(key):
    """(folder, result) of the latest Detect of this model that this version can use, or None."""
    found = jobs.latest_result(key)
    return found if found and found[1].get("engine") == ENGINE else None


def missing(doc, app, cloud, keys):
    """{key: why it cannot run} for what can be told before the start."""
    templates = {
        "inserts": (doors.TEMPLATES[:1] + windows.TEMPLATES[:1], lambda: find_template(app, doors.TEMPLATES) and find_template(app, windows.TEMPLATES)),
        "joinery": (joinery.TEMPLATES[:1], lambda: find_template(app, joinery.TEMPLATES)),
        "services": (fittings.TEMPLATES[:1], lambda: find_template(app, fittings.TEMPLATES)),
        "trim": (("Metric Profile-Hosted.rft",), lambda: _trim_template(app)),
    }
    found = {}
    for key in keys:
        if key in templates and not templates[key][1]():
            found[key] = "The family template {} is not installed.".format(" or ".join(templates[key][0]))
    if "stairs" in keys and not stairs.stairs_types(doc):
        found["stairs"] = "The model has no stair type."
    if "ground" in keys and not toposolids.toposolid_types(doc):
        found["ground"] = "The model has no toposolid type."
    if "finishes" in keys and not colours_of(doc, cloud)[0]:
        found["finishes"] = "The point cloud has no colour."
    return found


def _trim_template(app):
    path = roof_trim.find_template(app) or jobs.read_settings().get("hosted_template")
    return path if path and os.path.isfile(path) else None


class Conversion(object):
    """One run. Its methods named after the steps do them, and each adds to the outcome that it is given."""

    def __init__(self, doc, app, cloud, view, own_levels=False, reuse=None, trees=None, doubtful=False):
        """own_levels keeps to the levels of the model. reuse is a (folder, result) to go on from instead
        of running Detect. trees is the namespace of the tree finder. With doubtful,
        what is not certain is made too."""
        self.doc, self.app, self.cloud, self.view = doc, app, cloud, view
        self.key = doc.PathName or doc.Title
        self.own_levels, self.trees_library, self.doubtful = own_levels, trees, doubtful
        self.folder, self.result, self.doubts = None, None, None
        self.points = None  # (path, transform) of the points of Detect, until the stairs have been found
        self.detection_failed = None
        self.quiet = None
        self.place = ""  # such as "Step 2 of 9. ", for the progress bar
        low, high, frame, self.cropped = reader.region_of(view, cloud)
        self.region, self.inside = (low, high, frame), section_box(view)
        if reuse:
            self._use(*reuse)

    def _use(self, folder, result):
        self.folder, result = folder, decimals(result)
        self.edited = result.get("edited", False)
        # What the user has corrected is right, however doubtful it looked to Detect.
        sure, self.doubts = (result, None) if self.edited else likely(result)
        self.result = result if self.doubtful else sure

    def _reading(self, title, read):
        """read(progress) under a progress bar. Raises Cancelled if the user stops it."""
        with forms.ProgressBar(title=self.place + title + ": {value} of {max_value}", cancellable=True) as bar:

            def progress(done, total):
                bar.update_progress(done, total)
                return not bar.cancelled

            answer = read(progress)
            if bar.cancelled or answer is None:
                raise Cancelled()
        return answer

    def close(self):
        """Delete the points that were kept. They can be large."""
        if self.points and os.path.isfile(self.points[0]):
            os.remove(self.points[0])
        self.points = None

    # Detect

    def _levels(self):
        bottom, top = reader.height_range(*self.region)
        heights = [level.ProjectElevation for level in DB.FilteredElementCollector(self.doc).OfClass(DB.Level)]
        return sorted(z * FEET for z in heights if bottom - 0.4 / FEET <= z < top - 1.8 / FEET)

    def _survey(self, outcome):
        drawings = survey.drawings(self.doc)
        remembered = jobs.read_settings().get("survey_layers", {})
        name = choose_survey(sorted(drawings), remembered)
        if name is None:
            if drawings:
                outcome.checks.append(
                    "No survey drawing was used, because it is not clear which one to take. Click Detect to choose it."
                )
            return None
        layers = survey.read_layers(self.doc, drawings[name])
        walls, roof = choose_layers(layers, remembered.get(name))
        if not walls and not roof:
            return None
        outcome.checks.append("Used the drawing {} where the scan has gaps, with the layers {}.".format(name, ", ".join(sorted(set(walls + roof)))))
        return {
            "name": name,
            "walls": [line for layer in walls for line in layers[layer]],
            "roof": [line for layer in roof for line in layers[layer]],
        }

    def detect(self, outcome, keep_points=False):
        """Run Detect, unless that has been done. After a failure it is not tried again."""
        if self.result is not None:
            return
        if self.detection_failed:
            raise ValueError("Detect did not work, and this step needs it. " + self.detection_failed)
        try:
            self._detect(outcome, keep_points)
        except Cancelled:
            self.detection_failed = "It was cancelled."
            raise
        except Exception as error:
            self.detection_failed = "{}".format(error)
            raise

    def _detect(self, outcome, keep_points):
        levels = None
        if self.own_levels:
            levels = self._levels()
            if not levels:
                raise ValueError("The model has no level in the scanned area. Untick the use of its levels, or add some.")
        lines = self._survey(outcome)
        folder = jobs.new_job()
        points = os.path.join(folder, "points.f32")
        done = False
        try:
            count, transform = self._reading(
                "Reading the scan", lambda progress: reader.extract(self.cloud, self.region, folder, DETECT, progress)
            )
            jobs.write_json(os.path.join(folder, "job.json"), {
                "document": self.key, "transform": transform, "levels": levels,
                "settings": {"default_wall_thickness": WALL},
            })
            if lines:
                jobs.write_json(os.path.join(folder, "survey.json"), lines)
            jobs.run_engine(folder)
            done = True
        finally:
            if keep_points and done:
                self.points = points, transform
            elif os.path.isfile(points):
                os.remove(points)
        self._use(folder, jobs.read_json(os.path.join(folder, "result.json")))
        outcome.pages.append(("Plan of what was found", os.path.join(folder, "preview.html")))

    # The steps

    def _default_type(self, group, types):
        """The type that Revit itself would take, or else the first by name."""
        default = self.doc.GetDefaultElementTypeId(group)
        for item in types:
            if item.Id == default:
                return item
        return sorted(types, key=build.type_name)[0] if types else None

    def building(self, outcome):
        self.detect(outcome, keep_points=True)
        if not self.result["storeys"] and not self.result["roofs"]:
            outcome.lines.append("Nothing was found in the scan.")
            return
        doc, groups = self.doc, DB.ElementTypeGroup
        floor = self._default_type(groups.FloorType, build.floor_types(doc))
        ceiling = self._default_type(groups.CeilingType, build.ceiling_types(doc))
        roof = self._default_type(groups.RoofType, build.roof_types(doc))
        report = build.build(
            doc, self.result, floor, roof, 0.0, not self.result["levels_given"],
            {"door": inserts.PLAIN, "window": inserts.PLAIN}, True, ceiling, not self.result["levels_given"],
        )
        outcome.lines += report
        if self.doubts and self.doubtful:
            outcome.checks.append(
                "Made although doubtful: {}. Their Comments give a confidence under {}.".format(self.doubts, LIKELY)
            )
        elif self.doubts:
            outcome.lines.append("Left out as doubtful: {}.".format(self.doubts))
        outcome.lines += [w for w in self.result.get("warnings", ())]
        if self.quiet and self.quiet.messages:
            outcome.checks.append("Revit objected to some elements and changed or deleted them: " + " ".join(sorted(set(self.quiet.messages))))
        used = [("floors", floor), ("ceilings", ceiling), ("roofs", roof)]
        outcome.checks.append("Types used: {}. Change them where they do not fit.".format(
            ", ".join("{} {}".format(build.type_name(item), what) for what, item in used if item is not None)
        ))
        if not self.edited:
            outcome.checks.append(
                "Walls scanned from one side only are {:.0f} mm thick. This is assumed.".format(WALL * 1000)
            )
        jobs.write_report(self.folder, report)

    def inserts(self, outcome):
        self.detect(outcome)
        items = items_of(self.result)
        if not items:
            outcome.lines.append("Detect found no doors or windows.")
            return
        paths = {"door": find_template(self.app, doors.TEMPLATES), "window": find_template(self.app, windows.TEMPLATES)}
        if not paths["door"] or not paths["window"]:
            raise ValueError("Revit's family templates for doors and windows were not found.")
        looks = decimals(self._reading(
            "Measuring doors and windows",
            lambda progress: look_closely(self.cloud, items, reading_box, self.folder, CLOSE, progress),
        ))
        for old in ("checked.json", schedule.MADE):
            if os.path.isfile(os.path.join(self.folder, old)):
                os.remove(os.path.join(self.folder, old))
        checklist = make_checklist(self.result, items, looks)
        unsure = sum(not item["use"] for item in checklist["items"])
        if self.doubtful:
            twins = set(item["id"] for item in items if item["twin"])  # the same opening, seen from another wall
            for item in checklist["items"]:
                item["use"] = item["id"] not in twins
            unsure -= len(twins)
        jobs.write_json(os.path.join(self.folder, "checklist.json"), checklist)

        places, kept = [], 0
        for place in schedule.find_places(self.doc, checklist):
            # Plain openings from Create are replaced. Doors and windows from an earlier run stay.
            if any(not isinstance(self.doc.GetElement(i), DB.Opening) for i in place[2]):
                kept += 1
            else:
                places.append(place)
        wanted = set(item["id"] for item, _, _, _ in places)
        chosen = dict(checklist, items=[item for item in checklist["items"] if item["id"] in wanted])
        report = []
        families = self._reading("Making door and window families", lambda progress: schedule.make_families(
            self.app, self.doc, self.folder, chosen, looks, paths.get, FAMILIES, progress, report
        ))
        counts = schedule.place_all(self.doc, chosen, places, families, True, report)
        outcome.lines.append("Placed {door} doors, {window} windows and {opening} plain openings.".format(**counts))
        outcome.lines += report
        if kept:
            outcome.lines.append("{} in the model from an earlier run stayed as they are.".format(counted(kept, "door or window", "doors and windows")))
        if unsure and self.doubtful:
            outcome.checks.append(
                "The close look did not confirm {}, placed all the same. Their Comments say "
                "\"not measured closely\".".format(counted(unsure, "opening"))
            )
        elif unsure:
            outcome.checks.append(
                "The close look did not confirm {}. No family was made for these. Where Create cut a plain opening, "
                "it is still there. To go through them, click Doors and windows, then Open the list again.".format(
                    counted(unsure, "opening"))
            )
        jobs.write_report(self.folder, outcome.lines)

    def stairs(self, outcome):
        types = stairs.stairs_types(self.doc)
        chosen = self._default_type(DB.ElementTypeGroup.StairsType, list(types.values()))
        if chosen is None:
            raise ValueError("The model has no stair type.")
        folder = jobs.new_job()
        points = os.path.join(folder, "points.f32")
        try:
            if self.points:
                File.Move(self.points[0], points)
                transform, self.points = self.points[1], None
            else:
                _, transform = self._reading(
                    "Reading the scan for stairs",
                    lambda progress: reader.extract(self.cloud, self.region, folder, STAIRS, progress),
                )
            levels = [level.ProjectElevation * FEET for level in DB.FilteredElementCollector(self.doc).OfClass(DB.Level)]
            jobs.write_json(os.path.join(folder, "job.json"), {"kind": "stairs", "transform": transform, "levels": levels})
            jobs.run_engine(folder, module="pc2rvt.stairs")
        finally:
            if os.path.isfile(points):
                os.remove(points)
        result = decimals(jobs.read_json(os.path.join(folder, "stairs.json")))
        if not result["stairs"]:
            outcome.lines += ["No stairs were found."] + result["notes"]
            return
        outcome.pages.append(("Stairs", os.path.join(folder, "stairs.html")))
        found = dict((stair_label(number, stair), stair) for number, stair in enumerate(result["stairs"], 1))
        outcome.lines += stairs.create_stairs(self.doc, found, chosen) + result["notes"]
        outcome.checks.append("The stairs have no railing. Add one where there is one.")
        jobs.write_report(folder, outcome.lines)

    def joinery(self, outcome):
        self.detect(outcome)
        if not os.path.isfile(os.path.join(self.folder, "scan.npz")):
            raise ValueError("The scan of the latest detection is missing. Run Detect again first.")
        jobs.run_engine(self.folder, module="pc2rvt.joinery")
        found = decimals(jobs.read_json(os.path.join(self.folder, "joinery.json")))
        units = [unit for unit in found["units"] if unit["sure"] or self.doubtful]
        if found["units"]:
            outcome.pages.append(("Joinery", os.path.join(self.folder, "joinery.html")))
        if units:
            template = find_template(self.app, joinery.TEMPLATES)
            if not template:
                raise ValueError("Revit's template Metric Casework.rft was not found.")
            made = joinery.create_joinery(self.app, self.doc, template, units, FAMILIES, True, JOINERY_STEP)
            outcome.lines += made + found["notes"]
            outcome.checks.append("Loose furniture can look like built-in joinery. Delete what is not fixed.")
        else:
            outcome.lines.append("No fixed joinery was found that is clear enough.")
        self._doubts(outcome, sum(not unit["sure"] for unit in found["units"]), "All joinery")
        jobs.write_report(self.folder, outcome.lines)

    def _doubts(self, outcome, count, button):
        if count and self.doubtful:
            outcome.checks.append("{} doubtful. Delete what is wrong. The confidence is in the Comments.".format(
                counted(count, "of the finds is", "of the finds are")))
        elif count:
            outcome.checks.append("{} not made. Click {} to choose among them.".format(
                counted(count, "doubtful one was", "doubtful ones were"), button))

    def services(self, outcome):
        self.detect(outcome)
        patches = wall_patches(self.result) + ceiling_patches(self.result)
        if self.inside:
            patches = clip(patches, self.inside)
        if not patches:
            outcome.lines.append("Detect found no walls or ceilings to search.")
            return
        folder = jobs.new_job()
        points = os.path.join(folder, "patches.bin")
        try:
            transform = self._reading(
                "Reading walls and ceilings closely", lambda progress: read_patches(self.cloud, patches, folder, progress)
            )
            colours, blue_first = colours_of(self.doc, self.cloud)
            storeys = [dict((k, storey[k]) for k in ("elevation", "walls", "ceilings")) for storey in self.result["storeys"]]
            jobs.write_json(os.path.join(folder, "services.json"), {
                "transform": transform, "colours": colours, "swapped": blue_first, "patches": patches,
                "result": {"storeys": storeys},
            })
            jobs.run_engine(folder, module="pc2rvt.services")
        finally:
            if os.path.isfile(points):
                os.remove(points)
        answer = jobs.read_json(os.path.join(folder, "found.json"))
        outcome.pages.append(("Lights, switches and outlets", os.path.join(folder, "services.html")))
        items = [item for item in answer["items"] if item["sure"] or self.doubtful]
        if items:
            template = find_template(self.app, fittings.TEMPLATES)
            if not template:
                raise ValueError("Revit's template Metric Generic Model face based.rft was not found.")
            outcome.lines += fittings.place_all(self.app, self.doc, items, {}, template, FAMILIES)
            outcome.checks.append("Switches and outlets look alike in a scan and can be mixed up.")
        else:
            outcome.lines.append("No lights, switches or outlets were found that are clear enough.")
        outcome.lines += answer["notes"]
        self._doubts(outcome, sum(not item["sure"] for item in answer["items"]), "Lights and power")
        jobs.write_report(folder, outcome.lines)

    def trim(self, outcome):
        roofs = list(DB.FilteredElementCollector(self.doc).OfClass(DB.RoofBase))
        edges, references, notes = roof_trim.read_edges(self.doc, roofs)
        if not edges:
            outcome.lines += ["The model has no roofs with flat surfaces."] + notes
            return
        template = _trim_template(self.app)
        if not template:
            raise ValueError("Revit's template Metric Profile-Hosted.rft was not found.")
        folder = jobs.new_job()
        try:
            self._reading("Reading along the roof edges", lambda progress: roof_trim.read_points(self.cloud, edges, folder, progress))
            jobs.run_engine(folder, module="pc2rvt.trim")
        finally:
            if os.path.isfile(os.path.join(folder, "points.f32")):
                os.remove(os.path.join(folder, "points.f32"))
        result = jobs.read_json(os.path.join(folder, "result.json"))
        outcome.pages.append(("Roof edges", os.path.join(folder, "preview.html")))
        found = [k for k, edge in enumerate(result["edges"]) if edge["trim"]]
        chosen = [k for k in found if result["edges"][k]["source"] != "assumed"]
        if chosen:
            outcome.lines += roof_trim.create(
                self.doc, template, result, edges, references, chosen, folder, roof_trim.earlier(self.doc)
            )
        else:
            outcome.lines.append("The scan shows no gutters, barges or flashings.")
        outcome.lines += notes
        if len(found) > len(chosen):
            outcome.checks.append(
                "{} not made, because the scan does not show it there. Click Gutters and flashings to add assumed ones.".format(
                    counted(len(found) - len(chosen), "usual gutter, barge or flashing was", "usual gutters, barges or flashings were"))
            )
        jobs.write_report(folder, outcome.lines)

    def ground(self, outcome):
        types = toposolids.toposolid_types(self.doc)
        if not types:
            raise ValueError("The model has no toposolid type.")
        folder = jobs.new_job()
        try:
            _, transform = self._reading(
                "Reading the ground", lambda progress: reader.extract(self.cloud, self.region, folder, GROUND, progress)
            )
            job = {"kind": "ground", "transform": transform}
            if self.result:
                # The floors tell where the building is.
                job["floors"] = [
                    {"elevation": storey["elevation"], "outline": area}
                    for storey in self.result["storeys"] for area in storey["floors"]
                ]
            jobs.write_json(os.path.join(folder, "job.json"), job)
            jobs.run_engine(folder, module="pc2rvt.ground")
        finally:
            if os.path.isfile(os.path.join(folder, "points.f32")):
                os.remove(os.path.join(folder, "points.f32"))
        ground = decimals(jobs.read_json(os.path.join(folder, "ground.json")))
        outcome.pages.append(("Ground", os.path.join(folder, "ground.html")))
        name = sorted(types)[0]
        outcome.lines += toposolids.create_toposolids(self.doc, ground, types[name]) + ground["notes"]
        outcome.checks.append("The toposolid type is {}. The ground under the building is assumed.".format(name))
        jobs.write_report(folder, outcome.lines)

    def trees(self, outcome):
        section = self.view.GetSectionBox() if self.cropped else None
        found = self._reading(
            "Finding trees",
            lambda progress: self.trees_library.AutomaticTrees.Run(self.doc, self.cloud, section, self.doubtful, progress),
        )
        placed, known, doubtful = list(found)
        outcome.lines.append("Placed {}.".format(counted(placed, "tree")))
        if known:
            outcome.lines.append("{} in the model already.".format(counted(known, "other was", "others were")))
        self._doubts(outcome, doubtful, "Find trees")

    def finishes(self, outcome):
        colours, blue_first = colours_of(self.doc, self.cloud)
        if not colours:
            raise ValueError("The point cloud has no colour, so there are no finishes to read.")
        # Only what came from the scan. Nobody is there to say if other elements should be painted.
        elements = [e for e in finishes.paintable(self.doc) if _comment_of(e).startswith((MARK, "Survey drawing"))]
        surfaces, _ = finishes.list_surfaces(self.doc, elements)
        patches = make_patches(surfaces, COARSE, contains=self.inside)
        if not patches:
            outcome.lines.append("There are no walls, floors, ceilings or roofs from the scan to paint.")
            return
        kept = sorted(set(patch["surface"] for patch in patches))
        surfaces = [surfaces[k] for k in kept]
        for patch in patches:
            patch["surface"] = kept.index(patch["surface"])
        folder = jobs.new_job()
        points, path = os.path.join(folder, "patches.bin"), os.path.join(folder, "finishes.json")
        job = {
            "document": self.key, "swapped": blue_first, "surfaces": surfaces,
            "materials": sorted(material.Name for material in finishes.others(self.doc)),
        }
        try:
            for stage, title in (("look", "Reading colours"), ("sort", "Reading patterns")):
                if stage == "sort":
                    seen = jobs.read_json(os.path.join(folder, "looked.json"))["windows"]
                    patches = make_patches(surfaces, FINE, windows=seen, contains=self.inside)
                    if not patches:
                        raise ValueError("The scan shows too little of these faces to tell their finishes.")
                transform = self._reading(title, lambda progress: read_patches(self.cloud, patches, folder, progress))
                job.update(stage=stage, transform=transform, patches=patches)
                jobs.write_json(path, job)
                jobs.run_engine(folder, module="pc2rvt.finishes")
        finally:
            if os.path.isfile(points):
                os.remove(points)
        checked = decimals(jobs.read_json(os.path.join(folder, "finish-list.json")))
        if self.doubtful:
            # Paint that somebody else put there stays, however clear the finish is.
            painted = set(surface["id"] for surface in surfaces if surface["painted"])
            unclear = [face for face in checked["faces"] if not face["use"] and face["id"] not in painted]
            for face in unclear:
                face["use"] = True
            if unclear:
                jobs.write_json(os.path.join(folder, "finish-checked.json"), checked)
                outcome.checks.append("Painted although unclear: {}.".format(", ".join(face["label"] for face in unclear)))
        left = sum(not face["use"] for face in checked["faces"])
        if left < len(checked["faces"]):
            outcome.lines += finishes.paint_all(self.doc, folder, checked, decimals(surfaces), TEXTURES)
        else:
            outcome.lines.append("No face shows its finish clearly enough.")
        outcome.checks.append(
            "The names of the materials are guesses{}. To correct them, click Scanned finishes, then Open the list again.".format(
                ", and {} not painted".format(counted(left, "face was", "faces were")) if left else "")
        )
        jobs.write_report(folder, outcome.lines)


def run(conversion, keys, ask, notes=()):
    """Run the steps with these keys and write the report. Returns (path of its page, outcomes).

    ask(outcome) tells after a cancelled step whether to go on with the others. The page is written
    again after every step, so that it is there even if Revit does not get to the end.
    """
    outcomes = [Outcome(key, title) for key, title, _ in STEPS if key in keys]
    folder = jobs.new_job()
    page = os.path.join(folder, "automatic.html")

    def address(path):
        return "../{}/{}".format(os.path.basename(os.path.dirname(path)), os.path.basename(path))

    def write(finished=False):
        shown = []
        for outcome in outcomes:
            copy = Outcome(outcome.key, outcome.title)
            copy.__dict__.update(outcome.__dict__, pages=[(title, address(path)) for title, path in outcome.pages])
            shown.append(copy)
        jobs.write_text(page, make_page(conversion.doc.Title, shown, finished, notes))

    def action(number, key):
        def act(outcome):
            conversion.place = "Step {} of {}. ".format(number, len(outcomes))
            getattr(conversion, key)(outcome)

        return act

    actions = dict((o.key, action(number, o.key)) for number, o in enumerate(outcomes, 1))
    try:
        with Quiet(conversion.app) as conversion.quiet:
            run_steps(outcomes, actions, write, time.time, ask)
    finally:
        conversion.close()
    write(True)
    jobs.write_report(folder, as_text(outcomes))
    return page, outcomes
