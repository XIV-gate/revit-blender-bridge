"""User-facing Blender panel. All Blender calls happen on its main thread."""
import os
import json
from pathlib import Path
import blf

import bpy
from bpy_extras.io_utils import ExportHelper
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       IntProperty, PointerProperty, StringProperty)

from . import runtime, updater, workflow
from .core.catalog import initial_selection
from .core.selection_view import group_state, matches, exclusion_summary
from .core.reporting import raw_values
from .core.text_layout import pixel_wrap
from .core.import_modes import settings_mode


_SYNCING = False
_RELEASE_ITEMS = []
_REVIT_ITEMS = []
_MODE_SYNC = set()


def import_mode_changed(props, context):
    key=props.as_pointer()
    if key in _MODE_SYNC: return
    _MODE_SYNC.add(key)
    try: props.preserve_instances=settings_mode(props)!='OBJECTS'
    finally: _MODE_SYNC.discard(key)


def legacy_instances_changed(props, context):
    key=props.as_pointer()
    if key in _MODE_SYNC: return
    _MODE_SYNC.add(key)
    try: props.import_mode='INSTANCES' if props.preserve_instances else 'OBJECTS'
    finally: _MODE_SYNC.discard(key)


def _text_metrics(context, width=None, inset=0):
    """Return physical-pixel width and the current UI-font measurement.

    Dialogs supply their declared width in UI pixels. Sidebar regions also
    account for the user's View2D zoom, independently of the system UI scale.
    """
    # Background hosts have no window DPI yet and report ui_scale == 0.
    scale = context.preferences.system.ui_scale or 1.0
    zoom = 1.0
    region = context.region
    if width is None and region is not None:
        width = region.width / scale
        if region.type == 'UI':
            left = region.view2d.region_to_view(0, 0)[0]
            right = region.view2d.region_to_view(region.width, 0)[0]
            if right > left:
                zoom = region.width / (right - left) / scale
    width = 300 if width is None else width
    style = context.preferences.ui_styles[0]
    # Blender 5.x merged widget_label into widget; 4.2 has a separate style.
    points = getattr(style, 'widget_label', style.widget).points
    blf.size(0, points * scale * zoom)
    # Panel margins, box borders, scrollbar and optional icon gutter.
    available = max(1, width * scale - (40 + inset) * scale * zoom)
    return available, lambda value: blf.dimensions(0, value)[0]


def _wrapped(layout, text, context, icon='NONE', width=None):
    available, measure = _text_metrics(context, width, inset=20 if icon != 'NONE' else 0)
    column = layout.column(align=True)
    for index, line in enumerate(pixel_wrap(text, available, measure)):
        # Reserve the same icon gutter on all rows for a clean left edge.
        column.label(text=line, icon=icon if index == 0 else 'BLANK1' if icon != 'NONE' else 'NONE')


def revit_installations(self, context):
    return _REVIT_ITEMS or [('NONE', 'Установки не найдены', 'Укажите Revit.exe вручную')]


class RBB_OT_auto_revit(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.auto_revit'
    bl_label = 'Автовыбор Revit'
    bl_description = 'Прочитать версию RVT без запуска Revit и выбрать ту же установленную версию; если её нет — ближайшую более новую. Выбор не открывает модель и не подключает надстройку'
    def execute(self, context):
        from .core.rvt_metadata import file_info, choose_revit
        from .core.revit_versions import discover
        props=context.scene.xivgate_revit_bridge
        if props.busy or runtime.MAINTENANCE:return {'CANCELLED'}
        info=file_info(bpy.path.abspath(props.source_rvt),refresh=True)
        if not info['year']:
            self.report({'WARNING'},'Не удалось определить версию RVT. Выберите Revit вручную.')
            return {'CANCELLED'}
        choice=choose_revit(info['year'],discover())
        if not choice:
            self.report({'ERROR'},f"Не найден установленный Revit {info['year']} или новее.")
            return {'CANCELLED'}
        props.revit_exe=choice['path']
        self.report({'INFO'},f"Для файла Revit {info['year']} выбран Revit {choice['year']}.")
        return {'FINISHED'}


class RBB_OT_choose_revit(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.choose_revit'
    bl_label = 'Выбрать установленный Revit'
    bl_property = 'installation'
    bl_description = 'Найти версии 2024–2027 в стандартных папках и зарегистрированных установках Windows; выбрать одну для запуска'
    installation: EnumProperty(name='Версия Revit', items=revit_installations)

    def invoke(self, context, event):
        global _REVIT_ITEMS
        from .core.revit_versions import discover
        found = discover()
        from types import SimpleNamespace
        items = []
        for row in found:
            state = runtime.connection_info(SimpleNamespace(revit_exe=row['path'], addin_folder=context.scene.xivgate_revit_bridge.addin_folder))
            status = 'подключён' if state['connected'] else 'не подключён' if state['available'] else 'недоступен'
            items.append((row['path'], f"Revit {row['year']} · {row['version']} · {status}", row['path'] + '\n' + state['message']))
        _REVIT_ITEMS = items
        if not found:
            self.report({'INFO'}, 'Установки не найдены. Укажите путь Revit.exe вручную в настройках подключения.')
            return {'CANCELLED'}
        current = bpy.path.abspath(context.scene.xivgate_revit_bridge.revit_exe)
        self.installation = next((row['path'] for row in found if row['path'] == current), found[0]['path'])
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        if props.busy or runtime.MAINTENANCE:
            return {'CANCELLED'}
        from .core.revit_versions import inspect_revit
        try:
            props.revit_exe = inspect_revit(self.installation)['path']
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def release_items(self, context):
    global _RELEASE_ITEMS
    values = [(info['version'], info['version'] + (' · установлена' if info['version'] == updater.current_version() else ''),
               info['release_url']) for info in updater.visible_releases(self.release_channel)]
    # Blender retains references to callback strings; keep them alive between draws.
    if values != _RELEASE_ITEMS:
        _RELEASE_ITEMS = values
    return _RELEASE_ITEMS or [('NONE', 'Нет версий — получите список', '')]


def release_changed(self, context):
    if not updater.STATE.busy:
        updater.select_channel(self.release_channel)
        updater.select_release(self.release_version)


def channel_changed(self, context):
    if not updater.STATE.busy:
        updater.select_channel(self.release_channel)
        choices = updater.visible_releases()
        if choices:
            self.release_version = choices[0]['version']


def _props(item):
    return item.id_data.xivgate_revit_bridge


def rebuild_tree(props):
    from .core.catalog_tree import build_tree
    identity = None
    if 0 <= props.tree_index < len(props.tree_rows):
        old = props.tree_rows[props.tree_index]
        identity = (old.kind, old.item_index)
    rows = build_tree(props.categories, props.elements, props.search)
    if [(row.kind, row.item_index) for row in props.tree_rows] == rows:
        return
    props.tree_rows.clear()
    for kind, index in rows:
        row = props.tree_rows.add()
        row.kind, row.item_index = kind, index
    props.tree_index = rows.index(identity) if identity in rows else 0


def expansion_changed(item, context):
    if not _SYNCING:
        rebuild_tree(_props(item))


def tree_search_changed(props, context):
    global _SYNCING
    if _SYNCING:
        return
    if props.search.strip():
        from .core.catalog_tree import build_tree
        visible = build_tree(props.categories, props.elements, props.search)
        _SYNCING = True
        try:
            for kind, index in visible:
                if kind == 'category':
                    props.categories[index].expanded = True
        finally:
            _SYNCING = False
    rebuild_tree(props)


def centering_changed(props, context):
    if _SYNCING or props.busy or runtime.MAINTENANCE:
        return
    align_scene_previews(props)
    from .spatial_preview import PREVIEW_TAG, SCENE_TAG
    frame_previews(context, [obj for obj in props.id_data.objects
                            if obj.get(PREVIEW_TAG) is True and obj.get(SCENE_TAG) == props.id_data])


def align_scene_previews(props):
    from .spatial_preview import PREVIEW_TAG, SCENE_TAG, align_previews
    scene = props.id_data
    if scene.library is not None:
        return
    if any(obj.get(PREVIEW_TAG) is True and obj.get(SCENE_TAG) == scene for obj in scene.objects):
        align_previews(scene, catalog_preview_offset(props), preview_parent(scene, props))


def sync_groups(props):
    global _SYNCING
    previous = _SYNCING
    _SYNCING = True
    try:
        counts = {'category': {}, 'workset': {}, 'type': {}}
        for item in props.elements:
            for kind in counts:
                key = getattr(item, kind + '_id')
                total, selected = counts[kind].get(key, (0, 0))
                counts[kind][key] = (total + 1, selected + int(item.selected))
        for kind, rows in (('category', props.categories), ('workset', props.worksets), ('type', props.types)):
            for item in rows:
                item.count, item.selected_count = counts[kind].get(item.group_id, (0, 0))
                item.selected = item.count > 0 and item.count == item.selected_count
        props.selected_count = sum(item.selected for item in props.elements)
    finally:
        _SYNCING = previous
    rebuild_tree(props)


def element_changed(item, context):
    if not _SYNCING and not _props(item).busy:
        sync_groups(_props(item))


def group_changed(item, context):
    global _SYNCING
    props = _props(item)
    if _SYNCING or props.busy:
        return
    _SYNCING = True
    try:
        for element in props.elements:
            if getattr(element, item.group_kind + '_id') == item.group_id:
                element.selected = item.selected
    finally:
        _SYNCING = False
    sync_groups(props)


class RBB_Element(bpy.types.PropertyGroup):
    element_id: StringProperty()
    unique_id: StringProperty()
    name: StringProperty()
    category_id: StringProperty()
    category_name: StringProperty()
    workset_id: StringProperty()
    workset_name: StringProperty()
    type_id: StringProperty()
    type_name: StringProperty()
    family_name: StringProperty()
    bbox_json: StringProperty()
    recommendation: StringProperty(default='review')
    reason: StringProperty()
    selected: BoolProperty(default=True, update=element_changed)


class RBB_Group(bpy.types.PropertyGroup):
    group_id: StringProperty()
    group_kind: StringProperty()
    name: StringProperty()
    count: IntProperty()
    selected_count: IntProperty()
    selected: BoolProperty(update=group_changed)
    expanded: BoolProperty(name='Раскрыть категорию', description='Показать или скрыть элементы этой категории', update=expansion_changed)


class RBB_TreeRow(bpy.types.PropertyGroup):
    kind: StringProperty()
    item_index: IntProperty()


class RBB_Warning(bpy.types.PropertyGroup):
    message: StringProperty()
    severity: StringProperty(default='WARNING')
    count: IntProperty(default=1)
    raw_json: StringProperty()


def _default_revit():
    from .core.revit_versions import discover
    found = discover()
    return found[0]['path'] if found else ''


class RBB_Settings(bpy.types.PropertyGroup):
    release_channel: EnumProperty(name='Канал', items=[('stable', 'Стабильные', 'Обычные опубликованные релизы'),
        ('early', 'Ранний доступ', 'Тестовые сборки, возможны ошибки')], default='stable', update=channel_changed)
    release_version: EnumProperty(name='Версия', items=release_items, update=release_changed, options={'SKIP_SAVE'})
    source_rvt: StringProperty(name='Файл RVT', subtype='FILE_PATH')
    revit_exe: StringProperty(name='Revit.exe', subtype='FILE_PATH', default=_default_revit())
    cache_directory: StringProperty(name='Рабочая папка', subtype='DIR_PATH', description='Базовая папка для отдельных каталогов <имя RVT>.Data. Если пусто, дата создаётся рядом с выбранным RVT; сохранённый .blend не требуется')
    reuse_export_cache: BoolProperty(name='Использовать проверенный кэш выгрузки', default=True, description='Повторно использовать геометрию. Подготовленные RVT сохраняются автоматически: проверяются хеши исходника и копии, совместимость через Revit SDK. Новая выгрузка геометрии не требует повторного обновления версии RVT')
    catalog_worker_key: StringProperty()
    addin_folder: StringProperty(name='Каталог подключения Revit', subtype='DIR_PATH', description='Обычно определяется автоматически; нужен только при нестандартной установке')
    overwrite_source: BoolProperty(name='Перезаписывать оригинал RVT', default=False,
        description='Заменить выбранный оригинал подготовленной копией в версии выбранного Revit. При поиске даты может быть использована старая копия. Общая модель становится самостоятельным локальным снимком. Старые версии Revit не откроют обновлённый файл')
    reuse_prepared_model: BoolProperty(name='Использовать подготовленную копию', default=True,
        description='Искать подготовленный RVT в дате рядом с моделью и использовать его без открытия оригинала в Revit, даже если оригинал изменился. Если подходящей копии нет, подготовить оригинал заново')
    keep_temporary_data: BoolProperty(name='Сохранять временные данные', default=True,
        description='Сохранять подготовленный RVT, готовую геометрию и отчёты для повторного использования. Временные копии и tmp Revit удаляются после успешного импорта и штатного закрытия. Если выключено, сохраняются только необходимые неупакованные текстуры')
    catalog_preparation_options: StringProperty()
    catalog_dependencies_json: StringProperty()
    catalog_dependencies_verified: BoolProperty(default=True)
    catalog_revision: StringProperty()
    prepared_copy_date: StringProperty()
    prepared_copy_stale: BoolProperty(default=False)
    source_was_replaced: BoolProperty(default=False)
    preserve_instances: BoolProperty(default=True, update=legacy_instances_changed)
    import_mode: EnumProperty(name='Объекты', description='Структура результата: независимые объекты, редактируемые инстансы или семейства, объединённые до импорта в Blender', items=[
        ('OBJECTS','Отдельные объекты','Каждый элемент — отдельный объект с независимой сеткой'),
        ('INSTANCES','Отдельные объекты-инстансы','Каждый элемент — отдельный редактируемый объект; одинаковая геометрия использует общую сетку'),
        ('FAMILY','Объединить по семействам','Конвертер объединяет геометрию семейства до Blender. Меньше объектов; вершины не сшиваются, материалы и UV сохраняются')],
        default='INSTANCES', update=import_mode_changed)
    filter_remote_geometry: BoolProperty(name='Убирать дальние части', default=True,
        description='Убирать отдельные несвязанные части перекрытий далеко от здания. Основная часть сохраняется. Выключите для восстановления из кэша')
    use_revit_instances: BoolProperty(name='Учитывать данные Revit', default=True, description='Учитывать нативные варианты Revit, разные локальные начала и неиспользуемые UV нетекстурных материалов. Размеры, нормали и текстурные UV проверяются; мировое размещение сохраняется')
    instance_tolerance_mm: FloatProperty(name='Допуск, мм', default=0.1, min=0, max=1000, soft_max=10, precision=4,
        description='Допустимое расхождение геометрии при поиске инстансов. 0 — точное сравнение. Больший допуск объединяет больше близких вариантов; изменение применяется при обновлении импорта из сохранённой выгрузки')
    import_materials: BoolProperty(name='Переносить материалы', default=True, description='Создать материалы Blender из доступных данных Revit')
    import_textures: BoolProperty(name='Переносить доступные текстуры', default=True, description='Перенести найденные локальные изображения; отсутствующие файлы перечисляются в отчёте')
    pack_images: BoolProperty(name='Упаковать текстуры в .blend', default=True, description='Встроить найденные изображения в сохранённый .blend для передачи модели')
    center_model: BoolProperty(name='Разместить около начала координат', default=True, description='Общее смещение XY для превью и модели; высоты сохраняются', update=centering_changed)
    load_links: BoolProperty(default=False)
    detail_level: EnumProperty(name='Детализация семейств Revit', description='Выбрать представление семейства, заданное автором RVT: низкое, среднее или высокое. Это не упрощение произвольной сетки', items=[('coarse', 'Низкая', ''), ('medium', 'Средняя', ''), ('fine', 'Высокая', '')], default='medium')
    curve_detail: IntProperty(name='Детализация кривых', default=5, min=1, max=15,
        description='Разбиение криволинейных поверхностей на треугольники: 1 — грубее, 15 — плавнее и тяжелее. 5 сохраняет прежнее качество; 8 — обычный уровень Revit. Плоские грани не должны усложняться')
    show_import_settings: BoolProperty(name='Настройки импорта', default=True, description='Геометрия, инстансы, материалы, текстуры и координаты импортируемой модели')
    show_program_settings: BoolProperty(name='Настройки программы', default=False, description='Выбор и подключение версии Revit, расположение и хранение рабочих данных')
    show_advanced: BoolProperty(name='Настройки', default=False, description='Подключение Revit, параметры импорта и рабочие данные — каждый в своём разделе')
    list_mode: EnumProperty(name='Показать', items=[('categories', 'Категории', 'Группировать элементы по категориям Revit'),
        ('worksets', 'Рабочие наборы', 'Группировать элементы по рабочим наборам Revit'),
        ('types', 'Типы', 'Группировать по семейству и типу; один тип можно включить целиком'),
        ('elements', 'Объекты', 'Выбирать отдельные элементы и видеть причину рекомендации')])
    search: StringProperty(name='Поиск', options={'TEXTEDIT_UPDATE'}, update=tree_search_changed)
    tree_rows: CollectionProperty(type=RBB_TreeRow)
    tree_index: IntProperty()
    selection_filter: EnumProperty(name='Состав списка', items=[('all', 'Все', ''),
        ('selected', 'Выбранные', 'Фактически отмеченные для импорта'),
        ('excluded', 'Исключённые', 'Не отмеченные для импорта; можно включить вручную')])
    scope_kind: StringProperty()
    scope_id: StringProperty()
    scope_label: StringProperty()
    elements: CollectionProperty(type=RBB_Element)
    categories: CollectionProperty(type=RBB_Group)
    worksets: CollectionProperty(type=RBB_Group)
    types: CollectionProperty(type=RBB_Group)
    element_index: IntProperty()
    category_index: IntProperty()
    workset_index: IntProperty()
    type_index: IntProperty()
    selected_count: IntProperty()
    busy: BoolProperty(default=False, options={'SKIP_SAVE'})
    status: StringProperty(default='IDLE', options={'SKIP_SAVE'})
    message: StringProperty(default='Выберите RVT и получите список элементов.')
    progress: FloatProperty(min=0, max=1, default=0)
    import_id: StringProperty()
    import_source: StringProperty()
    import_context_json: StringProperty()
    import_manifest_path: StringProperty(subtype='FILE_PATH')
    import_snapshot_context_json: StringProperty()
    import_snapshot_selection_json: StringProperty()
    source_offset_json: StringProperty(default='[0,0,0]')
    preview_offset_json: StringProperty()
    preview_source: StringProperty()
    origin_valid: BoolProperty(default=False)
    origin_centered: BoolProperty(default=True)
    catalog_source: StringProperty()
    job_directory: StringProperty(subtype='DIR_PATH')
    result_collection: StringProperty()
    result_placements: IntProperty()
    result_prototypes: IntProperty()
    result_source_placements: IntProperty()
    warning_count: IntProperty()
    warnings: CollectionProperty(type=RBB_Warning)
    warning_index: IntProperty()


class RBB_UL_warnings(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=item.message.replace('\n', ' '), icon='INFO' if item.severity == 'INFO' else 'ERROR')


class RBB_OT_warnings(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.warnings'
    bl_label = 'Отчёт Revit'
    bl_description = 'Открыть ошибки, предупреждения и сводную информацию; записи без отдельной геометрии объединены'

    def invoke(self, context, event):
        props = context.scene.xivgate_revit_bridge
        runtime.set_warnings(props, raw_values(props.warnings))
        return context.window_manager.invoke_props_dialog(self, width=800)

    def draw(self, context):
        props = context.scene.xivgate_revit_bridge
        self.layout.template_list('RBB_UL_warnings', '', props, 'warnings', props, 'warning_index', rows=10)
        if 0 <= props.warning_index < len(props.warnings):
            _wrapped(self.layout, props.warnings[props.warning_index].message, context, width=800)
            self.layout.operator('xivgate_rbb.copy_report_details', text='Копировать подробности выбранной записи', icon='COPYDOWN')

    def execute(self, context):
        return {'FINISHED'}


class RBB_UL_catalog_tree(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        if item.kind == 'category' and 0 <= item.item_index < len(data.categories):
            group = data.categories[item.item_index]
            row.prop(group, 'expanded', text='', emboss=False,
                     icon='TRIA_DOWN' if group.expanded else 'TRIA_RIGHT')
            state = group_state(group.selected_count, group.count)
            toggle = row.operator('xivgate_rbb.toggle_group', text='', emboss=False,
                                  icon={'all': 'CHECKBOX_HLT', 'partial': 'REMOVE', 'none': 'CHECKBOX_DEHLT'}[state])
            toggle.kind, toggle.group_id = 'category', group.group_id
            row.label(text=group.name)
            row.label(text=f'{group.selected_count}/{group.count}')
            preview_button(row, data, 'category', group.group_id, group.name)
        elif item.kind == 'element' and 0 <= item.item_index < len(data.elements):
            element = data.elements[item.item_index]
            row.label(text='', icon='BLANK1')
            row.prop(element, 'selected', text='')
            info = row.operator('xivgate_rbb.element_info', text=element.name or element.type_name or element.element_id,
                                emboss=False)
            info.element_index = item.item_index
            preview_button(row, data, 'element', element.element_id, element.name or element.element_id)


class RBB_OT_element_info(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.element_info'
    bl_label = 'Элемент Revit'
    bl_description = 'Показать тип, рабочий набор и причину рекомендации для этого элемента'
    element_index: IntProperty()

    @classmethod
    def description(cls, context, properties):
        props = context.scene.xivgate_revit_bridge if context and context.scene else None
        if props is not None and 0 <= properties.element_index < len(props.elements):
            item = props.elements[properties.element_index]
            return f'{item.type_name or item.name} · ID {item.element_id} · {item.reason}'
        return cls.bl_description

    def invoke(self, context, event):
        if not 0 <= self.element_index < len(context.scene.xivgate_revit_bridge.elements):
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=700)

    def draw(self, context):
        props = context.scene.xivgate_revit_bridge
        if not 0 <= self.element_index < len(props.elements):
            return
        item = props.elements[self.element_index]
        values = (item.name, 'ID: ' + item.element_id, item.type_name,
                  'Рабочий набор: ' + item.workset_name,
                  'Выбран для импорта: ' + ('да' if item.selected else 'нет'),
                  'Рекомендация: ' + {'include': 'включить', 'exclude': 'исключить', 'review': 'проверить'}.get(item.recommendation, 'проверить'),
                  item.reason)
        for value in values:
            _wrapped(self.layout, value, context, width=700)

    def execute(self, context):
        return {'FINISHED'}


class RBB_UL_groups(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        state = group_state(item.selected_count, item.count)
        toggle = row.operator('xivgate_rbb.toggle_group', text='', emboss=False,
                              icon={'all': 'CHECKBOX_HLT', 'partial': 'REMOVE', 'none': 'CHECKBOX_DEHLT'}[state])
        toggle.kind, toggle.group_id = item.group_kind, item.group_id
        row.label(text=item.name)
        row.label(text=f'{item.selected_count}/{item.count}' + (' · частично' if state == 'partial' else ''))
        preview_button(row, data, item.group_kind, item.group_id, item.name)

    def filter_items(self, context, data, propname):
        props = context.scene.xivgate_revit_bridge
        query = props.search.casefold().strip()
        flags = [self.bitflag_filter_item if not query or query in item.name.casefold() else 0 for item in getattr(data, propname)]
        return flags, []


class RBB_UL_elements(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, 'selected', text='')
        symbol = 'CHECKMARK' if item.recommendation == 'include' else 'QUESTION' if item.recommendation == 'review' else 'REMOVE'
        row.label(text=item.name or item.element_id, icon=symbol)
        row.label(text=item.category_name)
        preview_button(row, data, 'element', item.element_id, item.name or item.element_id)

    def filter_items(self, context, data, propname):
        props = context.scene.xivgate_revit_bridge
        flags = []
        for item in getattr(data, propname):
            visible = matches(item, query=props.search, scope_kind=props.scope_kind,
                              scope_id=props.scope_id, status=props.selection_filter)
            flags.append(self.bitflag_filter_item if visible else 0)
        return flags, []


def active_group(props):
    fields = {'categories': ('categories', 'category_index'), 'worksets': ('worksets', 'workset_index'),
              'types': ('types', 'type_index')}
    if props.list_mode not in fields:
        return None
    field, index_field = fields[props.list_mode]
    rows, index = getattr(props, field), getattr(props, index_field)
    if not 0 <= index < len(rows):
        return None
    group = rows[index]
    query = props.search.casefold().strip()
    return group if not query or query in group.name.casefold() else None


class RBB_OT_toggle_group(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.toggle_group'
    bl_label = 'Изменить выбор группы'
    bl_description = 'Частично или не выбрано: выбрать всю группу. Выбрано всё: снять выбор'
    kind: StringProperty()
    group_id: StringProperty()

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        if props.busy or runtime.MAINTENANCE:
            return {'CANCELLED'}
        rows = {'category': props.categories, 'workset': props.worksets, 'type': props.types}.get(self.kind, [])
        item = next((row for row in rows if row.group_id == self.group_id), None)
        if item is None:
            return {'CANCELLED'}
        item.selected = group_state(item.selected_count, item.count) != 'all'
        return {'FINISHED'}


class RBB_OT_inspect_group(bpy.types.Operator):
    # Retained for saved 0.4.x operator references; the panel uses only the tree.
    bl_options = {'INTERNAL'}
    bl_idname = 'xivgate_rbb.inspect_group'
    bl_label = 'Показать исключённые'
    bl_description = 'Открыть элементы этой группы с объяснением рекомендации; галочки задаёт пользователь'
    excluded_only: BoolProperty(default=True)

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        group = active_group(props)
        if group is None:
            return {'CANCELLED'}
        props.scope_kind, props.scope_id, props.scope_label = group.group_kind, group.group_id, group.name
        props.selection_filter = 'excluded' if self.excluded_only else 'all'
        props.search = ''
        props.list_mode = 'elements'
        props.element_index = next((index for index, row in enumerate(props.elements)
            if matches(row, scope_kind=props.scope_kind, scope_id=props.scope_id, status=props.selection_filter)), 0)
        return {'FINISHED'}


class RBB_OT_clear_scope(bpy.types.Operator):
    bl_options = {'INTERNAL'}
    bl_idname = 'xivgate_rbb.clear_scope'
    bl_label = 'Показать все группы'
    bl_description = 'Сбросить ограничение текущей группой, поиск и фильтр списка; выбранные галочки сохраняются'

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        props.scope_kind = props.scope_id = props.scope_label = ''
        props.search = ''
        props.selection_filter = 'all'
        return {'FINISHED'}


class RBB_OT_copy_report_details(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.copy_report_details'
    bl_label = 'Копировать подробности'
    bl_description = 'Скопировать исходные сообщения и ID из выбранной сводной записи в буфер обмена'

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        if not 0 <= props.warning_index < len(props.warnings):
            return {'CANCELLED'}
        context.window_manager.clipboard = '\n'.join(raw_values([props.warnings[props.warning_index]]))
        self.report({'INFO'}, 'Исходные сообщения и ID скопированы')
        return {'FINISHED'}


class RBB_OT_export_logs(bpy.types.Operator, ExportHelper):
    bl_idname = 'xivgate_rbb.export_logs'
    bl_label = 'Экспорт логов'
    bl_description = 'Сохранить ZIP с журналами, временем этапов, версиями, RAM и VRAM; модели и текстуры не включаются. Доступно во время обработки'
    filename_ext = '.zip'
    filter_glob: StringProperty(default='*.zip', options={'HIDDEN'})

    def invoke(self, context, event):
        from datetime import datetime
        name = 'AGR_RevitBridge_Logs_' + datetime.now().strftime('%Y-%m-%d_%H-%M-%S') + '.zip'
        self.filepath = str(Path(bpy.data.filepath).parent / name) if bpy.data.filepath else name
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        try:
            result = runtime.export_logs(context.scene, bpy.path.abspath(self.filepath))
        except (OSError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, 'Не удалось экспортировать логи: ' + str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Логи сохранены: {result['path']} (файлов: {result['files']})")
        return {'FINISHED'}


class RBB_OT_readable_names(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.readable_names'
    bl_label = 'Обновить имена объектов и мешей'
    bl_description = 'Исправить служебные имена текущего импорта по данным Revit; пользовательские имена сохраняются'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        props = context.scene.xivgate_revit_bridge
        if not props.import_id or props.busy or runtime.MAINTENANCE:
            return {'CANCELLED'}
        from .blender_import import rename_owned_import
        try:
            result = rename_owned_import(props.import_id)
        except (ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Обновлено объектов: {result['objects']}; мешей: {result['meshes']}. Пользовательские имена сохранены.")
        return {'FINISHED'}


class RBB_OT_setup(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.setup_revit'
    bl_label = 'Подключить Revit'
    bl_description = 'Один раз зарегистрировать локальный обработчик в выбранной версии Revit'

    def invoke(self, context, event):
        try:
            self.plan = runtime.setup_plan(context.scene.xivgate_revit_bridge)
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=620)

    def draw(self, context):
        layout = self.layout
        _wrapped(layout, 'Будет подключён обработчик Revit через файл:', context, width=620)
        _wrapped(layout, self.plan['path'], context, width=620)
        _wrapped(layout, 'Текущий открытый Revit не изменяется. DLL работает только в процессе плагина.', context, width=620)
        if 'xivgate.revitbridge.loader.dll' in self.plan.get('content', '').lower():
            _wrapped(layout, 'При первом запросе Revit выберите «Всегда загружать» для загрузчика XIVgate.', context, width=620)

    def execute(self, context):
        try:
            plan = runtime.setup_plan(context.scene.xivgate_revit_bridge)
            path = updater.connect_revit(plan)
            self.report({'INFO'}, 'Обработчик подключён: ' + str(path))
            return {'FINISHED'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


class RBB_OT_scan(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.scan'
    bl_label = 'Получить список элементов'
    bl_description = 'Прочитать рабочую копию RVT в локальном Revit и показать каталог до импорта; предыдущий выбор сохраняется по ID'
    def invoke(self, context, event):
        idle = not context.scene.xivgate_revit_bridge.busy and runtime.STATE.action is None
        try:
            self.cache = str(workflow.prepare_settings(context.scene))
            self.plan = runtime.setup_plan(context.scene.xivgate_revit_bridge)
            from .core.updates import can_migrate_blender_registration
            needs_setup = (not runtime.manifest_matches(self.plan)
                           and not can_migrate_blender_registration(self.plan, Path(__file__).resolve().parent))
            if needs_setup or not Path(self.cache).is_dir():
                return context.window_manager.invoke_props_dialog(self, width=680)
            return self.execute(context)
        except Exception as error:
            if idle:
                runtime.record_failure(context.scene, error, 'scan')
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

    def draw(self, context):
        _wrapped(self.layout, 'Подключение локального обработчика Revit:', context, width=680)
        _wrapped(self.layout, self.plan['path'], context, width=680)
        _wrapped(self.layout, 'Копия RVT и промежуточные данные:', context, width=680)
        _wrapped(self.layout, self.cache, context, width=680)
        _wrapped(self.layout, 'Revit может один раз запросить доверие к надстройке.', context, icon='INFO', width=680)

    def execute(self, context):
        idle = not context.scene.xivgate_revit_bridge.busy and runtime.STATE.action is None
        try:
            workflow.prepare_settings(context.scene)
            plan = runtime.setup_plan(context.scene.xivgate_revit_bridge)
            if not runtime.manifest_matches(plan):
                updater.connect_revit(plan)
            runtime.begin_scan(context.scene)
            return {'FINISHED'}
        except Exception as error:
            if idle:
                runtime.record_failure(context.scene, error, 'scan')
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


class RBB_OT_import(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.import_selected'
    bl_label = 'Импортировать выбранное'
    bl_description = 'Применить отмеченный состав: использовать уже загруженные элементы, а недостающие получить из Revit'
    bl_options = {'REGISTER', 'UNDO'}
    force_refresh: BoolProperty(default=False, options={'SKIP_SAVE'})
    @classmethod
    def description(cls, context, properties):
        if properties.force_refresh:
            return 'Заново прочитать RVT и перевыгрузить выбранный набор; это полное обновление из исходника, которое может занять время'
        return cls.bl_description
    def execute(self, context):
        idle = not context.scene.xivgate_revit_bridge.busy and runtime.STATE.action is None
        try:
            runtime.begin_export(context.scene, force_refresh=self.force_refresh)
            return {'FINISHED'}
        except Exception as error:
            if idle:
                runtime.record_failure(context.scene, error, 'export')
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


class RBB_OT_select(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.select'
    bl_label = 'Изменить выбор'
    bl_description = 'Изменить только галочки выбора до импорта; изменения модели применяются кнопкой импорта'
    mode: EnumProperty(items=[('all', 'Всё', 'Отметить все элементы выбранной области'),
        ('none', 'Ничего', 'Снять отметки у всех элементов выбранной области'),
        ('recommended', 'Рекомендуемое', 'Восстановить предложенный плагином набор; ручной выбор этой области будет заменён')])
    scope: EnumProperty(items=[('model', 'Вся модель', ''), ('group', 'Текущая группа', ''),
                              ('visible', 'Видимые строки', '')])
    @classmethod
    def description(cls, context, properties):
        areas = {'model': 'во всей модели', 'group': 'в текущей группе', 'visible': 'только в показанных строках с учётом поиска и фильтра'}
        actions = {'all': 'Отметить все элементы', 'none': 'Снять отметки',
                   'recommended': 'Восстановить рекомендации плагина вместо ручного выбора'}
        return actions.get(properties.mode, 'Изменить выбор') + ' ' + areas.get(properties.scope, '') + '. Затем нажмите импорт.'
    def execute(self, context):
        global _SYNCING
        props = context.scene.xivgate_revit_bridge
        if props.busy or runtime.MAINTENANCE:
            return {'CANCELLED'}
        group = active_group(props) if self.scope == 'group' else None
        if self.scope == 'group' and group is None:
            return {'CANCELLED'}
        _SYNCING = True
        try:
            for item in props.elements:
                if group is not None and getattr(item, group.group_kind + '_id') != group.group_id:
                    continue
                if self.scope == 'visible' and not matches(item, query=props.search,
                        scope_kind=props.scope_kind, scope_id=props.scope_id, status=props.selection_filter):
                    continue
                item.selected = self.mode == 'all' or (self.mode == 'recommended' and item.recommendation != 'exclude')
        finally:
            _SYNCING = False
        sync_groups(props)
        return {'FINISHED'}


class RBB_OT_cancel(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.cancel'
    bl_label = 'Отменить'
    bl_description = 'Остановить текущее задание и закрыть рабочий Revit плагина; уже импортированная модель сохраняется'
    def execute(self, context):
        runtime.cancel(context.scene)
        return {'FINISHED'}


class RBB_OT_show_worker(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.show_worker'
    bl_label = 'Показать Revit'
    bl_description = 'Показать только процесс Revit, запущенный этим плагином, для ответа на его вопрос'
    def execute(self, context):
        try:
            runtime.show_worker()
            return {'FINISHED'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


class RBB_OT_cache(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.clear_cache'
    bl_label = 'Очистить кэш'
    bl_description = 'Очистить завершённые задания и подготовленные RVT; старые модели затем обновятся заново. Используемые текущей сценой файлы защищены'

    def invoke(self, context, event):
        try:
            self.info = workflow.cache_info(context.scene.xivgate_revit_bridge)
            return context.window_manager.invoke_props_dialog(self, width=600)
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


    def draw(self, context):
        _wrapped(self.layout, f"Завершённых заданий: {self.info['eligible_jobs']}; подготовленных RVT: {self.info['eligible_prepared_models']}; {self.info['eligible_bytes'] / 1024**2:.1f} МБ", context, width=600)
        _wrapped(self.layout, self.info['root'], context, width=600)
        _wrapped(self.layout, 'После очистки потребуется новая выгрузка, а старые RVT при следующем открытии обновятся заново.', context, width=600)
        _wrapped(self.layout, 'Активные и неизвестные каталоги сохраняются.', context, width=600)
        _wrapped(self.layout, 'Файлы, используемые текущими сценами, тоже сохраняются.', context, width=600)

    def execute(self, context):
        try:
            result = workflow.clean_cache(context.scene.xivgate_revit_bridge)
            self.report({'WARNING'} if result['errors'] else {'INFO'},
                        f"Удалено заданий: {result['deleted_jobs']}; подготовленных RVT: {result['deleted_models']}; ошибок: {len(result['errors'])}")
            return {'FINISHED'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


def preview_group_key(props, kind, identifier):
    return json.dumps([props.catalog_source, kind, identifier], ensure_ascii=True)


def preview_button(layout, props, kind, identifier, name):
    from .spatial_preview import has_preview
    shown = has_preview(props.id_data, preview_group_key(props, kind, identifier))
    button = layout.operator('xivgate_rbb.toggle_preview', text='',
        icon='HIDE_OFF' if shown else 'SHADING_BBOX', depress=shown)
    button.kind, button.group_id, button.group_name = kind, identifier, name


def catalog_preview_offset(props):
    if not props.center_model:
        return (0, 0, 0)
    if props.origin_valid and props.origin_centered and props.import_source == props.catalog_source:
        return json.loads(props.source_offset_json)
    if props.preview_source == props.catalog_source and props.preview_offset_json:
        return json.loads(props.preview_offset_json)
    from .core.origin import catalog_origin
    offset = catalog_origin(props.elements)
    props.preview_source = props.catalog_source
    props.preview_offset_json = json.dumps(offset)
    return offset


def preview_parent(scene, props):
    if props.origin_valid and props.origin_centered == props.center_model:
        return imported_root(scene, props)
    return None


def imported_root(scene, props):
    collection = bpy.data.collections.get(props.result_collection)
    if (collection is None or collection not in scene.collection.children_recursive
            or props.import_source != props.catalog_source):
        return None
    return next((obj for obj in collection.objects if obj.type == 'EMPTY'
                 and 'revit:source_offset_metres' in obj), None)


def frame_preview(context, obj):
    frame_previews(context, [obj])


def frame_previews(context, objects):
    # Explicit preview clicks frame their layer without changing selected objects.
    space = context.space_data if context else None
    if space is None or space.type != 'VIEW_3D' or space.region_3d is None:
        return
    from mathutils import Vector
    context.view_layer.update()
    corners = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    if not corners:
        return
    low = Vector(tuple(min(point[axis] for point in corners) for axis in range(3)))
    high = Vector(tuple(max(point[axis] for point in corners) for axis in range(3)))
    space.region_3d.view_location = (low + high) / 2
    space.region_3d.view_distance = max((high - low).length, .5)


class RBB_OT_toggle_preview(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.toggle_preview'
    bl_label = 'Превью границ слоя'
    bl_description = 'Показать или убрать рамки всех элементов этой строки независимо от галочек импорта; модель не загружается'
    bl_options = {'REGISTER', 'UNDO'}
    kind: StringProperty()
    group_id: StringProperty()
    group_name: StringProperty()

    @classmethod
    def description(cls, context, properties):
        return ('Показать/скрыть рамки слоя «' + properties.group_name +
                '». Работает до импорта и не зависит от выбранной строки или галочек. '
                'Повторное нажатие убирает только это превью; при показе вид приближается к слою.')

    def execute(self, context):
        from .spatial_preview import has_preview, clear_preview, preview_bounds, align_previews
        props = context.scene.xivgate_revit_bridge
        if props.busy or runtime.MAINTENANCE or self.kind not in ('category', 'workset', 'type', 'element'):
            return {'CANCELLED'}
        key = preview_group_key(props, self.kind, self.group_id)
        if has_preview(context.scene, key):
            clear_preview(context.scene, key)
            return {'FINISHED'}
        field = 'element_id' if self.kind == 'element' else self.kind + '_id'
        candidates = [row for row in props.elements if getattr(row, field) == self.group_id]
        rows = []
        for row in candidates:
            if row.bbox_json:
                try:
                    low, high = json.loads(row.bbox_json)
                    rows.append(dict(id=row.element_id, bbox_min=low, bbox_max=high))
                except (ValueError, TypeError):
                    pass
        if not rows:
            self.report({'INFO'}, 'В каталоге нет габаритов этого слоя. Нажмите «Получить список» заново; некоторые служебные элементы не имеют габаритов.')
            return {'CANCELLED'}
        try:
            offset = catalog_preview_offset(props)
            result = preview_bounds(context.scene, rows, offset, limit=len(rows), group_key=key, label=self.group_name)
            if not result['object_name']:
                self.report({'INFO'}, 'У элементов этого слоя нет корректных габаритов для превью')
                return {'CANCELLED'}
            align_previews(context.scene, offset, preview_parent(context.scene, props))
            frame_preview(context, bpy.data.objects[result['object_name']])
            self.report({'INFO'}, f"Превью «{self.group_name}»: {result['shown']} рамок; повторная кнопка скрывает этот слой")
            return {'FINISHED'}
        except (ValueError, TypeError) as error:
            self.report({'INFO'}, 'Не удалось показать превью: ' + str(error))
            return {'CANCELLED'}


class RBB_OT_check_update(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.check_update'
    bl_label = 'Проверить обновления'
    bl_description = 'Получить опубликованные версии с GitHub для стабильного канала и раннего доступа; установка отдельно'
    def execute(self, context):
        try:
            updater.start_check()
            return {'FINISHED'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


class RBB_OT_install_update(bpy.types.Operator):
    bl_idname = 'xivgate_rbb.install_update'
    bl_label = 'Установить обновление'
    bl_description = 'Скачать проверенный релиз AGR с GitHub и загрузить новую версию в этом Blender'
    def invoke(self, context, event):
        props = context.scene.xivgate_revit_bridge
        info = updater.info_for_props(props)
        if not updater._installable(info):
            self.report({'ERROR'}, 'Выберите версию для установки')
            return {'CANCELLED'}
        self.target_version = info['version']
        updater.select_channel(props.release_channel)
        updater.select_release(self.target_version)
        return context.window_manager.invoke_props_dialog(self, width=560)

    def draw(self, context):
        info = updater.STATE.info or {}
        _wrapped(self.layout, f'Установить AGR Revit Bridge {self.target_version}?', context, width=560)
        if info.get('channel') == 'early':
            _wrapped(self.layout, 'Ранний доступ: сборка может содержать ошибки.', context, icon='ERROR', width=560)
        if updater.updates._version(self.target_version) < updater.updates._version(updater.current_version()):
            _wrapped(self.layout, 'Переход на предыдущую версию. Новые функции станут недоступны.', context, icon='INFO', width=560)
        _wrapped(self.layout, 'Рабочий процесс Revit будет закрыт перед установкой.', context, width=560)

    def execute(self, context):
        try:
            if hasattr(self, 'target_version') and (not updater.STATE.info or updater.STATE.info['version'] != self.target_version):
                raise RuntimeError('Выбранная версия изменилась; повторите установку')
            updater.start_install()
            return {'FINISHED'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}


def draw_import_settings(layout, props):
    options = layout.box()
    options.label(text='Геометрия', icon='MESH_DATA')
    options.prop(props, 'import_mode')
    if settings_mode(props) == 'INSTANCES':
        options.prop(props, 'use_revit_instances')
        options.prop(props, 'instance_tolerance_mm')
    for field in ('detail_level', 'curve_detail', 'center_model', 'filter_remote_geometry'):
        options.prop(props, field)
    materials = layout.box()
    materials.label(text='Материалы и текстуры', icon='MATERIAL')
    for field in ('import_materials', 'import_textures', 'pack_images'):
        materials.prop(props, field)
    if props.import_id:
        layout.operator('xivgate_rbb.import_selected', text='Перевыгрузить из Revit', icon='FILE_REFRESH').force_refresh = True


def draw_program_settings(layout, props, context):
    connection = layout.box()
    connection.label(text='Подключение Revit', icon='PLUGIN')
    state = runtime.connection_info(props)
    title = f"Revit {state['year']} · {state['version']}" if 'year' in state else 'Выбрать установленный Revit'
    connection.label(text=title, icon='PLUGIN')
    _wrapped(connection, state['message'], context,
             icon='CHECKMARK' if state['connected'] else 'INFO')
    action = connection.row()
    action.enabled = state['available']
    action.operator('xivgate_rbb.setup_revit', text=('Переподключить' if state['connected'] else 'Подключить') +
                    (f" Revit {state['year']}" if 'year' in state else ' Revit'), icon='PLUGIN')
    connection.label(text='Ручной путь к Revit.exe')
    connection.prop(props, 'revit_exe', text='')
    if runtime.STATE.worker is not None:
        row = connection.row(align=True)
        row.operator('xivgate_rbb.cancel', text='Закрыть рабочий Revit', icon='CANCEL')
        row.operator('xivgate_rbb.show_worker', text='Показать Revit', icon='WINDOW')

    storage = layout.box()
    storage.label(text='Подготовка RVT и рабочие данные', icon='FILE_FOLDER')
    for field in ('overwrite_source', 'reuse_prepared_model', 'keep_temporary_data'):
        storage.prop(props, field, text={'overwrite_source': 'Перезаписывать оригинал RVT', 'reuse_prepared_model': 'Использовать подготовленный RVT', 'keep_temporary_data': 'Сохранять данные после импорта'}[field])
    storage.prop(props, 'reuse_export_cache', text='Использовать готовую геометрию')
    if not props.keep_temporary_data:
        storage.label(text='После импорта: удалить временные файлы' if props.pack_images else 'После импорта: оставить нужные текстуры')
    storage.label(text='Базовая папка для данных (необязательно)')
    storage.prop(props, 'cache_directory', text='')
    if not props.cache_directory:
        storage.label(text='Автоматически: рядом с выбранным RVT')
    try:
        root = workflow.cache_root(props)
        _wrapped(storage, 'Данные этой модели: ' + str(root), context)
    except (OSError, ValueError):
        storage.label(text='Выберите RVT, чтобы увидеть папку данных')
    storage.operator('xivgate_rbb.clear_cache', text='Очистить данные этой модели сейчас', icon='TRASH')


class RBB_PT_panel(bpy.types.Panel):
    bl_label = 'AGR Revit Bridge'
    bl_idname = 'RBB_PT_local_revit'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'AGR'

    def draw(self, context):
        layout = self.layout
        props = context.scene.xivgate_revit_bridge
        files = layout.column()
        files.enabled = not props.busy and not runtime.MAINTENANCE
        files.prop(props, 'source_rvt')
        from .core.rvt_metadata import file_info
        info=file_info(bpy.path.abspath(props.source_rvt)) if props.source_rvt else None
        if info:
            files.label(text=(f"Файл Revit {info['year']}" if info['year'] else 'Версия RVT не определена') + f" · {info['bytes']/1024**2:.1f} МБ", icon='INFO')
        from .core.revit_versions import inspect_revit
        try:
            selected=inspect_revit(bpy.path.abspath(props.revit_exe))
        except (OSError,ValueError,KeyError):
            selected=None
        version=files.row(align=True)
        version.operator('xivgate_rbb.choose_revit',text=f"Revit {selected['year']}" if selected else 'Выбрать Revit',icon='DOWNARROW_HLT')
        version.operator('xivgate_rbb.auto_revit',text='Авто',icon='VIEWZOOM')
        if info and info['year'] and selected and selected['year']<info['year']:
            _wrapped(files,f"Файл сохранён в Revit {info['year']}; выбранная версия старше и не сможет его открыть.",context,icon='ERROR')
        if props.overwrite_source:
            _wrapped(files, 'Оригинал будет заменён подготовленной копией, в том числе найденной в дате.', context, icon='ERROR')
        if props.prepared_copy_date and props.reuse_prepared_model:
            files.label(text='Копия: ' + props.prepared_copy_date)
        if props.prepared_copy_stale and props.reuse_prepared_model:
            _wrapped(files, 'Копия отличается от текущего RVT.', context, icon='INFO')
        row = files.row(align=True)
        row.operator('xivgate_rbb.scan', text='Получить список', icon='VIEWZOOM')
        box = layout.box()
        box.alert = props.status in {'REQUIRES_ACTION', 'STARTUP_CHECK'}
        icon = 'ERROR' if props.status in {'ERROR', 'REQUIRES_ACTION', 'STARTUP_CHECK'} else 'INFO'
        _wrapped(box, props.message, context, icon=icon)
        if props.busy:
            if props.status in {'REQUIRES_ACTION', 'STARTUP_CHECK'}:
                box.label(text='Ожидание ответа в Revit' if props.status == 'REQUIRES_ACTION' else 'Проверьте окно запуска Revit', icon='PAUSE')
            else:
                box.progress(factor=props.progress, type='BAR', text='Обработка модели')
            row = box.row(align=True)
            row.operator('xivgate_rbb.cancel', icon='CANCEL')
            row.operator('xivgate_rbb.show_worker', icon='WINDOW')
        if props.elements:
            selection = layout.column()
            selection.enabled = not props.busy and not runtime.MAINTENANCE
            selection.prop(props, 'search', text='', icon='VIEWZOOM')
            selection.template_list('RBB_UL_catalog_tree', '', props, 'tree_rows', props, 'tree_index', rows=10)
            row = selection.row(align=True)
            for mode, label in (('all', 'Все'), ('none', 'Ничего'), ('recommended', 'Рекомендуемые')):
                action = row.operator('xivgate_rbb.select', text=label)
                action.mode, action.scope = mode, 'model'
            selection.label(text=f'Выбрано: {props.selected_count} / {len(props.elements)}')
        settings = layout.column()
        settings.enabled = not props.busy and not runtime.MAINTENANCE
        settings.prop(props, 'show_import_settings', icon='TRIA_DOWN' if props.show_import_settings else 'TRIA_RIGHT', emboss=False)
        if props.show_import_settings:
            draw_import_settings(settings, props)
        settings.prop(props, 'show_program_settings', icon='TRIA_DOWN' if props.show_program_settings else 'TRIA_RIGHT', emboss=False)
        if props.show_program_settings:
            draw_program_settings(settings, props, context)
        action = layout.row()
        action.enabled = not runtime.MAINTENANCE and not props.busy and bool(props.catalog_source) and props.selected_count > 0
        action.operator('xivgate_rbb.import_selected', text='Обновить импорт' if props.import_id else 'Импортировать выбранное', icon='IMPORT')
        if props.result_collection:
            _wrapped(layout, props.result_collection, context, icon='OUTLINER_COLLECTION')
            if props.result_source_placements>props.result_placements:
                _wrapped(layout, f'{props.result_source_placements} элементов → {props.result_placements} объектов', context)
            else:
                _wrapped(layout, f'{props.result_placements} объектов · {props.result_prototypes} сеток', context)
            active=context.active_object
            if active and active.type=='MESH' and 'revit:source_table' in active.data:
                layout.operator('xivgate_rbb.select_source_faces',icon='FACESEL')
            rename = layout.row()
            rename.enabled = not props.busy and not runtime.MAINTENANCE
            rename.operator('xivgate_rbb.readable_names', icon='SORTALPHA')
        if props.warning_count:
            layout.operator('xivgate_rbb.warnings', text=f'Отчёт: {props.warning_count} записей', icon='INFO')
        layout.operator('xivgate_rbb.export_logs', icon='EXPORT')
        update = layout.box()
        update.label(text='AGR Revit Bridge ' + updater.current_version())
        check = update.row(align=True)
        check.enabled = not updater.STATE.busy
        check.operator('xivgate_rbb.check_update', text='Получить версии', icon='FILE_REFRESH')
        check.operator('wm.url_open', text='', icon='URL').url = 'https://github.com/' + updater.updates.REPOSITORY
        channels = update.column()
        channels.enabled = not updater.STATE.busy
        channels.prop(props, 'release_channel', expand=True)
        if updater.STATE.releases:
            channels.prop(props, 'release_version')
        if props.release_channel == 'early':
            _wrapped(update, 'Ранний доступ: возможны ошибки', context, icon='ERROR')
        info = updater.info_for_props(props)
        if updater._installable(info):
            install = update.row()
            install.enabled = not props.busy and not updater.STATE.busy and runtime.STATE.action is None
            install.operator('xivgate_rbb.install_update', text='Установить ' + info['version'], icon='IMPORT')
        _wrapped(update, updater.STATE.message, context)


@persistent
def _load_pre(*args):
    updater.cleanup()
    runtime.cleanup()


@persistent
def _load_post(*args):
    for scene in bpy.data.scenes:
        if scene.library is not None:
            continue
        props=scene.xivgate_revit_bridge
        if not props.is_property_set('import_mode'):
            props.import_mode='INSTANCES' if props.preserve_instances else 'OBJECTS'
        sync_groups(scene.xivgate_revit_bridge)
        align_scene_previews(scene.xivgate_revit_bridge)


class RBB_OT_select_source_faces(bpy.types.Operator):
    bl_idname='xivgate_rbb.select_source_faces'
    bl_label='Выделить исходный элемент'
    bl_description='В режиме редактирования выберите одну грань: кнопка выделит все грани того же исходного элемента Revit в текущем объединённом объекте'
    bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        obj=context.active_object
        return bool(context.mode=='EDIT_MESH' and obj and obj.type=='MESH' and 'revit:source_table' in obj.data)

    def execute(self,context):
        from .blender_provenance import select_source_faces
        try:
            context.tool_settings.mesh_select_mode=(False,False,True)
            result=select_source_faces(context.active_object)
        except (ValueError,KeyError,TypeError) as error:
            self.report({'ERROR'},str(error));return {'CANCELLED'}
        self.report({'INFO'},f"Элемент Revit {result['element_id']}: {result['faces']} граней")
        return {'FINISHED'}


def _initialize_tree():
    # addon_utils.enable restricts bpy.data during register; restore scene data
    # on the next Blender event after that restriction has been lifted.
    if not getattr(RBB_Settings, 'is_registered', False):
        return None
    if not hasattr(bpy.data, 'scenes'):
        return .1
    _load_post()
    return None


CLASSES = (RBB_Element, RBB_Group, RBB_TreeRow, RBB_Warning, RBB_Settings, RBB_UL_catalog_tree, RBB_OT_element_info, RBB_UL_groups, RBB_UL_elements, RBB_UL_warnings, RBB_OT_warnings,
           RBB_OT_auto_revit, RBB_OT_choose_revit,
           RBB_OT_toggle_group, RBB_OT_inspect_group, RBB_OT_clear_scope, RBB_OT_copy_report_details, RBB_OT_export_logs, RBB_OT_readable_names,
           RBB_OT_setup, RBB_OT_scan, RBB_OT_import, RBB_OT_select, RBB_OT_cancel,
           RBB_OT_show_worker, RBB_OT_cache, RBB_OT_toggle_preview, RBB_OT_check_update, RBB_OT_install_update, RBB_OT_select_source_faces, RBB_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.xivgate_revit_bridge = PointerProperty(type=RBB_Settings)
    if _load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_load_pre)
    if _load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_load_post)
    if hasattr(bpy.data, 'scenes'):
        _load_post()
    elif not bpy.app.timers.is_registered(_initialize_tree):
        bpy.app.timers.register(_initialize_tree, first_interval=.1)


def unregister():
    if bpy.app.timers.is_registered(_initialize_tree):
        bpy.app.timers.unregister(_initialize_tree)
    updater.cleanup()
    runtime.cleanup()
    if _load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_load_pre)
    if _load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_load_post)
    del bpy.types.Scene.xivgate_revit_bridge
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
