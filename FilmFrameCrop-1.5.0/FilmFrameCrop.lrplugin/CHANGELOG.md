# Changelog

All notable changes to Film Frame Crop.

## 1.5.0 (2026-12-17)

- Reworked frame detection to fit all four edges using local colour steps
  and a shared tilt. The detector checks the film on both sides of a
  candidate line and can recover a faint fourth edge.
- Updated automatic film type selection to compare negative and slide
  edge directions. Added checks for holders, sprocket holes and scratches.
- Enforced the straightening limit and kept reference crops inside
  smaller detected frames.
- Debug images show the measured edges and final crop without a colour tint.
- Added reproducible tests for detection, geometry and Lightroom job files.
- Preserved the command line, settings, dependencies and plug-in identifier.

## 1.4.0 (2026-11-20)

### Added
- **Crop Selected Like Active Photo** (File > Plug-in Extras). Crop one frame
  of a roll by hand, select it with the others (clicking it last, so it is the
  active photo), and the rest are cropped to match: the same size, in the same
  position relative to each frame.
  - When a frame is detected at a different size from the reference, the crop
    is anchored on the edge the plugin is sure of (a clear step, or a gap
    between frames), so one misread edge no longer spoils the crop.
  - Leftover room is shared in the same proportion as in your crop.
  - A crop never reaches past the frame; on a smaller frame it is trimmed to fit.
  - Frames rotated 90 degrees relative to the reference get the crop turned to
    match, centred on the frame.
  - The hand-cropped photo keeps its crop.

### Unchanged
- Automatic cropping (Crop Selected Scans) gives the same results as 1.3.

## 1.3.0 (2026-11-20)

### Fixed
- When the film strip runs off the edge of the scan, the clear gap between
  frames, and a slice of the neighbouring frame, are no longer included in the
  crop. A full-length band of flat, clear film near a side of the frame is
  recognised as a gap, and the frame is cut where it ends.
- A hairline running down such a gap no longer splits it in two.
- The thin bright band of clear film along the edge of the strip (the rebate)
  is no longer left inside the crop when the frame's edge met the holder.
- A flat, pale area of the picture next to a gap (pavement, sky) is no longer
  mistaken for a second gap.

## 1.2.0 (2026-11-05)

### Changed
- Released under the GPL-3.0 licence, with a LICENSE file.
- New plug-in identifier (com.filmframecrop.lightroom), so it cannot clash with
  other plug-ins. Remove the old version in Plug-in Manager before adding this one.
- The download now contains a single, ready-made FilmFrameCrop.lrplugin folder.
- README rewritten.

## 1.1.0 (2026-10-22)

### Improved
- Edges are placed at the colour step between frame and film base, measured
  from the holder inwards, for tighter crops on camera scans.
- Tilt is measured from how sharp the frame's edges become when it is
  straightened, without a bias towards 0 degrees.
- Film type defaults to Negative; auto-detect could be misled by a dark holder.

## 1.0.0 (2026-10-22)

- First release: automatic cropping of film scans to the exposed frame, with
  straightening, inset, aspect ratio and debug images.
