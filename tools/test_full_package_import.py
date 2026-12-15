"""Opt-in full import of an approved disposable RVT, via the installed ZIP in an isolated Blender."""
import hashlib
import json
import os
from pathlib import Path
import time

import addon_utils
import bpy


root = Path(os.environ['RBB_TEST_ROOT']).resolve(strict=True)
for key in ('BLENDER_USER_CONFIG', 'BLENDER_USER_SCRIPTS', 'BLENDER_USER_DATAFILES', 'BLENDER_USER_EXTENSIONS'):
    assert Path(os.environ[key]).resolve(strict=True).is_relative_to(root)
source = Path(os.environ['RBB_TEST_RVT']).resolve(strict=True)
assert source.is_relative_to(root) and source.suffix.lower() == '.rvt'
report = root / ('full-import-' + str(os.getpid()) + '.json')
assert not report.exists() and not bpy.data.filepath
package = Path(os.environ['RBB_PACKAGE_NAME']).resolve(strict=True)
assert bpy.ops.preferences.addon_install(filepath=str(package), overwrite=True) == {'FINISHED'}
addon_utils.modules_refresh()
addon = addon_utils.enable('xivgate_revit_bridge', default_set=False, persistent=False)
# The frozen loader must already be registered. Explicitly opt into staging
# the tested worker in its own versioned directory beside the registered loader.
os.environ['LOCALAPPDATA'] = os.environ['RBB_SHARED_LOCALAPPDATA']
runtime = addon.runtime
scene = bpy.context.scene
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
props = scene.xivgate_revit_bridge
props.source_rvt = str(source)
props.revit_exe = os.environ['RBB_REVIT_EXE']
props.import_mode = 'FAMILY'
props.import_materials = props.pack_images = True
props.filter_remote_geometry = False


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


original = digest(source)
start = time.monotonic()
events = []


def wait_for(expected):
    while True:
        delay = runtime.tick()
        if not events or props.status != events[-1][1]:
            events.append((round(time.monotonic() - start, 2), props.status, props.message))
            print(events[-1], flush=True)
        if delay is None:
            break
        time.sleep(max(.1, delay))
    assert props.status == expected, props.message


runtime.begin_scan(scene)
wait_for('READY')
recommended = props.selected_count
bpy.ops.xivgate_rbb.select(mode='all', scope='model')
assert props.selected_count == len(props.elements) > 0
runtime.begin_export(scene)
wait_for('DONE')
duration = time.monotonic() - start
assert original == digest(source)
meshes = [obj for obj in scene.objects if obj.type == 'MESH']
data = source.with_suffix('.Data')
files = {str(path.relative_to(data)): path.stat().st_size for path in data.rglob('*') if path.is_file()}
images = {hashlib.sha256(im.packed_file.data).hexdigest() for im in bpy.data.images if im.packed_file}
summary = dict(duration=duration, events=events, source_sha256=original, selected=props.selected_count,
               recommended=recommended, objects=len(meshes), polygons=sum(len(o.data.polygons) for o in meshes),
               images=sorted(images), files=files, warnings=[w.message for w in props.warnings])
report.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf8')
assert meshes and not runtime.STATE.worker
assert not list(data.rglob('*.pending'))
print('AGR_FULL_IMPORT passed', report)
