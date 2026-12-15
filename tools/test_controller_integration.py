"""Exercise real UI/controller/converter/importer with an explicit test-only worker double."""
import json
import hashlib
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

import bpy

SOURCE = Path(os.environ['RBB_SOURCE_DIR'])
WORK = Path(os.environ['RBB_TEST_ROOT']) / ('controller_' + str(os.getpid()))
WORK.mkdir()
sys.dont_write_bytecode = True
sys.path[:0] = [str(SOURCE), str(SOURCE / 'tests')]
from fixture_cache import write_fixture
import xivgate_revit_bridge
from xivgate_revit_bridge import runtime
from xivgate_revit_bridge.core.jobs import atomic_write_json, read_json


class TestWorker:
    """Only Revit I/O is simulated; conversion is a real bundled Python subprocess."""
    pid = None
    started_executables = []
    export_requests = []
    curve_levels = []
    composite_delta = False
    empty_delta = False
    crash_after_export = False
    exit_code = 0

    def start(self, exe, directory, token, extra_env=None):
        self.started_executables.append(str(exe))
        self.directory = Path(directory)
        self.pid = 123456
        self.exit_code = 0
        self.last = None
        self.poll()

    def poll(self):
        request = read_json(self.directory / 'request.json') if self.pid else None
        if request and request['request_id'] != self.last:
            self.last = request['request_id']
            output = Path(request['output_dir'])
            response = {key: request[key] for key in ('schema', 'session_id', 'request_id')}
            response.update(success=True, action=request['action'])
            if request['action'] == 'scan':
                Path(request['source_copy']).write_bytes(b'test-only working copy')
                (self.directory / 'tmp').mkdir(exist_ok=True)
                (self.directory / 'tmp/revittemp').write_bytes(b'test-only Revit temporary data')
                elements = [dict(id=key, unique_id='unique-' + key, name='Fixture ' + key,
                    category_id='windows' if key != '13' else 'walls', category_name='Окна' if key != '13' else 'Стены',
                    type_id='window' if key != '13' else 'wall', type_name='Window type' if key != '13' else 'Wall type',
                    family_name='Fixture family', bbox_min=[100, 200, 0], bbox_max=[102, 200.2, 3],
                    workset_id='facade', workset_name='Фасады', recommendation='include') for key in ('11', '12', '13')]
                catalog = output / 'catalog.json'
                atomic_write_json(catalog, dict(schema=1, elements=elements, warnings=[], source={'preserve_prepared_input': ''}))
                response['catalog_path'] = str(catalog)
            elif request['action'] == 'export':
                self.export_requests.append(tuple(request['selection']['include_ids']))
                self.curve_levels.append(request['options'].get('curve_detail', 5))
                fixture_ids = set(request['selection']['include_ids'])
                if self.empty_delta:
                    fixture_ids.discard('13')
                manifest = write_fixture(output, fixture_ids)
                data = read_json(manifest)
                original = Path(request['source_rvt'])
                data.update(cache_reusable=True, cache_dependencies=[])
                data['source'] = {'preserve_prepared_input': '', 'path': str(original), 'sha256': hashlib.sha256(original.read_bytes()).hexdigest()}
                atomic_write_json(manifest, data)
                if self.composite_delta and request['selection']['include_ids'] == ['13']:
                    data = read_json(manifest)
                    data['occurrences'][0]['source_element_ids'] = ['11', '13']
                    atomic_write_json(manifest, data)
                if self.empty_delta and request['selection']['include_ids'] == ['13']:
                    response.update(success=False, error='Выбранные элементы не дали геометрии. Проверьте состав выбора.')
                response['manifest_path'] = str(manifest)
            if request['action'] == 'shutdown':
                self.pid = None
            if request['action'] == 'export' and self.crash_after_export:
                self.pid = None
                self.exit_code = 17
            atomic_write_json(self.directory / 'response.json', response)
        return None if self.pid else self.exit_code

    def terminate(self):
        self.pid = None


def wait_ready():
    deadline = time.monotonic() + 45
    while runtime.STATE.action and time.monotonic() < deadline:
        runtime.tick()
        time.sleep(0.05)
    assert not runtime.STATE.action, 'Controller timeout'
    assert props.status != 'ERROR', props.message


xivgate_revit_bridge.register()
# Registration may refresh cached children after a manual ZIP update.
from xivgate_revit_bridge import ui, runtime
assert ui.RBB_Settings.is_registered
scene = bpy.context.scene
props = scene.xivgate_revit_bridge
source = WORK / 'test-only-source.rvt'
source.write_bytes(b'explicit test double, not a Revit document')
exe = WORK / 'Revit.exe'; exe.write_bytes(b'test double')
dll = WORK / 'test-worker.dll'; dll.write_bytes(b'test double')
pointer = WORK / 'test.addin'; pointer.write_text('test-only')
props.source_rvt = str(source); props.revit_exe = str(exe); props.cache_directory = str(WORK / 'jobs')
with patch.object(runtime, 'WorkerProcess', TestWorker), patch.object(runtime, 'worker_path', return_value=dll), \
        patch.object(runtime, 'inspect_revit', return_value=dict(key='2027', year=2027)), \
        patch.object(runtime, 'setup_plan', return_value=dict(path=str(pointer), content='test-only')), \
        patch.object(runtime, 'manifest_matches', return_value=True):
    runtime.begin_scan(scene)
    with patch.object(runtime.STATE.session, 'read_response', return_value=None), \
            patch('xivgate_revit_bridge.core.launcher.pending_trust_dialog', return_value=True):
        runtime.STATE.last_trust_check = 0
        runtime.tick()
        assert props.status == 'REQUIRES_ACTION' and 'Всегда загружать' in props.message
        assert props.busy and runtime.STATE.action == 'scan'
    runtime.STATE.last_trust_check = 0
    wait_ready()
    assert props.selected_count == 3 and props.status == 'READY'
    props.reuse_export_cache = False
    props.instance_tolerance_mm = 0.1
    runtime.begin_export(scene)
    # Switch active scene while conversion finishes. The result must still belong to its initiating scene.
    bpy.context.window.scene = bpy.data.scenes.new('Other active scene')
    wait_ready()
    assert props.status == 'DONE' and props.result_placements == 3, props.message
    assert runtime.STATE.worker is None, 'Successful import must close its Revit before cleaning scratch'
    assert not (Path(props.job_directory) / 'input').exists()
    assert not (Path(props.job_directory) / 'tmp').exists()
    assert Path(props.import_manifest_path).is_file()
    assert not runtime.STATE.converted_usd.exists(), "Transient USD survived import"
    assert props.result_collection in scene.collection.children
    assert props.result_collection not in bpy.context.scene.collection.children
    # Changing only the matcher must reprocess the verified original snapshot,
    # even when general export reuse is disabled and another scene is active.
    from xivgate_revit_bridge.core.export_cache import lookup_snapshot
    snapshot = props.import_manifest_path
    expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    assert read_json(Path(snapshot))['source']['sha256'] == expected_hash
    assert lookup_snapshot(__import__('xivgate_revit_bridge.workflow', fromlist=['cache_root']).cache_root(props), snapshot, expected_hash) == Path(snapshot)
    assert lookup_snapshot(__import__('xivgate_revit_bridge.workflow', fromlist=['cache_root']).cache_root(props), snapshot, '0' * 64) is None
    assert json.loads(props.import_snapshot_context_json)['sha256'] == expected_hash
    exports, starts = len(TestWorker.export_requests), len(TestWorker.started_executables)
    identity = props.import_id
    # A scene saved by 0.5.0 carries the old matcher algorithm revision. Same
    # selection/options must still reconvert, using its verified raw snapshot.
    legacy_context = json.loads(props.import_context_json)
    legacy_context['format'] = 3
    props.import_context_json = json.dumps(legacy_context, sort_keys=True)
    runtime.begin_export(scene)
    assert runtime.STATE.action == 'convert', 'Old matcher revision must not use the selection-only no-op'
    wait_ready()
    assert json.loads(props.import_context_json)['format'] == 9
    assert props.import_id == identity and props.result_placements == 3
    assert props.import_manifest_path == snapshot
    assert len(TestWorker.export_requests) == exports and len(TestWorker.started_executables) == starts
    for tolerance in (0.2, 0.0):
        props.instance_tolerance_mm = tolerance
        runtime.begin_export(scene)
        assert runtime.STATE.action == 'convert', 'Tolerance change must actually reconvert the raw snapshot'
        wait_ready()
        assert props.result_placements == 3 and props.import_id == identity
        assert props.import_manifest_path == snapshot
        assert len(TestWorker.export_requests) == exports, 'Tolerance change must not request another Revit export'
        assert len(TestWorker.started_executables) == starts, 'Tolerance change must not start Revit'
        assert not props.reuse_export_cache
    props.elements[1].selected = False
    props.elements[2].selected = False
    runtime.begin_export(scene)
    wait_ready()
    assert props.result_placements == 1 and props.origin_valid
    assert len(TestWorker.export_requests) == 1, 'Subset removal must not export or convert again'
    # Change an import option while only one element remains selected. The
    # converter must receive that subset, but retain the full source snapshot
    # selection for a later restore without another worker request.
    props.filter_remote_geometry = False
    runtime.begin_export(scene)
    assert runtime.STATE.action == 'convert' and runtime.STATE.conversion_selection_ids == {'11'}
    selection_path = Path(runtime.STATE.converted_usd).with_suffix('.selection.json')
    assert read_json(selection_path)['include_ids'] == ['11']
    wait_ready()
    assert props.result_placements == 1
    assert json.loads(props.import_snapshot_selection_json) == ['11', '12', '13']
    assert json.loads(props.import_context_json)['filter_remote_geometry'] is False
    assert read_json(runtime.STATE.conversion_response)['remote_components'] == {}
    assert len(TestWorker.export_requests) == exports and len(TestWorker.started_executables) == starts
    props.elements[1].selected = props.elements[2].selected = True
    props.filter_remote_geometry = True
    runtime.begin_export(scene)
    assert runtime.STATE.action == 'convert'
    wait_ready()
    assert props.result_placements == 3 and props.import_manifest_path == snapshot
    assert len(TestWorker.export_requests) == exports and len(TestWorker.started_executables) == starts
    props.elements[1].selected = props.elements[2].selected = False
    runtime.begin_export(scene)
    wait_ready()
    assert props.result_placements == 1
    other_install = WORK / 'another-revit-installation'
    other_install.mkdir()
    other_exe = other_install / 'Revit.exe'; other_exe.write_bytes(b'explicit worker double')
    props.revit_exe = str(other_exe)
    runtime.begin_export(scene)
    wait_ready()
    assert TestWorker.started_executables[-1] == str(other_exe)
    assert len(TestWorker.started_executables) == 2
    assert props.result_placements == 1
    for curve in (15, 5):
        before=len(TestWorker.export_requests)
        props.curve_detail=curve
        runtime.begin_export(scene);wait_ready()
        assert len(TestWorker.export_requests)==before+1, 'Curve change must request new native tessellation, not reuse an old raw snapshot'
        assert TestWorker.curve_levels[-1]==curve
assert source.read_bytes() == b'explicit test double, not a Revit document'
xivgate_revit_bridge.unregister()
report = dict(status='passed', blender=bpy.app.version_string, real_converter_subprocess=True,
              catalog_selection=True, selective_reimport=True, scene_binding=True, changed_revit_restarts_worker=True,
              tolerance_snapshot_reimport_without_revit=True, snapshot_original_sha256=True,
              legacy_matcher_context_reconverted_without_revit=True,
              remote_option_and_subset_reconverted_without_revit=True,
              general_export_reuse_disabled=True, revit_io='test double')
(WORK / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print('XIVGATE_CONTROLLER ' + json.dumps(report))
