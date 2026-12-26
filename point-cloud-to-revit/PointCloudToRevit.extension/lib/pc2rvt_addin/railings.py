"""Makes rail profiles, rail types and a railing type from a handrail found in the scan."""
from __future__ import division

import os

import clr
from Autodesk.Revit import DB
from Autodesk.Revit.DB import Architecture as arch
from System.IO import Directory, SearchOption

from pc2rvt_addin import FEET
from pc2rvt_addin.plan import unused_name
from pc2rvt_addin.railing_plan import (
    bottom_rail,
    profile_name,
    profile_parts,
    rail_roles,
    set_out,
    size_text,
    support_layout,
    tidy,
    type_name,
)

TEMPLATES = ("profile-rail", "profile - rail", "metric profile", "profile")  # best first
CLOSE = 0.0005  # metres that a rail may lie off its height
NOTHING = DB.ElementId.InvalidElementId


def find_template(app):
    """The family template for rail profiles that came with Revit, or None."""
    home = app.FamilyTemplatePath
    if not home or not Directory.Exists(home):
        return None
    found = []
    for path in Directory.GetFiles(home, "*.rft", SearchOption.AllDirectories):
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        for rank, wanted in enumerate(TEMPLATES):
            # "Profile" alone must match completely, or it would find mullions and stair nosings.
            if stem == wanted or (rank < 2 and stem.endswith(wanted)):
                found.append((rank, path))
                break
    return min(found)[1] if found else None


def _name(element):
    return element.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def _types(doc, kind):
    return list(DB.FilteredElementCollector(doc).OfClass(clr.GetClrType(kind)))


def _curve(part, plane_z):
    start, middle, end = [p and DB.XYZ(p[0] / FEET, p[1] / FEET, plane_z) for p in part]
    return DB.Line.CreateBound(start, end) if middle is None else DB.Arc.Create(start, end, middle)


def _draw(family, parts):
    """Draw the outline in the view that the template has for it."""
    views = [v for v in DB.FilteredElementCollector(family).OfClass(clr.GetClrType(DB.View)) if not v.IsTemplate]
    views.sort(key=lambda v: not isinstance(v, DB.ViewPlan))
    error = None
    for view in views:
        step = DB.SubTransaction(family)
        step.Start()
        try:
            for part in parts:
                family.FamilyCreate.NewDetailCurve(view, _curve(part, view.Origin.Z if view.Origin else 0.0))
            step.Commit()
            return
        except Exception as problem:
            step.RollBack()
            error = problem
    raise ValueError("The profile could not be drawn in this template. {}".format(error or ""))


def write_profile(app, template, rail, name, folder, lift):
    """Draw the profile in a new family and save it. Returns the path."""
    family = app.NewFamilyDocument(template)
    try:
        transaction = DB.Transaction(family, "Draw profile")
        transaction.Start()
        try:
            _draw(family, profile_parts(rail, lift))
            usage = family.OwnerFamily.get_Parameter(DB.BuiltInParameter.FAM_PROFILE_USAGE)
            if usage is not None and not usage.IsReadOnly:
                usage.Set(int(DB.ProfileFamilyUsage.Railing))
        except Exception:
            transaction.RollBack()
            raise
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Revit did not accept the outline of the profile.")
        path = os.path.join(folder, name + ".rfa")
        options = DB.SaveAsOptions()
        options.OverwriteExistingFile = True
        family.SaveAs(path, options)
    finally:
        family.Close(False)
    return path


def _families(doc):
    return dict((f.Name, f) for f in _types(doc, DB.Family))


def _symbol(doc, family):
    symbol = doc.GetElement(list(family.GetFamilySymbolIds())[0])
    if not symbol.IsActive:
        symbol.Activate()
    return symbol.Id


def _load(doc, path):
    loaded = clr.Reference[DB.Family]()
    if not doc.LoadFamily(path, loaded):
        raise ValueError("Revit did not load the profile {}.".format(os.path.basename(path)))
    return _symbol(doc, loaded.Value)


def _copy(doc, kind, name):
    """A copy of any type of this kind under a new name, or None if the model has none."""
    present = _types(doc, kind)
    if not present:
        return None
    return present[0].Duplicate(unused_name(name, [_name(t) for t in present]))


def _attempt(doc, action):
    """Do something that Revit may refuse, without leaving half of it behind. True if it worked."""
    step = DB.SubTransaction(doc)
    step.Start()
    try:
        action()
        step.Commit()
        return True
    except Exception:
        step.RollBack()
        return False


def _set(owner, name, value):
    """Set a property that this version or type may not allow."""
    try:
        setattr(owner, name, value)
        return True
    except Exception:
        return False


def _plain_ends(rail_type):
    """No extensions, because the scan of one straight piece does not tell what they look like."""
    none = getattr(arch.RailExtensionStyle, "None")
    for end in ("StartOrBottom", "EndOrTop"):
        _set(rail_type, end + "ExtensionStyle", none)
        _set(rail_type, end + "ExtensionLength", 0.0)


def _set_length(element, names, metres):
    for name in names:
        parameter = element.LookupParameter(name)
        if parameter is not None and not parameter.IsReadOnly and parameter.StorageType == DB.StorageType.Double:
            return bool(parameter.Set(metres / FEET))
    return False


def _upright_types(doc, part, name):
    """Types made to the measured size, one for each loaded baluster or post family that allows it."""
    symbols = DB.FilteredElementCollector(doc).OfClass(clr.GetClrType(DB.FamilySymbol)).OfCategory(
        DB.BuiltInCategory.OST_StairsRailingBaluster
    )
    seen = set()
    for symbol in list(symbols):
        if symbol.FamilyName in seen or "panel" in symbol.FamilyName.lower():
            continue
        seen.add(symbol.FamilyName)
        for other in symbol.Family.GetFamilySymbolIds():
            if _name(doc.GetElement(other)) == name:
                yield other
                break
        else:
            made = []

            def size():
                copy = symbol.Duplicate(name)
                if part["shape"] == "round":
                    fits = _set_length(copy, ("Diameter",), part["width"]) or _set_length(
                        copy, ("Radius",), part["width"] / 2
                    )
                else:
                    if copy.LookupParameter("Diameter") is not None:
                        raise ValueError("This family is round.")
                    fits = _set_length(copy, ("Width",), part["width"])
                    square = abs(part["width"] - part["depth"]) < 0.2 * part["width"]
                    fits = fits and (_set_length(copy, ("Depth", "Thickness"), part["depth"]) or square)
                if not fits:
                    raise ValueError("This family has no size to set.")
                copy.Activate()
                made.append(copy.Id)

            if _attempt(doc, size):
                yield made[0]


def _use_family(doc, infos_of, part, title, report):
    """Give balusters or posts a family of the measured size. False if none is loaded.

    infos_of returns them. They are asked for again each time, because what Revit handed out
    before a step was undone is no longer valid.
    """
    name = "{} ({})".format(size_text(part, "depth"), "assumed" if part.get("assumed") else "scan")
    for symbol in _upright_types(doc, part, name):

        def assign():
            for info in infos_of():
                info.BalusterFamilyId = symbol

        if _attempt(doc, assign):
            return True
    report.append(
        "No {} baluster or post family with a size to set is loaded, so the {} keep the family of the "
        "copied type. Load one and pick it under Baluster Placement. Scanned size: {}.".format(
            "round" if part["shape"] == "round" else "square", title, size_text(part, "depth")
        )
    )
    return False


def _hide(infos):
    return all([_set(info, "BalusterFamilyId", NOTHING) for info in infos])


def _end_posts(placement):
    posts = placement.PostPattern
    return [posts.StartPost, posts.CornerPost, posts.EndPost]


def _place_uprights(doc, railing, result, others, report):
    """Set out posts and balusters in the type."""
    placement = railing.BalusterPlacement
    pattern = placement.BalusterPattern
    placement.UseBalusterPerTreadOnStairs = False
    steps, end_posts = set_out(result)
    low = (result["low_wall"] or 0.0) / FEET
    if end_posts:
        for info in _end_posts(placement):
            info.BaseReferenceName = arch.BalusterInfo.GetReferenceNameForHost()
            info.TopReferenceName = arch.BalusterInfo.GetReferenceNameForTopRail()
            info.BaseOffset, info.TopOffset, info.Offset = low, 0.0, result["posts"]["offset"] / FEET
    for index in range(pattern.GetBalusterCount() - 1, 0, -1):
        pattern.RemoveBaluster(index)
    if not steps:
        if not _hide([pattern.GetBaluster(0)]):
            report.append("Revit kept a baluster in the type. Set it to None under Baluster Placement.")
    else:
        for _ in range(len(steps) - 1):
            pattern.DuplicateBaluster(0)
        infos = [pattern.GetBaluster(k) for k in range(len(steps))]
        host, above = arch.BalusterInfo.GetReferenceNameForHost(), arch.BalusterInfo.GetReferenceNameForTopRail()
        stands_on = bottom_rail(others)
        for number, (info, (what, distance)) in enumerate(zip(infos, steps), 1):
            info.Name = "{} {}".format(what.capitalize(), number)
            info.DistanceFromPreviousOrSpace = distance / FEET
            info.BaseReferenceName = host
            if what == "baluster" and stands_on is not None:
                info.BaseReferenceName = stands_on["name"]
            info.TopReferenceName = above
            part = result["posts"] if what == "post" else result["balusters"]
            info.TopOffset = 0.0
            # On a low wall they start at its top. The railing line itself lies on the floor.
            info.BaseOffset = low if info.BaseReferenceName == host else 0.0
            info.Offset = part["offset"] / FEET
        pattern.EndSpace = 0.0
        pattern.DistributionJustification = arch.PatternJustification.SpreadPatternToFit

    def uprights(what):
        placement = railing.BalusterPlacement
        found = [placement.BalusterPattern.GetBaluster(k) for k, step in enumerate(steps) if step[0] == what]
        return found + (_end_posts(placement) if what == "post" and end_posts else [])

    # Before the families, because undoing a step would make what is held here invalid.
    if not end_posts and not _hide(_end_posts(placement)):
        report.append("Revit kept the end posts of the copied type. Set them to None under Baluster Placement.")
    for what, key in (("baluster", "balusters"), ("post", "posts")):
        if uprights(what):
            _use_family(doc, lambda: uprights(what), result[key], key, report)


def _supports(doc, rail_type, rail, has_posts, report):
    """Give a handrail its brackets, at the scanned spacing. The size of the bracket is that of its family."""
    symbols = DB.FilteredElementCollector(doc).OfClass(clr.GetClrType(DB.FamilySymbol)).OfCategory(
        DB.BuiltInCategory.OST_RailingSupport
    )
    # What the copied type has is sure to fit, so it comes first.
    choices = [rail_type.SupportTypeId] + [symbol.Id for symbol in symbols]
    layout, distance, seen = support_layout(rail, has_posts)

    for symbol in choices:
        if symbol is None or symbol == NOTHING:
            continue

        def assign():
            rail_type.SupportTypeId = symbol
            if layout == "posts":
                rail_type.SupportLayout = arch.RailSupportsLayout.AlignWithRailingPosts
            else:
                rail_type.SupportLayout = arch.RailSupportsLayout.FixedDistance
                rail_type.SupportSpacing = distance / FEET
                rail_type.SupportJustification = arch.RailSupportJustification.Center

        if _attempt(doc, assign):
            where = "at the posts" if layout == "posts" else "every {:.0f} mm".format(distance * 1000)
            line = "Brackets {}, family \"{}\".".format(where, doc.GetElement(symbol).FamilyName)
            if not seen:
                line += " This spacing is assumed, because the scan does not show it."
            report.append(line)
            return
    report.append(
        "The handrail has no brackets, because no handrail support family is loaded that Revit accepts. Load one and "
        "pick it under Supports in the handrail type. Spacing: {}.".format(
            "at the posts" if layout == "posts" else "{:.0f} mm".format(distance * 1000)
        )
    )


def _add_handrail(doc, railing, rail, profile, place, wall, has_posts, name, report):
    """Handrail 1 or 2 of the railing type."""
    made = _copy(doc, arch.HandRailType, name)
    if made is None:
        raise ValueError("This model has no handrail type to copy.")
    made.ProfileId = profile
    made.Height = rail["top"] / FEET
    gap = rail["clearance"] if wall else abs(rail["offset"]) - rail["width"] / 2
    made.HandClearance = max(gap, 0.0) / FEET
    _plain_ends(made)
    _supports(doc, made, rail, has_posts, report)
    setattr(railing, place + "HandrailType", made.Id)
    left = rail["offset"] > 0
    if wall:
        left = wall["side"] == "right"  # the railing line lies on the wall
    side = arch.HandRailPosition.Left if left else arch.HandRailPosition.Right
    _set(railing, place + "HandRailPosition", side)


def _no_handrail(railing, place):
    return _set(railing, place + "HandrailType", NOTHING)


def _without_top(doc, railing):
    """Switch the top rail off. False if Revit does not allow it."""

    def switch():
        parameter = railing.get_Parameter(DB.BuiltInParameter.RAILING_SYSTEM_HAS_TOP_RAIL)
        if parameter is not None and not parameter.IsReadOnly:
            parameter.Set(0)
        else:
            railing.TopRailType = NOTHING

    return _attempt(doc, switch)


def _make_type(doc, result, profiles, report):
    """The railing type and everything it uses. profiles holds the profile id of each rail."""
    name = type_name(result)
    railing = _copy(doc, arch.RailingType, name)
    if railing is None:
        raise ValueError("This model has no railing type to copy. Load one from a Revit template first.")
    name = _name(railing)
    top, hands, others = rail_roles(result)
    structure = railing.RailStructure
    for index in range(structure.GetNonContinuousRailCount() - 1, -1, -1):
        structure.RemoveNonContinuousRail(index)

    wall = result["wall"] if result["kind"] == "wall" else None
    if wall:
        added = []

        def on_the_wall():
            for place, rail in zip(("Primary", "Secondary"), hands):
                _add_handrail(doc, railing, rail, profiles[id(rail)], place, wall, False, name, added)

        if _without_top(doc, railing) and _attempt(doc, on_the_wall):
            report.extend(added)
        else:
            # A top rail always works, and stays at the right height.
            report.append(
                "Revit did not accept a handrail without a top rail, so the handrail is the top rail of this type. "
                "Draw the railing line at the middle of the handrail, {:.0f} mm from the wall. A top rail has no brackets, so place them by hand.".format(
                    (hands[0]["clearance"] + hands[0]["width"] / 2) * 1000
                )
            )
            parameter = railing.get_Parameter(DB.BuiltInParameter.RAILING_SYSTEM_HAS_TOP_RAIL)
            if parameter is not None and not parameter.IsReadOnly:
                parameter.Set(1)
            top, others, hands = hands[0], hands[1:] + others, []
    if top is not None:
        top_type = _copy(doc, arch.TopRailType, name)
        if top_type is None:
            raise ValueError("This model has no top rail type to copy.")
        top_type.ProfileId = profiles[id(top)]
        _plain_ends(top_type)
        railing.TopRailType = top_type.Id
        railing.TopRailHeight = top["top"] / FEET
    structure = railing.RailStructure
    for number, rail in enumerate(others, 1):
        rail["name"] = "Rail {}".format(number)
        structure.AddNonContinuousRail(rail["name"], rail["top"] / FEET, rail["offset"] / FEET)
        structure.GetNonContinuousRail(structure.GetNonContinuousRailCount() - 1).ProfileId = profiles[id(rail)]
    if not wall:
        for place, rail in zip(("Primary", "Secondary"), hands):

            added = []

            def beside():
                _add_handrail(doc, railing, rail, profiles[id(rail)], place, None, bool(result["posts"]), name, added)

            if _attempt(doc, beside):
                report.extend(added)
            else:
                report.append("Revit did not accept the handrail at {:.0f} mm.".format(rail["top"] * 1000))
    for place in ("Primary", "Secondary")[len(hands):]:
        _no_handrail(railing, place)
    _place_uprights(doc, railing, result, others, report)
    if result["low_wall"]:
        report.append(
            "The low wall under the railing, {:.0f} mm high, is not part of the type. Heights are from the floor.".format(
                result["low_wall"] * 1000
            )
        )
    comment = railing.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_COMMENTS)
    if comment is not None and not comment.IsReadOnly:
        comment.Set("From point cloud, {:.0f}% of the rail surface scanned".format(result["rails"][0]["seen"] * 100))
    return railing


def _measured_top(doc, railing_type):
    """Height in metres at which Revit puts the highest rail of this type, from a railing drawn for a moment.

    None if Revit does not draw it.
    """
    levels = _types(doc, DB.Level)
    if not levels:
        return None
    transaction = DB.Transaction(doc, "Try the railing type")
    transaction.Start()
    try:
        z = levels[0].ProjectElevation
        path = DB.CurveLoop()
        path.Append(DB.Line.CreateBound(DB.XYZ(0, 0, z), DB.XYZ(3 / FEET, 0, z)))
        railing = arch.Railing.Create(doc, path, railing_type.Id, levels[0].Id)
        doc.Regenerate()
        tops = []
        for rail in [railing.TopRail] + list(railing.GetHandRails()):
            rail = doc.GetElement(rail) if rail != NOTHING else None
            box = rail.get_BoundingBox(None) if rail is not None else None
            if box is not None:
                tops.append((box.Max.Z - z) * FEET)
        return max(tops) if tops else None
    except Exception:
        return None
    finally:
        transaction.RollBack()


def _build(doc, app, template, result, folder, lift, report):
    """Everything in one transaction group, which is left open. Returns (group, railing type)."""
    present = _families(doc)
    paths, ready, taken = {}, {}, set(present)
    for rail in result["rails"]:
        name = profile_name(rail)
        if rail["shape"] != "traced" and (name in present or name in ready):
            ready.setdefault(name, None)
            paths[id(rail)] = name
            continue
        name = unused_name(name, taken)
        taken.add(name)
        # Families have to be saved before anything is opened in the model.
        ready[name] = write_profile(app, template, rail, name, folder, lift)
        paths[id(rail)] = name
    group = DB.TransactionGroup(doc, "Create handrail type")
    group.Start()
    transaction = DB.Transaction(doc, "Create handrail type")
    transaction.Start()
    try:
        symbols = dict(
            (name, _load(doc, path) if path else _symbol(doc, present[name])) for name, path in ready.items()
        )
        railing = _make_type(doc, result, dict((key, symbols[name]) for key, name in paths.items()), report)
        status = transaction.Commit()
    except Exception:
        transaction.RollBack()
        group.RollBack()
        raise
    if status != DB.TransactionStatus.Committed:
        group.RollBack()
        raise ValueError("Revit did not accept the changes, so nothing was created.")
    return group, railing


def create(doc, template, result, folder):
    """Create the profiles and the railing type as one step to undo. Returns lines for a report."""
    result = tidy(result)
    app = doc.Application
    wanted = max(rail["top"] for rail in result["rails"])
    report = []
    group, railing = _build(doc, app, template, result, folder, 0.0, report)
    top = _measured_top(doc, railing)
    if top is not None and CLOSE < abs(top - wanted) < 0.3:
        # Templates differ in where they expect the top of the rail. Draw it again, moved by the difference.
        group.RollBack()
        report = []
        group, railing = _build(doc, app, template, result, folder, wanted - top, report)
        top = _measured_top(doc, railing)
    name = _name(railing)
    group.Assimilate()
    lines = ["Created the railing type \"{}\".".format(name)]
    lines += ["Profile: {}".format(p) for p in sorted(set(profile_name(rail) for rail in result["rails"]))]
    if top is None:
        lines.append("Revit could not draw a test railing with it. Draw one and check it.")
    elif abs(top - wanted) > CLOSE:
        lines.append(
            "In a test railing the top came out at {:.0f} mm instead of {:.0f} mm. Check the profile.".format(
                top * 1000, wanted * 1000
            )
        )
    else:
        lines.append("Checked with a test railing: the top is at {:.0f} mm.".format(top * 1000))
    return lines + report
