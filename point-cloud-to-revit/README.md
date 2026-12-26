# Point cloud to Revit

A pyRevit extension that turns a linked ReCap point cloud into native Revit floors, straight walls, doors, windows, columns and roofs. It is a prototype for Revit 2027 and building scans.

**Detect has run in Revit. Create has not been confirmed yet.** See [What has been tested](#what-has-been-tested).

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
4. Check the plan, then click **Create**. Choose which walls to keep, your wall, floor, door, window and roof types, and how to handle levels. For doors and windows you can also cut plain openings, which needs no family. One undo removes everything.

**Jobs folder** opens the files of every Detect run. **Delete old jobs** clears them, after asking, and keeps the latest result of each model because Create uses it.

Each new element's Comments parameter records the measured thickness and, for walls, the confidence.

### Trees

1. For part of a large scan, open a 3D view and set a section box. Include the ground around the trees.
2. Click **Find trees**. It lists each tree with its height, crown width, trunk diameter at 1.4 m and confidence. Low-confidence ones start unticked. This button needs no Python.
3. Place the ticked trees and check them against the scan. Running it again adds only trees that are not in the model yet. One undo removes a batch.
4. To identify them on site, click **Send to TreeID** and save the file. In the TreeID app, choose **Open a backup file** and pick it. Nothing is sent over the internet.

Trees are solids in the Planting category, marked T1, T2 and so on, with their sizes in Comments. **Find trees** does not use the results of Detect, and Create does not touch the trees.

Map positions are exact when the shared coordinates are MGA (GDA94 or GDA2020). Otherwise they are measured from the survey point, taken to be at the project address.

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
- **Floors:** they fill rooms that walls close off, up to the outside faces of the walls. Two floors meet in the middle of the wall between them. Terraces are left out.
- **Roofs:** each flat or pitched plane becomes its own roof, meeting its neighbours at ridges, hips and valleys. Rooflights are filled in. Planes under 6 m² are skipped.
- A roof scanned from one side takes its thickness from the type you choose. The scanned face stays in place.
- Walls under a pitched roof are attached to it. Any that Revit refuses are listed so you can attach them by hand.
- A flat ceiling over a stairwell can be taken for a roof.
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
| `PointCloudToRevit.extension/engine` | Its own Python | Finds floors, walls, openings, columns and roofs, draws the preview |
| `PointCloudToRevit.extension/bin` | Revit | Finds, places and exports trees. Compiled from the C# in [`trees`](trees/README.md) for Revit 2027 |

Revit limits how many points it returns per request, and returns an arbitrary subset if more would match. The add-on asks for 500,000 at a time. Any tile that comes back full is halved and read again, so no points are silently lost.

The two parts exchange files in `%LOCALAPPDATA%\PointCloudToRevit\jobs`. The full points are deleted after each run. The results are kept, with a copy of the scan thinned to 50 mm that helps to find out why something was missed.

Detection settings and their defaults are in `engine/pc2rvt/settings.py`.

## What has been tested

- **Detection:** made-up two-storey buildings with noise, furniture, doors, windows, a stair void, a garden, a sunken garage, rooms with different floor and ceiling heights, and gable, hipped, flat and raked roofs. Wall ends came out within 30 mm and measured thickness within 5 mm at normal density. In a building with four windows, three doors, two columns, a cupboard and a picture, it found exactly the openings and columns that are there, within 30 mm.
- **A real laser scan:** three areas of a school from the [3DSES dataset](https://zenodo.org/records/13323342), by eye only. It found most of the main walls. It missed the stairwell and parts of the office walls that the scan covers thinly.
- **Revit calls:** the API calls compile against the Revit 2027 API. Reading and creating were run in IronPython 2.7 and 3.4 with a stand-in for Revit.
- **In Revit 2027:** earlier versions of Detect ran to the end on a real two-storey house. They missed many of its walls and its garage. This version was run on a thinned copy of that scan outside Revit and found the garage, the lower rooms, most of the walls, the one free-standing column, and most of the doors and windows, checked by eye. Some were missed and some are false. It has not been run in Revit yet.
- **Trees:** both buttons and their windows ran under Wine, from IronPython 3.4, with a stand-in for Revit and a made-up site under a turned and shifted scan. All three trees were found, measured, placed and exported, and none were repeated on a second run. On the thinned house scan it listed one tree, with low confidence, where one stands at the edge, and nothing inside the house.
- **Not tested in Revit:** the two tree buttons, Create, doors, windows, columns, roofs, lower rooms, the two Jobs buttons, and how Revit joins the new walls.

To run the tests: `pip install numpy scipy pytest`, then `pytest` in this folder. For the tree finder, `dotnet test trees/tests`.
