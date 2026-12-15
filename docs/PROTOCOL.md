# File protocol, schema 1

## 0.7.0 import policy

The UI never requests source replacement. Read the saved file with sharing, verify the snapshot and reject stale prepared data. A forced refresh bypasses reuse. Track bitmap paths, sizes and SHA-256 across incremental exports. Unknown, changed or conflicting dependencies invalidate local reuse. After success, close only the matching scene and source session, including local imports following a scan. Protect the input when publication of the upgraded copy fails.

The intermediate USD belongs to one conversion. After a successful import and worker shutdown, compact fresh non-reusable exports only when packed and free of external references. Retain the prepared model, catalog, diagnostics, reusable data and unrelated files. Appearance memoization is scoped to a single view export.

A single InstanceNotCuttingAnything error may use one permitted DeleteElements resolution during authenticated opening of a fresh, verified disposable input. Only a group type, a wall and one grouped generic model absent from its symbol collector qualify. Never supply the entire failure ID list as deletion targets. Verify the wall, group type, removed ID and peer IDs after reopening. Do not publish this copy or reuse its geometry. Store the request and outcome in warnings.json and surface the exclusion in Blender. All other blocking errors retain the rollback path.

Each session has an absolute job directory, session_id UUID, and random token. The Blender launcher sets XIVGATE_RBB_JOB_ROOT and XIVGATE_RBB_SESSION_TOKEN in the owned Revit child's environment. The worker is inert without them. Document, transaction and geometry API calls never occur on file-watcher/timer threads; their only Autodesk operation is the documented cross-thread `ExternalEvent.Raise` signal.

JSON files are UTF-8; readers accept a BOM. Writers write a same-directory temporary file and atomically replace the destination. Never consume a partially written request or accept another session's result. request_id values are unique. Worker startup ignores request files from a previous session.

request.json:
```json
{"schema":1,"request_id":"uuid","session_id":"uuid","token":"random","action":"scan","source_rvt":"absolute input.rvt","source_copy":"absolute job/input/model.rvt","output_dir":"absolute job/output/revision","selection":{"include_ids":["5050748"]},"options":{"detail_level":"medium","load_links":false}}
```

Actions: scan, export, shutdown. A scan copies source_rvt to the job-owned source_copy before opening it and retains the opened copy for subsequent exports. Do not save it. include_ids is the complete exact selected element-ID set, not an advisory filter. An empty set exports nothing (fail clearly rather than accidentally exporting all). IDs are strings preserving 64-bit values. options should tolerate omitted fields with documented defaults.

status.json: schema, session_id, request_id, state, message, progress (0..1), optional dialog_id and details. States: starting, opening, scanning, ready, exporting, requires_action, completed, error, closing. It is progress, not a terminal response.

response.json: schema, session_id, request_id, success boolean, action, optional catalog_path, manifest_path, error, warnings. Only a matching request/session may be accepted. Errors retain diagnostic files and do not replace Blender geometry.

catalog.json:
```json
{"schema":1,"source":{"path":"original.rvt","sha256":"...","revit_version":"2027"},"categories":[{"id":"-2000011","name":"Стены","count":5380}],"worksets":[{"id":"1","name":"Фасады","count":100}],"elements":[{"id":"5050748","unique_id":"...","name":"Окно","category_id":"-2000014","category_name":"Окна","workset_id":"1","workset_name":"Фасады","type_id":"123","type_name":"Тип окна","recommendation":"include","reason":"Окно"}],"warnings":[]}
```

Recommendations: include, review, exclude. Review is selected by default. Defaults must not drop all windows based on misleading Interior host tags. Category/workset toggles update element selections; the final explicit ID set is authoritative. Preserve choices by unique_id when rescanning; new items use recommendations. Users can override every suggestion.

Geometry export: manifest.json and geometry.bin inside output_dir. Same schema as the verified pilot with new generic filenames. manifest: schema=1, units=metres, up=Z, source metadata, summary, prototypes, occurrences, materials, warnings. Prototype: id integer, offset, bytes, triangles, sha256. Each triangle uses 104 little-endian bytes: 3 vertices of 8 float32 (position XYZ, normal XYZ, UV), followed by int64 material key. Occurrence: id string, unique_id, name, category, category_id, workset, workset_id, prototype, decision, transform (12 values: basis X,Y,Z rows then translation in metres). Material table keyed by integer-as-string; values retain source IDs, name, RGB in sRGB, transparency 0..1, smoothness, appearance properties and any available copied texture paths. Textures reside below output_dir with relative manifest references. Preserve exact mesh/material signatures when deduplicating.

For native Revit geometry, binary UVs carry face UV lengths in Revit internal feet and become the `st` primvar. A material may provide `bitmap_sizes_ft`, a map from exact appearance property paths for `texture_RealWorldScaleX/Y` to positive sizes in feet. The worker converts each `AssetPropertyDistance` using its own unit ID. The original, unit-dependent values remain in `properties`. `base_texture_property` identifies the exact appearance key used for `base_texture`, including when multiple bitmaps refer to the same image. USD applies the reciprocal of each bitmap's physical size to its color coordinates. The optional `revit:height_uv_scale` USD attribute carries the corresponding height multipliers to Blender. Older manifests or bitmaps with incomplete sizes retain direct `st` sampling. See [Autodesk Developer Blog](https://blog.autodesk.io/revit-20211-update-and-normalising-custom-export-uv/) and [AssetPropertyDistance.GetUnitTypeId](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/aa6b4157-c386-1ae4-7f00-31eecea26d66.htm).

The manifest is promoted only after binary/textures are complete. Never overwrite an existing successful revision; create a new output revision. Links not supported by a worker must be reported explicitly, never silently treated as exported.


0.5.5 scan options add three independent booleans: `overwrite_source` (false),
`reuse_prepared_model` (true), `keep_temporary_data` (true). Cache lookup may reuse
older source content only with matching source identity, SDK/build and verified
model hash. The identity is SHA-256 of the invariant-uppercase absolute source
path; matching source/model content also permits safe unchanged-file relocation.
Linked-mode prepared copies are not published to this cache.

Source metadata additionally reports `prepared_sha256`, `prepared_source_sha256`,
`prepared_utc`, `used_prepared_cache`, `source_replaced`. `sha256` tracks the
selected original after any explicit successful replacement. A found prepared
snapshot may differ from the current original by user choice; provenance stays
explicit. Errors preserve Blender geometry; an explicitly requested original
replacement can already have succeeded if a later export/import step fails.

Source replacement is restricted to an authenticated scan with an explicit
true overwrite flag. The worker never opens the original in Revit. It saves and
verifies an owned current-version copy, checks the selected original, atomically
replaces it with a uniquely named backup of the actually displaced file, and
checks that backup hash. Concurrent pathname replacement restores/preserves the
concurrent content; locked backups are reported rather than silently deleted.
Automatic Blender cleanup requires successful import, shutdown ACK and exit 0.

## Prepared cache policies (0.6.1)

Policy 1 retains independent legacy snapshots. Policy 2 verifies local dependency fingerprints and source identity. Policy 3 retains upgraded recovery snapshots with unverifiable dependencies; it is never an automatic cache hit. `source.dependencies`, `dependencies_verified` and `preserve_prepared_input` describe reuse eligibility and preservation fallback. Cleanup requires explicit empty-string fallback metadata; unknown metadata preserves input. Publication/pruning is serialized per cache root. Only fully validated, same-source, same-Revit-build snapshots are pruned.
