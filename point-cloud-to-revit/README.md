# Point cloud to Revit

A pyRevit extension that turns a linked ReCap point cloud into native Revit floors, straight walls, doors, windows, columns, ceilings and roofs. It is a prototype for Revit 2027 and building scans.

**Detect, Mark up and Create have run in Revit, but the roofs have only come out as plain solids so far.** See [What has been tested](#what-has-been-tested).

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

### Trees

1. For part of a large scan, open a 3D view and set a section box. Include the ground around the trees.
2. Click **Find trees**. It lists each tree with its height, crown width, trunk diameter at 1.4 m and confidence. Low-confidence ones start unticked. This button needs no Python.
3. Place the ticked trees and check them against the scan. Running it again adds only trees that are not in the model yet. One undo removes a batch.
4. Click **Send to TreeID**, then **Send directly**. The first time, it asks for the address of your TreeID app, and for its access code if it has one. Open the site from the message that follows. To move it to your phone, scan the code under **Open on another device**.
5. Identify the trees in TreeID. Open each one from the list or the map, so that the name goes to that tree. Changes are sent as you make them, or when the phone next has signal.
6. Click **Update from TreeID**. Each tree gets its common name, scientific name, plant family, origin, how it was identified, whether a specialist verified it, and notes. They are under Identity Data, and work in schedules and tags. One undo takes them out again.

Trees are matched by a hidden id, so moving or renumbering them is safe. Trees deleted in TreeID are listed but stay in the model. Sending again adds new trees, but does not change the position or size of ones already sent.

**What is shared:** the trees' positions, sizes, names and notes, and the project's name and address, are stored on your TreeID server. Photos and the scan are not. Anyone with the site's link can see and change the trees, and the link is saved in the model. **Stop sharing** in TreeID deletes the server's copy. To keep everything off the internet, choose **Save as a file** instead, which cannot bring names back.

Trees are solids in the Planting category, marked T1, T2 and so on, with their sizes in Comments. **Find trees** does not use the results of Detect, and Create does not touch the trees.

Map positions are exact when the shared coordinates are MGA (GDA94 or GDA2020). Otherwise they are measured from the survey point, taken to be at the project address.

## Correct the plan

**Mark up** opens the plan in your browser, over a picture of the scan. Use a mouse, a pen or a finger. It saves as you go, and **Undo** takes any step back. The original result is kept.

- **Sketch walls:** draw roughly along a wall. It is straightened, moved onto the wall in the scan and given the thickness measured there. If only one face was scanned it gets the thickness you set. Hold Shift to keep it exactly where you draw it.
- **Paint** adds to a floor, ceiling or roof, or starts a new one. Edges near a wall face are drawn onto it.
- **Rub out** removes the walls, openings and columns you stroke across, or takes away part of a floor, ceiling or roof.
- **Select** moves things, changes sizes and heights, or deletes them.
- There are also tools for straight walls, doors, windows, columns, holes, and areas drawn corner by corner.

The page runs on your own computer and sends nothing out. Doors, windows and columns sit on the walls and levels that Detect found. A level cannot be added on the page: draw it in Revit and run Detect with your own levels.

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
- **Pitched roofs:** they are completed the way roofs are built, even if only some slopes were scanned. The eaves run level, at the scanned height and overhang. The roof covers the rooms below it, with one pitch, and its slopes meet in ridges, hips and valleys. An end becomes a gable or a hip, whichever fits the scan better.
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
- Curved walls, curved roofs, stairs and services are not modelled.
- Floors are flat. Voids of 1.5 m² or more are kept on upper storeys. The lowest storey is filled in, so an opening to a cellar is not cut.
- Glazed or thinly scanned walls are often missed.
- Shelving that reaches the ceiling can be taken for a wall.
- **Trees:** ones that stand apart with a visible trunk come out best. Packed trees, hedges and shrubs are often split or joined. On a public street scan that was not used for tuning, it found 64% of the labelled trees, and 88% of what it listed was a plant. Trunk diameters need dense points and have not been compared with a tape. See [`trees/README.md`](trees/README.md).

## How it works

| Part | Runs in | Does |
| --- | --- | --- |
| `PointCloudToRevit.extension/lib` | Revit, through pyRevit | Reads points in tiles, creates elements |
| `PointCloudToRevit.extension/engine` | Its own Python | Finds floors, walls, openings, columns, ceilings and roofs, draws the preview, runs the mark-up page |
| `PointCloudToRevit.extension/bin` | Revit | Finds, places and exports trees. Compiled from the C# in [`trees`](trees/README.md) for Revit 2027 |

Revit limits how many points it returns per request, and returns an arbitrary subset if more would match. The add-on asks for 500,000 at a time. Any tile that comes back full is halved and read again, so no points are silently lost.

The two parts exchange files in `%LOCALAPPDATA%\PointCloudToRevit\jobs`. The full points are deleted after each run. The results are kept, with a thinned copy of the scan (`scan.npz`). The mark-up page and the examples use it, and it helps to find out why something was missed.

Detection settings and their defaults are in `engine/pc2rvt/settings.py`.

## What has been tested

- **Detection:** made-up two-storey buildings with noise, furniture, doors, windows, a stair void, a garden, a sunken garage, rooms with different floor and ceiling heights, and gable, hipped, flat and raked roofs. Wall ends came out within 30 mm and measured thickness within 5 mm at normal density. In a building with four windows, three doors, two columns, a cupboard and a picture, it found exactly the openings and columns that are there, within 30 mm. Ceilings came out within 10 mm in height, including a bulkhead and a stair void. A hip roof of which less than half was scanned, and a gable roof scanned from one side, were completed with every corner within 120 mm.
- **A real laser scan:** three areas of a school from the [3DSES dataset](https://zenodo.org/records/13323342), by eye only. It found most of the main walls. It found the ceilings of the office and the corridor. It missed the stairwell and parts of the office walls that the scan covers thinly.
- **Revit calls:** the API calls compile against the Revit 2027 API. Reading and creating were run in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **Trees:** both buttons and their windows ran under Wine, from IronPython 3.4, with a stand-in for Revit and a made-up site under a turned and shifted scan. All three trees were found, measured, placed and exported, and none were repeated on a second run. The round trip was run the same way with a TreeID server on the same computer: trees were sent, one was named and one deleted in a simulated phone, and the right tree in the model got the name. On the thinned house scan it listed one tree, with low confidence, where one stands at the edge, and nothing inside the house.
- **In Revit 2027:** Detect, Mark up and Create have run on a real two-storey house. Create made 126 walls, 36 doors, 21 windows, 4 floors, 24 ceilings and all 8 roofs, but the roofs came out as plain solids. The cause was one wrong argument in the add-on's call to Revit. It is corrected, but the corrected version has not been run in Revit yet. Outside Revit, on a thinned copy of that scan, Detect found the garage, the lower rooms, most of the walls, doors and windows, and the ceilings, checked by eye. From three partly scanned slopes it now builds one connected hipped roof per storey. How much of that matches the real roof has not been checked. Some were missed and some are false.
- **Mark-up page:** also driven in a browser with mouse, pen and touch input. On a real scan, five of six walls sketched roughly over known ones landed within 5 mm of them, with the same thickness. The sixth was off by 32 mm, because only one face was found.
- **Not confirmed in Revit:** the tree buttons, Save example, roofs as real Revit roofs, attaching walls to them, and how Revit joins the new walls.

To run the tests: `pip install numpy scipy pytest`, then `pytest` in this folder. For the tree finder, `dotnet test trees/tests`.
