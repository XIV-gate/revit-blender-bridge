# Verification history

## 0.7.0 local validation

Revit 2027.2, Blender 5.3.1. A previously upgraded 59,924-element model was scanned with a writer handle sharing reads. Exported 16 selected elements. Catalog timings were 58 s initially and 22 s on reuse. The texture retest found 11 maps including wood and concrete base colors in Blender. Replacing the disposable source with another RVT at the same path produced a 49-element catalog and one prepared model matching the new source digest. Source hashes were unchanged. This measures a catalog and a subset, not a full export or a legacy format upgrade.

### Full model, 2026-12-15

Blender 5.3.1 and Revit 2027.2, local ZIP, all 19,218 entries of a Revit 2024 facade model selected, family mode, medium detail, curves 5, distance filtering off. Cold import finished in 265.61 s including upgrade. 12,676 placements became 104 objects with 2,946,996 triangles. After shutdown the 259,027,936 bytes included one prepared RVT (235,364,352 bytes), catalog and diagnostics. Reopening the blend verified 19 packed images and identical face and UV usage for all 14 supplied maps versus the baseline.

Separately relinked 20 appearance references on a disposable upgraded model, saved under the same test name and refreshed the previous scene. The changed source invalidated reuse. A subsequent full import using this edited prepared model took 99.91 s. The two inputs differ in linked drawing content. The optimized worker produced byte-identical geometry on the edited input.

To exercise another disposable source, run tools/run_blender_test.py with --workspace, --blender and --script tools/test_full_package_import.py. Set RBB_TEST_RVT inside the isolated workspace, RBB_PACKAGE_NAME and RBB_REVIT_EXE to absolute paths, and RBB_SHARED_LOCALAPPDATA to the root containing the registered loader. This opt-in test stages the versioned worker and writes a JSON report. Reopen and inspect materials separately.

### Group cut regression, 2026-12-15

A workshared 2023 model previously rolled back on InstanceNotCuttingAnything. Revit 2027.2 offered only deletion of the offending instance. The worker verified the original wall and group type after reopening. The source SHA-256 stayed unchanged. An exploratory family-mode run produced 50 objects in 472 s. The guarded instance-mode run on Blender 5.3.1 reached DONE in 528 s with 32,126 selected entries, 16,590 objects and 1,866 meshes. No prepared copy was published. A follow-up test used a bare type ID against a composite UI key and failed after DONE. A separate geometry-only reimport of the same USD checked catalog IDs against nonempty Blender meshes and found all 25 active grille instances. The excluded group member was outside that set. No claim of visual equivalence for the cut or linked files.

All six variants compiled. Protocol assertions 305/301/301 and prepared assertions 44 per target passed. Python suite 270 tests with one skip. Final package install passed on Blender 4.2.14 and 5.3.1. The only archive changes after the instance test were the user guide and its manifest digest.

## 0.6.1 Stable — 2026-12-08

- Published as stable/latest v0.6.1. Anonymous updater and actual GitHub ZIP download/digest validation pass in both Blender 5.3.0 and 4.2.14. Asset SHA256 matches the tested package.
- 266 Python tests: pass, one privilege-dependent skip. C# prepared-cache tests: 41 assertions on each of .NET Framework 4.8, .NET 8 and .NET 10; protocol assertions: 275 / 271 / 271. All six worker variants compile. Frozen loader files and registration remain unchanged.
- Isolated Blender 5.3.0 and 4.2.14: installation/enabling of the actual ZIP, controller/import cleanup, cross-scene worker ownership, unverified dependencies, scene lifecycle, hidden owned security-window recognition, and actual 0.6.0 → 0.6.1 → 0.6.0 updater transitions pass. Source workflow checks also cover selective exports, local reimport and unpacked texture preservation in 5.3.
- Native Revit 2027: copied 2023 model, full catalog 59,924 elements. First preparation/scan 379.55 seconds; cached repeats 28.43 and 27.19 seconds. Eight selected elements exported and imported through actual USD/Blender; this is not a full-model Blender import benchmark. Source SHA256 unchanged. Final worker SHA256: a953a3585516f3eeb04a936db7f4d37a2ac43390b52c81e119b426694a5f67dc. Final native process exits 0 after authenticated API shutdown; test deadline increased because 15 seconds could be insufficient.
- Native scratch compaction removed working RVTs (first run 633,574,911 bytes; cached run 367,104,000 bytes), retaining one prepared model and usable exported geometry. Revit-created AdskCRS junctions are removed as links without traversing shared Autodesk data. A later Windows run retained an empty locked scratch directory: reported as a cleanup warning, no remaining scratch files/links. Tests distinguish this from retained data.
- Invalid/unverified dependencies preserve recovery copies but do not permit automatic reuse; failed publication protects input. Concurrent cache publication is serialized; unknown/corrupt/locked snapshots are not force-deleted. Dependency changes by external applications are not a cross-application atomic transaction.
- Security caption recognition uses the owned process ID. GUI popup styling was not visually inspected; background host and hidden Win32 fixtures exercise detection and controller behavior. No trust button is clicked automatically.
- Package SHA256: 0b78c116517396f879fdb0c294ddcda27d444ae7a91502f9c00a316a91593dbb. User profiles, Preferences, original RVT and original blend remain untouched. Existing user folders are not retroactively cleaned.

## 0.5.3 Early Access — 2026-11-03

- Reproduced the actual startup failure: the installed Dynamo Player selects
  port 55000; Windows excludes 54961–55060. An independent localhost
  HttpListener registration on 55000 returns NativeErrorCode 32.
- Real Revit 2027 replay automatically closed exactly the identified Dynamo
  Player startup failure, then scanned the supplied 2024 workshared model:
  19,531 catalog elements and 32 selected exported placements. Original RVT
  SHA256 unchanged. The exported subset imported into isolated Blender 5.2
  as 32 editable Mesh placements / 8 shared Mesh data; transform error below
  6e-8. This is a subset smoke test, not a full-model import benchmark.
- After a final warning-deduplication adjustment, the exact packaged 2027
  worker was replayed on the small native fixture: the same actual startup
  failure was closed automatically, scan/export completed, warning persisted,
  original SHA256 unchanged, and only the owned test process was closed.
  Final worker SHA256: ec580677861c4ff72c0fd1b0ec5eeee1ca646dfcf572729fb19b3cde03a972a3.
- All six worker variants compile; policy/protocol checks pass on .NET 4.8
  (144 assertions), .NET 8 and .NET 10 (140 each). Normal user sessions,
  unauthenticated requests, document operations, repeated dialogs, other
  application names, trust/license/repair and nonexact IDs are rejected by
  the optional-failure allowlist. Native host execution was Revit 2027 only.
- 236 Python tests pass, one Windows privilege-dependent skip. Blender 4.2.14
  and 5.2.3 UI tests verify waiting dialogs do not show a processing bar.
  Runtime-error and controller integration checks pass in isolated Blender 5.2.
  ZIP validation and isolated installation pass in both hosts without saving
  Preferences. Stable 0.5.0 → 0.5.3 → 0.5.0 installation/rollback passes in
  isolated Blender 5.2. Existing frozen loaders and registration remain unchanged.
- ZIP SHA256: 9a050298d4b137cad29c4765fdf680b95d5739195230238f0542e07a25cd0a45.
- Post-publication anonymous updater/download validation passes in both Blender
  4.2.14 and 5.2.3: Early Access selects 0.5.3, public asset SHA256 matches,
  and latest stable remains 0.5.0. Reviewer found no P1/P2 issues.
- Owned native test processes exited; the user's original Revit process was
  left running. The two large generated RVT copies (about 554 MiB combined)
  were removed after verification; reports, subset export, isolated profiles
  and small fixtures remain in the approved project test area for reproduction.

## 0.5.2 Early Access — 2026-11-03

- Three import layouts: OBJECTS / INSTANCES / FAMILY. FAMILY concatenates raw
  transformed geometry in the external converter before Blender, with no weld or
  bpy join. Chunk limit 1,000,000 triangles; 50,000,000 total expansion limit and
  available-RAM preflight. The memory estimate is not a peak-use guarantee.
- 236 pure tests passed, one Windows privilege-dependent skip. Host checks passed
  in Blender 4.2.14 and 5.2.3: mode migration, source face-index/table/range transfer,
  source-element Edit Mode selection, FAMILY subset/restore and all-mode changes
  through a real converter subprocess and validated raw snapshot without Revit.
- Multi-material face assignments, actual Blender loop UVs, world custom normals
  and mirrored winding are checked per face; packed texture bytes and decoded
  pixels match the fixture. Unknown family fallback uses stable native type ID;
  label renames preserve group identity. No native C# function changed; all six
  metadata-only workers compile as 0.5.2.0 with the unchanged ABI-1 loaders.
- Blender 5.2 synthetic benchmark: 73,133 placements, 183,000 triangles became ten
  family meshes. Conversion 5.776 s; Blender import 0.457 s. Blender 4.2 replay:
  6.438 s / 0.656 s. Independent-instances baseline was stopped by the external
  180 s process limit before conversion completed; no import time is inferred.
- Blender 5.2 real-cache benchmark: 26,400 placements / 7,283,485 output triangles
  became 88 meshes in 82 families (six extra chunks). Conversion 24.654 s; import
  3.294 s. All raw inputs retain SHA256. Revit opening/export are excluded from
  these times. The 803 MB T1 RVT from the screenshots was not supplied locally.
- Previous UI fixture refreshed cached modules after register to exercise the
  actually registered callbacks; the existing manual-ZIP reload behavior had made
  its earlier references stale. No production selection behavior was weakened.
- Deep-job-cache replay reproduced a Windows MAX_PATH failure caused by repeating
  the long destination filename in its temporary name. A short exclusive UUID
  temporary fixes that case; full mode/subset/restore replay passes in both hosts.
- Final ZIP SHA256: 96682b423d60352b8c84bf977dafe6ee6d65f5aa6f4a7badd31b58b1bdba40f8.
  Installation passed in 4.2/5.2, actual 0.5.0 → 0.5.2 → 0.5.0 switching passed,
  and the 0.4.7 validator, all six frozen loaders, pinning and rollback passed.
- Published as v0.5.2 at commit 26ed233, Early Access. After publication the actual
  public ZIP was downloaded and validated anonymously through the updater in both
  Blender 4.2.14 and 5.2.3. Stable/EA lists passed and Latest remains v0.5.0.
- Public 0.5.1 was published at tag 9c4bbde with ZIP SHA256
  f5cdf0b6fd567cd9fe37758fe9e3439ac0abd0f363b1b7ec95629a5e502a5900;
  anonymous public download and 0.5.0 → 0.5.1 → 0.5.0 installation passed.

## Corrected size-preserving candidate 0.5.1 — 2026-11-02

The earlier scale-based sharing below is superseded. Different dimensions must
stay independent within the user tolerance; output placement singular values
are unchanged (observed maximum error 2.22e-16 across all 26,400 placements).
Context 7 invalidates prior instance grouping. Full real conversion plus focused
USD/Blender imports passed in 4.2.14 and 5.2.3: 4,281 prototypes at 0.1 mm;
panels 5748745/6497161 share despite 12/20 triangles; 22 mm width differences and
different heights remain separate; filtered floor retains 1,006 triangles.

223 pure tests passed, one Windows privilege skip. New regression fixtures cover
extra coplanar edges, a valid T-junction, missing/overlapping faces, a 20 mm hole
in a 100 m face, textured UV preservation, rotated source-local coordinates and
nonuniform world-scale tolerance amplification. Rectangle boundary coverage is
proved with directed sub-edge cancellation; dimensions use a bounded 3D index.
No native Revit launch or new Revit-version coverage is claimed for Python-only fixes.

## Historical scale-based candidate — superseded

## Local candidate 0.5.1 — 2026-11-02, validation in progress

- Conversion context 6 includes local-pivot compensation, unused-UV handling for
  explicitly untextured materials, positive local-axis affine sharing and optional
  remote floor-component filtering. Affine placements preserve physical dimensions;
  geometry, material, inverse-transpose normal and UV checks constrain sharing.
- Current observed live Blender scene: 26,400 objects / 3,537 Mesh data blocks,
  versus the original 5,123 Mesh, using the retained legacy 5 mm tolerance plus
  affine sharing. All 1,512 inspected glass panels share one Mesh with placement
  scales preserving their dimensions. These counts are scene/configuration evidence,
  not default-0.1-mm results or a guarantee for other models.
- Selection reversibly hid 32 distant helper/CAD/Mass elements. Generic distant
  Mass remains a recommendation with reasons and per-element overrides; no silent
  category-wide prohibition was introduced. Independently, optional
  `filter_remote_geometry` removed 158 disconnected remote triangles from floor
  5602806 and retained 1,006. Raw geometry and original RVT are unchanged; disabling
  the filter permits reconstruction from a valid snapshot.
- Verified raw snapshot subsets can support regrouping without another Revit export,
  subject to source, selection and dependency validation. This does not claim that
  every changed selection or invalidated cache can avoid Revit.
- Latest pure Python suite: 215 tests, one Windows privilege-dependent skip. Fresh
  C# protocol assertions: 125 on .NET 10 / 129 on .NET Framework 4.8; six metadata-only
  worker builds report 0.5.1.0. Existing 2025/2026 net10 CS1701 caveat is unchanged.
- Candidate ZIP SHA256: `44b4e8956f728181db6ec26718cab52fdb7e58107f17455ce3ef37bbc938dbd4`.
  Fresh isolated package installs passed in Blender 4.2.14 / 5.2.3; the actual
  0.5.0 → 0.5.1 → 0.5.0 updater cycle passed in 5.2.3. Frozen-loader migration,
  registration/package rollback and legacy 0.4.7 client compatibility passed in 4.2.14.
- With explicit permission, the live add-on was updated to 0.5.1 through the validated
  transaction and owned-Revit shutdown. Mesh sharing, selection and all 13 packed,
  loaded file images survived; Preferences and original blend were not saved.
- No publication, new native Revit execution or expanded native-version coverage
  is claimed here. Published stable remains 0.5.0. Earlier candidate mesh counts
  are superseded by the explicitly scoped live-scene observation above.
- Eight fresh host scenarios passed across Blender 4.2.14 and 5.2.3: affine sharing,
  tolerance changes, controller context 6 and real remote-component replay. The real
  replay switched floor 5602806 through 1006 → 1164 → 1006 triangles, retained 1512
  users of the control panel mesh, imported only two requested IDs for a subset,
  then restored 1542 placements. Raw manifest/binary hashes were unchanged. The
  controller's subset/toggle/restore cycle made no additional worker export/start.

## Automated evidence

- Host-independent Python: catalog recommendations and manual overrides, authenticated
  job transport, stale/partial response rejection, cancellation, contained paths,
  source preservation, conservative registration installation, geometry hashes/layout.
- Revit-independent .NET assertions: protocol validation and scoped warning policy.
- Revit 2027 worker compiles against the locally installed Autodesk SDK with warnings
  treated as errors, using .NET 10. No Autodesk runtime assemblies are bundled.
- Isolated Blender 4.2.14 LTS and 5.2.3 LTS: register/unregister, category/workset/object
  callbacks, USD prototypes, mirrored placements, UV/material/image handling,
  texture packing disabled/enabled, materials disabled, independent mesh option,
  selective reimport, stable world coordinates, preservation of unrelated objects
  and foreign children, and correct target scene during asynchronous import.
- Controller tests use a clearly marked Revit I/O test double and the actual bundled
  Python conversion subprocess. They cover catalog → selection → export request →
  conversion → import → changed selection → reimport. They do not claim real RVT parsing.
- Complete ZIP installation/enabling is tested only inside an isolated profile;
  no live Blender installation or Preferences save is performed.

## Live RVT smoke test

The supplied Revit 2024 source is copied before opening in a separately launched
Revit 2027. Its original SHA256 remains unchanged after the initial opening test.
The first run reached a standard document warning concerning an automatically
corrected lift-door family. The worker now has scoped automatic acknowledgement
for this exact document-warning dialog and captures API/persistent warnings.

The user allowed the revised unsigned local DLL once. The worker opened/upgraded
the copied source, collected warnings without manual model-warning confirmation,
and returned a 19,531-element catalog. Advisory defaults selected 14,811 elements,
excluding known helper categories and internal wall types. Export produced 12,108
placements, 5,203 prototypes, 391,971 unique triangles and 59 material variants.
The Blender 5.2.3 real-export smoke test imported every placement, verified matrices
(maximum observed error 2.1e-7), preserved unrelated geometry, and saved a new test
`.blend`. Missing source V: textures were reported.

The final FileSystemWatcher/ExternalEvent worker consumed an export request in
0.068 seconds without window activation. Its full export has the same 12,108
placements and 5,203 prototypes. Exact library-relative lookup recovered four
available texture files, including three base-color maps. Missing V: assets remain
reported rather than replaced with guessed images.

A large-scene reimport regression opens an immutable full result and imports a
real four-element subset. It verifies exact selection, unchanged retained world
matrices, preserved unrelated geometry and no leftover empty import collection.
The original individual-ID deletion failed the 20-second test timeout and a Python
stack dump identified `_remove_revision`. The batch-ID version passes: approximately
2.44 seconds on Blender 5.2.3 and 4.39 seconds on 4.2.14 in this session (these
measure Blender replacement, excluding Revit export time). Foreign child-object
preservation also passes both versions' fixture tests after this change.

The complete live-controller rerun passed in isolated Blender 5.2.3: catalog →
full import → UI selection → real Revit subset export → asynchronous conversion →
selective reimport. The full scene contains three packed base-color images. Four
selected IDs replace the 12,108-placement result, with stable coordinates and
unrelated geometry preserved. Both a full scene and a separate subset scene were
saved to explicit new test paths; no original Blender scene or Preferences was saved.

Fresh checks: 26 Python tests, 83 .NET assertions, SDK compilation, Blender fixture
integration, complete ZIP installation in isolated 4.2/5.2 profiles, large-scene
reimport regression and the real-Revit controller run. The SDK build is deterministic
within the same installed toolchain. The original RVT SHA256 is unchanged after
the completed opening/export/reimport sequence. The owned worker accepted an
authenticated shutdown request without saving its document.

## Limits

Only one source model and one Revit major version are available for live validation.
Recommendations are heuristics, not proof of geometric exterior visibility.
Linked RVT geometry, complete Revit renderer reproduction, automatic repair of
error-severity failures, and missing source texture recovery are unsupported.
First-load trust/licensing and unknown dialogs may require the user. The plugin
never disables Revit security checks or resolves failures by deleting model elements.

## 0.2.0 AGR/update verification

The display name and sidebar are AGR Revit Bridge / AGR; the module, scene keys,
add-in GUID and geometry protocol retain compatibility. Revit code changes in
this version are assembly branding/version metadata; geometry behavior is unchanged.

Fresh host-independent checks include 52 Python tests and the existing 83 .NET
assertions. The updater tests cover HTTP/offline errors, metadata/archive bounds,
GitHub digest/identity checks, malformed ZIPs, in-place rollback, old DLL retention,
registration migration/no-clobber recovery and a real second-process OS lock.

Isolated Blender 5.2.3 and 4.2.14 exercise update 0.2.0 → synthetic 0.2.1 with an
injected network transport. They verify that new submodule code actually loads,
settings/selection/scene objects survive, an old DLL held by a Windows read lock
is unchanged, and registration points at the new worker. An intentionally broken
0.2.2 register callback restores 0.2.1 and its pointer. Tests also cover refused
worker shutdown, file loading during checks/downloads, and release of the OS lock
even when registration rollback itself fails. Blender Preferences are not saved.

Following the owner's explicit approval, the repository was made public and
v0.2.0 was published on 2026-10-30. A post-publication check used the production
fetch/download/validation functions without GitHub credentials. The downloaded
archive SHA256 matched the published asset. The same check passed inside isolated
Blender 5.2.3 with per-process online access: the actual UI controller reports 0.2.0
as current, and an older-version query downloads and validates the live release.
No Preferences were saved. Private drafts remain intentionally rejected.

Repeat the opt-in host check with `--script test_public_update.py --online` on
`tools/run_blender_test.py`; the flag enables network only for that isolated process.


## 0.3.0 candidate

89 pure tests (one Windows symlink-privilege skip). Real worker API reference
compilation:2024/.NETFramework4.8,2025/2026.NET8,2025/2026.NET10variants,2027.NET10.
Framework4.8 runtime90assertions; actual.NET8.0.33 and.NET10 each86assertions.
2025/2026.NET10 use same-year baselineAPIrefs and document CS1701 reference unification.
Full Revit2024–2026 document open/export has not been run: these hosts are absent.

Isolated Blender4.2.14 and5.2.3: native linked-mesh edits propagate, independent
copies, mirror transforms, name stability across fullreimports, subset removal,
foreign-object and shared-scene guards; stable/early selector scene switching;
upgrade/explicit downgrade/failed-code rollback. All processes use isolated profiles.
Real user export12108 placements/5203prototypes: import as direct Mesh objects45.917s;
remove exact72mass/massfloor placements0.419s, retained identities/names unchanged.
SourceUSD read-only, no user scene or Preferences written.


## 0.3.1 Early Access candidate

89puretests (one Windows symlink-privilege skip). All6workerDLLs compiled with
assemblyversion0.3.1.0; onlyassemblymetadata differs from0.3.0 C# behavior.
RealBlender4.2.14 and5.2.3 tests cover staged delta merge and rollback, signature
mesh/material reuse, moved roots, parent/source boundaries, shared scenes, local
stash/restore, object names, EditMode shared mesh updates and bounds-preview safety.
End-to-endcontroller fixtures use real bundled-Python conversion and test-only
RevitI/O: onlynewID12 exported, oldwindow mesh/pointer retained; toggleoff/on uses
noexport; compositeoverlap andemptydelta safelytransitiontofullscan/export.
Cache reuseaftershutdown andcorruptcachemiss verified. A currentlyreferenced
unpackedimage preserves its finishedjob duringcleanup. No live userprofile writes.
Fullmodel missing-block diagnosis is not claimed: screenshot lacks elementIDs;
newbbox catalog/type tools provide a spatial investigation path.

Actualbuildingdelta benchmark0.3.1 in isolatedBlender5.2.3: baseline12026placements,
5131uniqueprototypes imported61.126s; add10windows conversion0.011s, merge8.432s.
All12026existing objectIDs/names/mesh pointers retained; all10newwindows reused
the same intentionally edited sharedmesh. No collection-instance placeholders,
transformerror0,3packedimages. Readonlysource manifest hash unchanged.
Fullhost4.2/5.2 ZIPswitch stable0.3.0→EA0.3.1→stable0.3.0 preserves scene/settings,
uses only owned isolated registration and never saves Preferences.

Published0.3.0 stable and0.3.1 prerelease on2026-10-30. Anonymous GitHub checks
inside isolatedBlender5.2.3 verified both channel lists, lateststable=0.3.0,
both downloads and exact archive/fileSHA256. No Preferences saved.


## 0.3.2 migration regression

92puretests (one Windows symlink-creation privilege skip). New tests recover a
missing OWN old DLL but refuse a missing replacement or foreign registration.
RealZIP0.3.0 installation→stale0.2.0pointerfailure→disable/install0.3.2/enable in
sameBlenderprocess→newUI and repairedregistration PASS5.2.3+4.2.14. Newupdater also
recovers the stale pointer during a verified release transition. No Preferences
saved and no live profile writes. All6 worker assemblies rebuilt0.3.2.0; only
assembly version changed in C#.


## Unified stable 0.4.0 — 2026-10-30

- 103 ordinary Python tests passed; one Windows symlink privilege skip.
- All six Revit workers rebuilt; API baseline/CLR unification caveat for the
  2025/2026 net10 variants remains documented. No new live RVT conversion run.
- Actual isolated Blender 5.2.3 and 4.2.14: full controller/converter, reversible
  composition, delta-only export with exact linked Mesh reuse, ambiguous/empty
  delta fallback, verified cache after worker shutdown and unpacked image protection.
- Per-row previews: both hosts passed pre-import operation, 1001 boxes without
  truncation, independent groups, unchanged import checkbox/active row, origin
  correction, moved parent, shared-scene guards and missing-bounds diagnostics.
- Selection report and native editable Mesh naming passed on both supported hosts;
  custom names and foreign shared data retained. Registry candidates are validated,
  deduplicated and sorted; actual local discovery found Revit 2027 build27.2.0.39.
- Final ZIP installation and scan invoke path, updater hot reload, graceful shutdown,
  locked DLL, rollback/downgrade, no Preferences saves passed on both hosts.
- Real ZIP 0.3.0 -> 0.4.0 manual migration and 0.4.0 -> 0.3.2 -> 0.4.0 updater
  switching passed in isolated Blender 5.2.3; prior 4.2 migration coverage retained.
- Package SHA256: e61c44e775f8612e2156d13174404a5bdd7460b9f71993d9f3d43c5a978aeb8a.
- Full real-model import was previously checked on Revit2027. Full Revit2024–2026
  operation is not claimed as tested; API builds and common tests are not substitutes.
- Unsigned publisher trust remains a native Revit user decision. No trust settings
  were changed, no certificate installed and no security prompt automated.


## Early Access 0.4.1 — settings layout

- UI-only regrouping: connection, import options and working data. Legacy addin_folder
  remains internally compatible but has no visible field. No export/import algorithm changes.
- 103 ordinary Python tests passed (one Windows symlink privilege skip).
- Real Blender4.2.14/5.2.3 panel drawing recorded: every option appears once in its
  intended section; RVT stays at top, manual EXE/search/setup are connection-only,
  hidden registration path stays absent, full refresh is import-only.
- Both hosts: final ZIP install/enable and scan invoke passed; actual ZIP switch
  0.4.0 -> 0.4.1 -> 0.4.0 passed with settings and scene preserved.
- Six worker variants rebuilt, assembly version0.4.1.0; known net10 baseline
  CS1701 API unification caveats unchanged. No new live RVT run for a layout change.
- ZIP SHA256:58d95f7071e85ce1f2182f5522d809a00e2933cc5469daaaea7b797d2de3e788.


## Early Access 0.4.2 — category tree

- 104 ordinary Python tests passed (one Windows symlink privilege skip).
- Actual Blender4.2.14/5.2.3: category expansion and canonical element checkboxes,
  search without selection changes, fixed outer panel trace when switching the
  active category, no inline reasons/boilerplate, layer/element preview payloads.
- Actual linked Scene fixture verified: load handler skips read-only library scenes.
- Cold ZIP enable respects Blender RestrictData and defers tree restoration; final
  package installation+scan invoke passed on both hosts. Real ZIP0.4.1->0.4.2->0.4.1
  and updater rollback/file-load tests passed on both hosts. No Preferences saves.
- Full workflow/controller/converter/delta/cache regression passed on Blender5.2.3.
  Export algorithms unchanged; no new live RVT run.
- All six workers rebuilt; final ZIP verified. Every ZIP payload scanned for the
  personal username and Desktop/TEST path in ASCII/UTF-16LE: no matches.
- ZIP SHA256:dd4df07e8554ae44bf86c2085c210ccdca658f696d8da74f467dc34b739f6b5e.

## Early Access 0.4.3 — preview origin, texture and UV verification

- 110 ordinary Python tests completed successfully (one Windows symlink privilege skip).
- Isolated Blender5.2.3/4.2.14: real converter -> USD -> editable Mesh -> preview
  alignment with large coordinates, distant survey points, preserved elevations,
  checkbox transitions and old-preview repair passed.
- Both hosts: height-map explicit source amount, UV st, Non-Color, packing/ownership,
  unchanged base color, existing Normal protection and invalid-image skip passed.
- Full controller, selective reimport, shared Mesh reuse and export-cache regression,
  category tree and per-row preview regression passed on Blender5.2.3.
- Read-only export audit matched the current RVT snapshot by path and SHA256.
  Its 5203 unique Mesh datablocks all have finite, complete UV layers; 112 textured
  meshes have varying UV. Twelve textured prototype samples had exact binary/USD/
  Blender per-loop UV agreement (max error0). This verifies the exported payload,
  not a fresh Revit opening or the user's unsaved live Blender scene.
- Four copied bitmap files were decoded. After the height fix, a real two-prototype
  subset covering all three textured materials used and packed all four with exact
  SHA256; isolated Cycles CPU renders verified their material nodes. Fifteen bitmap
  references point to an unavailable source drive; two further references remain
  ambiguous. No client model, bitmap, private audit or render is committed.
- Six worker assemblies rebuilt0.4.3.0. Revit2024-2026 live-model coverage and the
  existing2025/2026 net10 CS1701 baseline caveat are unchanged.
- Final ZIP installation and real0.4.0->0.4.3->0.4.0 switches, updater rollback,
  file-load cancellation, retained locked DLLs and no Preferences saves passed in
  both isolated hosts. ZIP verified; personal username/Desktop paths absent.
- ZIP SHA256:1414f0e33b80ac0abd11dbcdb885a7478bb477f17b6a6a6888b47a0173b5a8d6.
- Online Essentials stale metadata was diagnosed from installed Blender source;
  its native cache and user Preferences were not modified.

## Early Access 0.4.4 — worker windows and retained operation errors

- 113 ordinary Python tests successful (one Windows symlink privilege skip).
  Window inventory/Win32 adapter doubles verified only the owned Revit main
  window is revealed; hidden notification/runtime windows and foreign processes
  are excluded. Visible owned active popups remain available. No real desktop
  windows were manipulated by this test.
- Isolated Blender5.2.3/4.2.14: immediate import validation error, asynchronous
  converter failure and Revit error response all remain in the report; traceback,
  request identity and versions are written inside the owned job. Attempting
  another import during an active task leaves its state intact.
- Both hosts: final ZIP install/enable, scan invoke and actual0.4.3->0.4.4->0.4.3
  release switching passed without Preferences saves. Controller/converter and
  early workflow regression passed on Blender5.2.3 with Revit I/O test doubles.
- Six worker assemblies rebuilt0.4.4.0; C# logic unchanged. Existing net10
  baseline CS1701 caveat unchanged. Revit2026.4 screenshot failure was not locally
  reproduced: no log from that computer has been supplied. This release does
  not claim its underlying export failure is resolved.
- ZIP verified; no personal username paths. SHA256:
  552c4999db688ee6054dc87367242decc58a57f1dbdef2ba08c198be63f135a6.

## Early Access 0.4.5 — diagnostic archive with timings and memory

- 118 ordinary Python tests successful (one Windows symlink privilege skip).
  Coverage includes phase durations without idle pauses, running snapshots,
  saved history, archive allowlist, token redaction, log tail limits, no overwrite,
  refusal to read unowned jobs, and unknown driver counters without false zeros.
- Final ZIP installed/enabled in isolated Blender5.2.3 and4.2.14. The installed
  export operator produced a valid ZIP while a fixture job stayed active. Actual
  Windows physical/process RAM counters and local NVIDIA VRAM counters were read.
  No original model/profile or Preferences modified. Driver absence remains an
  explicit unknown; AMD/Intel free VRAM is not claimed as supported.
- Actual0.4.4->0.4.5->0.4.4 release transitions passed in both hosts. The timing
  feature's controller, delta/cache, runtime-error and category-tree regressions
  were checked in5.2.3 before packaging. No new live Revit model run.
- All six workers rebuilt0.4.5.0 with unchanged C# logic. Existing net10 baseline
  CS1701 warnings and lack of local Revit2024-2026 live-model coverage remain.
- ZIP verified, 46 payload files; no personal username paths. SHA256:
  6192d64644ed70bb69ceb57e3865e2481beb08f67df7ce7fbdca2a4645f24e6e.

## Early Access 0.4.6 — Scene RNA lifetime and cancellation

- Exact reported ReferenceError reproduced with a real removed Scene in5.2.3
  before the fix. Runtime now stores session_uid and resolves current Scene RNA
  afresh; no long-lived Scene wrapper or name-based reassignment.
- Final ZIP installed/enabled in isolated5.2.3 and4.2.14: removed owner, reused
  scene name, rename, real Undo, UI cancellation, unwritable cancel signal and
  automatic worker stop after owner removal passed. Worker I/O uses a fixture;
  this is not a live Revit termination/export test.
- Actual0.4.5->0.4.6->0.4.5 switches passed in both hosts. Controller, scene binding,
  delta/cache, runtime errors and log export source regressions passed5.2.3.
- 118 pure tests successful (one privilege skip). Six workers rebuilt0.4.6.0,
  unchanged C# logic and existing net10 CS1701 baseline caveat.
- ZIP verified; SHA256:
  d3f36344c0d37f4bbd77743f8543cd1a5509032feb5bcda7696dc54db34b7b5b.
- The remote Revit2026 export delay/failure remains unproven without its logs;
  reproducing the cancellation bug does not establish that separate root cause.

## Early Access 0.4.7 — local workshared preparation and temporary view templates

- Native Revit 2027.2 reproduced a Revit Server wait inside
  TransmissionData.ReadTransmissionData on the supplied Revit 2024 model.
  Detach/closed worksets/native link Unload(null)/local SaveAs/reopen all worksets
  avoided that call. A separate native export reproduced Detail Level cannot be
  modified; removing the template from only the temporary export view resolved it.
- Full original-file run: 2962 catalog elements, 1414 occurrences, 890 prototypes,
  32,912 triangles, 28 materials. Preparation/format upgrade took about 4 minutes;
  export after readiness took 3.52 seconds. Source SHA256 unchanged.
- Previous larger model: all 19,531 element IDs and raw recommendations matched
  the prior catalog, and the same annotated default selection contained 14,811 IDs.
  Full export succeeded with 12,108 occurrences, 5203 prototypes, 2,844,112 triangles
  and 59 materials. Source SHA256 unchanged. Owned Revit exited via shutdown request;
  original .addin pointer restored byte for byte. Live Blender scene not modified.
- Supplied-model payload converted/imported in isolated Blender 5.2.3 and 4.2.14:
  890 finite mesh UV sets, sampled UV values preserved, instance transforms within
  floating-point tolerance, three available images decoded/connected/packed.
  The successful image test used a shorter isolated payload path; an initial
  deeply nested test path exceeded embedded Python filesystem handling limits.
  This does not establish arbitrary long-path texture support.
- Final ZIP installation/enabling and actual 0.4.6 → 0.4.7 → 0.4.6 transitions
  passed in both hosts. Log export and Scene-removal/cancellation regressions also
  passed in both hosts, without Preferences saves. Native functional runs preceded
  the final metadata-only relative-reference warning; that warning compiled against
  all supported APIs but was not exercised with a linked CAD fixture.
- 118 pure Python tests (one privilege skip); 93 .NET 10 / 97 .NET Framework
  protocol assertions. All six worker variants built 0.4.7.0. Existing net10 CS1701
  baseline warnings unchanged. Native Revit 2024–2026 execution remains untested.
- Package manifest hashes, six worker variants and absence of personal username
  paths verified. ZIP SHA256:
  006cee2b9602e69ce97f739640374280237efe38a3b281ea197f2e72f9d1e8d6.
- Relative non-Revit external references are reported for inspection, without
  automatic reloading/rebasing. Their transfer is not guaranteed by this release.
  DLL trust prompts remain unchanged; no security settings were modified.

## Stable 0.5.0 — 2026-10-31

- Python: 172 tests completed, one privilege-dependent test skipped. Worker
  protocol assertions: 125 on .NET 10 and 129 on .NET Framework 4.8. Loader
  assertions: 67 and 64 respectively. All six workers built as 0.5.0.0.
- Native Revit 2027: the owned prepared workshared fixture produced 2,962 catalog
  elements and 1,566 geometry placements / 673 raw prototypes. The permanent
  loader bootstrapped changed worker bytes without another trust prompt; the
  worker exited normally and the original registration was restored byte for byte.
- Actual family payload in Blender 4.2.14 and 5.2.3: 598 Mesh data blocks at the
  default 0.1 mm, 593 at 5 mm, and 660 at zero tolerance with native identity still
  enabled. All 35 tested chairs shared one Mesh at 5 mm; 0.1/0 mm restored two
  variants. Maximum observed world-bounds difference remained within the selected
  tolerance plus floating-point error. Raw manifest/binary bytes were unchanged.
- Three available images decoded and packed; every imported Mesh retained a UV
  layer. Material UI thumbnails were excluded from bitmap dependencies, while
  genuine missing bitmap references remained UV-sensitive.
- Controller regression used an explicit Revit I/O double and a real converter
  subprocess: changing tolerance reused the validated raw snapshot even with
  general export-cache reuse disabled. No new worker or export request occurred.
- Both Blender hosts passed final ZIP installation, real 0.5.0 → 0.4.7 → 0.5.0
  switching, old 0.4.7 validator acceptance, frozen loader immutability under a
  Windows read lock, synthetic next-worker update and rollback, error reporting,
  scene lifetime, idle shutdown, UI layout and font-measured wrapping checks.
  Background font/layout checks are not a screenshot-based visual inspection.
- Anonymous post-publication checks in both hosts downloaded and verified the
  public release: 0.5.0 is latest stable, 0.4.7 remains Early Access. ZIP SHA256:
  `b9156dbb10be7f844a317a4c44b6ab8c20201b1c9aa3985fc850162a016ecd64`.
- Native Revit 2024–2026 execution remains untested; API builds and pure tests are
  separate evidence. The third independent upgrade fixture stopped on door-insert
  errors; its direct-opening comparison was interrupted. No source-specific
  geometry repair or guarantee for arbitrary RVT/long-path inputs is claimed.
- All Blender automation used isolated project-owned profiles. No original RVT,
  production blend or user Preferences were overwritten. Owned Revit probes are
  closed; test payloads/profiles/reports are retained in the approved project Temp
  directory for reproducible diagnosis and are excluded from Git and release ZIPs.


## 0.5.4 Early Access — 2026-11-10

- 248 pure Python tests completed, one privilege-dependent skip. Prepared-cache
  cleanup covers ownership, junctions, protected files, locks and 2 MiB warning
  descriptors. Descriptor limits agree at 8 MiB on both sides.
- 242 protocol assertions on .NET Framework 4.8 and 238 on .NET 8 / 10, including
  25 prepared-cache checks: source/build invalidation, full SHA verification,
  corruption rejection, immutable publication, partial-publication cleanup and
  a write-capable source handle matching native Revit SaveAs behaviour.
- Six worker variants compiled against Revit 2024–2027 APIs. Native application
  execution was Revit 2027.2 only; 2024–2026 native execution remains untested.
  Frozen ABI 1 loader hashes remain unchanged.
- The supplied Revit 2019 model (1,135,845,376 bytes) had eight unavailable RSN
  references. Before/after metadata preparation, 11 other streams and all 14
  other CFB entries matched. Native TransmissionData read/write/read passed.
  Upgrade completed in approximately 80 minutes and produced 226,815 catalog
  elements; both analytical-model and missing-updater notices were acknowledged
  by their exact dialog IDs. Native upgrade reported family repair/deletions;
  these warnings are retained rather than claiming unchanged upgraded geometry.
- The first export smoke selected non-geometric datum rows and correctly failed
  with no geometry. The harness now chooses bounding-box-bearing recommended
  elements and has regressions protecting that selection. Eight actual windows
  then exported successfully. Actual payload imports passed isolated Blender
  4.2.14 / 5.2.3 with eight placements, six mesh prototypes and preserved transforms.
- The already-upgraded copy was seeded into the new prepared cache only after
  checking its provenance and raw-source SHA. Opening the original 2019 input
  then logged HIT, skipped format upgrade, scanned 226,815 rows in 54.3 seconds
  and exported eight windows. Source SHA remained unchanged. Tiny native tests
  additionally exercised automatic STORED then HIT across separate Revit runs.
- Selective-export isolation passed 14 native baseline/current cases, covering
  nested families, groups, assemblies, curtain components, railings and stairs.
  Geometry/material/UV/ownership signatures matched; absolute placement error
  stayed below 0.1 mm (maximum 0.03052 mm at large coordinates). Transaction
  rollback preserved source documents. No full 226k-element import was attempted.
- Atomic-transport regressions hold real Windows read handles: short locks retry,
  permanent locks preserve the previous file; JSON parsing releases its handle.
- Candidate ZIP installation, stable 0.5.0 → 0.5.4 → 0.5.0 switching, controller
  subprocess integration, Scene lifecycle/cancellation and UI contract are tested
  in isolated Blender profiles. Live scene and Preferences are not saved.
- Published v0.5.4 is prerelease=true; v0.5.0 remains Latest stable. Anonymous
  public release discovery and ZIP download/manifest verification passed in both
  Blender hosts. Downloaded 0.5.4 SHA-256:
  `3a06e7025f36ceaf0dd4209ba79687eb47bb76f56293236c6afae1f9162ee773`.


## 0.5.5 Early Access — 2026-11-10

- 251 pure Python tests completed, one privilege skip. Six Revit worker variants
  compiled; 256 .NET Framework 4.8 / 252 .NET 8 and 10 protocol assertions passed.
  Native application execution was Revit 2027.2 only; 2024–2026 remain SDK-build
  and pure-protocol coverage rather than native application verification.
- Isolated Blender 4.2.14 / 5.2.3 exercised all 16 flag combinations, unsaved-scene
  model-owned paths, bitmap decoding after external retention, packing, discovery
  of the installed Revit and the direct version-choice popup contract.
- Controller regression runs use a real converter subprocess with a Revit I/O test
  double. They cover delta imports, snapshot regrouping, source/host changes,
  graceful shutdown, pack-on/off automatic cleanup and a simulated Revit crash
  during conversion. Crash data survives; no Preferences or live .blend saved.
- Nine tiny native runs exercised all eight overwrite/reuse/keep combinations
  plus cache seed. Stale-source cases intentionally appended a marker to the
  disposable original while using a valid prepared cache. Default operations
  preserved source SHA; requested replacements matched the resulting source SHA.
  After the final concurrent-save recovery change, fresh and stale-cache source
  replacement were repeated with the final binary and keep-data disabled.
- Source-replacement tests hold actual Windows locks, reject changed originals,
  and test the atomic commit with an actual concurrent-version file replacing
  the expected input. Displaced user content is restored; normal commits remove
  their own transient backup. Additional concurrent content is preserved on error.
- The final worker reused the prepared supplied 2019 model, read 226,815 catalog
  elements in 65.4 seconds and exported eight windows. Original source SHA stayed
  unchanged. No new 80-minute upgrade and no full-building import were performed.
- Code review found/fixed shared-cache source substitution, linked-mode cache
  contamination, cleanup after an unconfirmed worker exit and the atomic-save
  pathname race. New source identity and model namespaces prevent cross-model reuse.
- Candidate ZIP manifest validation, isolated installation/enabling, stable
  0.5.0 → 0.5.5 → 0.5.0 transitions and Scene lifecycle tests passed in both hosts.
  Frozen ABI 1 loader hashes remain unchanged.
- Published v0.5.5 is Early Access. Anonymous GitHub discovery and actual ZIP
  download/manifest checks passed from both isolated Blender hosts; v0.5.0
  remains Latest stable. Published ZIP SHA-256:
  `1a18f2a0800f2135c79d72f852b4082f0f3cc55f9982843f63b8793a68d12039`.
- Test-only worker DLLs were moved out of the live runtime after verifying their
  hashes and confirming all owned Revit test processes had exited. The live
  Python add-on and Preferences were not overwritten. Approved prepared-model
  migration copied the existing verified blob into the new model-owned Data;
  original RVT and the previous cache were preserved.


## 0.5.6 Early Access — 2026-11-10

- Import/program folds have independent saved booleans; import defaults open,
  program defaults closed. Layout tests verify each control's group and both
  independent fold states in isolated Blender 4.2.14 / 5.2.3.
- Per-year connection tests use simulated 2024/2027 executables/worker files and
  real owned manifest files inside the approved test workspace. Connecting one
  year preserves the other's bytes. Reading status is checked with setup_plan
  forbidden; year-mismatched legacy folder overrides are ignored safely.
- Installed-program discovery on this machine found only Revit 2027.2. No real
  2024 installation or native 2024 execution is claimed by the simulated test.
- 251 pure Python tests completed, one privilege skip. All six SDK worker variants
  compiled; only assembly version metadata changed in worker code. No new native
  model opening run was needed for this UI/registration-planning change.
- Existing 16 lifecycle combinations and automatic cleanup/packing/crash-retention
  controller regressions passed in both isolated Blender hosts. Original RVT,
  current live Blender scene, live registration and Preferences were not changed.
- Final ZIP installed/enabled and switched 0.5.0 → 0.5.6 → 0.5.0 in both hosts;
  frozen loader manifest hashes remained unchanged. Scene lifecycle tests passed.


## 0.5.7 Early Access — 2026-11-10

- Independent family and curve detail flow through snapshot/import contexts,
  export signatures, JSON requests, validation and ViewNode.LevelOfDetail.
  Default 5 retains the previous setting. Invalid/out-of-range values fail early.
- Native Revit 2027 synthetic cylinder/flat-box regression passed 12 combinations:
  Coarse/Medium/Fine × curve levels 1/5/8/15. Cylinder triangles: 12/161/511/3394;
  flat box: 12 throughout; temporary view rollback restored element counts.
- The actual production worker then opened the saved disposable fixture and
  exported levels 1 and 15 via authenticated protocol requests. Total triangles
  including the flat control: 24 and 3406. Fixture source SHA remained unchanged.
- Source-version inspection read the supplied 1.135 GB original as 2019 and its
  prepared copy as 2027 without Revit/Autodesk API or file writes. Initial local
  reads took approximately 16 ms / 5 ms. These timings are example measurements.
- Isolated Blender 4.2.14 / 5.2.3 read the original metadata on both main and
  explicit COM MTA threads and exercised automatic installed-version selection.
  Pure tests cover same-year/newest-patch/nearest-newer selection, no downgrade,
  ambiguous/unknown metadata and retry after a temporary read lock via Auto refresh.
- 255 Python tests completed, one privilege skip; 262 .NET Framework 4.8 / 258
  .NET 8 and 10 protocol assertions passed. Six worker SDK variants built.
  Native execution remains Revit 2027 only, not a 2024–2026 application claim.
- Controller tests use a real converter and Revit I/O double: changing curve
  detail 5 → 15 → 5 requests native exports with those exact values, rather than
  reusing an incompatible raw snapshot. Earlier delta/cache/preview workflows
  and UI layout passed in both Blender hosts. Four storage flags remain in fold.
- Final ZIP installed/enabled and switched 0.5.0 → 0.5.7 → 0.5.0 in both hosts;
  Scene lifecycle tests passed. Packaged 2027 worker bytes match the actual native
  production level-15 run; frozen ABI 1 loader hashes are unchanged.

После публикации 0.5.7 анонимная проверка GitHub updater прошла в Blender 4.2.14 и 5.2.3: обе ветки видны, ZIP 0.5.7 скачан и проверен по SHA-256 `63bae922f0030d287722403e2c9da2dfa78bbf8cce4cc592b1fc7f1cab34b7d6`; latest stable остался 0.5.0. Две частные тестовые DLL убраны из установленного runtime после закрытия проверочных процессов Revit; пользовательские Preferences не сохранялись.


## 0.5.8: переход между профилями Blender

- 258 Python-тестов, один пропуск из-за прав ОС. Сначала воспроизведён отказ
  старого кода при переносе 5.2 → 5.3, затем проверены перенос, повторное
  подключение, откат и возврат в предыдущий профиль; изменённые, отсутствующие
  и посторонние DLL не принимаются.
- Изолированные Blender 4.2.14 и 5.3.0: обычные scan.invoke/execute без диалога
  переподключения, настоящий файловый перенос регистрации с запуском Revit,
  заменённым заглушкой. Рабочие приложения и профиль пользователя не затрагивались.
- В обоих хостах прошли установка ZIP и переключение 0.5.7 → 0.5.8 → 0.5.7.
  Для Blender 4.2 профиль проверки размещён в более коротком разрешённом корне:
  первоначальный длинный тестовый путь превысил Win32 MAX_PATH; updater корректно
  откатил установку. Это ограничение прежнего updater в длинных профилях, а не
  отказ миграции; общей поддержки произвольно длинных путей данный фикс не заявляет.
- Все шесть SDK worker-вариантов собраны; native Revit не запускался, алгоритм
  геометрии не менялся. Загрузчики проверены по прежнему замороженному hash lock.
- ZIP 0.5.8 SHA-256: e7df51e540a35c42d3a65c15c0e0ef48d080d8a5932a35b20793c84559055185.
- Независимое ревью изменения: существенных P1/P2 не обнаружено.

После публикации v0.5.8 анонимный updater в Blender 4.2.14 и 5.3.0 увидел ранний выпуск, скачал и проверил SHA-256 ZIP. Latest stable остался 0.5.0.


## 0.5.9: постоянное подключение и уведомление о доверии

- 262 Python-теста, один пропуск из-за прав ОС. Проверены неизменность loader
  при смене worker/папки пакета, защита изменённых DLL, миграция регистрации и
  фиксация проверенной идентичности до отката на пакет без payload.
- Blender 4.2.14 / 5.3.0: скрытые принадлежащие тесту окна RU/EN, отказ при
  другом DLL/PID; никаких кликов, раскрытия пользовательских окон или доверия.
- Контроллер обоих хостов переводит интерфейс в REQUIRES_ACTION при запросе;
  после подтверждения имитация обычного scan/import/reimport завершается.
  Revit I/O заменён тестовым обработчиком; конвертер работает настоящим процессом.
- Установка ZIP и переключение 0.5.8 → 0.5.9 → 0.5.8 прошли в обоих хостах.
  Дополнительно в 5.3 прошёл 0.4.7 → 0.5.9 → 0.4.7 без loader payload.
- По явному разрешению создано постоянное хранилище. Подготовка из разных
  пакетов 0.5.8 и 0.5.9 сохранила путь/mtime/SHA настоящего замороженного DLL.
  Revit не запускался, пользовательская .addin и Preferences не менялись.
- Все шесть SDK worker-вариантов собраны; loader ABI 1 не пересобран.
  Проверено независимым ревью, найденная проблема downgrade исправлена.
- Итоговый ZIP SHA-256: 1da87f13e2e90fdfebe8900beaf2b2c76ddd21dcc48d1ea722a5ad8d4a7780c8.
- Новая реальная сессия Revit и сохранение «Всегда загружать» не проверялись,
  чтобы не менять подключение параллельно работающего проекта. Не заявляется
  общее доверие между всеми годами/.NET или обход политик Revit.

После публикации v0.5.9 анонимная проверка updater в Blender 4.2.14 и 5.3.0 подтвердила список каналов, скачивание и SHA-256 итогового ZIP; latest stable остался 0.5.0.


## 0.6.0 stable — 2026-12-08

- Продвижение функций 0.5.1–0.5.9 в стабильный канал. Алгоритмы импорта и
  геометрии не менялись; VERSION, bl_info, worker AssemblyInfo согласованы.
- 262 Python-теста, один пропуск из-за прав ОС. Сборка всех шести SDK-вариантов.
  C# проверки: 262 protocol + 28 cache assertions для Framework 4.8;
  258 protocol + 28 cache assertions для каждого .NET8/.NET10 target.
- В среде сборки SDK10 заменён SDK11.0.100: build-common теперь принимает
  стабильный SDK10 или новее. Точные reference assemblies Framework4.8/8/10
  остались прежними, замороженные ABI1 loaders повторно не собирались.
- Изолированные Blender **5.3.0** и **4.2.14 LTS**: установка итогового ZIP,
  контроллер с реальным конвертером и тестовым Revit I/O, импорт/реимпорт,
  локальное исключение/восстановление объектов, linked Mesh, превью границ,
  защита распакованных текстур и уведомление о доверии RU/EN.
- В обоих хостах проверен переход 0.5.0 → 0.6.0 → 0.5.0; в5.3 также
  0.5.9 → 0.6.0 → 0.5.9, сохранение настроек и идентичности импорта.
  В5.3 дополнительно прошла отмена после удаления/смены Scene RNA.
- Новый запуск настоящего Revit с пользовательским RVT не выполнялся.
  Живые Blender Preferences, .addin и пользовательские сцены не менялись.
- Итоговый пакет:61 файл, проверены соответствие исходникам, манифест,
  все6обработчиков, отсутствие Autodesk SDK и пользовательских данных.
  SHA-256: af05d37bbe0b513a3ea3e31b530c260a7879f5e897109cdd0ba961bbfdc0bd86.

После публикации GitHub подтвердил v0.6.0 как latest stable (draft=false, prerelease=false), SHA-256 ассета совпал с локальным ZIP. Анонимный встроенный updater в Blender 5.3.0 и 4.2.14 увидел 0.6.0 в стабильном канале, скачал и проверил пакет; 0.5.9 осталась историческим ранним доступом.
