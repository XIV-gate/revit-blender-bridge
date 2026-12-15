"""Exercise retention and cross-scene cleanup ownership with native IO doubled."""
import os
from pathlib import Path
import runpy
from unittest.mock import patch
import bpy
ns = runpy.run_path(str(Path(__file__).with_name('test_controller_integration.py')))
addon, TestWorker = ns['xivgate_revit_bridge'], ns['TestWorker']
addon.register()
from xivgate_revit_bridge import runtime
scene = ns['scene']
bpy.context.window.scene = scene
def wait():
    import time
    deadline = time.monotonic() + 45
    while runtime.STATE.action is not None and time.monotonic() < deadline:
        runtime.tick(); time.sleep(.02)
    assert runtime.STATE.action is None, runtime.STATE.props.message
source, dll, pointer = ns['source'], ns['dll'], ns['pointer']
props = scene.xivgate_revit_bridge
original_read = runtime.read_json

def catalog_with_unverified(path):
    value = original_read(path)
    if value and Path(path).name == 'catalog.json':
        value.setdefault('source', {})['dependencies_verified'] = False
        value['source']['dependencies'] = [{'path':'D:/missing.dwg','exists':False,'bytes':0,'sha256':''}] * 257
    return value

with patch.object(runtime, 'WorkerProcess', TestWorker), patch.object(runtime, 'worker_path', return_value=dll), \
     patch.object(runtime, 'inspect_revit', return_value=dict(key='2027',year=2027)), \
     patch.object(runtime, 'setup_plan', return_value=dict(path=str(pointer),content='test-only')), \
     patch.object(runtime, 'manifest_matches', return_value=True):
    # The previously imported scene B has a retained verified snapshot. Keep an
    # unrelated scene A's Revit open while B reconverts that snapshot.
    a = bpy.data.scenes.new('Unrelated ready scene')
    pa = a.xivgate_revit_bridge
    pa.source_rvt, pa.revit_exe, pa.cache_directory = props.source_rvt, props.revit_exe, props.cache_directory
    runtime.begin_scan(a); wait()
    session, worker = runtime.STATE.session, runtime.STATE.worker
    assert session is not None and worker is not None and worker.poll() is None
    props.instance_tolerance_mm += .01
    runtime.begin_export(scene); wait()
    assert runtime.STATE.worker is worker and worker.poll() is None, 'Cached scene B must not close scene A worker'
    assert (session.directory / 'input').is_dir() and (session.directory / 'tmp').is_dir()
    # Native scan/export B in the same model cache must acquire B ownership.
    runtime.begin_scan(scene); wait()
    assert runtime.STATE.worker is not worker
    assert runtime.STATE.worker_scene_uid == scene.session_uid
    runtime.begin_export(scene, force_refresh=True); wait()
    assert runtime.STATE.worker is None
    assert not (Path(props.job_directory) / 'input').exists()
    # Reopening the catalog followed by a local selection must close that scan.
    runtime.begin_scan(scene); wait()
    local_job = Path(props.job_directory)
    runtime.begin_export(scene); wait()
    assert runtime.STATE.worker is None and not (local_job / 'input').exists()
    # Content changes invalidate old scene settings even at identical size and date.
    timestamp = source.stat().st_mtime_ns
    source.write_bytes(b'X' + source.read_bytes()[1:])
    os.utime(source, ns=(timestamp, timestamp))
    previous_hash = props.catalog_source_sha256
    props.overwrite_source = True
    runtime.begin_export(scene); wait()
    assert props.catalog_source_sha256 != previous_hash and props.status == 'DONE'
    assert source.read_bytes().startswith(b'X')
    # A non-verifiable/>256 dependency catalog must import without auto-scan loops.
    props.keep_temporary_data = False
    with patch.object(runtime, 'read_json', side_effect=catalog_with_unverified):
        runtime.begin_scan(scene); wait()
        assert not props.catalog_dependencies_verified
        runtime.begin_export(scene); wait()
        assert props.status == 'DONE' and not props.busy
        assert runtime.STATE.worker is None
        assert (session.directory / 'input').exists(), 'Full cleanup B must protect another scene catalog A'
assert not (Path(os.environ['BLENDER_USER_CONFIG']) / 'userpref.blend').exists()
print('AGR_CLEANUP_WORKFLOW passed ' + bpy.app.version_string)
