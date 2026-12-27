# -*- coding: utf-8 -*-
"""Creates Revit stairs from the flights and landings that the engine found."""
from __future__ import division

import math

from Autodesk.Revit import DB
from Autodesk.Revit.DB.Architecture import (
    Railing,
    RailingPlacementPosition,
    RailingType,
    StairsLanding,
    StairsRun,
    StairsRunJustification,
    StairsType,
)
from System.Collections.Generic import List

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import clean_loop, unused_name
from pc2rvt_addin.roofs import _CatchFailures as CatchFailures
from pc2rvt_addin.roofs import in_transaction
from pc2rvt_addin.stair_plan import choose_levels, is_regular, off_place, outline_of, run_line, usual_going

CLOSE = 0.001 / FEET
PLACE = 0.06  # metres that a run may be off before it is sketched instead
SUFFIX = " (scan)"


def _name(element_type):
    return element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def _types(doc, kind):
    """Types of a kind by name, with the family name in front where a name is used twice."""
    found = list(DB.FilteredElementCollector(doc).OfClass(kind))
    names = [_name(t) for t in found]
    return dict(
        (name if names.count(name) == 1 else "{}: {}".format(t.FamilyName, name), t) for name, t in zip(names, found)
    )


def stairs_types(doc):
    return _types(doc, StairsType)


def railing_types(doc):
    return _types(doc, RailingType)


def _fitting_type(doc, chosen, rise, going, width):
    """The chosen type if its limits allow the scanned steps, or else a copy with wider limits."""

    def allows(item):
        return item.MaxRiserHeight >= rise - CLOSE and item.MinTreadDepth <= going + CLOSE

    if allows(chosen):
        return chosen
    name = _name(chosen)
    name = name if name.endswith(SUFFIX) else name + SUFFIX
    same = [
        t for t in DB.FilteredElementCollector(doc).OfClass(StairsType)
        if _name(t).startswith(name) and t.FamilyName == chosen.FamilyName
    ]
    for item in same:
        if allows(item):
            return item

    def action():
        copy = chosen.Duplicate(unused_name(name, [_name(t) for t in same]))
        copy.MaxRiserHeight = max(copy.MaxRiserHeight, rise + 0.001 / FEET)
        copy.MinTreadDepth = min(copy.MinTreadDepth, going - 0.001 / FEET)
        copy.MinRunWidth = min(copy.MinRunWidth, width)
        return copy

    return in_transaction(doc, "Make stair type", action)


def _point(place, z):
    return DB.XYZ(place[0] / FEET, place[1] / FEET, z)


def _curves(items):
    curves = List[DB.Curve]()
    for item in items:
        curves.Add(item)
    return curves


def _chain(points, z):
    points = [_point(p, z) for p in points]
    return [DB.Line.CreateBound(a, b) for a, b in zip(points, points[1:])]


def _arc(flight, radius, z):
    start, turn = flight["start"], flight["turn"]
    low, high = min(start, start + turn), max(start, start + turn)
    return DB.Arc.Create(_point(flight["centre"], z), radius / FEET, low, high, DB.XYZ.BasisX, DB.XYZ.BasisY)


def _sketched_run(doc, stairs, flight, base, rise):
    """A run drawn riser by riser. It fits any shape, but is edited by its sketch."""
    lines = flight["lines"]
    if flight["kind"] == "curved":
        inner, outer = flight["inner"], flight["outer"]
        sides = [_arc(flight, inner, base), _arc(flight, outer, base)]
        path = [_arc(flight, (inner + outer) / 2, base)]
    else:
        left = flight.get("left") or [lines[0][0], lines[-1][0]]
        right = flight.get("right") or [lines[0][1], lines[-1][1]]
        sides = _chain(left, base) + _chain(right, base)
        middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in lines]
        path = _chain(middles if flight["kind"] == "winding" else [middles[0], middles[-1]], base)
    risers = [DB.Line.CreateBound(_point(a, base), _point(b, base)) for a, b in lines]
    return StairsRun.CreateSketchedRun(
        doc, stairs.Id, flight["first"] * rise, _curves(sides), _curves(risers), _curves(path)
    )


def _regular_run(doc, stairs, flight, going, base, rise):
    """Revit's own straight or spiral run. Raises ValueError if it comes out differently."""
    z = base + flight["first"] * rise
    if flight["kind"] == "straight":
        start, end = run_line(flight, going)
        path = DB.Line.CreateBound(_point(start, z), _point(end, z))
        run = StairsRun.CreateStraightRun(doc, stairs.Id, path, StairsRunJustification.Center)
    else:
        run = StairsRun.CreateSpiralRun(
            doc,
            stairs.Id,
            _point(flight["centre"], z),
            (flight["inner"] + flight["outer"]) / 2 / FEET,
            flight["start"],
            abs(flight["turn"]),
            flight["turn"] < 0,
            StairsRunJustification.Center,
        )
    run.ActualRunWidth = flight["width"] / FEET
    if not run.BeginsWithRiser:
        run.BeginsWithRiser = True
    if not run.EndsWithRiser:
        run.EndsWithRiser = True
    doc.Regenerate()
    if run.ActualRisersNumber != flight["risers"]:
        run.TopElevation = (flight["first"] + flight["risers"]) * rise
        doc.Regenerate()
    if run.ActualRisersNumber != flight["risers"]:
        raise ValueError("Revit made {} risers.".format(run.ActualRisersNumber))
    if flight["kind"] == "straight":
        made = [curve.GetEndPoint(0) for curve in run.GetFootprintBoundary()]
        if off_place(outline_of(flight), [(p.X * FEET, p.Y * FEET) for p in made]) > PLACE:
            raise ValueError("Revit put the run in another place.")
    return run


def _attempt(doc, action):
    """Run action, and take back what it did if it fails."""
    part = DB.SubTransaction(doc)
    part.Start()
    try:
        made = action()
    except Exception:
        part.RollBack()
        raise
    part.Commit()
    return made


def _add_run(doc, stairs, flight, going, base, rise):
    """(run, whether it had to be sketched)."""
    if is_regular(flight, going):
        try:
            return _attempt(doc, lambda: _regular_run(doc, stairs, flight, going, base, rise)), False
        except Exception:
            pass
    return _attempt(doc, lambda: _sketched_run(doc, stairs, flight, base, rise)), True


def _add_landing(doc, stairs, landing, before, after, base, rise):
    """A landing with the scanned outline, or else Revit's own between the two runs."""

    def sketched():
        points = clean_loop(landing["outline"], doc.Application.ShortCurveTolerance * FEET)
        if points is None:
            raise ValueError("Its outline is too small.")
        loop = DB.CurveLoop()
        for line in _chain(points + points[:1], base):
            loop.Append(line)
        return StairsLanding.CreateSketchedLanding(doc, stairs.Id, loop, landing["step"] * rise)

    try:
        _attempt(doc, sketched)
        return None
    except Exception as error:
        try:
            _attempt(doc, lambda: StairsLanding.CreateAutomaticLanding(doc, before.Id, after.Id))
            return "The landing has Revit's own shape, because it refused the scanned one."
        except Exception:
            return "The landing at riser {:.0f} could not be made. Add it by hand. {}".format(landing["step"], error)


def _set(element, parameter, value):
    found = element.get_Parameter(parameter)
    if found is None or not found.Set(value):
        raise ValueError("Revit did not accept the height of the stair.")


def _fill(doc, stairs, found, stairs_type, levels, tied):
    """Everything inside the edit mode of one stair. Returns report lines."""
    foot, head = levels
    base, top = found["base"] / FEET, found["top"] / FEET
    rise, going = (top - base) / found["risers"], usual_going(found)
    parameters = DB.BuiltInParameter
    stairs.ChangeTypeId(stairs_type.Id)
    _set(stairs, parameters.STAIRS_BASE_OFFSET, base - foot.ProjectElevation)
    if tied:
        _set(stairs, parameters.STAIRS_TOP_OFFSET, top - head.ProjectElevation)
    else:
        _set(stairs, parameters.STAIRS_TOP_LEVEL_PARAM, DB.ElementId.InvalidElementId)
        stairs.Height = top - base
    stairs.DesiredRisersNumber = int(found["risers"])
    stairs.ActualTreadDepth = going / FEET
    doc.Regenerate()
    if abs(stairs.Height - (top - base)) > CLOSE or abs(stairs.ActualRiserHeight - rise) > CLOSE:
        raise ValueError("Revit gave the stair another height than the scan.")

    report, runs = [], []
    for number, flight in enumerate(found["flights"], 1):
        run, sketched = _add_run(doc, stairs, flight, going, base, rise)
        runs.append(run)
        if sketched and flight["kind"] != "winding":
            report.append("Flight {} is a sketched run, because Revit's own would not fit the scan.".format(number))
    for number, landing in enumerate(found["landings"]):
        line = _add_landing(doc, stairs, landing, runs[number], runs[number + 1], base, rise)
        if line:
            report.append(line)
    comments = stairs.get_Parameter(parameters.ALL_MODEL_INSTANCE_COMMENTS)
    if comments and not comments.IsReadOnly:
        comments.Set("Point cloud: riser {:.0f} mm, going {:.0f} mm".format(found["rise"] * 1000, going * 1000))
    return report


def _create(doc, found, chosen):
    """One stair. Returns (its id, report lines)."""
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    foot, head, tied = choose_levels(
        found["base"], found["top"], [level.ProjectElevation * FEET for level in levels]
    )
    width = min(flight["width"] for flight in found["flights"])
    stairs_type = _fitting_type(doc, chosen, found["rise"] / FEET, usual_going(found) / FEET, width / FEET)
    scope = DB.StairsEditScope(doc, "Create stair from point cloud")
    stairs_id = scope.Start(levels[foot].Id, levels[head].Id)
    caught = CatchFailures()
    try:
        stairs = doc.GetElement(stairs_id)
        report = in_transaction(
            doc,
            "Create stair",
            lambda: _fill(doc, stairs, found, stairs_type, (levels[foot], levels[head]), tied),
        )
        scope.Commit(caught)
    except Exception:
        if scope.IsActive:
            scope.Cancel()
        raise
    stairs = doc.GetElement(stairs_id)
    if stairs is None:
        raise ValueError(" ".join(caught.errors) or "Revit did not accept it.")
    if stairs.ActualRisersNumber != found["risers"]:
        report.append(
            "It has {} risers, but the scan shows {:.0f}. Check it.".format(stairs.ActualRisersNumber, found["risers"])
        )
    if not tied:
        report.append("No level lies near its top, so it has a height of its own.")
    return stairs_id, report


def create_stairs(doc, chosen, stairs_type, railing_type=None):
    """Create the stairs, given as {label: stair}. Returns a list of report lines.

    Revit closes the edit mode of a stair only outside other steps, so each stair is a
    step to undo, and its railing another.
    """
    report, count = [], 0
    for label in sorted(chosen, key=lambda text: int(text.split(":")[0].split()[-1])):
        try:
            stairs_id, lines = _create(doc, chosen[label], stairs_type)
        except Exception as error:
            report.append("{}. Could not be created. {}".format(label, error))
            continue
        count += 1
        report.append("{}.".format(label))
        report += ["  " + line for line in lines + chosen[label]["notes"]]
        if railing_type is None:
            continue
        try:
            in_transaction(
                doc,
                "Add stair railing",
                lambda: Railing.Create(doc, stairs_id, railing_type.Id, RailingPlacementPosition.Treads),
            )
        except Exception as error:
            report.append("  The railing could not be added. {}".format(error))
    report.insert(0, "Created {} stair{}.".format(count, "" if count == 1 else "s"))
    return report
