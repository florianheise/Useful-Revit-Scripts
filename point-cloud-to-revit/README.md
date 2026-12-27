# Point cloud to Revit

A pyRevit extension that turns a linked ReCap point cloud into native Revit floors, straight and curved walls, doors, windows, columns, ceilings, exterior soffits and roofs. It is a prototype for Revit 2027 and building scans.

**Detect, Mark up and Create have run in Revit on one house. Check what they make before you rely on it.** See [What has been tested](#what-has-been-tested).

## Install

1. Install [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) 7.1.0 or later. Its release notes cover Revit 2023 to 2027.
2. Install 64-bit [Python](https://www.python.org/downloads/) 3.10 or later.
3. Download this repository and run `install_engine.bat` in this folder. It installs numpy and scipy into `%LOCALAPPDATA%\PointCloudToRevit`, separate from any other Python.
4. In Revit, open pyRevit > Settings > Custom Extension Directories, add this folder (the one holding `PointCloudToRevit.extension`), then save and reload.

A **Point Cloud** tab appears.

## Use

1. Link the ReCap file (`.rcp` or `.rcs`).
2. Open a 3D view and set a section box around the area. Start with one or two storeys. Include the floor and the ceiling.
3. Click **Detect**. Choose whether to find the floor levels in the scan or use levels you have drawn in the model. It does not change the model. A plan of what it found opens in your browser.
4. If the plan has mistakes, click **Mark up** and correct them. See [Correct the plan](#correct-the-plan).
5. Click **Create**. It uses your marked-up version if there is one. Choose which walls to keep, your floor, door, window, ceiling and roof types, and how to handle levels. For doors and windows you can also cut plain openings, which needs no family. One undo removes everything. What Create reports is also saved as `create-report-….txt` in the job folder.

Create makes the wall types itself, in steps of 10 mm. They are named after their thickness, such as `Existing 110 mm`, and have one layer in a material called `Finish`. Types and a `Finish` material that are already there are used again. "Existing" is only in the name: the add-on does not set the phase of the walls.

**Jobs folder** opens the files of every Detect run. **Delete old jobs** clears them, after asking, and keeps the latest result of each model because Create uses it.

Each new element's Comments parameter records the measured thickness and, for walls, the confidence.

## Make a door type

**Door type** makes a loadable door family from one door in the scan.

1. Open a 3D view and set its section box around the door, up to 5 m long. Include the floor and at least 100 mm of wall on both sides and above. If the door stands open, include the whole leaf.
2. Click **Door type**. A page with the measured door over the scan opens in your browser. Check it.
3. In Revit, choose the measured size or the nearest Australian standard leaf size, and give the family a name.

It measures the width between the frame, the height, the leaf thickness, how far the leaf is set back, the architraves on both sides, one pane of glass, single or double leaves, the hinge side and the side it opens to. What the scan does not show is assumed, and the page and the report say so. Handles, panels and mouldings on the leaf, sidelights, fanlights and sliding doors are not made.

The family is built from Revit's own template, `Metric Door.rft`. If that is not installed, you are asked for it. The family is loaded into the model and saved in `%LOCALAPPDATA%\PointCloudToRevit\families`. Its width, height, architraves, leaf and materials are type parameters. The door opens to the exterior side of the family. After making it, the add-on tries another size and tells you if a part does not follow. You can choose the family for the doors in **Create**.

- Scan both sides of the door if you can. From one side, the wall thickness and often the leaf thickness stay unknown.
- A door that is seen only from the side it opens away from is narrowed by its door stops. 12 mm is added for each.
- An open leaf that hides the wall next to it makes the width up to 30 mm less exact.
- A closed door that is level with the wall and has no architrave cannot be measured from that side.

## Find lights, switches and power outlets

**Lights and power** searches the whole building, or one room, and places what it finds on the walls and ceilings of the model.

1. Run **Detect** and **Create** first. The search follows the walls and ceilings that Detect found, and the items are placed on the elements in the model.
2. To search one room, open a 3D view and set its section box around it. Without a section box everything is searched, which can take long.
3. Click **Lights and power**. A page opens in your browser with a plan and a picture of each item.
4. In Revit, tick the ones to place. Doubtful ones are not ticked. In the next list you can swap switches and outlets that were mixed up.
5. Choose one of your own face-based types for each kind, or let the add-on make simple families at the scanned size. They go into the categories Lighting Fixtures, Lighting Devices and Electrical Fixtures.

One undo removes them all. Running it again leaves out what is there already.

- **What it needs:** a plate stands only about 5 to 10 mm off the wall. The scan needs a point at least every 10 mm on the wall. The page says on how many wall faces the scan is too coarse or too uneven. Colour helps if the scan has it, but is not needed. Revit does not pass on the intensity of the laser.
- **Lights:** recessed downlights, round lights, panels, battens, and lights that hang from the ceiling. Hanging ones are always doubtful. Wall lights, lights on sloping ceilings and track lights are not found.
- **Smoke alarms, vents and hatches** can look like lights. What has the size of a smoke alarm is marked as doubtful.
- **Switch or outlet** is told from the height, from the distance to a door, and from whether the plate stands or lies. Single and double outlets have the same plate in Australia and are not told apart. Data and TV plates come out as outlets, and thermostats and intercoms as doubtful switches.
- Plates behind furniture, on curved walls, on tiles with deep joints, or touching a door frame are missed.
- The families are plain solids of the right size, without symbols for electrical plans or a light source.

## Paint the model with the scanned finishes

**Scanned finishes** reads the colours of the scan on the walls, floors, ceilings, roofs and columns of the model, makes a material for each finish and paints the faces with it.

1. Run **Create** first, or use elements that you drew yourself on the scan. Select some, or set a section box in a 3D view, to do only a part. Try one room first.
2. Click **Scanned finishes**. A page opens in your browser with every finish and the faces that have it.
3. Check the names, colours and patterns, and which faces to paint. Type the name of a material that is in the model already to use that one unchanged. **This is white** corrects all colours for the light in the scan. The page saves as you go.
4. In Revit, click **Paint the model**. One undo takes it all out again.

- **The scan needs colour** from the photos of the scanner.
- **Names are guesses:** bricks, blocks, tiles, ceiling grids, boards, cladding, corrugated metal and roof tiles are told from the steps of their pattern, and timber and carpet from colour and grain. No AI service or texture library is used.
- **What the materials hold:** the colour and a model pattern with the scanned steps for shaded views, and for patterned faces and floors a picture from the scan for realistic views. Things on the wall and changes in the light are taken out of the picture. The pictures are kept in `%LOCALAPPDATA%\PointCloudToRevit\textures`, which has to be copied along if the model is opened on another computer.
- **Types stay as they are.** Paint lies on the faces only. Revit does not paint the plain solids that stand for columns and for some roofs, so those are made again with the material in them. A round column gets one material.
- **One finish for each face.** Revit has no call that splits a face. Where a second colour covers 15% or more, the page says so. Use **Split Face** by hand and read the scan again: each part is then a face of its own.
- Faces with paint that this add-on did not make are listed, but not ticked. Faces that were hardly scanned, or on which no colour covers 60%, are not ticked either.
- Patterns at an angle to the walls, or with steps over about 600 mm, are not found. Stacked walls, curtain walls, reveals, doors and windows are left out.
- Colours come from photos in the light of the day of the scan. They are not good enough to match paint.

## Correct the plan

**Mark up** opens the plan in your browser, over a picture of the scan. Use a mouse, a pen or a finger. It saves as you go, and **Undo** takes any step back. The original result is kept.

- **Sketch walls:** draw roughly along a wall. It is straightened, moved onto the wall in the scan and given the thickness measured there. If only one face was scanned it gets the thickness you set. Hold Shift to keep it exactly where you draw it.
- **Paint** adds to a floor, ceiling or roof, or starts a new one. Edges near a wall face are drawn onto it.
- **Rub out** removes the walls, openings and columns you stroke across, or takes away part of a floor, ceiling or roof.
- **Select** moves things, changes sizes and heights, or deletes them.
- **Curves:** a curved stroke with Sketch walls gives a curved wall, and there is a tool to place one by its two ends and a point on it. Select a wall, or a side of an area, to bend it, set its radius or make it straight again.
- **Aerial picture:** see [Use an aerial picture for the roof](#use-an-aerial-picture-for-the-roof).
- There are also tools for straight walls, doors, windows, columns, holes, and areas drawn corner by corner.

The page runs on your own computer and sends nothing out. Doors, windows and columns sit on the walls and levels that Detect found. A level cannot be added on the page: draw it in Revit and run Detect with your own levels.

## Use an aerial picture for the roof

Where the scan shows little of the roof, a picture from above tells what kind of roof it is.

1. Click **Mark up**, then **Roofs**, and paste the picture with Ctrl+V. You can also drop a file on the page or choose one.
2. Line it up: click a roof corner in the picture and the same corner on the scan, then do the same with a second corner far from the first.
3. The roof is laid out by itself, which takes up to a minute. **Undo** brings back the old one, and **Lay out the roof as in the picture** does it again.

The picture only decides the layout: one connected roof or several separate ones, about where, and hips or gables. No measure is taken from it. Every roof that is tried stands on the walls that Detect found. Its gutters lie where the scanned slopes come down to them, or at the usual overhang, and pitch and height come from the scan. The one that looks most like the picture is used. If the present roof looks best, it stays.

The parts of the building between separate pitched roofs get a low roof at 3°, 200 mm above the ceilings. The scan does not show those, so check their height and fall. A separate gable roof is only used if one of its slopes was scanned. The layout can be no better than the walls: a step in the roof that no wall shows is not found. It needs a pitched roof from Detect to start with.

To set the edges yourself, click **Roof lines** and trace every one: gutters, ridges, hips and valleys. Lines join at their ends and on each other. Hold Shift to switch that off. Then click **Build roof**. Where the scan shows part of a slope, its pitch and height come from there. The other slopes get the same pitch and eaves height, and meet along the lines you drew. Corners can move by up to 500 mm to where the slopes really meet. Without any scanned slope, the pitch and height of the old roof are used.

Use a picture taken from straight above. Tall roofs lean outwards in ordinary aerial photos, so gutters fit better than ridges for lining up. The picture stays in the job folder on your computer and is not part of saved examples. Check that you may use it: Google's terms, for example, forbid making 3D models from its imagery.

## Use a survey drawing

If a survey (DWG) is linked into the model, Detect can use it where the scan has gaps.

1. Link the drawing where it belongs, on the point cloud. It must sit in this model, not in another linked Revit file.
2. Click **Detect** and choose the drawing.
3. Tick the layers that show the outline of the building or its walls, then the layers that show roof edges. Likely ones are ticked for you, and your choice is remembered for that drawing.

The scan always takes priority:

- **Position:** Detect compares the outline with the scanned walls and moves it by up to 1.5 m if that clearly fits better. It does this for its own use only and does not touch the link. A drawing that is turned, or that does not fit, is left out, and the preview says so.
- **Walls:** where the outline runs along the rooms and no wall was scanned, a wall is added on the lowest level. The outline is taken as its outside face. These walls have a confidence of 0.5 or less, and their Comments say "Survey drawing, not scanned". Curved outlines are not made into walls.
- **Roof:** closed roof lines replace the guessed slopes. Pitch and height come from the scan. Heights in the drawing are used only if at least three points agree with the scan. If the lines do not fit the scanned slopes, the roof stays as the scan shows it.
- **Thickness:** if opposite walls were scanned from inside only, the preview says how thick the drawing suggests they are.

The preview and the Mark up page show the lines. New walls and edges snap to them, and **Add the lines of the survey** under Roofs copies them so that you can correct them before building the roof. Text in the drawing, such as spot heights, cannot be read. Examples do not keep the drawing or its name.

## Save examples

**Save example** stores a corrected building in a folder that you pick, to test the detection against. It saves the scan next to the correct walls, floors, ceilings, roofs and openings, taken from the finished Revit model or from your marked-up plan. The files do not contain the name of the model, but they do hold the scan of the building, so treat them as private.

The detection does not learn from these by itself. They show whether a change to it helps buildings in general. To score it on every example, run this from `PointCloudToRevit.extension/engine` with the engine's Python:

    %LOCALAPPDATA%\PointCloudToRevit\venv\Scripts\python -m pc2rvt.score "D:\path\to\examples"

Put the folder on a shared or synced drive to use it from several computers.

## Move to another computer

Copy this folder, but not `venv`, which only works on the computer it was made on. Then follow [Install](#install) there from step 1. Jobs stay in `%LOCALAPPDATA%\PointCloudToRevit\jobs` on each computer. Copy that folder as well if you want to continue with old results.

## What to expect

It gives a first draft to check, not a finished model.

- Walls run from floor to the ceiling that was scanned, so a suspended ceiling gives walls that stop at it. Rooms with different ceiling heights are allowed for when finding walls.
- Where only one face was found and both sides of it are open, the wall is taken as 100 mm thick. Check these, shown in red or orange: some are curtains, cupboard fronts or screens.
- Fences and garden walls close to the house can still appear. If the walls close off enough rooms to tell, those outside get a lower confidence, so that the filter in Create can leave them out.
- A wall scanned from one side has no measurable thickness. You enter one, and the wall is placed behind the scanned face. The preview shows these dashed.
- **Your own levels:** only the levels you pick are used, within 400 mm of the scanned floor. Elements sit exactly on them, and the preview says how far off the scan is. Walls still stop at the scanned ceiling.
- **Automatic levels:** ground, decks and low roofs next to a real storey are ignored, so outdoor areas do not become floors.
- **Rooms at another height:** rooms with a floor at least 80 mm above or below the main one, such as a sunken garage, get their own floor and walls, even without a level there. If you drew a level at that height, they go on it.
- **Two levels close together:** each scanned floor is used once. If no separate floor is found for a level, the preview says so.
- **Floors:** they fill rooms that walls close off, up to the outside faces of the walls. Two floors meet in the middle of the wall between them. Terraces are left out. Edges are long and straight: small jogs are evened out, gaps under a metre wide are closed, and floors side by side share their edge.
- **Pitched roofs:** they are completed the way roofs are built, even if only some slopes were scanned. The eaves run level, at the scanned height and overhang. The roof covers the rooms below it, and porches and balconies whose soffit was scanned, with one pitch, and its slopes meet in ridges, hips and valleys. An end becomes a gable or a hip, whichever fits the scan better. If the scan of a slope runs on above the ridge that the rooms alone would give, the roof is made larger until it reaches that ridge. If the lowest tiles were not scanned well, the roof goes on down to the gutter in line with them, up to 1 m further.
- Parts that were hardly scanned are dashed in the preview, and their Comments in Revit say "assumed". Check these. If the scan does not fit such a roof, for example with mixed pitches or dormers, only the slopes that were scanned are made, with straightened edges.
- A pitched roof is only completed if at least one slope of it was scanned from outside. A storey with no scanned slope takes the pitch from the rest of the building.
- **Flat and low-pitched roofs, and sloping ceilings:** each plane becomes its own roof, square to the walls. Rooflights are filled in. Planes under 6 m² are skipped.
- Create can add a level at the lowest edge of the roofs. Roofs within 600 mm of each other share one, and a level that is already within 300 mm is used instead.
- If Revit refuses a roof by footprint, Create tries a flat roof with lifted corners, then a plain solid in the Roofs category. The report says which roofs these are and why. Walls cannot be attached to a plain solid.
- A roof scanned from one side takes its thickness from the type you choose. The scanned face stays in place.
- Walls under a pitched roof are attached to it. Any that Revit refuses are listed so you can attach them by hand.
- A flat ceiling over a stairwell can be taken for a roof.
- **Ceilings:** each flat part gets its own ceiling at its own height, straight from wall face to wall face. Ceilings of one storey within 30 mm of each other are made level. Lights, hatches and narrow strips are filled in. Under the floor of the next storey there is always a ceiling, and cupboards that were not seen get the one beside them. Where the scan shows the floor but no ceiling over 1.5 m² or more, it is left open as a stair or void. A sloping ceiling is made as a roof plane instead.
- **Doors and windows:** an opening is a clean rectangle missing from a wall face, with its reveals or frame scanned inside the wall. Openings from the floor up count as doors, so a wide passage or a sliding door is a "door" too. Which way a door swings is not detected.
- Openings hidden by curtains, blinds or furniture, and openings that reach the ceiling, can be missed. A closed garage door that is flush with the wall is taken for wall. Tall cupboards and shelves can show up as windows or doors.
- Sizes are rounded to 10 mm. Create makes a type of that size in the family you choose. If the family has no width and height to set, it keeps its own size and the report says so.
- **Columns:** free-standing ones from 80 mm to 1 m wide, round or rectangular, that reach what is overhead. Columns built into a wall are not separated from it. Create models each one as a solid of the scanned size in the Columns category, so no family is needed. Revit gives add-ons no way to make a true in-place family. These solids (DirectShapes) are the nearest thing to one, but Edit In-Place and Cut Geometry do not work on them. To change the size, delete the column and model it again.
- **Curves:** curved walls become arc walls, with their doors and windows. Curved edges of floors, ceilings, soffits, flat roofs and scanned roof planes become true arcs. Every curve is a part of a circle, or several joined together. In traced edges, curves shorter than 1.5 m, or that turn less than 35°, are drawn straight.
- **Exterior soffits:** flat undersides of eaves, porches and balconies next to the house become ceilings, from the wall to the edge that was scanned. Their Comments say "exterior soffit". Where only part of an eave was scanned, the soffit can be too short, so check these. A sloping soffit is not made separately: it is the underside of its roof.
- Curved roof surfaces, such as vaults, cones and domes, are not modelled. Pitched roofs that are completed keep straight eaves. Stairs and services are not modelled either.
- Floors are flat. Voids of 1.5 m² or more are kept on upper storeys. The lowest storey is filled in, so an opening to a cellar is not cut.
- Glazed or thinly scanned walls are often missed.
- Shelving that reaches the ceiling can be taken for a wall.

## How it works

| Part | Runs in | Does |
| --- | --- | --- |
| `PointCloudToRevit.extension/lib` | Revit, through pyRevit | Reads points in tiles, creates elements and families |
| `PointCloudToRevit.extension/engine` | Its own Python | Finds floors, walls, openings, columns, ceilings and roofs, draws the preview, runs the mark-up page, finds lights, switches and outlets, measures single doors, finds finishes and runs the page to check them |

Revit limits how many points it returns per request, and returns an arbitrary subset if more would match. The add-on asks for 500,000 at a time. Any tile that comes back full is halved and read again, so no points are silently lost.

The two parts exchange files in `%LOCALAPPDATA%\PointCloudToRevit\jobs`. The full points are deleted after each run. The results are kept, with a thinned copy of the scan (`scan.npz`). The mark-up page and the examples use it, and it helps to find out why something was missed.

Detection settings and their defaults are in `engine/pc2rvt/settings.py`.

## What has been tested

- **Detection:** made-up two-storey buildings with noise, furniture, doors, windows, a stair void, a garden, a sunken garage, rooms with different floor and ceiling heights, and gable, hipped, flat and raked roofs. Wall ends came out within 30 mm and measured thickness within 5 mm at normal density. In a building with four windows, three doors, two columns, a cupboard and a picture, it found exactly the openings and columns that are there, within 30 mm. Ceilings came out within 10 mm in height, including a bulkhead and a stair void. A hip roof of which less than half was scanned, and a gable roof scanned from one side, were completed with every corner within 120 mm.
- **Curves:** a made-up house with a half-round end, a curved partition, a curved window, a door on an arc and a soffit all round, at two rotations. Radii came out within 30 mm and wall thickness within 10 mm.
- **A real laser scan:** three areas of a school from the [3DSES dataset](https://zenodo.org/records/13323342), by eye only. It found most of the main walls. It found the ceilings of the office and the corridor. It missed the stairwell and parts of the office walls that the scan covers thinly.
- **Revit calls:** the API calls compile against the Revit 2027 API. Reading and creating, curves included, were run in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **In Revit 2027:** Detect, Mark up and Create have run on a real two-storey house. Create made 126 walls, 36 doors, 21 windows, 4 floors, 24 ceilings and all 8 roofs, but the roofs came out as plain solids. The cause was one wrong argument in the add-on's call to Revit. After it was corrected, a second run made 140 walls, 31 ceilings and soffits and 21 roofs, and none of the roofs had to be made in another way. One roof stopped short of its ridge there. That is corrected too, but not run in Revit yet. Outside Revit, on a thinned copy of that scan, Detect found the garage, the lower rooms, most of the walls, doors and windows, and the ceilings, checked by eye. From three partly scanned slopes it now builds one connected hipped roof per storey. How much of that matches the real roof has not been checked. Some were missed and some are false.
- **Door type:** simulated scans of doors, closed, open at 15 to 135 degrees, double, glazed, and seen from one or both sides. Width and height came out within 10 mm, except up to 30 mm in width where the open leaf hid the wall. On four doors of the school in the 3DSES dataset, three seen from the corridor and one from its office, the widths were 932 to 952 mm and the heights 2052 to 2056 mm. Hinge sides were right by eye. There is no tape measure to compare with. Making the family was run in IronPython 2.7 and 3.4 with a stand-in for Revit that keeps the constraints.
- **Lights and power:** a made-up room with a switch, two outlets and six things on the ceiling, with points every 4 to 7 mm and up to 3 mm of noise. All were found, and the sizes of the plates came out within 15 mm. It was also run on eight scans of the school in the 3DSES dataset, which were used to tune it, so another building can give worse results. It marked 21 lights as sure, and all of them are lights. It missed at least three that were scanned thinly. All three labelled switches were found, one of them as doubtful. Outlets were found at one of seven labelled places. The other six are sunk into the wall, partly hidden or hit by only a few hundred points. French plates are smaller than Australian ones. The button was run from start to end in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **Scanned finishes:** made-up faces with paint, bricks, tiles, floor boards, weatherboards and corrugated metal, with a point every 4 mm. Colours came out within 5 of 255, and the steps of bricks, tiles, weatherboards and metal within 5 mm. Floor boards of 130 mm were found in about four of five tries, and otherwise as two to five boards together. On two rooms of the school in the 3DSES dataset it found the 600 mm grid of the ceilings and a grey carpet, and put the painted walls of each room into one finish. There is no brick, tile or timber in those rooms to try. The page was driven in a browser. The button was run from start to end in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **Mark-up page:** also driven in a browser with mouse, pen and touch input. On a real scan, five of six walls sketched roughly over known ones landed within 5 mm of them, with the same thickness. The sixth was off by 32 mm, because only one face was found.
- **Aerial picture:** driven in a browser with a drawn picture of the roof of the real house, turned by 25°. The roof built from traced lines had the same ridge height as before, within 20 mm. The automatic layout was run on eight houses in an open aerial photo of Auckland (LINZ, CC BY 4.0) with made-up walls: on seven it kept the right layout it was given, and on the eighth it found the gables that were missing from it. Where a step in the roof was left out of the walls, it stayed missing. With the scan of the real house and one real picture, it gave two separate pyramid roofs with low roofs beside them, as the picture shows, also when the picture was up to 600 mm out of place.
- **Survey drawing:** made-up drawings, some up to 800 mm out of place and turned with the building. On the scan of the real house, with a made-up outline 700 mm out of place, it was put back within 10 mm. Reading a drawing was run with a stand-in for Revit. No real survey has been tried.
- **Not confirmed in Revit:** Scanned finishes, Lights and power, Door type, reading a survey drawing, roofs laid out from a picture or built from traced lines, curved walls and edges, exterior soffits, Save example, attaching walls to them, and how Revit joins the new walls.

To run the tests: `pip install numpy scipy pytest`, then `pytest` in this folder.
