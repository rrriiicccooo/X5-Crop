# X5 Crop V5 User Guide (Development Preview)

- Scope: unreleased V5 source on repository `main`
- Current public stable release: v4.2.8; its commands and behavior differ, so use the documentation bundled with it
- Intended input: Hasselblad / Imacon X5 holder scans whose format and exposure-slot count are already known

## Product Behavior

X5 Crop uses a known format's design-size prior to establish a bounded physical template for each source; it is not a
general-purpose photo-boundary recognizer. Official TIFFs are written only when every slot in the source has a directly
usable crop that meets the current safety rules. Otherwise the entire source becomes `needs_review`; individual slots
are never salvaged.

Cropping protects photograph content already visible in the input TIFF. Image content hidden by the holder and absent
from the TIFF is outside the recovery scope. Visible content, including tilted corners, must be retained.

The program uses the registered dimensions of the holder's scanned area to calculate a separate pixel scale for each
TIFF axis. DPI tags are retained as file metadata; automatic cropping still requires boundary evidence and the full
safety checks.

### Format and Count

Format is always required. Count may be omitted or explicit:

- omit `--count` to confirm the matched holder's default complete count;
- use `--count N` to confirm exactly N slots, including intermediate blank exposures;
- count must be positive and no greater than the matched-holder capacity;
- `135-dual` is automatic only at 12 slots, six per lane; every other count enters review.

Default complete counts are 135=6, half=12, XPan=3, 120-645=4, and 120-66=3. 120-67 uses 3 on an ordinary holder
and 2 on the short holder. 135-dual uses 12 total.

V5 applies the same physical and safety contract to every format. Current development gold has no real gold source for
`xpan`, `120-645`, or `135-dual`, so these formats are implemented by the Runtime without real-sample accuracy
coverage. They receive neither a special disable rule nor a looser acceptance rule.

The program never infers format or real photo count from filenames, picture content, holder capacity, or blank slots. It
does not remove, merge, or reorder blank slots. V5 has no full/partial mode.

### Automatic Approval and Review

When one exposure is requested and a scan also contains a fragment, the program can verify the complete photo using
the original film-base divider, the scanner exterior, and the visible extent beyond the divider. A crop that passes
content protection and margin checks can be written automatically as TIFF.

When an opaque leader reaches the edge of the scan, the program can verify the extent of each photo using the original
dividers, scanner edges along both sides, and background at the opposite end. The fixed crops can be written automatically
as TIFF when every photo passes the content protection and margin checks.
If photos after a long black leader have several possible top or bottom edges, X5 Crop checks the visible area
column by column along the strip. It writes the TIFFs only when the same fixed crops preserve every photo under
all plausible arrangements and pass the order and margin checks. If any frame remains uncertain, the whole scan
goes to review.

If the scan extends well beyond a short strip, X5 Crop checks the film base after the last photo and any
image detail farther along the scan. It excludes distant detail only when it cannot belong to the last photo,
even at the maximum tilt. Your selected frame count and blank exposures are preserved.
When measurements from several photos confirm the edges and spacing, X5 Crop uses them to check
estimated positions and reduce excess border on the wider side.

When shadows resemble the film base, X5 Crop compares colour changes at two scales and checks the end of
the strip along multiple lines. If only one side of a gap is clear, X5 Crop checks the opposite edge
against it at several points in the original scan. For a bright patch on the leader, X5 Crop checks whether
the scanner background runs through the patch from edge to edge and checks the film base before the first photo.
If any image detail remains unassigned, check the first frame against the original scan during review.
If an opaque leader precedes the photos and the last photo extends beyond the scan, X5 Crop checks each photo’s
starting edge, image detail at both ends, and the gaps between photos. It can write the full set of TIFFs when
the order is clear and every crop preserves the visible image and passes the margin checks. Image detail
outside the scan cannot be recovered. Each confirmed blank exposure still counts as a frame.
Once photo order is confirmed, the program can rule out a proposed edge if every possible position and angle
would cut into the photo in three independently measured regions. The crop must still protect the picture and
keep the required margins under every remaining interpretation.
On a three-photo scan, the two gaps alone may leave the spacing uncertain. The program can check photo order
using the continuous film base in both gaps and image detail at one end of the strip. Automatic TIFF export
requires verified positions, full image protection, and the required margins for all three photos.

When a seam in the film leader looks like a divider, the program checks the continuous film base, the scanner
background, and image detail in the first photo. If a pair of edges could mark either the photo or the outer
scan area, the same fixed crop must preserve the entire photo under both interpretations.

If your count includes a blank first exposure, X5 Crop keeps that slot and checks the positions of the
following photos and the end of the scan. The darkness of the leader alone cannot establish the edges of
a blank frame. X5 Crop can measure width and height from other photos and check the visible image in
every column. A clear, continuous gap between two interior photos lets X5 Crop check the measured
edges of both photos and trim excess film base. It preserves the blank frame and the area where
it meets the first photo. If the same fixed crops safely cover every possible arrangement, it can write the TIFFs
automatically, including the blank frame. If a crop could miss an image or match the wrong frame, the
entire scan goes to review.

If only part of a photo is visible at the start or end of the strip, X5 Crop can use complete photos
on the strip to check the width and verify the visible part column by column. It exports the full set
of TIFFs only if every possible arrangement preserves that area and all other photos with the fixed
margins. Content outside the scan cannot be recovered.

If the end of the scan is opaque, the program can follow the continuous film base between photos and check
where it meets each image. Automatic TIFF export requires verified photo order, full image protection, and
the required margins for every frame.

When two edges appear close together at the end of a strip, the program can use the film base color on that
strip to distinguish the photo edge from the outer edge of the scan. If a measured divider shows that an edge
faces the wrong way, photo width alone cannot establish it as a missing boundary. Automatic TIFF export
requires verified positions, full image protection, and required margins for every photo.
When several photos share a scan edge, the program reserves enough measurement capacity to check that edge
across the group before starting individual checks.

When image detail resembles a short edge, the program checks whether texture continues across it and whether
both sides contain image detail. If only one short edge is directly measurable, the program can also check the
full extent of the film against a darker scan background. Automatic TIFF export requires the fixed crop to
preserve the entire photo and its margins for every remaining interpretation.

When only one side of a film-base divider is registered, the program can measure its color in the original TIFF and
verify photo order by checking that the dividers reach the same scanner edges. Automatic TIFF output still requires
each crop to pass the boundary, content protection, and margin checks.
When two photos are close together, their estimated edges may overlap. The program can check for a continuous
divider across the strip and verify the image on each side against the scan edges. It can write the full set of
TIFFs automatically once every fixed crop preserves the whole photo and passes the margin checks.
When a dark line inside a photo looks like a divider, the program checks image detail on both sides of the
measured film gap. Once photo order is clear, this detail can also help locate indistinct edges. Each fixed-size
crop must still preserve the whole photo and pass the margin checks.
When two dark bands are close together, the program checks the image detail between them. It can rule out a
divider that would put two details too far apart to fit in one photo. The top and bottom edges still need
separate checks after the photo order is confirmed.
When the top and bottom edges are unclear, X5 Crop can check the scan column by column to verify that the
fixed crop preserves the entire photo. If you request fewer frames than the holder can fit, the first
margin may include part of an earlier exposure. X5 Crop checks each detail crossing the leading crop edge.
If any of it could belong to the first requested photo, the whole scan goes to review.
If there is a long stretch of spare film at either end, the program checks photo order using image detail on both
sides of the dividers and the distance between those details. It can rule out a proposed edge if even the widest
photo at the maximum tilt would miss detail next to the divider. It can also rule out an edge that leaves too little room
for a complete interior photo. It can also check dimensions against complete photos, trace the visible area
column by column, and verify a slanted cut in the spare film. Even when a local edge is unclear, automatic
output is possible if the same fixed-size crops preserve every photo under all remaining alignments and
pass the safety checks. Otherwise, the program keeps the original scan for review.
If a divider is cut off at the edge of the scan, the program can check the background along the opposite edge
and at both ends, then verify image detail in each photo. It treats the clipped area as part of both neighboring
photos during this check. If the photo boundaries remain uncertain, it keeps the original scan for review.
For narrow or slanted gaps, the program checks both measured edges before sampling the film base to avoid
including colors from the neighboring photo.
If the scan background is darker than the film base and one gap is only partly visible, X5 Crop checks the
visible section against the other gaps to verify photo order. It can measure photo dimensions from complete
gaps and check all four edges of the scan. Both neighboring crops retain the uncertain area, with room for tilt.
X5 Crop exports the full set of TIFFs only if one set of fixed boxes protects every plausible arrangement.
Otherwise, the entire scan goes to review.
If one side of a gap is unclear, the program can trace the continuous film base toward the image.
It can confirm that edge only if every measured strip identifies the same transition. All photos must
still pass the image protection and margin checks.
When dark photos look similar to the film base, X5 Crop can recheck contrast on both sides of a gap.
If a thin bright line interrupts the gap near the scan edge, it can trace the film base across adjacent
rows and check photo order using two independent sets of image details. Uncertain scans still go to review.
If the scanner background ends near the limit of the initial measurement, X5 Crop can read farther along
the same lines and check photo order against details at both ends. Photo edges still need separate confirmation.
When the top or bottom edge is unclear, X5 Crop can measure a minimum photo height from visible image details
and check the scanner background column by column. The margin check applies only within the verified area.
Uncertain strip ends still require review.
When X5 Crop can measure the widths of several interior photos independently, it also checks details
near the gaps to avoid assigning part of the first or last photo to its neighbor.
If a wide stretch of unexposed film precedes the first photo, X5 Crop checks whether it spans the strip
and verifies photo order to distinguish marks on the leader from the first image. Your count and blank
frames stay unchanged.
For a tilted photo at either end, X5 Crop can follow continuous image detail across the strip to check
whether a proposed edge would cut off a corner.
When only part of an edge is visible, X5 Crop checks the scan extent at the end of the strip and the gaps
on both sides of the photo to see whether the whole image could fit. It keeps the uncertain part of each
gap in both neighboring frames.
If the Review suggestion lacks enough margin and the full scan extent is verified, X5 Crop checks all
remaining layouts and inspects the pixels next to each gap. The strip stays in Review unless one set of
fixed crops can protect the photos in every remaining layout.
If a frame in the middle of the strip shows no clear image, X5 Crop checks the photo order from both
ends and keeps the frame count you specified. It can use two earlier photos with clear edges to check
the dimensions and look for film base between the scan edge and the photo.
It can rule out a layout that places the same edge inside the image on both photos.
It also checks both sides of the first gap to avoid mistaking the start of the second photo for the end of the first.
When enough measurements line up across the strip, X5 Crop checks the spacing on both sides of the
unclear frame. It also checks whether a continuous band of film base separates the end photo from the scan edge.
If it confirms that separation, it excludes the scan edge when measuring photo width. If one proposed edge
follows the scanner border and the other cuts into the image, X5 Crop can measure height from a photo with
clear edges. It protects the entire dark stretch and the visible area of every photo. It writes the full set
of TIFFs only if the same fixed crops protect every remaining layout and pass the margin checks.
A dark stretch alone cannot establish a blank exposure or a crop boundary. The strip stays in Review if
X5 Crop cannot confirm that every photo is protected.
When X5 Crop confirms the scan edges and finds continuous film base at the leader and in every gap,
it can protect the entire visible strip even if the top and bottom edges are uncertain. It writes the
full set of TIFFs only when the same fixed crops cover the measured edges and tilted corners in every
remaining layout.
When a gap narrows and disappears, X5 Crop checks the film base and both photos where the gap is still
visible. It can then rule out layouts that swap the end of one photo with the start of the next.
It also checks for continuous film base at both ends to avoid mistaking the scanner background for a photo edge.
X5 Crop can use other clear gaps on the strip to locate where a gap disappears, then check photo order
using two separate areas of detail in each photo. Clear gaps help rule out edges assigned to the wrong photo.
X5 Crop can measure the height of a photo with clear gaps on both sides and check every possible layout
even when the initial review crops lack enough margin. If a wide gap precedes a photo and the gap after it
narrows and disappears, X5 Crop checks the photo's position using measurements from both sides.
For a slanted photo edge beside a clear gap, X5 Crop checks each unclear section in the original scan.
When it has to estimate a photo's position between two others, it also checks how far the measured edges
on both sides can differ from their predicted positions.
Both crops still include any area that could belong to either photo. If the safe crop remains uncertain,
the entire scan goes to review.
X5 Crop also checks the edges of the entire scan and verifies the width using two photos with clear gaps
on both sides. Even when it cannot tell whether two photos touch, it can export the whole strip if the same
set of fixed crop windows protects every photo in all remaining layouts.
If the transition from film base to photo is gradual, the program checks both sides in the original scan
and accounts for the range of possible edge positions when checking the gap between photos.
If a gap is visible only in places, X5 Crop can measure photo height elsewhere on the same strip
where the gaps are clear. It checks the visible film across all possible crop positions for each photo.
It checks both photos beside the unclear gap together and protects the uncertain area in both crops.
If a narrow gap near the start of a strip is followed by a wider one, X5 Crop can measure both gaps
along the same scan lines to locate the photo between them. It exports the set only when every fixed crop
preserves the full photo and its margins. If any uncertainty remains about safety, the whole scan goes to review.
Changes in brightness within a photo can look like a frame edge. X5 Crop can trace the image back from
the gap between photos to rule out positions that would cut into the picture. It can also follow image detail
toward a gap. If film base or scanner background interrupts the detail, the edge stays under consideration.
X5 Crop writes TIFFs automatically
only when every photo on the strip passes the boundary and margin checks.
If only parts of a gap are clear, the program can recheck the film base across the original scan. If a strip
end is unclear, it can compare the spacing of image details in three regions to rule out positions that would
cut into a photo. The original scan stays available for review if any crop remains uncertain.
If only part of an interior photo edge is clear, X5 Crop can trace the transition from film base to image
at multiple points across the strip to check whether they identify the same edge. When the first two photo
widths can be measured independently, X5 Crop also checks the image at the start of the scan and verifies
the edge in the original layout. Automatic output requires one set of safe, fixed-size crops that works for
every remaining layout.
If an estimated photo position crosses a gap, the program can use verified gaps to recalculate the positions
of all photos together. A measurement taken on confirmed film base cannot establish a photo's top or bottom
edge. The margin can still include part of a neighboring photo.
When both the top and bottom edges can be traced across the strip, X5 Crop checks each against the
measured strip direction. To verify a gap, it looks for a location where it can sample both sides in full.
If the gap reaches a narrow black band at the scan edge, the program also checks both edges of that band.
On a strip with several photos, X5 Crop can use detail at both ends of each photo to rule out an evenly
spaced layout that would cut into the image. If the film base meets the first two photos at four independently
measurable edges, the program can use both measurements to check the photo width for the strip.
When an edge is only partly visible, the program can check the opposite edge of the photo. It can rule out
a position if the opposite edge would cross the entire gap in every case and both photos show distinct detail
on their respective sides.
If only one edge of an interior photo is known, the program can follow the original scan from the gap
into the photo. It can rule out an alignment if even the narrowest possible photo would extend through
confirmed film base in three separate regions. This check applies to the photo itself. The margin
may still include part of a neighboring photo.
If neither edge of a photo can be located at first, the program can check again using the measured width
of complete photos in the same arrangement. It accepts a new edge only when a measured gap links it to
the neighboring photo and a fresh width measurement agrees.
When the top or bottom edge remains uncertain, the program can check whether the fixed crop covers
the entire scanned height. If the scan cuts through the end of a gap, the program can also measure
photo height from the top and bottom edges of an interior frame. For arrangements found early in the scan,
it can check the original edges against the completed measurements before looking for missing edges.
If a bright line near a photo edge looks like a gap, the program can use other photos on both sides to align
the strip. It then checks both photos in full. Automatic output requires a verified gap and crops that protect
every possible edge of each photo.
When the same edge is detected again, the program checks the original measurements. It can rule out an
arrangement if that edge would cut off visible detail in three separate regions of the same photo.
Repeated detections count as one observation.
Once both ends of every photo are confirmed, the program can also check detail near the upper and lower
edges. If a faint local edge would exclude two separate areas of visible detail at every possible position,
the program rules it out as a boundary for the entire strip and checks the remaining alternatives.
When an arrangement relies on a single edge, the program can check the original readings against the
confirmed photo regions. It accounts for the uncertainty of every reading, including those combined into
one edge. This check rules out an arrangement only if it would cut off visible detail in all three regions
of the same photo.
A margin may include part of a neighboring photo. X5 Crop preserves the full photo and aims to keep
the margins small and even. Each remaining arrangement must pass its own checks, and all arrangements
must share a safe set of crops.
When gaps vary, the program can recalculate later photo positions from previously verified edges,
then check every edge at the original precision.
If a possible arrangement lacks enough evidence for further calculations, the program can use the remaining
processing budget to check other arrangements. It keeps the original scan for review if any unresolved position
could affect the crop.
For photos near the end of a scan, the program can check the last few rows or columns for image detail.
If the image continues past a sharp change in brightness, it can rule out a crop that ends there.
When the photo position remains uncertain, it keeps the original scan for review.
When photo order is confirmed and more than one short-axis interpretation remains, the program can verify scanner
background column by column from the measured dividers. It writes fixed-size TIFF crops when every window protects
each viable photo extent and passes the content protection and margin checks.
When a long blank area precedes the first photo, the program checks where that photo begins. Your confirmed frame
count stays the same, including any blank exposure you counted. If estimated photo areas overlap, the program can
trace a divider across the original scan to verify their positions. If the positions remain uncertain, it keeps the
original scan for review.

Boundaries found by different measurement methods are checked for a common physical line. Overlapping protection
margins alone do not merge distinct measured boundaries. An incomplete check requires review; retained observations
still need photo attribution, complete competition checks, and adequate output margins.
The program can use the original 16-bit brightness values to measure a low-contrast material edge. When every
original boundary point matches that material edge and both measurements support the same physical line, the crop
check uses the full uncertainty ranges of both measurements.
When a narrow band obscures a boundary's direction, the program can use original image texture on either side of the
band and check each crop interpretation separately.
A consistent tone on one side across multiple measured regions can help establish boundary direction. That edge can
be checked together with an independently measured same-side edge on the photo at the opposite end of the strip.
When both gaps and both ends of a three-frame strip have independent image evidence, the program can check the
position and crop width of all three photos together.
Association checks use confirmed physical conflicts to complete more checks within the existing budget. All feasible
interpretations remain represented, and incomplete checks still require review.

The program builds a physical template with a common W/H from the supplied format/count, then locates it using whole-strip
and local-edge evidence. Directly observed photo boundaries retain their native coordinates. Missing boundaries may be
inferred only from established common dimensions, position anchors, and checked adjacency relations. Aspect-ratio
information or outer support may help locate the crop, but cannot impersonate a direct photo boundary or override
counterevidence.

When the allowed common-width interval narrows, inferred boundaries use the updated range. Placement ambiguity and
competing interpretations still require every safety check.
For a single requested slot, independent qualified native evidence for both long edges can establish that slot's width,
while retaining its full uncertainty. A single observed side, an incomplete pair, or competing interpretations still require
the corresponding safety checks.
When all four long edges of two adjacent slots are independently qualified and their intervening separator is directly
measured, they can also establish a correlated common width while retaining the full observed variation. Shared material
does not add independent evidence or resolve photo order or placement competition.
Separator checks retain the full measurement uncertainty of both boundaries. For separator material already identified
in the scan, the program can recheck both edges along the same scan lines. If a local average obscures a transition,
the program can check whether neighboring original pixels connect that transition to the same film base. An uncertain
gap still goes to manual review.
Common-height checks across individual photos retain each boundary's complete native uncertainty and correlated ranges.
Physical conflicts, missing evidence, or insufficient output margins still require manual review.
When the scan independently establishes photo order, separators, and scanner edges, the program can measure boundaries
between the original scan lines. It writes TIFFs automatically when every fixed crop covers the visible photo and all
registered protection, and passes the content and margin checks.
Measured strong boundary points within each photo also undergo a complete association check, retaining the original
candidates and uncertainty. Automatic output requires independent support for every relevant interpretation and adequate
margin for their common crop window; successful local tracking still requires the remaining checks.
Crop proposals distinguish outer ends from internal photo boundaries. Support qualified only for an outer end does not
mask an independently measured boundary at an internal position.
Whole-strip spacing is calibrated from independently measured separators. Boundary pairs assigned within one
interpretation constrain that interpretation's spacing.
For a three-photo strip, two independently measured separators and one measured end can establish the
photo positions together. The opposite end and crop window still need individual protection and margin checks.
Repeated measurements of one separator count as a single gap location.
With enough independently measured separators, the program fits their positions and the individual gaps together.
Position anchors, common width, and pitch vary together while retaining the complete measurement ranges of direct
boundaries. Distinct legal contact or overlap interpretations still require review; more local support alone does not
exclude another interpretation. When position or contact relations remain ambiguous, each interpretation keeps its own
native boundaries and allowed position ranges for review.
Placement checks skip fits that cannot satisfy either the holder or the TIFF sampling area.
First and last photos clipped by a true TIFF edge remain eligible for individual checks.
Source-clipped diagnostic proposals also retain distinct contact or separator interpretations within the existing count
limit, with their protection ranges and output margins assessed separately.
Local boundary completion checks photo width against the full measured error ranges. Multiple possible boundaries
still require manual review.
When a complete separator pair is independently established, the program checks the correspondence of both ends
together before completing boundaries. Original pixel roles and other competing interpretations remain; ambiguous
correspondence or missing evidence still requires manual review.
Boundary tracking checks both light-to-dark and dark-to-light transitions while retaining original measurements and
their full uncertainty. Boundaries sharing measured points do not add independent evidence; recovered boundaries
must still pass qualification and safety checks.
After model projection, original boundary interpretations may also be retained for manual review, with their full
protection ranges and margins checked independently. Missing role or position evidence remains explicit.
Within the review capacity, original interpretations from successful and failed authority projections are retained
separately, with protection ranges and margins assessed independently.
When position remains ambiguous, the program can also check the complete top and bottom boundary set within each
photo of a retained interpretation and provide a full crop proposal. The report marks this proposal for manual
review. If the source TIFF independently establishes the extent and order of every photo, the program can check one fixed
window per photo against all viable interpretations. It writes TIFFs automatically when those windows pass the boundary,
content-protection, and margin checks for the entire source.
Reports retain direct-boundary proposals, calibrated-template proposals, and diagnostic proposals blocked by evidence,
with each proposal's geometric basis and unresolved reason. Counterevidence remains attached to diagnostic proposals,
which still require manual review.
The primary and retained competing interpretation each check their own boundaries and relations between adjacent photos.
Reports show evidence for registered partners and physical conflicts. Incomplete coverage of competing interpretations
requires manual review; fitting two proposals into one window alone does not qualify the result for automatic output.
Production reports retain the original competing-member ledger, all existing proposals, independent Review proposals,
and the final safety decision. The primary crop must also match its own measured boundaries, dimensions, and range
admission evidence. Missing or failed proof retains the proposal for manual review; passing geometry checks still
requires content protection and the complete crop's margin checks.
When the primary crop's top/bottom competition remains incomplete, the program also checks the complete boundary
sets already measured within each photo. Recovered output must independently establish a common size and pass
every member's safety, content-protection, and crop-margin checks; otherwise manual review remains required.
Completed boundary associations remain available for photo positioning. Placement alternatives require review when the
common windows for the full set have yet to pass. If a common crop exceeds its margin, reports may also retain its native proposals that
cover every requested photo, with their own boundaries and margins. These proposals still require manual review;
a local measurement of one photo cannot supply the other photos' crop proposals.
When positioning still has unresolved plural competition, Debug Analysis development
reports additionally check each historical member's own width, height, top/bottom association, and protection budget.
Historical interpretations can also be checked against each photo's own complete boundary set. Existing measurements
are reused only when the full inputs match and that interpretation independently meets its prerequisites. Its crop
windows and margins are checked separately; a qualified interpretation does not establish a common window for the complete set.
These reports distinguish qualified, physically refuted, and unresolved members.
A source measurement that verifies where a photo meets the film between frames can restore that boundary's
eligibility in the matching interpretation. Crop size, protection, and margins still have to pass.
Reports distinguish width measured from native photo pairs from joint derivations, retaining the
separator inputs and alternatives excluded during qualification. Width indirectly derived from a
boundary cannot establish that boundary's reliability; missing independent evidence still requires review.
Independent native width measurements retained within a joint width result can also bound additional
top/bottom checks. Their full measured range and original weak-boundary uncertainty remain protected.
When one end has a long film leader, the program can verify the start of the first photo, the other end,
and the intervening separators from the original scan. Complete boundaries from the first and last photos
can establish a common width when each pair is verified against a different separator.
Refuted records and their evidence remain visible; common windows cover the complete remaining set. Missing evidence,
failed fitting, or failed budgets do not exclude an interpretation. This validation does not automatically select another proposal.
When a positioning proposal terminates because of a registered adjacent-boundary conflict, reports can retain its
actual numeric state before rejection and recheck the original measurements in that state. The original failure remains
visible; only independently established physical evidence removes that interpretation's common-window obligation.
Members with missing qualification evidence remain in the set;
when prerequisites are unmet, their evidence remains and output geometry and budget are explicitly marked unevaluated.
Registered adjacency relations are jointly checked against each member's original boundaries. Missing independent
facts or an inability to preserve the original boundary assignments require manual review.
A weak boundary explicitly found to lack coordinate authority may leave the fit while its original observation and
counterevidence remain. Other boundary assignments must stay intact, and each interpretation must still pass its own
size, protection, and budget checks.
Complete photos with a measured width range can support further top/bottom checks for another photo missing one side,
including when the complete photos share separator material. The full uncertainty and original evidence remain,
and every photo must still pass its crop-protection checks.
Reports retain separate proofs for actual native-to-template boundary associations and original/current range admission.
Classification as clipping at a true source edge does not automatically grant range admission.
When native image texture reaches padding connected to the true TIFF edge and independently measured frame widths
place the physical end beyond the TIFF, X5 Crop can qualify the visible portion under the usual crop checks.
The report retains the original range check and the positioning records used for output.
Reports list the native pairs and measured adjacencies used in joint validation, roles lacking qualification,
and the original observation, when present, for each model coordinate outside the admitted range.
Independently qualified joint geometry retains the full original measurement ranges; narrower positions from a
single fit cannot replace physical protection. Manual review remains necessary when the full ranges exceed the fixed crop margin.
When a calibrated template has not been established, reports still list the original positioning anchors and their
qualification gaps. Raw observations with incomplete associations continue to require manual review.
Original complete-photo boundaries independently accepted by every interpretation can establish common dimensions;
each interpretation retains its own dimension ranges and protection requirements. Reports distinguish a positioning
stage's common window from the complete historical set. Passing some stages still requires manual review.
Where the film leader meets the image along a curve, X5 Crop can use the measured transition and the connected image
in the first source compartment to check positioning interpretations. Unmeasured areas remain uncertain and the crop
still has to pass protection checks for the whole photo.
When the actual gaps differ from the nominal spacing, X5 Crop also looks for continuous strips of unexposed film
and checks photo order against the image content between them. The first and last compartments extend to the TIFF
edges. X5 Crop excludes only independently verified scanner background and keeps the transition next to it.
When texture in three separate areas of the same photo extends past a proposed edge, X5 Crop can rule out
the layout that would cut into the image. For the first and last frames it also checks the scan edges and
which photo the texture belongs to. A lack of texture alone never rules out a layout or a blank exposure.
When several bright lines appear near the end of a strip, X5 Crop checks whether a continuous strip of film
base separates the image from the scanner background. If so, it can rule out layouts that mistake the scan
edge for a photo edge. The photo boundary still needs independent confirmation.
When the scan confirms both strip ends, all dividers and the image in every frame, X5 Crop also checks
proposed edges for interior photos. It can rule out a layout if the space between an edge and the opposite
divider is too narrow for the smallest photo allowed by the format. Any remaining layout must still pass
the image protection and margin checks before automatic output.
Once all dividers are confirmed, X5 Crop keeps them and checks any additional measurements at the ends of
the strip. Conflicting measurements require manual review.
Each crop must still pass the content protection and margin checks.
If a gap appears to be missing, X5 Crop can compare dark bands at several brightness levels across the strip.
Where the film base fades into the scanner background over a wider area, X5 Crop can trace that connection
outward, checking each pixel in the transition. Even when both edges of a gap are visible, X5 Crop checks
that the divider reaches both sides of the scan before using it to establish photo order.
It checks the original colors, the continuity of the film base, and the images at the ends. For both the first
choice and every alternative, any edge added later must belong to that photo. Dark bands alone cannot authorize
output, change the confirmed count, or remove a blank exposure.
If two layouts use the same boundaries but differ by one frame, X5 Crop checks the gaps and image texture at
both ends, along with photo width and frame spacing across the strip. If only one layout fits this evidence,
Review shows it first. Both layouts remain available. This check alone cannot authorize automatic output.
X5 Crop checks where a dark band lies to avoid sampling the film leader or a bright stripe as the film base
between photos. If neither edge can be located independently, X5 Crop checks whether both edges appear
together on at least two different scan lines. A single shared line cannot locate the photo, even if
the distance between the edges matches the photo width.
When two adjacent photos each have a missing edge, X5 Crop also checks the order of the two sides
of a gap to avoid assigning weak edges to the wrong photos.
X5 Crop keeps the measured gaps when comparing layouts so that rounding the coordinates
does not turn one layout into two alternatives.
When the film base color is hard to identify, X5 Crop looks for dark bands that persist at several
brightness thresholds along the strip. It checks each band against colors from the other gaps and
verifies photo order from both ends. Dark bands alone cannot authorize automatic output.
X5 Crop also follows image detail from a confirmed part of the photo toward the gap. If that detail
extends beyond a proposed edge, the program keeps it in the photo and checks the other possible edges.
It stops tracing where the detail breaks off.
If the top or bottom edge has several possible positions, X5 Crop can measure complete photos
inside the strip and check the visible area column by column. It can export automatically
when every remaining layout passes the safety checks and one set of fixed crop windows protects
every photo. Both crops retain any part of the gap that could belong to either photo. Otherwise, the entire strip
goes to manual review.
During manual review, the report can recommend the alternate layout if the original misses content
in three regions along the same side of one photo. The alternate must cover all measured content
in every photo, and both layouts must pass the margin checks. X5 Crop keeps the original layout
and still requires manual review.
If the scan shows only part of the first or last photo, X5 Crop also checks for dividers near the scan edge.
When measurements across the strip agree on a layout, the report can show it first for manual review.
The frame count stays the same. Parts of a photo outside the scan cannot be recovered.
When two layouts both miss image detail at one end, X5 Crop checks the edges and texture of each photo
for a shift of one frame. If boundaries remain uncertain, the revised layout still needs manual review.
A region with no texture may be a blank exposure.
If two layouts disagree about where adjacent photos touch, X5 Crop checks several scan lines for gaps
at both positions and compares frame widths and spacing across the strip. The recommended layout may
change, and you still need to confirm the photo boundaries.
For a narrow gap at an angle, X5 Crop looks for matching film base colors along several scan lines and
checks the whole divider against the original pixels. If a small patch of image detail touches the divider
and its ownership is uncertain, X5 Crop protects that area in both adjacent frames.
If a measured edge has no assigned role, X5 Crop checks it at several points from a confirmed gap.
Only when every point matches the slope of the original edge can it become a candidate for that photo.
Conflicting assignments still need separate checks.
When filling in a missing edge, X5 Crop checks the photo width against the original edge measurements.
The crop may include part of the gap between photos, but that gap does not count toward the photo width.
If part of the upper or lower edge is unclear, X5 Crop checks the film base and takes more measurements near
the gap. Measurements from an end frame can rule out short lines inside the photo. X5 Crop also checks color
and texture at several points between two dividers to catch parts of a photo assigned to a neighboring frame.
It checks each remaining layout frame by frame and keeps the original scan for Review if it cannot confirm the crop.
Two pairs of upper and lower boundaries may both fit the expected photo height. If one pair extends beyond every
measured outer frame on the same side and the other fits inside all of them, Review shows the enclosed pair first.
Both choices remain available for you to check.
When the first proposal estimates the top or bottom edge from the photo's aspect ratio, X5 Crop checks the
image, dark film base, and scanner background at several positions. If every position shows both transitions,
it protects the additional picture area and fits the same size crop around it. If the photo order is still
uncertain, the original scan stays in the Review folder.
If the first crop may cut off the end of a photo, X5 Crop checks the film leader, gaps, photo width and
distance between successive frames. When the measurements agree, it protects the additional image area and
balances the margins at both ends of each fixed-size crop. This updates the Review proposal only.
You still need to confirm the photo order.
If an opaque film leader has a curved edge, X5 Crop can trace the start of the first image column by
column and check the gaps that follow. If a dark strip remains at the far end, the program checks
where the last image ends and where the scan ends. Two distinct confirmed gaps let it measure the
first and last photos separately and compare their widths. If they agree, X5 Crop can check the height
of the last photo by tracing inward from both edges of the scan. If the two detected lines mark the edges
of the scan, X5 Crop follows the film base inward to locate the photo edges while keeping the outer area
protected. It writes TIFFs automatically only when the same fixed crops protect all photos under every
remaining layout and pass the safety checks. Unresolved conflicts keep the scan in Review.
If the original proposal may cut off part of a photo, it uses
these measurements to reposition the fixed-size crops. The original scan stays in the Review folder
when the photo height is uncertain.
If two possible frame orders place a photo slightly differently, X5 Crop checks whether the original
crop size can protect the image area required by both. If this works for every frame, it moves the
crops only as far as needed along the film. If the second order cannot produce a full set of crops,
the program can balance the first proposal's available margin along the film. The original TIFF stays
in Review for you to confirm the frame order.
When X5 Crop can measure both end photos and verify every gap between frames, it also checks the scanner
background above and below each photo, column by column. If several edge positions remain possible,
automatic TIFF output requires one set of fixed-size crops that protects the full image in every case
and meets the margin requirements for each frame. X5 Crop keeps your frame count and blank exposures.
For a single exposure, the same edge may look like either the beginning or the end of the photo. X5 Crop can check
the original colors and image texture on both sides. If the image signal continues through two distinct areas of
texture, X5 Crop checks the scan background above and below both areas. It checks each column for pixels that may
belong to the photo. Automatic output requires one fixed crop that protects every remaining possible photo area.
When several edge pairs point to the same gap, X5 Crop checks the area they share for a continuous strip of film
base. If the central samples show only blank film, it checks the remaining locations in that region. The entire
scan stays in Review if the program cannot confirm which photo the boundaries belong to.
When the photo order is confirmed and several short-axis positions remain plausible, measured separators and scan edges
can establish the complete visible area of each photo. The fixed crop must protect that area and all uncertain pixels
at the film end before automatic output.
With a short strip of visible scan background at the TIFF edge, X5 Crop can check the full-width background and the
film-base transitions. The crop preserves the entire uncertain strip at the end.
Where the film base meets a differently colored end material, X5 Crop measures the material join and the photo edge
separately. A fixed crop that covers the full short axis can retain the entire visible height while each crop is
checked for long-axis coverage, neighboring photo content, and remaining margin.
The measured divider and a confirmed short edge of the same photo can establish where a partial long edge belongs.
Each remaining short-edge interpretation and its crop margin still has to pass the crop checks.
Reports identify the positioning set used by the current decision, distinguishing current gaps from historical results.
This identity alone does not grant automatic-output eligibility.
For overlapping photos, top/bottom support is partitioned at the native boundaries and checked against the proven overlap range.
Manual review continues until the complete set has a compliant window under the same fixed dimensions.

Acceptance concerns the final crops: correct slot correspondence, no missing or duplicate photos, full protection of
confirmed content, and compliance with fixed dimensions, source bounds, and risk budgets. Internal boundary names need
not match human labels. For touching photos, one physical boundary may end the previous slot and start the next while
anchoring their common template. It remains one physical observation.
Every slot still needs sufficient position and protection evidence. The entire source enters `needs_review` if content
is missing, an internal boundary is crossed, necessary evidence is absent, or a competing interpretation cannot be fully
verified and protected. A score cannot replace these conditions or enlarge the fixed box.
The program checks complete separator material already identified in the scan. An interpretation is rejected if it
omits the other side of that material and thereby requires a photo wider than the format's physical upper limit.
Other interpretations must independently pass every safety check.
Material strips can also lie inside a photo. Competing interpretations remain when the correspondence between
boundaries and photo ordinals is unproven. Full endpoint uncertainty and material-center protection remain in later
association checks; a complete signed gap spanning zero still requires manual review.
Local support or shared measurement points alone do not establish a
continuous edge; another long edge cannot supply that missing proof to reduce protection.
Fewer generated candidates do not by themselves rule out earlier interpretations; resolving ambiguity still requires
independent physical evidence.
Passing the protection budget does not establish photo ownership; automatic output still requires every safety check.
Independent diagnostic proposals may use initial dimensions that measurements have not narrowed.
A larger diagnostic window or contact with the TIFF edge does not establish photo order or permit official output.

When photo ownership is established and several complete top/bottom interpretations remain, one fixed box may protect
them all. Automatic approval requires every interpretation to pass content containment and source-wide safety checks.
Touching or overlapping photos use the same checks and remain in review when evidence is insufficient.
If independently measured borders and film material enclose one photo, the program can check whether texture
continues across a proposed shared edge. The check can sample between the original traces when its work budget allows.
The original observation and counterevidence remain available in the report.
The program can also confirm one photo from measured film stock and connected image content at both ends. It checks
both proposed edges of an overlap against continuous texture in that same photo.
If one edge of a possible overlap is still unassigned, X5 Crop checks it against the measured gaps between photos.
If the edge lies entirely outside the proposed photo even after allowing for measurement uncertainty, X5 Crop
rules out that pairing. It still checks other possible pairings and the margins of every photo.
When the first photo has conflicting edge readings, the program can use measured film stock and connected image
content to distinguish the photo boundary from a signal within it. The report keeps the original measurements.
If the common window is too narrow, the program can use measured film stock, the full outer edge, and connected
image content to check whether a suspected edge lies inside the photo. The report keeps the measurements. Every
remaining interpretation still has to fit the same protected crop window and pass the source-wide safety checks.
When every interpretation has direct top and bottom measurements, the height range covering the complete set may
establish one source-wide photo height before fixed boxes are generated. Each interpretation retains its native
boundaries and full protection requirements. Missing members, insufficient evidence, or an over-budget common window
still require review.

Short-axis search completeness, independent boundary evidence, and output eligibility are checked separately.
When both film margins extend from the photo to verified material beyond it, they can bound the visible protection area.
When a lower edge is inferred, a continuous measured transition from the outside of an adjacent photo can
bound the protection needed on that side. If the next photo also lacks a measured lower edge, the program can
trace the original material column by column from the following photo and keep pixels it cannot identify as film
stock inside the protected area. Automatic output protects the measured upper edges and requires one fixed crop
window to cover every remaining interpretation.
When both ends of a photo have independent evidence, the program can check whether its border material connects to
the TIFF edge and whether image texture continues across a proposed boundary. The report keeps the original
measurements and counterevidence. Every remaining interpretation still passes its own protection and crop-margin checks.
An independently measured long edge and width can establish a photo's interior. Inside that area, connected image
texture can show that a proposed short edge crosses the image. Multiple measured transitions on the same film carrier
can also bound the visible area that the crop must protect.
The program can establish photo order when the original scan shows both strip ends and each divider's connection to the
TIFF edges. It measures the two faces of the film stock separately at each end. Once the stock at one end is verified,
its measured color can help check the scan exterior, stock, and actual image boundary at the other end.
At a strip end, continuous scan background that reaches the TIFF edge can confirm that some sample lines
fall outside the film. When a divider is missing some original trace measurements on one side, the program can measure
both stock-to-image transitions to check whether film separates the two photos. If one transition is too faint, the
program can use verified stock color from elsewhere on the strip to check how the divider connects to both images.
When the scan background varies in color, the program can trace the outer film edges from a verified divider.
Pixels that cannot be confirmed as background stay within the protected area.
Verified film stock and original image content from both neighboring photos can also rule out a proposed starting edge inside an image.
When there are more dark bands than expected gaps, the program can check photo order from both ends of the strip.
Darkness alone cannot establish a crop boundary.
If checking adjacent photos reveals uncertainty about their order, the program can still examine the
gaps in the original scan. When several top and bottom edges are plausible for one photo, it checks
whether the fixed crop protects the image for each pair. Unresolved scans go to Review.
When shadows resemble the film base, the program compares both sides of the gap along several scan lines.
If image detail at the gap could belong to either photo, it includes that detail in the area protected for both.
When the scan shows continuous image detail on both sides of a gap, the program measures each photo's
width separately to check whether the end of one photo was mistaken for the start of the next.
If the top or bottom edge is unclear, it can check the photo height using the adjacent frame.
On a tilted strip, the visible area can sit higher or lower in each frame. The program checks each
fixed crop against the full visible area of its photo. It rules out an arrangement if every allowed position
would cut into a photo. If a bright band lies beside a gap, the program also checks both sides of the gap
and both ends of the strip. It can export automatically when every remaining arrangement passes its checks
and the same fixed crops preserve every photo. Otherwise the whole scan goes to Review.
When a long section of film extends past the photos, the program traces image content from the gap in three
regions. This helps distinguish frame edges from lines outside the photo and changes in brightness within it.
Your frame count and blank exposures are preserved.
If less than a full frame fits at one end of the scan, the program can check every divider and photo for evidence
that a proposed layout would cut off visible image content. If the photo boundaries or safe crop limits remain
uncertain, the whole scan goes to review.
Once photo order is established, the program can use measured dividers and scan edges to check whether
each photo's full visible area fits its fixed crop window.
A common crop for each photo must cover
every remaining positioning interpretation and pass the dimension,
content protection, crop-margin, and source-wide safety checks.
When the scan establishes every divider and both outer rails, measured photo rims and connected image content can
verify a partial long edge on its own photo. The program writes TIFFs when every interpretation and the common crop pass.
When the photo extent and supporting boundary have independent evidence, the program may also measure original
pixels near the boundary's endpoints to check continuity and reduce positional uncertainty. New measurements of
the same edge apply to every relevant boundary combination, with all added measurement uncertainty protected.
Competing peaks, broken connections, or insufficient resources retain the original proposals for review. Automatic
TIFF output still requires the complete competing set, crop margins, and all scan safety checks to pass.
Even a completed search requires review when independent support is missing or later fitting exceeds its work limit.
Reports distinguish search completeness from whether the complete set meets later fitting limits; completing the search
does not itself grant output eligibility.
Per-photo checks allocate resources for the complete set of measured competitors. If a later check exceeds its limit,
the measured boundaries and reason remain available for manual review.
Unused fit allowance from earlier photos may support later photos in the same fit category. The whole-batch limit
remains unchanged, and every new result must pass all safety checks.
Memory no longer needed by a completed check is released for later photos, with the same resource limits and safety checks.
For manual review, reports may also offer a fixed-size crop centered on the complete protected region, alongside the
original proposal. The centered proposal has its own budget results; photo boundaries and all other safety checks still need review.
Conflicting combinations that assign different original peaks to the same sampling line are rejected before further
search, leaving its limited budget for the remaining complete interpretations. Sharing the same peak remains valid.
Every surviving interpretation still requires the full boundary, independent-evidence, and output-safety checks.
Boundary association also checks whether one direction can retain a majority of sampling lines in each of the three
sampled regions. Rejecting combinations that cannot coexist leaves the existing search budget for complete
interpretations, while preserving touching boundaries and each edge's original uncertainty.
When both photo positioning and top/bottom boundaries are ambiguous, reports retain existing alternatives for each
axis for manual review. These proposals still require complete safety qualification.
When capacity permits, reports may also retain another top/bottom interpretation already found during independent
positioning, with its own complete protection and crop-margin checks. Missing evidence or insufficient margins still
require manual review; retaining an alternative does not trigger automatic TIFF output.
When top/bottom interpretations remain ambiguous, Review proposals prioritize boundary pairs whose fitted height is
compatible with the current photo dimensions. All original competitors and uncertainty protection remain; proposal
ordering alone does not qualify automatic output.
If paired boundaries are supported only by broad uncertainty ranges and still lack independent evidence, the program
may also retain a manual crop proposal based on one boundary and the existing height range. The original paired
interpretations and full protection requirements remain; the single-boundary proposal must pass its own output checks.
The program also compares two-dimensional texture on both sides of longitudinal and short-axis boundaries in the
original pixels, adding background information that a single scan line may miss. All original peaks are measured
and checked against the available resources as a complete batch; an incomplete batch still requires manual review.
Local texture alone does not establish that fragments
belong to one photo boundary, and a local closure cannot cancel a required source-wide check.
Overlapping texture regions share calculations to reduce repeated processing while preserving the original
measurement points, results, and safety checks.
The program also compares smoothed texture within the same local windows to reduce the influence of grain noise
on boundary direction. Additional direction cues require agreement across independent regions of a complete edge;
photo ownership, full protection, and output margins must still pass their own checks.
When a long-axis edge receives an opposing direction, the program checks the original texture outside the transition
on both sides. A confirmed direction still goes through photo assignment, content protection, and fixed-window checks.
If a few samples are missing, the existing continuous extent must still be established. Missing rows count as unknown,
and support proportions continue to use all registered samples.
Longitudinal and short-axis edges use the same complete-sampling checks. New direction evidence for a top or bottom
edge must still pass photo-ownership, complete-competition, and fixed-crop margin checks.
Within independently established photo regions, the program also tracks original edges separately by the direction
of their brightness change, reducing interference between nearby inner and outer edges. Additional edges still
require continuity, background-side evidence, full uncertainty, and output-safety checks; brightness direction
alone does not establish a photo boundary.
Boundary pairing retains the full position range allowed by the original measurements, reducing omissions caused
by narrower fitted positions. Final crops must still contain the complete measurement uncertainty and pass all
safety checks.
When boundary measurements are merged, original boundaries that still establish complete coverage are retained.
Every competing interpretation and its full uncertainty remain subject to safety checks; missing independent
evidence still requires manual review.
When both longitudinal boundaries of every photo are independently established, the program also checks sampling
coverage and background texture within each photo's actual extent. A short photo can therefore retain valid support
inside a long scan. Every photo and its full uncertainty must pass; missing boundaries or unresolved competing
interpretations still require manual review.
When photo order and longitudinal boundaries have independent evidence, the program can also measure top/bottom
boundaries for each photo, retain every complete interpretation, and choose a crop that protects them all for that
photo. Shared measurements preserve the full measured range and avoid size shifts caused by repeated
representations of the same geometry. Independent pairs from complete photos may establish the source-wide height;
partial boundaries
still require independent position and height evidence. Official TIFFs require every photo, competing member,
protection budget, and source-wide safety check to pass.
Complete boundary pairs from unambiguous photos may independently establish the common photo dimensions. Direct-boundary
and enclosing-support interpretations of every other photo remain intact, including their full measurement uncertainty.
Each interpretation must fit the same fixed window; insufficient space or any failed safety check still requires review.
When independent complete-photo boundary pairs establish the size, the program may also retain one measured-size
Review proposal covering the original proposal's full protection. Debug Analysis marks this proposal separately;
unresolved local evidence and its failures remain visible, and manual review is still required.
If one photo still has an unresolved boundary, independently closed measurements from other photos can continue
to support this whole-scan Review proposal. The unresolved evidence remains visible, and the scan still needs review.
If a new common plan still needs review, the independent Review proposal may remain available alongside it.
The report shows each plan's protection and remaining margin separately.
A common plan with complete independent safety evidence can also use independent photo boundary pairs to establish
the photo dimensions. All original interpretations and protection remain. TIFF output requires every slot budget, content check,
and source-wide safety check to pass.
When photo extents have independent evidence, the program checks each photo's top/bottom boundaries before
continuing the whole-scan competing-evidence search. All checks share the same resource limits; any incomplete
required proof still leads to manual review.
When one photo has several feasible boundary combinations, the program retains each combination's complete
measurements and checks them separately. Safe output requires independent support for every legal combination
and one crop window that fully protects them all. A combination without that support remains a reason for review.
Confirmed longitudinal boundaries, photo order, and the full width range can also bound a measurement area;
an unconfirmed boundary cannot narrow that area by itself. Once photo order has independent support, the full
uncertainty of calibrated positions can support further top/bottom checks for photos without directly observed
longitudinal edges. Existing boundary and direction uncertainty remains protected; missing necessary direction
evidence or any failed safety check still requires manual review. Complete boundary pairs within one photo can establish
their local direction on a bent strip. Source-wide height measurements compare top and bottom at the same position.
Full original uncertainty and every competing interpretation remain protected; TIFF export requires all source-wide checks.
When top and bottom directions differ, each edge's complete native measurements can establish that they remain ordered
across the entire photo. Full uncertainty, competing boundaries, and the fixed crop window must still pass every check.
A completely measured set of enclosing supports can also bound a photo together. Every interpretation is retained,
and the shared crop window must pass each frame's margin checks.
The program measures continuing enclosing supports within the independently confirmed interior of that photo.
It uses the additional measurements for cropping when they fit every retained interpretation.
When a photo has several possible enclosing borders, the program can trace each side to the TIFF exterior and the
photo body. If both sides confirm the same enclosure, it enters the shared window check. Insufficient margin or
content protection still requires review.
The program can follow a verified enclosure across the full photo width to measure the carrier edge. It also protects
uncertainty along the long edges and continues to allow for changes in direction beyond the original measurements.
For a tilted border, the program protects each corner according to its distance from the measured area.
Confirmed edge pairs determine the crop position. Every remaining possible enclosure must fit that same window.
When the preceding or following photo has measured top and bottom carrier edges, the program can check those same
pixels to verify that the carrier continues across the target photo's full protected width. It checks the exterior colors
and crop margins using the target photo's own measurements and preserves the original measured boundaries and material.
If checking one edge cannot establish a safe crop, the program can use the remaining measurement budget to
check the opposite edge independently while keeping the original protection on the first side.
The program can check the TIFF exterior across each photo's full protected width when it verifies a complete
strip partition or two independently measured dividers establish the same exterior color. It preserves every
independently measured photo boundary and every pixel that differs from the verified exterior color.
If the remaining budget permits measuring only one carrier edge, the program can use that edge's independent evidence
to check the crop and retain the original protection on the opposite side.
When a measurement window cuts off a peak group, the program checks the full observable source trace for the original
peak and all physically compatible alternatives.
The program reuses recorded source measurements to check the full segment between two verified boundary samples.
All verified measurements contribute to photo protection when it checks the fixed crop window.
Partial longitudinal edges must also stay inside the guaranteed top/bottom aperture over their complete original sampling
span. Passing a narrower statistical box does not replace the full uncertainty check.
Near a true TIFF edge, crop protection is checked against the pixels visible in the source. Off-image regions do not
inflate protection in the other direction through boundary tilt. Full original uncertainty and safety checks remain;
internal holder-lane boundaries cannot trim this protection.
When coarse and fine measurements are proven to share the same original boundary peaks, and an independently
continuous edge and every competing continuation pass validation, the program can use the fuller measured span
to protect output. Original intervals and local variation remain protected. Extrapolation beyond that span still
carries its full uncertainty; missing evidence requires manual review.
Coarse boundary tracking also uses the full sampled span to reduce unnecessary extrapolation near the strip ends.
Boundaries and photo ownership must still pass all safety checks.
When membership search is complete, alternatives that cannot undergo additional fitting remain in the full raw ledger
for independent peak-association checks; their output eligibility is still assessed separately.
Peaks selected by tone or texture also retain their full provenance so coarse and fine measurements can identify
the same original peak. Boundary roles and continuity of the whole edge still require separate validation;
a weak gradient or local signal alone does not establish photo ownership.
For independently supported top and bottom edges, the program can measure the missing tail between original sample
lines. The edge gains a larger proven continuous span only when original peaks, the complete connection, and full
uncertainty pass validation. Multiple peaks, a broken path, or insufficient measurement budget require review.
The full signal group used to select each peak must also have both sides observed within the original query.
A locally connected response does not replace that evidence.
Boundary fitting over long sampling spans uses a consistent numeric scale to reduce evidence gaps caused by
premature solver termination. Raw measurements, full uncertainty protection, and boundary eligibility still
require their own checks.
When several peaks could belong to a broad boundary, the program checks their associations within the same
resource limits. After the search finishes, the report identifies any remaining positioning or crop checks that
require review. An incomplete search sends the whole scan to review.
For independently supported long-axis edges, the program can also measure connections between original points.
Once original peaks, full signal groups, and a common straight-line range pass validation, those measurements can
reduce uncertainty in positioning and photo width and contribute to actual output protection. Existing error,
material-center ranges, and newly measured local variation remain protected. A connected edge alone does not
establish photo ordinals or the true first and last boundaries.
A TIFF edge does not invalidate fully measured connections inside the image. Missing observations on either
side of a signal group still require manual review.
Connection checks reserve resources for complete measurements while retaining original peaks, full signal groups,
and uncertainty. Missing evidence or an insufficient whole-batch measurement budget still requires manual review.
When an original peak already fails a necessary connection condition, the program records the evidence gap and
avoids that dense measurement, leaving resources for later required checks. Passing this precheck still requires
verification of the complete connection between original points.
When complete peak refinement cannot fit, the program may use a conservative proof based on complete signal ranges,
including observation of their weaker gradient tails. Every compatible branch and its full uncertainty contribute to
positioning and output protection. Missing tails, disconnected original points, or no common straight line still require review.
After a complete batch, unused measurement reservations can fund later required checks. The whole batch must
still fit the resource limits before reading source pixels. Reports distinguish a missing selected original peak
on the connected response from multiple compatible peaks; both require further evidence.
An edge can proceed to further validation when an extra connected branch is incompatible with its original
complete physical range. All branches remain recorded, and a common line, original peaks, and full uncertainty still
require checks. Newly measured local variation can increase the required protection and still require review.
Reusing the same evidence does not add independent support. Source provenance, boundary roles, and full uncertainty
protection remain subject to their own checks.

Development reports retain the original material bands and boundary sources behind outer-material candidates.
Photo ordinals and the true first and last boundaries still require independent evidence.

Separator material is checked for adjacency using the actual coordinates on each scan line. A line with an intervening
boundary does not support the outer pair. Local and source-wide separator relationships are checked separately; relations
with insufficient evidence remain subject to review.
When transition pixels affect the separator measurement, the program can check the interior bounded by both edges
using the original 16-bit pixels.
If only one edge of a photo is clear, X5 Crop can check the photo width and separators along multiple
scan lines to determine where the opposite edge could be. The crop must also protect the corners of
a tilted photo. If the program cannot verify that protection, it sends the whole scan to review.
When the fixed crop height covers the entire scanned short axis, confirmed photo order and independently
measured long-axis bounds can qualify a crop that keeps the full scan height or width. When a measured
film-base separator reaches the TIFF edge or continuous scanner background, adjacent crops may share
that film-base area. The margin rule below applies when the photos are closer together.
If every separator reaches the same TIFF edge, X5 Crop checks the scanner background on the opposite side and
at both ends of the strip to verify the visible extent of each photo.
When photos are spaced farther apart than expected, X5 Crop checks their spacing and order against measured
edges from several photos. It also checks whether a narrow strip of film base connects the photo to the scanner
background. If the scan ends partway through a separator transition, the program requires independent background
measurements at other separators and both ends of the strip. It keeps the entire transition in both adjacent crops.
Insufficient evidence sends the scan to review.
Before fitting a non-overlapping sequence, the program checks whether adjacent boundaries can retain their order,
so a clearly conflicting pair does not distort other photo positions. Uncertain ranges remain subject to review;
actual overlaps are assessed using independent overlap evidence.
Clearly incompatible photo edge pairs are kept out of positioning. This check uses the full allowed photo width and
measurement uncertainty; original measurements and other interpretations remain available.

Debug Analysis shows the primary, runner, and retained proposals with their evidence, coverage results, and blocking
reasons for inspection. Reports preserve the original evidence and failure reason for each displayed interpretation;
displaying one does not grant crop or automatic-output authority. The current Runtime does not use development ranking
scores to select crops.
When the budget permits, development reports preserve original-peak provenance on both axes so the same original
measurement can be checked. Matching provenance alone does not establish boundary continuity, photo identity, or ordinals.

Holder fill is assessed only after placement by asking whether another W fits beyond either outer. It never searches for
or centers a placement. Both lanes of 135-dual must be complete.

## Margins, image protection, and deskew

X5 Crop measures photo dimensions and positions across the strip, then chooses each crop individually.
It aims for a margin of about **3% per side** relative to the photo width and height, and writes each
TIFF directly from the original scan in one pass. **TIFFs from the same strip can differ in pixel dimensions.**
Extra space for one photo leaves the others free to use narrower margins. The margins along and across
the strip can also differ. This applies to both horizontal and vertical scans.

X5 Crop uses the frame size measured across the strip to check each photo’s margins. Where both
film edges are clear, it can follow them across several photos. It checks the original scan for
each photo before trimming equal amounts of extra background from both sides. This keeps the
center in place and leaves the other pair of margins unchanged. A photo with uncertain edges
keeps the extra space it needs.

X5 Crop checks the distance between the two long edges of the image near the start, middle, and end
of a photo and compares it with other photos on the strip. Where the measurements are farther apart,
it reserves more room for possible tilt. If the measurements agree and both sides have extra space,
it can trim both margins equally, keeping the photo centered on that axis. On a vertical scan these
are the left and right margins. If the other two edges are also clear, X5 Crop can reduce excess space
on both axes at once. It checks each axis independently against the original scan to protect all four
corners, even when the photo is tilted.

If the film ends before the scan does, X5 Crop checks the actual end of the strip and the film edges
beside each photo. It can follow both edges from a neighboring frame and check the background column
by column. Along the strip, it checks both ends of the photo at several points, both faces of each
adjoining gap, and the width of another complete photo. When these checks confirm extra space at both
ends, it can trim equal amounts while keeping the photo centered.

Even when the spacing between photos cannot be predicted, another complete photo farther along
the strip can confirm the frame width. When both ends of each photo are clear, X5 Crop reserves
the full frame width measured from either end and allows for tilt before trimming extra margins.
If the measured edges have already helped center the photo, X5 Crop can still use a second
photo to confirm the width. It then removes equal amounts of excess space at both ends
without shifting the corrected center.
When three consecutive photos and both gaps are clear, X5 Crop can also check the leading edge of
the middle photo against the following photo's width and the trailing edge against the preceding
photo's width. The two gaps can differ in size. Broken or estimated edges get extra room for
uncertainty. After checking the scanner background column by column, X5 Crop can trim one margin
without moving the opposite edge if every plausible position agrees on which margin is wider.

When a uniform bright background surrounds the scan, X5 Crop checks both film edges near the
start, middle and end of each photo. It then checks each column before trimming the background.
If your count includes a blank first frame, X5 Crop can still check the interior photos individually.
It keeps the original protection for the blank frame, the photo next to it and the last photo.
Even when it trims the top or bottom of one photo, X5 Crop uses the original height to check
both ends of every photo so tilted corners stay inside the crop.

The scanner background can change color along a strip. X5 Crop checks the film edges at both ends
and at the gaps between photos, then checks the background column by column. When the measurements
agree across a photo, it trims the wider margin first. If the scan itself is narrow, X5 Crop preserves
the visible image without adding space to reach 3%.

X5 Crop checks both film edges near each photo so a bend in one spot need not widen every crop.
If the scanner background darkens and brightens again, X5 Crop checks both changes in the same
column of the original scan. It also checks that nearby columns lead to the same film edge.
Even one uncertain column protects that part of the margin. To judge whether a margin is too wide,
the program accounts separately for the precision of the gap and film edge measurements.
If the original image bounds and both film edges agree that the opposite margin is wider,
X5 Crop can still remove confirmed excess background on that side alone. It checks both photos
before trimming film base between them. If it must infer an edge from a distant reading or the
other end of the photo, it keeps room for the uncertainty in that position.
When the measured image edges, tilt and local film edges agree on which margin is
wider, it can trim more from that side. Otherwise it trims only equal amounts of confirmed background.
Where both film edges are continuous, X5 Crop checks the full transition from the first color change
to a continuous band of film in each column. Even one conflicting column or possible photo position
can prevent it from trimming more on one side.
If only part of the film shows at an end, X5 Crop can check the extent of that part from a second
direction. It keeps the transition and compares the margins where both edges are continuously
visible. A conflicting reading on even one side can prevent an uneven trim.
If both film edges turn and end together within the scan, X5 Crop checks the corner column
by column and verifies the background all the way to the edge of the scan. It trims one margin
alone only when every measured section agrees that this margin is wider.
If an estimated edge extends into the scanner background, X5 Crop can check which positions
and angles fit the measured edge together. Complete photos farther along the strip help confirm
the frame size. It trims the outer margin only when all possible photo positions agree that
it is wider, keeping the transition and the opposite edge in place.
When bright scanner background shows on both sides, X5 Crop also checks for continuous edges
from inside the film outward. If several photo heights fit the scan, it protects the area required by
each one. It trims only confirmed excess background on the wider side, keeping even isolated color
changes and the transition next to them. The opposite edge and other photos can stay in place.
If the strip runs at an angle across the scan, the photos can shift from one side to the other.
Where the film edges are clear at both gaps around a photo, X5 Crop checks both edges column by
column. It removes only excess background on the wider side that it can trace to both gaps.
If a column fails this check, the photo keeps its original margins.

When some photos need extra room because their positions depend on film spacing, the program can
still trim other photos whose two ends it can measure directly. If only one side of a gap is clear,
it can follow the gap to check color and brightness changes on the other side. X5 Crop uses the photo
size measured across the strip to check whether both ends point to the same oversized margin.
It trims only the excess on that side and leaves the opposite edge in place. If an estimated edge
lacks consistent support along the gap, X5 Crop keeps the crop centered at its original position.

When only one end is clear, X5 Crop can check the width against at least two complete photos on
the strip. It keeps the widest possible frame, including tilted corners and the transition at each
end. If extra space remains on both ends, it can trim an equal number of pixels from each.
A possible image edge in the area to be removed on the estimated side keeps the original crop in place.
If the clear end borders a complete photo, X5 Crop can also follow both edges of the gap and
check the width against another complete photo on the strip. Each photo keeps the space it needs,
even when the top and bottom edges vary. This check covers both ends. If either cut could cross
an image edge, the original crop stays in place.

For a slanted gap, X5 Crop checks the edge at several points along its length. If only one end is
unclear, it can check nearby color, brightness, and texture. A consistent edge can reduce the extra
space allowed for tilt. Conflicting measurements keep the wider margin.
When uncertainty about both position and tilt widens the same border, X5 Crop checks the colors on
both sides of the gap and examines the strip it would remove column by column. If the film base
continues across that strip, it can trim just the wider border and leave the opposite edge in place.

X5 Crop allows room for deskew and pixel rounding while protecting the entire image and all four corners.
When an edge is uncertain, the program can recheck both outer edges of the film at that photo.
Margins may exceed 3% or be uneven near the end of a scan. Wider margins still allow automatic output
when all safety checks pass.
If a bright band extends from the film to the edge of the scan, X5 Crop can check its width for each
photo. When it can locate the film edge, it trims only the background side and keeps the transition
area. If the edge is uncertain, the original coverage stays in place.
At either end of a strip, X5 Crop can check the scanner background across the full width of the film.
The first color change in any column limits the trim, protecting the transition and tilted corners.
If the edge direction is uncertain, X5 Crop keeps the original coverage.
If the estimated film edge extends into a uniform scanner background, X5 Crop checks both
measured ends of the photo. When they agree that this border is wider, it can trim excess
background connected to the end of the scan. The transition and the opposite edge stay in place.
When unexposed film separates the photo from a bright scanner background, X5 Crop can check the
color transitions on both sides of the strip to avoid overestimating photo size. It retains the
original edges when checking that the crop preserves the entire image.

When two lanes share photo measurements, the program retains both lanes' full dimension constraints.
Conflicting constraints keep the entire source in manual review.

X5 Crop aims to keep the margins small and balance each pair of opposite sides. Near a scan end,
it follows the angle of the divider to check both photos. When those edges are clear, it can trim
the wider margin while holding the other side in place.
If a photo reaches the end of the scan, X5 Crop also checks for a continuous band of film base
between it and the preceding photo. When it can verify both photos' extents, it keeps the scan
end in place and trims excess space only on the side facing the preceding photo.
When a continuous band of film base separates the photo from a marking at either end of the strip,
X5 Crop keeps the band and its transition while trimming excess space toward the marking.
For a photo with an estimated position, it checks how far a tilted edge could extend across the
visible film and leaves room for every plausible position.
When a continuous band of film base separates two photos, X5 Crop checks the image on each side.
If it can verify both ends of each photo, it can trim just the wider margin of each crop.
When several edges appear near a gap, X5 Crop follows the gap and checks colors on both sides
of the entire transition, keeping every possible photo edge. A change in brightness inside
a neighboring photo can look like another edge. X5 Crop can trim the extra space this creates
only when the scan establishes where that line belongs and independently confirms the edge
of the current photo. For a photo between two gaps, it trims a border only when both ends and all plausible layouts
agree on which side is wider.
Even when some photos on the strip have estimated positions, a photo with two measured edges
may need less extra space for variations in film advance. X5 Crop checks its size against two
other complete photos before trimming that space.
For a photo with an estimated position between two complete frames, X5 Crop checks each neighbor's
width and follows both gaps along their tilt. It trims the wider border first when the evidence
identifies it. If both ends are estimated, it usually trims both sides equally.
When a gap on one side looks wider than expected, X5 Crop checks brightness, texture and the
neighboring photo's edge at several points along the gap. It can trim that side alone if the
readings agree and the full estimated photo area remains protected. The opposite edge stays in place.
If the band ends partway
across the strip, the program rechecks tilted edges over the visible film to reduce excess margins.
Both crops keep any area that could belong to either photo. When X5 Crop estimates an edge from the
width of other photos on the strip, it can check that estimate against a clear gap and the measured
edge of the neighboring photo. This can reduce excess margins across the strip while keeping the
entire gap and all image corners. A margin may include part of a neighboring photo. X5 Crop does
not widen the opposite margin to keep that area out. If any photo cannot be preserved in full,
the entire scan goes to review.
When the scan clearly shows both strip ends and the internal dividers, the program can check photo width
using the first and last frames. Unresolved top or bottom edges or uncertain frame identity keep the entire scan in review.
If only one side of a divider is clear, the program checks whether that edge connects to the photo side of the film
base. This helps distinguish the boundary from isolated spots inside the divider.
For a narrow divider, the program can also check the red, green and blue channels to see whether the two
edges stay apart all the way across the strip.
When a dark area of a photo blends into a divider, the program checks whether the film base runs across the strip
and looks for image texture in different parts of each frame. If the top and bottom edges are unclear in the
middle frames, it can also follow the film base and measure photo height at several points in the first and
last frames. When only one edge of a photo is visible, the program can check the images on both sides of a
divider. It rules out a placement if even the minimum photo width would put the opposite edge beyond the entire
divider after accounting for measurement uncertainty. If the order or extent of the photos remains uncertain,
the entire scan stays in review.
When the scan background is visible at both ends and every divider is clear, X5 Crop measures the first
and last photos from both sides and checks the frame order against the image texture in each photo.
It keeps any dark strip at the end in the area under review.
When a long black leader is present, X5 Crop checks both edges of every divider. If part of the first or last
photo has little texture, it traces the image from two textured areas to see whether it continues into that
region. It preserves your frame count and any blank exposures.
It also checks the frame order against two distinct sets of image details to rule out arrangements that
would cut into a photo or leave too little room for a full frame.
If an interior photo has a missing edge or an edge was assigned to its neighbor, X5 Crop can recheck
both dividers around that photo. If two measurements of a divider differ, X5 Crop checks the original
edges and accounts for uncertainty in both measurements. If the first photo seems to end early, it
traces the image from three areas to check for detail that continues toward the divider.
For bright images, it compares the scanner background, film base and
image at the same locations to measure photo height. The strip stays in review if the crops might still
cut into the top or bottom of any photo.
If it can also measure photo height, X5 Crop checks the scanner background across the full width of both
ends and checks the corners of every photo. It keeps any material that could belong to either adjacent photo
in both crops. The whole strip can be exported automatically when the same fixed crops are safe for every
remaining frame arrangement.
After locating an edge in the scan, X5 Crop checks the area it originally searched. If it can verify that
the area served only to find that edge, it protects the measured edge, including tilt and measurement
uncertainty. It still protects any other possible photo edges.
If the earlier estimate falls inside a divider, X5 Crop checks the extra area column by column.
It keeps the full column if even one pixel is uncertain.
X5 Crop checks the same boundary at several points to distinguish a tilted photo edge from a line inside the picture.
If the first photo appears to start outside the scan, it checks that estimate against the scanner background
and both measured edges of the photo.
If the scanner edges have a color cast, X5 Crop compares channel levels and color differences with texture
in each photo to check the order. The entire scan stays in review if any photo's extent is still uncertain.
If two neighboring photos claim that same edge, the program checks it at multiple positions in the original scan.
It rules out the incorrect assignment only when the measurements resolve ownership within their error bounds.
When the original scan independently establishes the photo order and each photo's extent, several interpretations
can share one fixed crop. Every remaining combination of boundaries must preserve the entire target photo and pass
its margin checks before the TIFFs can be exported automatically.
If edge markings obscure a reading, the program can follow the continuous film base in the original scan to
check the top and bottom edges. An uncertain outer boundary cannot set the crop position. If any such boundary
would leave visible content outside the chosen crop, the entire scan goes to manual review.
The shared TIFF crops use independently measured dimensions. The report retains each interpretation's budget
at its original dimensions for inspection.
Each boundary's own position and angle ranges determine its complete protection. The box must contain all visible TIFF content,
including tilted corners. When credible evidence requires a complete
physical envelope that cannot fit inside the fixed box, the whole source enters `needs_review`. An offset within the
fixed box is not independently rejected when all visible photograph content remains protected.

When independent evidence uniquely establishes both photo edges, the program uses those coordinates to choose the fixed
box position rather than replacing the measured height with an inferred height inside the frame. Continuous outer support
can provide position evidence only when the credible complete physical envelope fits in the fixed box; local support does
not authorize extrapolating the whole strip, and calibration does not turn support into a photo boundary. Missing,
conflicting, or unresolved evidence still requires Review.

A true TIFF edge may be source-clipped, and the report records that fact. Edge clipping is limited to source pixels that
actually exist; it never expands or shrinks an internal photo boundary. Crossing an internal lane or other authority
boundary still enters review and cannot be bypassed by shrinking the window. The fixed box cannot be enlarged by taking a
union.

Two-dimensional content is a conservative veto on the final fixed box: reliable content crossing its boundary blocks
automatic output, while an in-box offset does not independently move the position. When one edge and the common width
infer the opposite edge, the complete allowed position range is used to select the fixed box; the window is not shrunk and
content protection is not bypassed. Local boundaries with established coordinate support remain available when weak
boundaries are reassessed.

Deskew is optional cleanup after automatic approval and never participates in detection or the Gate. `--deskew auto`
rotates only when both sides support one stable small angle; missing, conflicting, or excessive evidence preserves the
source orientation. `--deskew off` skips observation. When rotation is applied, the source and already-safe polygons use
the same affine transform before an axis-aligned envelope is taken. Small black no-data corners may remain, but protected
content cannot be cut. Deskew's axis-aligned envelope, true-TIFF edge clipping, and integer rounding can change final
pixel width and height.

## Install the Development Source

Use a complete repository checkout. Do not copy only `X5_Crop.py`, and do not treat GitHub's generated Source code
archive as a stable release package. Regular users should download v4.2.8 from
[GitHub Releases](https://github.com/rrriiicccooo/X5-Crop/releases).

The V5 development source supports Python 3.12–3.14:

- macOS: `tools/install/X5_Crop_Mac_install.command`
- Windows: `tools/install/X5_Crop_win_install.bat`

The same installers are under `install/`, without the `tools/` prefix, in a future V5 Release package.

Setup finds 64-bit Python 3.12–3.14, reuses dependencies that meet the required versions, and installs or updates the rest
through their recognized package manager. Unknown ownership stops before changes. Homebrew is not required, and no private
environment is created.

To remove dependencies, run `X5_Crop_Mac_uninstall.command` or `X5_Crop_win_uninstall.bat`
in the same folder under the original user account and Python environment. The uninstaller removes
only user packages it can trace to this setup and that no other installed package requires.
It keeps pre-existing, shared, or independently reinstalled packages. For an older receipt, use the
uninstaller from that version. If the user directory has changed, switch back to the original environment.
An incomplete removal leaves the receipt in place for investigation.

## Input Contract

V5 production input must be:

- a one-page TIFF;
- unsigned 16-bit samples;
- three-channel RGB with contiguous planar configuration;
- `NONE`, `LZW`, `DEFLATE` / `ADOBE_DEFLATE`, or `ZSTD` lossless compression;
- TIFF Orientation 1–8.

An out-of-domain file becomes `runtime_error`; it is never silently converted. Orientation is normalized on read and
official output uses `Orientation=1`.

## Run

In the repository root, run the command with one TIFF or a scan directory. Use `python3 X5_Crop.py --interactive` to
process TIFFs in the current directory interactively. A future V5 release package provides macOS and Windows double-click
launchers.

Command-line example:

```bash
python3 X5_Crop.py /path/to/scans --format 120-66 --count 2
```

Main options:

- `input`: one TIFF or a directory; defaults to the current directory;
- `--output PATH`: a fresh output directory;
- `--format`: `135`, `135-dual`, `half`, `xpan`, `120-645`, `120-66`, or `120-67`;
- `-n, --count N`: explicit slot count; omit it to confirm the default complete count;
- `--layout`: `auto`, `horizontal`, or `vertical`;
- `--deskew`: `auto` (default) or `off`;
- `--jobs N`: source concurrency, default 1 and maximum 3;
- `--debug-analysis`: write 1,800 px wide, height-adaptive three-panel diagnostic JPGs, a development report, and a
  summary, but no official TIFFs;
- `--interactive`: prompt for format, count, deskew, and Debug Analysis.

There is no `--overwrite`. The target must not exist. Use different fresh directories for Debug Analysis and official
cropping; an official run always rereads the source TIFF. If another operation creates the target during processing, it is
preserved and publication reports an output error. Publication also stops if the filesystem cannot guarantee atomic
no-replace behavior. On macOS, write to a fresh directory on an APFS/HFS+ volume that supports atomic no-replace
publication. If needed, copy the completed output directory to exFAT afterward.

## Status, Output, and Exit Codes

Each input has exactly one terminal state:

- `approved_auto`: writes the complete official TIFF set;
- `needs_review`: writes no photos and retains the minimum missing fact and suggested action;
- `runtime_error`: this input failed while other inputs continue.

Debug Analysis shows the template, observations, winner/runner, raw and guarded aspect-ratio intervals, inferred H, the
fixed source-space window's size and position, content-protection evidence, and first blocking reason. It also shows
`DESKEW APPLIED`, `ROTATION NOT NEEDED`, or a typed `DESKEW SKIPPED`. It reads the same detection facts and never solves
geometry again. The development report retains the exterior-region plan as not requested. These statistics are
not part of automatic measurement and provide no holder identity or crop authority.

Default output:

```text
x5_crop_output/
  source_name_01.tif
  source_name_02.tif
  needs_review/
  _debug_analysis/
  x5_crop_report.jsonl
  x5_crop_summary.csv
```

The JSONL report uses compact UTF-8 encoding, with one complete record per line, and can be read with standard JSON tools.
`photo_geometry.complete_phase_validation_requested` records whether complete historical-member qualification
diagnostics were requested: `false` for ordinary cropping and `true` for Debug Analysis and golden verification.
This post-selection development check does not participate in current candidate selection or automatic approval;
all proposals and actual outputs still undergo the production safety checks.

Exit codes:

- `0`: published successfully with no `runtime_error`;
- `1`: published with a runtime error, or every input failed;
- `2`: CLI, input-set, or preflight failure;
- `3`: a fresh output directory could not be published safely.

Official TIFFs are read and written only by `tifffile + imagecodecs`, with checks for bit depth, channels, ICC,
resolution, supported metadata, lossless compression, and `Orientation=1`. Each run writes staging and publishes with one
rename; an existing target is never traversed, replaced, or deleted.

License: MIT — [GitHub LICENSE](https://github.com/rrriiicccooo/X5-Crop/blob/main/LICENSE)
