# Film Frame Crop by @GianmarcoMaioli

A Lightroom Classic plugin that crops film scans to the exposed frame. It
straightens small tilts and trims away the film base, sprocket holes, holder
and neighbouring frames. The crop is an ordinary Lightroom crop:
visible in Develop, adjustable by hand, and undoable in History.
It works on colour negatives, black-and-white negatives and slides.

## Requirements
- Lightroom Classic
- Python 3.8 or later with NumPy and OpenCV:
      py -m pip install numpy opencv-python        (Windows)
      python3 -m pip install numpy opencv-python   (Mac)

## Installing

1. Unzip, and put the `FilmFrameCrop.lrplugin` folder somewhere permanent.
2. In Lightroom: File > Plug-in Manager > Add, and choose that folder.
3. Open File > Plug-in Extras > Film Frame Crop: Settings... and click **Test**.

### Updating from 1.4.0

Back up your existing plug-in folder first. You can replace just
`detect_crop.py` in that folder to use the new detector. To update the
displayed version and documentation too, replace the whole folder with the
one in the archive. Keep a single copy enabled. Reload it in Plug-in Manager.
The plug-in identifier, settings and Python requirements are unchanged.

## Using it
All commands are under **File > Plug-in Extras** and work in any module.

- **Crop Selected Scans** crops each selected photo to its exposed frame.
If a photo can't be cropped, it keeps its previous crop and is listed at the end.
- **Crop Selected Like Active Photo** crops the selection the way you cropped
one photo by hand. Every photo gets a crop of the same size, placed in the same
position relative to its own frame, so a whole roll matches.

### Cropping a roll like one photo

1. Crop one frame of the roll by hand, the way you like it.
2. Select the frames you want cropped, then click the hand-cropped frame last,
so it is the active (brightest) photo in the filmstrip.
3. Choose **File > Plug-in Extras > Film Frame Crop: Crop Selected Like Active Photo**.

The hand-cropped photo keeps its crop. Each other photo is found as usual, and
a crop of your size is placed where yours sits in your frame: if you cropped
more off the left than the right, so will the others. When a frame comes out a
different size from yours, which means one of its edges was misread, the crop
is hung from the edge the plugin is sure of. A crop never reaches past the
frame: on a smaller frame it is trimmed to fit.

Use it for frames scanned in one session, with the same camera position and
holder. The tilt is measured on each frame, since every frame sits a little
differently in the holder. Inset and Aspect ratio are not applied in this mode,
because your crop already sets both.

## The Process
For each photo, cropping works in three stages:

1. It briefly clears the crop
(history step "Film Frame Crop: prepare").
2. It renders a small uncropped preview and finds the frame, its edges and its tilt.
3. It applies the new crop, in one step ("Film Frame Crop").

**To undo**, click the history step just before "Film Frame Crop: prepare",
or press Ctrl+Z | Cmd+Z twice. You can also adjust the crop by hand in Develop.

I recommend cropping before converting the negative, so the conversion only
sees the image and not the film base or holder.

## Settings

| Setting | What it does |
|---------|--------------|
| Film type | Negative (default) or Slide. Auto-detect compares both types across all four sides. Set the type explicitly for a known roll. |
| Straighten up to | The largest tilt that will be corrected, in degrees. 0 never rotates. |
| Inset | Extra trim, as a percentage of the frame's short side, to remove the soft edge. |
| Aspect ratio | Free keeps the frame as detected. "Snap" uses the nearest standard ratio if it is within 3%. Or force a ratio. |
| Sensitivity | Start at 1. Raise it to pick up faint transitions or lower it if film grain and dust create false edges. |
| Keep debug images | Cyan shows confident edges, amber shows uncertain edges and red shows the final crop. The folder opens afterwards. |
| Reverse straighten direction | A safety valve. Use it only if straightened crops come out tilted the wrong way. |

## How it works

The detector analyses the uncropped preview at up to 1,200 pixels on its
long side. It samples rows and columns, locates local colour changes and
fits lines to changes that recur at a common angle. It checks which side
of each line looks like film base and which contains picture detail.
It also looks for clear film between two nearby lines to distinguish
the exposure from the edge of a holder or an adjacent frame.

The four sides vote on the frame angle. If only three edges are clear,
the detector averages across the expected length of the fourth to look
for a faint transition. Where picture detail continues to a scan boundary,
that boundary can serve as the missing side. If the detector cannot
establish a usable frame, it reports a failure so Lightroom can restore
the previous crop.

The detector limits the correction to the selected angle, fits the
rectangle within the preview, then applies the inset and aspect ratio.
Limiting straightening on a tilted frame can trim more picture to keep
the crop inside the exposure. The existing Lightroom orientation and
mirroring conversions are preserved.

## Limitations

- Use one main exposure spanning the centre of the scan. Part of a
  neighbouring frame can be visible. Separate multi-frame strips first.
- Very narrow or blurred borders, a nearly invisible edge, strong
  reflections and straight lines within a flat sky can still cause an
  incorrect crop. Check the overlays on a few frames from a new setup.
- A single Lightroom crop cannot follow curved film edges or correct
  perspective. The default 1% inset leaves some room for those variations.
- When picture detail reaches the outer edges with no visible film base,
  the full preview may be used, subject to your inset and aspect ratio.

## Detector tests

From the plug-in folder, run `python3 -m unittest discover -s tests -v`
on macOS or `py -3 -m unittest discover -s tests -v` on Windows. The tests
generate their own JPEG previews with known boundaries. No photographs,
Lightroom installation or extra packages are required.

## Credits

Film Frame Crop was created by Gianmarco Maioli
find more at Youtube @gianmarcomaioli or Instagram @gianmarcomaioli

Copyright (c) 2026 Gianmarco Maioli
released under GPL-3.0 licence
Film Frame Crop is free and open-source software.
You may use, copy, modify and share it, provided the implementation
of its code remains free and sourceable.
