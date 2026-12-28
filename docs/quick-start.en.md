# X5 Crop V5 Quick Start (Development Preview)

This guide covers only the unreleased V5 source on repository `main`. The latest public stable release is v4.2.8;
download its release package and follow its bundled documentation instead.

## Install

Obtain a complete repository checkout, then run its platform installer:

- macOS: `tools/install/X5_Crop_Mac_install.command`
- Windows: `tools/install/X5_Crop_win_install.bat`

The same installers are under `install/`, without the `tools/` prefix, in a future V5 release package. Setup finds
64-bit Python 3.12–3.14, reuses suitable dependencies, and installs or updates the rest. Homebrew is not required,
and no private environment is created.

## Run one source

From the repository root, use one TIFF or a scan directory and provide the known format:

```bash
python3 X5_Crop.py /path/to/scans --format 135
```

Omitting `--count` confirms the matched holder's default complete count. Use an explicit count when the source has a
different known count:

```bash
python3 X5_Crop.py /path/to/scans --format 120-66 --count 2
```

For a first inspection, use a fresh debug directory and then a different fresh directory for the official run:

```bash
python3 X5_Crop.py /path/to/scans --format 135 --debug-analysis --output /path/to/x5_debug
python3 X5_Crop.py /path/to/scans --format 135 --output /path/to/x5_crops
```

Debug Analysis writes diagnostic JPGs and reports, but no official TIFFs. A normal run rereads the source TIFF and
does not reuse the debug report. The target directory must not already exist; an existing target is preserved and the
run reports an output error.

## Read the result

X5 Crop writes TIFFs directly from the scan, aiming for about 3% on each side while preserving the full
photo. Margins and pixel dimensions can vary between photos on the same strip. Where the edges are
clear, the program can trim excess space on one side, including confirmed scanner background.
If the edges vary or only part of the film shows at an end, it checks both edges of each photo
and keeps the transition at the first color change.
X5 Crop can follow both film edges from a neighboring photo. If the film ends before the scan
does, it checks where the strip ends. It can trim equal amounts of confirmed background from
both sides while keeping the photo centered.
If the background varies in color, X5 Crop checks the film edges at both ends and between
photos, then trims the wider margin first when those measurements agree.
For an angled strip, it can follow the film edges between two gaps to check which side of each photo
has extra scanner background.
If a border includes extra background at the end of the scan, X5 Crop checks both ends of
the photo and the position and tilt of its edges before trimming just the wider side.
To reduce uneven borders, it checks the photo size against other frames and follows slanted gaps
at several points. A photo with two clear edges can have less extra space for variations in film
advance even if other photos have estimated positions. When only one end is clear, X5 Crop can
check both edges of a gap and compare widths across complete photos. It can trim both ends
equally while keeping the widest possible frame. For a photo with an estimated position,
two complete neighbors and clear gaps on both sides can also help identify excess space.
If the scan confirms an unusually wide gap on one side, X5 Crop can trim that border alone
and leave the opposite edge in place.
Where several edges appear near a gap, the program checks colors on both sides to identify which
edges belong to each photo. If a slanted edge leaves a wider border on one side, it also checks
the film base column by column and keeps any area that could belong to the photo.
If a photo reaches the end of the scan, X5 Crop keeps that edge in place and trims excess space
on the opposite side only when it can verify that the photo stays intact.
The crop retains the transition between
film and scanner background at either end. When a continuous band of film base separates a photo
from an end marking, the crop keeps the band and can trim excess space toward the marking.
An uncertain edge can keep a wider margin without widening the borders of other photos.

```text
x5_crop_output/
  source_name_01.tif
  source_name_02.tif
  needs_review/
  _debug_analysis/
  x5_crop_report.jsonl
  x5_crop_summary.csv
```

Approval is source-wide: if any required slot is unsafe or evidence is insufficient, the complete source enters
`needs_review`. Deskew is optional cleanup after the safety decision. See the [English User Guide](user-guide.en.md)
for the complete input contract, format/count rules, geometry contract, output details, and exit codes.
