"""Import actual native output in isolated Blender, then compact the owned exited job."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import bpy
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ['RBB_SOURCE_DIR'])
from xivgate_revit_bridge.core.jobs import JobSession, job_identity, atomic_write_json, read_json
from xivgate_revit_bridge.core.cache_management import compact_finished_job, IMPORTED_MARKER
from xivgate_revit_bridge.conversion import build_usd
from xivgate_revit_bridge.blender_import import import_result
root = Path(os.environ['RBB_TEST_ROOT']).resolve()
report = read_json(root / os.environ['RBB_NATIVE_RESULT'])
assert report and report['success'] and report['source_unchanged']
job = Path(report['directory']).resolve()
assert job.is_relative_to(root)
# The private worker must have exited; never mark/clean a live process.
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE,wintypes.DWORD]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
handle = kernel.OpenProcess(0x00100000, False, report['pid'])
if handle:
    try: assert kernel.WaitForSingleObject(handle, 0) == 0, 'Revit is still alive'
    finally: kernel.CloseHandle(handle)
else:
    assert ctypes.get_last_error() in (87,1168), 'Cannot prove Revit exited'
response = read_json(job / 'response.json')
assert response and response['action'] == 'shutdown' and response['success']
manifest = Path(report['manifest'])
import uuid
target = manifest.with_name('cleanup-' + uuid.uuid4().hex[:8] + '.usdc')
assert not target.exists()
build_usd(manifest, target)
result = import_result(target, source_path=str(root / 'fixtures/model.rvt'))
assert result['placements'] > 0
session = JobSession(job, job.name, 'test-owned-session-already-exited')
atomic_write_json(job / IMPORTED_MARKER, job_identity(session.session_id))
session.finish()
result = compact_finished_job(job, protected_paths=[Path(value).resolve() for value in bpy.utils.blend_paths(absolute=True, packed=False, local=False)])
assert not (job / 'input').exists()
# Windows may retain an empty scratch directory handle after Revit exits.
# Treat retained bytes/links as a failure; report empty locked directories honestly.
if (job / 'tmp').exists():
    assert all(path.is_dir() and not path.is_symlink() and not (getattr(path.lstat(), 'st_file_attributes', 0) & 0x400) for path in (job / 'tmp').rglob('*')), result
assert manifest.exists() and target.exists()
models = list((job.parent / 'prepared_models').glob('*/model.rvt'))
assert len(models) == 1, models
assert not (Path(os.environ['BLENDER_USER_CONFIG']) / 'userpref.blend').exists()
proof = dict(status='passed',blender=bpy.app.version_string,removed_bytes=result['deleted_bytes'],prepared_models=len(models),cleanup_warnings=result['errors'])
atomic_write_json(root / ('cleanup-' + Path(os.environ['RBB_NATIVE_RESULT']).stem + '.json'), proof)
print('AGR_NATIVE_CACHE_CLEANUP ' + json.dumps(proof))
