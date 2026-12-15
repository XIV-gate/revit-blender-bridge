"""Main-thread Blender controller; external processes do all long-running work."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import bpy

from .core.catalog import annotate_catalog, initial_selection, selection_by_unique_id
from .core.installer import manifest_matches
from .core.jobs import JobSession, read_json, source_sha256
from .core.model_lifecycle import preparation_options, preparation_key
from .core.launcher import WorkerProcess
from .core.revit_versions import inspect_revit
from .core.reporting import report_entries, raw_values
from .core.diagnostics import Timeline
from .core.import_modes import settings_mode


def worker_path(props=None):
    from . import bl_info
    version = '.'.join(map(str, bl_info['version']))
    override = os.environ.get('XIVGATE_RBB_WORKER_DLL')
    key = inspect_revit(bpy.path.abspath(props.revit_exe))['key'] if props is not None else '2027'
    return Path(override) if override else Path(__file__).parent / 'runtime' / 'revit' / key / version / 'XIVgate.RevitBridge.Worker.dll'


def registration_options(props, year):
    """An old year-specific override must not register another year's worker."""
    if not props.addin_folder:
        return {}
    folder = Path(props.addin_folder)
    label = folder.name.removeprefix('Revit ')
    if len(label) == 4 and label.isdigit() and label != str(year):
        return {}
    return {'addin_folder': props.addin_folder}


def setup_plan(props):
    from .core.installer import manifest_plan
    from .core.loader import ensure_loader
    info = inspect_revit(bpy.path.abspath(props.revit_exe))
    kwargs = registration_options(props, info['year'])
    from .core.bridge_store import ensure_shared_runtime
    addon = Path(__file__).resolve().parent
    local_entry = ensure_loader(addon, info['key'])
    entry = ensure_shared_runtime(addon, info['key']) if local_entry else worker_path(props)
    return manifest_plan(info['path'], entry, year=info['year'], **kwargs)


def connection_info(props):
    """Inspect the selected year's registration without extracting/installing files."""
    from .core.installer import manifest_plan
    from .core.loader import _payload, payload_record
    try:
        info = inspect_revit(bpy.path.abspath(props.revit_exe))
        worker = worker_path(props)
        if not worker.is_file():
            return {**info, 'connected': False, 'available': False,
                    'message': f"Нет обработчика для Revit {info['year']} в этом комплекте"}
        addon = Path(__file__).resolve().parent
        raw = _payload(addon)
        entry = worker
        if raw is not None:
            relative, _, digest = payload_record(raw, info['key'])
            from .core.bridge_store import shared_entry
            entry = shared_entry(addon, info['key']) or (addon / relative)
            if entry.is_file() and source_sha256(entry) != digest:
                return {**info, 'connected': False, 'available': True,
                        'message': 'Загрузчик отличается от комплекта; требуется проверка установки'}
        kwargs = registration_options(props, info['year'])
        plan = manifest_plan(info['path'], entry, year=info['year'], **kwargs)
        connected = manifest_matches(plan)
        message = ('Подключён' if connected else 'Не подключён') + f" Revit {info['year']}"
        return {**info, 'connected': connected, 'available': True, 'message': message, 'plan': plan}
    except (OSError, ValueError, KeyError) as error:
        return {'connected': False, 'available': False, 'message': str(error)}


def selected_ids(props):
    return {item.element_id for item in props.elements if item.selected}


def catalog_from_props(props):
    return {'elements': [{'id': item.element_id, 'unique_id': item.unique_id, 'name': item.name,
                         'category_id': item.category_id, 'category_name': item.category_name,
                         'workset_id': item.workset_id, 'workset_name': item.workset_name,
                         'recommendation': item.recommendation, 'reason': item.reason}
                        for item in props.elements]}


def _within_job(path):
    value = Path(path).resolve()
    root = STATE.file_root or (STATE.session.directory if STATE.session else None)
    if root is None or not value.is_relative_to(root):
        raise ValueError('Ответ обработчика указывает за пределы задания')
    return value


class Runtime:
    def __init__(self):
        self.scene_uid = None
        self.session = None
        self.worker_scene_uid = None
        self.worker = None
        self.request_id = None
        self.action = None
        self.previous_selection = {}
        self.auto_import = False
        self.started = 0
        self.converter = None
        self.conversion_response = None
        self.conversion_progress = None
        self.converted_usd = None
        self.pending_options = {}
        self.worker_exe = ''
        self.pending_context = ''
        self.pending_snapshot_context = ''
        self.conversion_manifest = None
        self.conversion_selection_ids = None
        self.snapshot_selection_override = None
        self.conversion_remote_report = None
        self.pending_selected_ids = None
        self.scanned_source_hash = ''
        self.force_refresh = False
        self.file_root = None
        self.cache_index = None
        self.cache_signature = ''
        self.delta_ids = None
        self.force_scan_done = False
        self.timings = Timeline()
        self.timing_write_error = ''
        self.cleanup_root = None
        self.cleanup_summary = ''

    @property
    def scene(self):
        # RNA wrappers may be invalidated by undo/reallocation. Resolve the ID
        # afresh, never by name: a different scene may reuse a deleted name.
        if self.scene_uid is None or not hasattr(bpy.data, 'scenes'):
            return None
        return next((scene for scene in bpy.data.scenes if scene.session_uid == self.scene_uid), None)

    @scene.setter
    def scene(self, scene):
        self.scene_uid = scene.session_uid if scene is not None else None

    @property
    def props(self):
        scene = self.scene
        if scene is None:
            raise RuntimeError('Сцена задания больше не существует; задание остановлено')
        return scene.xivgate_revit_bridge

    def stop(self):
        if self.scene is not None and self.action is not None:
            _record_stage('stopped', terminal=True)
        if self.converter and self.converter.poll() is None:
            self.converter.terminate()
            try:
                self.converter.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if self.worker:
            self.worker.terminate()
        if (self.session and (self.worker is None or self.worker.poll() is not None)
                and (self.converter is None or self.converter.poll() is not None)):
            try:
                self.session.finish()
            except (OSError, ValueError):
                pass
        self.converter = None
        self.worker = None
        self.session = None
        self.action = None
        self.file_root = None
        self.conversion_selection_ids = None
        self.snapshot_selection_override = None
        self.conversion_remote_report = None
        self.cleanup_root = None
        self.cleanup_request = None
        self.worker_scene_uid = None


STATE = Runtime()
MAINTENANCE = False


def _timer_start():
    if not bpy.app.timers.is_registered(tick):
        bpy.app.timers.register(tick, first_interval=0.2)


def _message(state, message, *, busy=False, progress=None, timing_stage=None):
    _record_stage(timing_stage or state.lower(), terminal=not busy)
    props = STATE.props
    props.status = state
    if state in {'READY', 'DONE'} and any(w.message.startswith('Восстановление выреза:') for w in props.warnings):
        message += ' В рабочей копии исключён элемент группы. Проверьте отчёт.'
    props.message = message
    props.busy = busy
    if progress is not None:
        props.progress = max(0, min(1, float(progress)))
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _warnings(values):
    set_warnings(STATE.props, values)


def set_warnings(props, values):
    props.warnings.clear()
    for entry in report_entries(values):
        row = props.warnings.add()
        for key, value in entry.items():
            setattr(row, key, value)
    props.warning_count = len(props.warnings)


def _remote_component_warnings(props, report, warnings):
    prefix = 'Убраны удалённые части: '
    marker = '\n' + prefix
    values = [value for value in warnings if not str(value).startswith(prefix)]
    details = report.get('elements', []) if isinstance(report, dict) else []
    details = [row for row in details if isinstance(row, dict) and isinstance(row.get('id'), str)
               and type(row.get('removed_components')) is int and row['removed_components'] > 0
               and type(row.get('removed_triangles')) is int and row['removed_triangles'] > 0]
    by_id = {row['id']: row for row in details}
    for row in props.elements:
        base = row.reason.split(marker, 1)[0]
        detail = by_id.get(row.element_id)
        if detail:
            base += marker + f"компонентов {detail['removed_components']}, треугольников {detail['removed_triangles']}"
        if row.reason != base:
            row.reason = base
    if details:
        values.append(prefix + f"компонентов {sum(row['removed_components'] for row in details)}, "
                      f"треугольников {sum(row['removed_triangles'] for row in details)}; элементы: "
                      + ', '.join(sorted(by_id)) + '. Отключить: «Убирать дальние части».')
    return values


def _process_ids():
    result = {'blender': os.getpid()}
    for name, process in (('revit', STATE.worker), ('converter', STATE.converter)):
        pid = getattr(process, 'pid', None)
        if type(pid) is int and pid > 0:
            result[name] = pid
    return result


def _record_stage(stage, *, terminal=False, scene=None):
    from .core.jobs import atomic_write_json
    from .core.resources import memory_snapshot
    trace = STATE.timings
    request_id = None if stage in ('preparing_scan', 'checking_source_and_cache') else STATE.request_id
    if trace.events and (trace.events[-1]['stage'], trace.events[-1]['request_id']) == (stage, request_id):
        return
    try:
        memory = memory_snapshot(_process_ids())
    except (OSError, ValueError, TypeError) as error:
        memory = {'unavailable': [str(error)]}
    trace.transition(stage, request_id=request_id, terminal=terminal, memory=memory)
    if STATE.session and (scene is None or STATE.scene == scene):
        try:
            atomic_write_json(STATE.session.directory / 'client_timing.json', trace.snapshot())
        except (OSError, ValueError) as error:
            STATE.timing_write_error = str(error)


def export_logs(scene, target):
    import platform
    from . import bl_info
    from .core.diagnostics import export_bundle, timestamp
    from .core.resources import gpu_memory, memory_snapshot
    props = scene.xivgate_revit_bridge
    directories = [props.job_directory]
    if STATE.scene == scene and STATE.session:
        directories.append(STATE.session.directory)
    if STATE.scene == scene and STATE.file_root:
        # A cache hit can reference a different, verified job's output revision.
        directories.append(STATE.file_root.parent.parent)
    options = {name: getattr(props, name) for name in ('detail_level', 'curve_detail', 'preserve_instances', 'import_mode', 'use_revit_instances', 'instance_tolerance_mm',
        'import_materials', 'import_textures', 'pack_images', 'center_model', 'reuse_export_cache', 'filter_remote_geometry')}
    try:
        revit = inspect_revit(bpy.path.abspath(props.revit_exe))
    except (OSError, ValueError, KeyError) as error:
        revit = {'unavailable': str(error), 'path': props.revit_exe}
    snapshot = dict(captured=timestamp(), addon_version='.'.join(map(str, bl_info['version'])),
        blender_version=bpy.app.version_string, python_version=sys.version, os=platform.platform(),
        cpu=platform.processor(), logical_cpus=os.cpu_count(), revit=revit,
        status=props.status, message=props.message, busy=props.busy,
        selected_elements=props.selected_count, catalog_elements=len(props.elements),
        placements=props.result_placements, prototypes=props.result_prototypes,
        options=options, warnings=[dict(message=row.message, severity=row.severity, count=row.count,
            details=row.raw_json[:16384], details_truncated=len(row.raw_json) > 16384) for row in list(props.warnings)[:1000]],
        warnings_total=props.warning_count,
        timings=STATE.timings.snapshot() if STATE.scene == scene else None,
        timing_write_error=STATE.timing_write_error,
        memory=memory_snapshot(_process_ids()), gpu_memory=gpu_memory())
    return export_bundle(target, directories, snapshot)


def record_failure(scene, error, action=None):
    """Keep failures in the scene report and an owned job, never just a popup."""
    import traceback
    from . import bl_info
    from .core.jobs import atomic_write_json
    props = scene.xivgate_revit_bridge
    owns_state = STATE.scene == scene
    if owns_state:
        _record_stage('error', terminal=True)
    phase = action or (STATE.action if owns_state else None) or 'operation'
    details = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
    entry = f'Ошибка операции ({phase}): {error}\n{details}'
    if owns_state and STATE.session is not None:
        directory = STATE.session.directory
        entry += '\nПапка задания: ' + str(directory)
        path = directory / ('blender_error_' + uuid.uuid4().hex + '.json')
        try:
            atomic_write_json(path, dict(schema=1, action=phase, error=str(error), traceback=details,
                request_id=STATE.request_id, addon_version='.'.join(map(str, bl_info['version'])),
                blender_version=bpy.app.version_string))
            entry += '\nДиагностика: ' + str(path)
        except OSError as log_error:
            entry += '\nНе удалось записать диагностику: ' + str(log_error)
    set_warnings(props, raw_values(props.warnings) + [entry])
    props.warning_index = len(props.warnings) - 1
    props.status = 'ERROR'
    props.message = f'{error} — подробности в отчёте.'
    props.busy = False
    if owns_state:
        STATE.action = None
        STATE.force_refresh = False
        STATE.force_scan_done = False
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def begin_scan(scene, *, auto_import=False):
    props = scene.xivgate_revit_bridge
    if MAINTENANCE or props.busy or STATE.action is not None:
        raise RuntimeError('Дождитесь завершения текущего задания')
    if os.name != 'nt':
        raise RuntimeError('Локальный Revit требует Windows')
    _record_stage('preparing_scan', scene=scene)
    from .workflow import prepare_settings
    cache = prepare_settings(scene)
    exe = Path(bpy.path.abspath(props.revit_exe))
    source = Path(bpy.path.abspath(props.source_rvt)).resolve()
    info = inspect_revit(exe)
    if not source.is_file() or source.suffix.casefold() != '.rvt':
        raise ValueError('Укажите существующий файл RVT')
    if not worker_path(props).is_file():
        raise FileNotFoundError('В комплекте отсутствует обработчик Revit ' + info['key'])
    from .core.loader import launch_environment
    from .core.bridge_store import ensure_shared_runtime
    from . import bl_info
    worker_environment = launch_environment(Path(__file__).resolve().parent, info['key'], '.'.join(map(str, bl_info['version'])))
    ensure_shared_runtime(Path(__file__).resolve().parent, info['key'])
    plan = setup_plan(props)
    if not Path(plan['path']).is_file():
        raise RuntimeError('Сначала нажмите «Подключить Revit» в этой панели')
    if not manifest_matches(plan):
        raise RuntimeError('Регистрация Revit отличается от этого комплекта; подключите правильный обработчик')
    if STATE.worker_exe and os.path.normcase(str(exe.resolve())) != STATE.worker_exe:
        STATE.stop()
    previous = selection_by_unique_id(catalog_from_props(props), selected_ids(props)) if props.catalog_source == str(source) else {}
    if props.import_source and props.import_source != str(source):
        props.import_id = ''
        props.origin_valid = False
    STATE.scene = scene
    STATE.file_root = None
    STATE.scanned_source_hash = source_sha256(source)
    STATE.previous_selection = previous
    STATE.auto_import = auto_import
    if props.preview_source != str(source):
        props.preview_source = ''
        props.preview_offset_json = ''
    from .spatial_preview import clear_preview
    clear_preview(scene)
    props.tree_rows.clear()
    props.elements.clear()
    props.categories.clear()
    props.worksets.clear()
    props.types.clear()
    props.scope_kind = props.scope_id = props.scope_label = ''
    props.selection_filter = 'all'
    props.catalog_source = ''
    if STATE.session and (STATE.session.directory.parent != cache or getattr(STATE, 'worker_scene_uid', None) != scene.session_uid):
        STATE.stop()
        STATE.scene = scene
    if STATE.worker is None or STATE.worker.poll() is not None:
        STATE.session = JobSession.create(cache)
        STATE.worker = WorkerProcess()
    options = preparation_options(props)
    if auto_import and STATE.force_refresh:
        STATE.force_scan_done = True
        options['reuse_prepared_model'] = False
    request = STATE.session.request('scan', source_rvt=str(source), options={'load_links': props.load_links, **options})
    STATE.request_id = request['request_id']
    STATE.action = 'scan'
    STATE.started = time.monotonic()
    STATE.trust_pending = False
    STATE.trust_notified = False
    STATE.last_trust_check = 0
    props.job_directory = str(STATE.session.directory)
    _message('STARTING', 'Запуск локального Revit и чтение рабочей копии…', busy=True, progress=0)
    if STATE.worker.pid is None or STATE.worker.poll() is not None:
        STATE.worker.start(str(exe), STATE.session.directory, STATE.session.token,
                           extra_env={**worker_environment, 'XIVGATE_RBB_SESSION_ID': STATE.session.session_id})
        STATE.worker_exe = os.path.normcase(str(exe.resolve()))
        STATE.worker_scene_uid = scene.session_uid
    _timer_start()


def _load_catalog(path):
    from .ui import sync_groups
    catalog = read_json(_within_job(path))
    if not catalog or catalog.get('schema') != 1:
        raise ValueError('Не удалось прочитать каталог модели')
    catalog = annotate_catalog(catalog)
    props = STATE.props
    provenance = catalog.get('source', {})
    STATE.scan_preserves_input = provenance.get('preserve_prepared_input') != ''
    props.catalog_source_sha256 = provenance.get('sha256') or STATE.scanned_source_hash
    props.catalog_preparation_options = preparation_key(props)
    props.catalog_revision = provenance.get('prepared_sha256') or provenance.get('sha256') or STATE.scanned_source_hash
    props.catalog_dependencies_json = json.dumps(provenance.get('dependencies', []), sort_keys=True)
    props.catalog_dependencies_verified = provenance.get('dependencies_verified', True) is True
    if provenance.get('dependencies'):
        import hashlib
        props.catalog_revision = hashlib.sha256((props.catalog_revision + props.catalog_dependencies_json).encode()).hexdigest()
    props.prepared_copy_date = provenance.get('prepared_utc', '')[:19].replace('T', ' ')
    props.prepared_copy_stale = bool(provenance.get('used_prepared_cache') and provenance.get('prepared_source_sha256')
        and provenance['prepared_source_sha256'] != provenance.get('sha256') and provenance.get('prepared_sha256') != provenance.get('sha256'))
    props.source_was_replaced = bool(provenance.get('source_replaced'))
    if provenance.get('sha256'):
        STATE.scanned_source_hash = provenance['sha256']
    choices = initial_selection(catalog, STATE.previous_selection)
    for item in catalog.get('elements', []):
        row = props.elements.add()
        row.element_id = str(item['id'])
        row.unique_id = item.get('unique_id', '')
        row.name = item.get('name', '')
        row.category_id = str(item.get('category_id', ''))
        row.category_name = item.get('category_name', '')
        row.workset_id = str(item.get('workset_id', ''))
        row.workset_name = item.get('workset_name', '')
        row.type_id = row.category_id + ':' + str(item.get('type_id', '-1'))
        row.family_name = item.get('family_name', '')
        row.type_name = row.category_name + ' · ' + ' / '.join(value for value in (row.family_name, item.get('type_name') or row.name) if value)
        minimum, maximum = item.get('bbox_min'), item.get('bbox_max')
        row.bbox_json = json.dumps((minimum, maximum)) if minimum is not None and maximum is not None else ''
        row.recommendation = item.get('recommendation', 'review')
        row.reason = item.get('reason', '')
        row.selected = choices[row.element_id]
    for kind, field in (('category', 'categories'), ('workset', 'worksets'), ('type', 'types')):
        unique = {getattr(item, kind + '_id'): getattr(item, kind + '_name') for item in props.elements}
        collection = getattr(props, field)
        for identifier, name in sorted(unique.items(), key=lambda pair: pair[1].casefold()):
            row = collection.add()
            row.group_id = identifier
            row.group_kind = kind
            row.name = name or 'Без рабочего набора'
    props.catalog_source = STATE.session.source_path
    _warnings(catalog.get('warnings', []))
    sync_groups(props)
    origin = 'Проверенная копия' if provenance.get('used_prepared_cache') else 'Исходный RVT'
    _message('READY', f'{origin} · {len(props.elements)} элементов. Отметьте нужное.', progress=1)
    if STATE.auto_import:
        STATE.auto_import = False
        begin_export(STATE.scene, force_refresh=STATE.force_refresh, _dependency_retry=True)


def begin_export(scene, *, force_refresh=False, _dependency_retry=False):
    props = scene.xivgate_revit_bridge
    if MAINTENANCE or props.busy or STATE.action is not None:
        raise RuntimeError('Текущее задание ещё не завершено')
    if not props.elements:
        raise RuntimeError('Сначала получите список элементов модели')
    source = Path(bpy.path.abspath(props.source_rvt)).resolve()
    if source != Path(props.catalog_source):
        raise ValueError('Файл RVT изменён в панели; сначала получите новый список')
    STATE.force_refresh = force_refresh
    try:
        source_hash = source_sha256(source)
    except PermissionError as error:
        raise RuntimeError('Нет доступа к RVT. Завершите сохранение и проверьте доступ на чтение.') from error
    if props.catalog_source_sha256 != source_hash or props.catalog_preparation_options != preparation_key(props):
        if _dependency_retry:
            raise RuntimeError('RVT изменяется во время чтения. Завершите сохранение и повторите импорт.')
        begin_scan(scene, auto_import=True)
        return
    from .core.model_lifecycle import dependencies_current
    try:
        dependencies = json.loads(props.catalog_dependencies_json) if props.catalog_dependencies_json else None
    except (ValueError, TypeError):
        dependencies = None
    if props.catalog_dependencies_verified and not dependencies_current(dependencies):
        if _dependency_retry:
            raise RuntimeError('Внешние файлы меняются во время подготовки. Дождитесь окончания их записи и повторите импорт.')
        begin_scan(scene, auto_import=True)
        return
    ids = selected_ids(props)
    if not ids:
        raise ValueError('Не выбран ни один элемент')
    STATE.conversion_selection_ids = None
    STATE.snapshot_selection_override = None
    STATE.conversion_remote_report = None
    _record_stage('checking_source_and_cache', scene=scene)
    STATE.force_refresh = force_refresh
    if force_refresh and not STATE.force_scan_done:
        STATE.force_scan_done = True
        begin_scan(scene, auto_import=True)
        return
    if not force_refresh:
        STATE.force_scan_done = False
    STATE.delta_ids = None
    STATE.file_root = None
    STATE.pending_snapshot_context = json.dumps(dict(format='native_family_v1', preparation=preparation_key(props), revision=props.catalog_revision, source=str(source), sha256=source_hash,
        exe=os.path.normcase(str(Path(bpy.path.abspath(props.revit_exe)).resolve())), detail=props.detail_level, curve_detail=props.curve_detail), sort_keys=True)
    import_mode=settings_mode(props)
    STATE.pending_context = json.dumps(dict(format=9, preparation=preparation_key(props), revision=props.catalog_revision, source=str(source), sha256=source_hash,
        exe=os.path.normcase(str(Path(bpy.path.abspath(props.revit_exe)).resolve())),
        detail=props.detail_level, curve_detail=props.curve_detail, instances=import_mode!='OBJECTS', import_mode=import_mode, materials=props.import_materials,
        textures=props.import_textures, pack=props.pack_images, centered=props.center_model,
        native_instances=props.use_revit_instances, instance_tolerance_mm=props.instance_tolerance_mm,
        filter_remote_geometry=props.filter_remote_geometry), sort_keys=True)
    STATE.pending_selected_ids = ids
    STATE.pending_options = {'preserve_instances': import_mode!='OBJECTS', 'import_mode':import_mode, 'materials': props.import_materials,
                            'textures': props.import_textures, 'pack_images': props.pack_images,
                            'center_model': props.center_model, 'instance_tolerance_mm': props.instance_tolerance_mm,
                            'use_revit_instances': props.use_revit_instances,
                            'filter_remote_geometry': props.filter_remote_geometry}
    from .core.export_cache import texture_state_current
    textures_current = texture_state_current(props.import_dependencies_json)
    same_context = textures_current and props.catalog_dependencies_verified and props.import_id and props.import_context_json == STATE.pending_context
    if not force_refresh and same_context:
        from .blender_import import apply_selection, OWNER, ROOT_FLAG, AVAILABLE_IDS, SELECTION
        with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
            result = apply_selection(props.import_id, ids, stash_deselected=True)
        if result is not None:
            STATE.scene = scene
            props.result_collection = result['collection']
            props.result_placements, props.result_prototypes = result['placements'], result['prototypes']
            _message('DONE', f"Выбор применён без Revit: {result['placements']} размещений; скрыто {result['removed']}, восстановлено {result.get('restored', 0)}.", progress=1)
            _close_after_import(props, props.message)
            return
        roots = [root for root in scene.collection.children_recursive if root.get(OWNER) == props.import_id and root.get(ROOT_FLAG)]
        if len(roots) == 1:
            try:
                available = set(json.loads(roots[0].get(AVAILABLE_IDS, roots[0].get(SELECTION, '[]'))))
                added = ids - available
                if added and props.origin_valid and import_mode!='FAMILY':
                    STATE.delta_ids = added
            except (ValueError, TypeError):
                pass  # Unknown metadata requires a complete source refresh.
    from .workflow import cache_root
    from .core.export_cache import export_signature, lookup_export
    if (not force_refresh and textures_current and props.import_id and props.catalog_dependencies_verified
            and props.import_snapshot_context_json == STATE.pending_snapshot_context
            and props.import_manifest_path):
        from .core.export_cache import lookup_snapshot, snapshot_subset_compatible
        try:
            stored_ids = json.loads(props.import_snapshot_selection_json)
            if not isinstance(stored_ids, list) or any(not isinstance(value, str) for value in stored_ids):
                raise ValueError('Неверный набор ID снимка')
            snapshot_ids = set(stored_ids)
        except (TypeError, ValueError):
            snapshot_ids = set()
        if ids.issubset(snapshot_ids):
            snapshot = lookup_snapshot(cache_root(props), props.import_manifest_path, source_hash)
            if snapshot is not None:
                if ids == snapshot_ids or snapshot_subset_compatible(read_json(snapshot), ids, snapshot_ids):
                    STATE.scene = scene
                    STATE.file_root = snapshot.parent
                    STATE.delta_ids = None
                    if ids != snapshot_ids:
                        STATE.conversion_selection_ids = ids.copy()
                        STATE.snapshot_selection_override = snapshot_ids.copy()
                    _start_conversion(snapshot)
                    _timer_start()
                    return
    from . import bl_info
    host = inspect_revit(bpy.path.abspath(props.revit_exe))
    key = '|'.join((host['key'], host.get('version', ''), os.path.normcase(str(Path(bpy.path.abspath(props.revit_exe)).resolve()))))
    import hashlib
    STATE.cache_index = cache_root(props) / 'last_export.json'
    STATE.cache_signature = export_signature(source, ids, props.detail_level, key, '.'.join(map(str, bl_info['version'])), curve_detail=props.curve_detail)
    STATE.cache_signature = hashlib.sha256((STATE.cache_signature + preparation_key(props) + props.catalog_revision).encode()).hexdigest()
    if not force_refresh and STATE.delta_ids is None and props.catalog_dependencies_verified:
        manifest = lookup_export(STATE.cache_index, STATE.cache_signature)
        if manifest is not None:
            STATE.scene = scene
            STATE.file_root = manifest.parent
            _start_conversion(manifest)
            _timer_start()
            return
    if (STATE.session is None or STATE.worker is None or STATE.worker.poll() is not None
            or getattr(STATE, 'worker_scene_uid', None) != scene.session_uid or STATE.session.source_path != props.catalog_source
            or STATE.worker_exe != os.path.normcase(str(Path(bpy.path.abspath(props.revit_exe)).resolve()))
            or STATE.session.directory.parent != cache_root(props)
            or STATE.scanned_source_hash != source_hash):
        begin_scan(scene, auto_import=True)
        return
    STATE.scene = scene
    export_ids = STATE.delta_ids if STATE.delta_ids is not None else ids
    request = STATE.session.request('export', selection_ids=export_ids, options={'detail_level': props.detail_level, 'curve_detail': props.curve_detail})
    STATE.request_id = request['request_id']
    STATE.action = 'export'
    STATE.started = time.monotonic()
    _message('EXPORTING', ('Дозагрузка новых элементов: ' if STATE.delta_ids is not None else 'Выгрузка выбранных элементов: ') + str(len(export_ids)), busy=True, progress=0)
    _timer_start()


def _start_conversion(manifest):
    manifest = _within_job(manifest)
    STATE.conversion_manifest = manifest
    STATE.conversion_remote_report = None
    # A unique target belongs to this conversion only, even for a shared snapshot.
    target = manifest.with_name('r' + uuid.uuid4().hex + '.usdc')
    response = target.with_suffix('.conversion.json')
    python_exe = Path(sys.prefix) / 'bin' / ('python.exe' if os.name == 'nt' else 'python3')
    if not python_exe.is_file():
        raise FileNotFoundError('Не найден встроенный Python Blender: ' + str(python_exe))
    command = [str(python_exe), '-m', 'xivgate_revit_bridge.convert_cli', '--manifest', str(manifest),
               '--target', str(target), '--response', str(response)]
    STATE.conversion_progress=target.with_suffix('.progress.json')
    command.extend(['--progress',str(STATE.conversion_progress)])
    options = STATE.pending_options
    command.extend(['--import-mode',options.get('import_mode','INSTANCES')])
    if STATE.conversion_selection_ids is not None:
        from .core.jobs import atomic_write_json
        selection = target.with_suffix('.selection.json')
        atomic_write_json(selection, {'include_ids': sorted(STATE.conversion_selection_ids)})
        command.extend(['--selection', str(selection)])
    if not options.get('filter_remote_geometry', True):
        command.append('--keep-remote-components')
    command.extend(['--instance-tolerance-mm', str(options.get('instance_tolerance_mm', 0.1))])
    if not options['preserve_instances']:
        command.append('--no-instance-matching')
    if not options.get('use_revit_instances', True):
        command.append('--no-revit-instances')
    if not options['materials']:
        command.append('--no-materials')
    if not options['textures']:
        command.append('--no-textures')
    if not options['center_model']:
        command.append('--source-origin')
    elif STATE.props.import_id and STATE.props.origin_valid and STATE.props.origin_centered:
        command.extend(['--offset', *map(str, json.loads(STATE.props.source_offset_json))])
    elif STATE.props.preview_source == STATE.props.catalog_source and STATE.props.preview_offset_json:
        command.extend(['--offset', *map(str, json.loads(STATE.props.preview_offset_json))])
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parent.parent)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONNOUSERSITE'] = '1'
    temporary = (STATE.file_root or STATE.session.directory) / 'tmp'
    temporary.mkdir(exist_ok=True)
    env['TEMP'] = env['TMP'] = str(temporary)
    kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    with manifest.with_name('conversion.log').open('wb') as stream:
        STATE.converter = subprocess.Popen(command, cwd=str(manifest.parent), env=env,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, **kwargs)
    STATE.conversion_response = response
    STATE.converted_usd = target
    STATE.transient_usd = target
    STATE.action = 'convert'
    _message('CONVERTING', 'Подготовка геометрии и материалов для Blender…', busy=True, progress=0.5)


def _release_conversion():
    # Keep snapshots and textures. A Blender cache or library may still use the USD.
    target = getattr(STATE, 'transient_usd', None)
    if not target or target != STATE.converted_usd:
        return
    STATE.transient_usd = None
    try:
        if _within_job(target) != target or target.is_symlink():
            return
        for path in bpy.utils.blend_paths(absolute=True, packed=False, local=False):
            if Path(os.path.abspath(path)) == target:
                return
        target.unlink(missing_ok=True)
    except (OSError, ValueError, RuntimeError) as error:
        _warnings(raw_values(STATE.props.warnings) + [f'Временный USD оставлен на диске: {error}'])


def _apply_import():
    from .blender_import import import_result
    props = STATE.props
    if source_sha256(Path(props.catalog_source)) != props.catalog_source_sha256:
        raise RuntimeError('Исходный RVT изменился во время выгрузки. Повторите импорт для чтения новой версии.')
    _message('IMPORTING', 'Создание проверенного результата Blender…', busy=True, progress=0.9)
    with bpy.context.temp_override(scene=STATE.scene, view_layer=STATE.scene.view_layers[0]):
        kwargs = dict(preserve_instances=STATE.pending_options['preserve_instances'],
                      pack_images=STATE.pending_options['pack_images'], source_path=props.catalog_source)
        if STATE.delta_ids is not None:
            from .blender_import import merge_result
            result = merge_result(STATE.converted_usd, import_id=props.import_id,
                selected_element_ids=STATE.delta_ids, final_selection_ids=STATE.pending_selected_ids, **kwargs)
            if result is None:
                _fallback_full('Составные элементы требуют полной выгрузки; предыдущая модель сохранена.')
                return
        else:
            result = import_result(STATE.converted_usd, import_id=props.import_id or None,
                                  selected_element_ids=STATE.pending_selected_ids, **kwargs)
    props.import_id = result['import_id']
    props.import_source = props.catalog_source
    props.import_context_json = STATE.pending_context
    from .core.export_cache import capture_texture_state
    props.import_dependencies_json = capture_texture_state(
        STATE.conversion_manifest, props.import_dependencies_json if STATE.delta_ids is not None else None)
    if (STATE.delta_ids is None and STATE.conversion_manifest is not None
            and props.import_dependencies_json):
        props.import_manifest_path = str(STATE.conversion_manifest)
        props.import_snapshot_context_json = STATE.pending_snapshot_context
        snapshot_ids = STATE.snapshot_selection_override if STATE.snapshot_selection_override is not None else STATE.pending_selected_ids
        props.import_snapshot_selection_json = json.dumps(sorted(snapshot_ids))
    else:
        # A union of separate delta exports is not a single complete raw snapshot.
        props.import_manifest_path = ''
        props.import_snapshot_context_json = ''
        props.import_snapshot_selection_json = ''
    props.source_offset_json = json.dumps(result['source_offset'])
    props.origin_valid = True
    props.origin_centered = STATE.pending_options['center_model']
    props.result_collection = result['collection']
    from .spatial_preview import align_previews
    from .ui import imported_root
    align_previews(STATE.scene, result['source_offset'] if props.origin_centered else (0, 0, 0),
                   imported_root(STATE.scene, props))
    _warnings(_remote_component_warnings(props, STATE.conversion_remote_report,
        raw_values(props.warnings) + ['Недоступно изображение: ' + path for path in result['missing_images']]))
    props.result_placements = result['placements']
    props.result_prototypes = result['prototypes']
    props.result_source_placements = result.get('source_placements',result['placements'])
    STATE.disposable_manifest = (STATE.conversion_manifest if not props.import_dependencies_json
                                 and STATE.file_root is None else None)
    STATE.packed_export = bool(STATE.pending_options.get('pack_images') and not result['missing_images']
                               and result.get('packed_images', 0) > 0)
    _release_conversion()
    STATE.action = None
    STATE.converter = None
    STATE.force_refresh = False
    STATE.force_scan_done = False
    summary=(f"Импортировано: {props.result_source_placements} элементов → {result['placements']} объектов."
             if STATE.pending_options.get('import_mode')=='FAMILY' else
             f"Импортировано: {result['placements']} объектов, {result['prototypes']} сеток.")
    _message('DONE', summary, progress=1)
    _close_after_import(props, summary)


def _close_after_import(props, summary):
    # A fresh scan may be followed by local selection or a previous export.
    # Close only this scene's scan of the same model, even on a cache hit.
    if (STATE.session is not None and STATE.worker_scene_uid == STATE.scene.session_uid
            and STATE.session.source_path == props.catalog_source
            and STATE.scanned_source_hash == props.catalog_source_sha256):
        from .core.jobs import atomic_write_json, job_identity
        from .core.cache_management import IMPORTED_MARKER
        try:
            atomic_write_json(STATE.session.directory / IMPORTED_MARKER, job_identity(STATE.session.session_id))
            if STATE.worker is not None and STATE.worker.poll() is None:
                protected_input = []
                if getattr(STATE, 'scan_preserves_input', True):
                    # A failed publication must never discard the sole upgraded model.
                    # Protect the whole owned input tree on malformed/unavailable metadata.
                    protected_input.append(STATE.session.directory / 'input')
                    _warnings(raw_values(props.warnings) + ['Готовая рабочая копия RVT оставлена в input: публикация повторного кэша не подтверждена.'])
                request = STATE.session.request('shutdown')
                STATE.cleanup_protected_input = protected_input
                STATE.cleanup_root, STATE.cleanup_summary = STATE.session.directory.parent, summary
                STATE.cleanup_request = (STATE.session.session_id, request['request_id'])
                STATE.request_id = request['request_id']
                STATE.action, STATE.started = 'shutdown', time.monotonic()
                _message('CLOSING', 'Импорт завершён; закрытие рабочего Revit и очистка временных копий', busy=True)
            else:
                _warnings(raw_values(props.warnings) + ['Временные файлы сохранены: штатное завершение Revit не подтверждено.'])
        except (OSError, ValueError, RuntimeError) as error:
            _warnings(raw_values(props.warnings) + ['Импорт сохранён; временные файлы оставлены: ' + str(error)])


def _fallback_full(message):
    STATE.action = None
    STATE.converter = None
    STATE.delta_ids = None
    STATE.force_scan_done = False
    _message('EXPORTING', message, busy=False, progress=0)
    begin_export(STATE.scene, force_refresh=True)


def tick():
    try:
        if STATE.action is None:
            return None
        if STATE.scene is None:
            # Do not orphan a live worker after its receiving scene is removed.
            _record_stage('scene_removed', terminal=True)
            STATE.stop()
            return None
        if STATE.action == 'shutdown':
            response = STATE.session.read_response(STATE.request_id)
            if response is not None and not response['success']:
                raise RuntimeError(response.get('error', 'Revit не разрешил штатный выход; процесс оставлен открытым.'))
            if STATE.worker.poll() is not None:
                response = response or STATE.session.read_response(STATE.request_id)
                if response is None or not response.get('success') or STATE.worker.poll() != 0:
                    raise RuntimeError('Импорт сохранён. Штатное завершение Revit не подтверждено (код ' + str(STATE.worker.poll()) + '); очистка пропущена, временные данные и диагностика сохранены.')
                auto_cleanup = getattr(STATE, 'cleanup_request', None) == (STATE.session.session_id, STATE.request_id)
                cleanup_root = STATE.cleanup_root if auto_cleanup else None
                cleanup_summary = STATE.cleanup_summary
                cleanup_job = STATE.session.directory
                protected_input = getattr(STATE, 'cleanup_protected_input', [])
                discard = getattr(STATE, 'disposable_manifest', None)
                packed = getattr(STATE, 'packed_export', False)
                STATE.disposable_manifest = None
                STATE.action = None
                STATE.stop()
                if cleanup_root is not None:
                    from .core.cache_management import compact_finished_job
                    references = [Path(os.path.abspath(value)) for value in
                                  bpy.utils.blend_paths(absolute=True, packed=False, local=False)]
                    result = compact_finished_job(cleanup_job, protected_paths=protected_input + references,
                                                  disposable_manifest=discard, packed=packed)
                    if not result.get('eligible'):
                        result['errors'].append('Не подтверждены маркеры завершённого импорта; временные файлы оставлены.')
                    if result['errors']:
                        _warnings(raw_values(STATE.props.warnings) + ['Очистка: ' + error for error in result['errors']])
                    _message('DONE', cleanup_summary, progress=1)
                else:
                    _message('IDLE', 'Рабочая копия Revit закрыта. Результат импорта сохранён.')
                return None
            if time.monotonic() - STATE.started > 60:
                raise RuntimeError('Revit не завершил штатный выход за 60 секунд. Процесс оставлен открытым; используйте «Показать Revit».')
            return 0.25
        if STATE.action == 'convert':
            code = STATE.converter.poll()
            if code is None:
                status=read_json(STATE.conversion_progress) if STATE.conversion_progress else None
                if isinstance(status,dict) and isinstance(status.get('message'),str):
                    fraction=status.get('progress',0)
                    if type(fraction) in (int,float) and 0<=fraction<=1:
                        _message('CONVERTING',status['message'][:500],busy=True,progress=.45+.4*fraction)
                return 0.25
            response = read_json(STATE.conversion_response)
            if code != 0 or not response or not response.get('success'):
                raise RuntimeError((response or {}).get('error', 'Не удалось подготовить геометрию; см. conversion.log'))
            _warnings(raw_values(STATE.props.warnings) + ['Не найдена текстура: ' + path for path in response.get('missing_textures', [])])
            STATE.conversion_remote_report = response.get('remote_components')
            _apply_import()
            return .25 if STATE.action else None
        response = STATE.session.read_response(STATE.request_id)
        if response is not None:
            _warnings(response.get('warnings', []))
            if not response['success']:
                error = str(response.get('error', 'Revit не завершил задание'))
                if STATE.action == 'export' and STATE.delta_ids is not None and error.startswith('Выбранные элементы не дали геометрии'):
                    _fallback_full('Новые элементы не дали сетки; проверка полного набора с сохранением текущей модели.')
                    return .25
                raise RuntimeError(error)
            if STATE.action == 'scan':
                STATE.action = None
                _load_catalog(response['catalog_path'])
                return 0.25 if STATE.action else None
            if STATE.action == 'export':
                if STATE.delta_ids is None:
                    from .core.export_cache import record_export, CacheError
                    try:
                        record_export(STATE.cache_index, STATE.cache_signature, _within_job(response['manifest_path']))
                    except (CacheError, OSError) as error:
                        _warnings(raw_values(STATE.props.warnings) + ['Для следующей выгрузки потребуется Revit. ' + str(error)])
                _start_conversion(response['manifest_path'])
                return 0.25
        loader_error = _within_job(STATE.session.directory / 'loader_error.txt')
        if loader_error.is_file():
            with loader_error.open(encoding='utf-8-sig', errors='replace') as stream:
                reason = stream.read(4096).splitlines()
            STATE.worker.terminate()
            raise RuntimeError('Ошибка загрузчика Revit: ' + (reason[0] if reason else 'см. loader_error.txt'))
        from .core.launcher import pending_trust_dialog
        now = time.monotonic()
        if now - getattr(STATE, 'last_trust_check', 0) >= 2:
            STATE.last_trust_check = now
            STATE.trust_pending = pending_trust_dialog(STATE.worker.pid)
        if getattr(STATE, 'trust_pending', False):
            _message('REQUIRES_ACTION', 'Revit ждёт подтверждения загрузки надстройки. Нажмите «Показать Revit». Для загрузчика AGR Revit Bridge выберите «Всегда загружать». До ответа импорт не начнётся.', busy=True, timing_stage='trust_confirmation')
            if not getattr(STATE, 'trust_notified', False):
                STATE.trust_notified = True
                if not bpy.app.background:
                    def draw_notice(menu, context):
                        menu.layout.label(text='Revit ждёт подтверждения загрузки надстройки.', icon='ERROR')
                        menu.layout.label(text='Для загрузчика AGR выберите «Всегда загружать».')
                        menu.layout.operator('xivgate_rbb.show_worker', text='Показать Revit', icon='WINDOW')
                    try:
                        bpy.context.window_manager.popup_menu(draw_notice, title='Импорт ожидает ответа в Revit', icon='ERROR')
                    except RuntimeError:
                        pass  # Persistent panel warning remains if a popup context is unavailable.
            return .25
        status = STATE.session.read_status()
        if status:
            name = str(status.get('state', '')).upper()
            allowed = {'OPENING': 'SCANNING', 'SCANNING': 'SCANNING', 'EXPORTING': 'EXPORTING',
                       'DETACHING': 'SCANNING', 'NORMALIZING': 'SCANNING', 'REFERENCES': 'SCANNING',
                       'REQUIRES_ACTION': 'REQUIRES_ACTION', 'STARTING': 'STARTING'}
            if name == 'STARTING' and time.monotonic() - STATE.started > 15:
                _message('STARTUP_CHECK', 'Проверьте окно Revit: запуск может ожидать подтверждения загрузки надстройки. Для загрузчика AGR выберите «Всегда загружать», если появился запрос.', busy=True)
            else:
                _message(allowed.get(name, STATE.props.status), str(status.get('message', 'Обработка модели…')),
                         busy=True, progress=status.get('progress', STATE.props.progress), timing_stage=name.lower() or 'worker')
        elif time.monotonic() - STATE.started > 15:
            _message('STARTUP_CHECK', 'Проверьте окно Revit: запуск может ожидать разрешения загрузки надстройки. Нажмите «Показать Revit»; для загрузчика AGR выберите «Всегда загружать», если появился запрос.', busy=True)
        if STATE.worker.poll() is not None:
            raise RuntimeError('Процесс Revit завершился до получения ответа. Журнал: ' + str(STATE.session.directory))
        return 0.25
    except Exception as error:
        if STATE.scene is not None:
            try:
                record_failure(STATE.scene, error)
            except ReferenceError:
                pass
        STATE.action = None
        STATE.cleanup_root = None
        STATE.cleanup_request = None
        STATE.force_refresh = False
        STATE.force_scan_done = False
        return None


def cancel(scene=None):
    owner = STATE.scene
    if (STATE.action is None and owner is not None and STATE.session is not None
            and STATE.worker is not None and STATE.worker.poll() is None):
        # An idle worker can exit through Revit's normal API path. In particular,
        # do not interrupt persistence of the user's first Always Load decision.
        STATE.cleanup_root = None
        STATE.cleanup_request = None
        request = STATE.session.request('shutdown')
        STATE.request_id = request['request_id']
        STATE.action = 'shutdown'
        STATE.started = time.monotonic()
        _message('CLOSING', 'Штатное закрытие рабочей копии Revit…', busy=True)
        _timer_start()
        return
    signal_error = None
    try:
        if STATE.session and STATE.request_id:
            STATE.session.cancel(STATE.request_id)
    except (OSError, ValueError) as error:
        signal_error = str(error)
    finally:
        # A missing scene or an unwritable cancel file must not block stopping.
        STATE.stop()
    STATE.force_refresh = False
    STATE.force_scan_done = False
    if owner is not None:
        _message('IDLE', 'Задание отменено. Предыдущий результат сохранён.')
        if signal_error:
            set_warnings(STATE.props, raw_values(STATE.props.warnings) +
                         ['Файл отмены недоступен; процесс остановлен напрямую: ' + signal_error])
    elif scene is not None and scene.library is None:
        props = scene.xivgate_revit_bridge
        props.busy = False
        props.status = 'IDLE'
        props.message = 'Задание остановлено. Исходная сцена задания больше не существует.'


def show_worker():
    """Only called by an explicit user button; never by the development agent."""
    if os.name != 'nt' or not STATE.worker or not STATE.worker.pid or STATE.worker.poll() is not None:
        raise RuntimeError('Обработчик Revit не запущен')
    from .core.launcher import show_main_window
    show_main_window(STATE.worker.pid)


def cleanup(*_):
    STATE.stop()
    STATE.scene = None
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
