"""Independent model preparation flags and durable external texture retention."""
import json
from pathlib import Path
import shutil
from .cache_management import _guard, _owned
from .jobs import source_sha256, atomic_write_json


def preparation_options(props):
    return {name: bool(getattr(props, name, default)) for name, default in
            (("overwrite_source", False), ("reuse_prepared_model", True), ("keep_temporary_data", True))}


def preparation_key(props):
    return json.dumps({**preparation_options(props), "load_links": bool(getattr(props, "load_links", False))}, sort_keys=True)


def retain_texture(root, source):
    root, source = _guard(root), _guard(source)
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError("Текстура не принадлежит выбранной рабочей папке")
    parts = source.relative_to(root).parts
    if parts[0] == 'textures':
        return source
    if not _owned(root, root / parts[0]):
        raise ValueError("Не подтверждён владелец временной текстуры")
    digest = source_sha256(source)
    textures = _guard(root / 'textures')
    marker = textures / '.agr_revit_bridge_textures.json'
    identity = {'schema': 1, 'package_id': 'xivgate_revit_bridge', 'kind': 'retained_textures'}
    if textures.exists():
        if not marker.is_file() or json.loads(marker.read_text(encoding='utf-8')) != identity:
            raise ValueError("Папка textures не принадлежит аддону; очистка отменена")
    else:
        textures.mkdir()
        atomic_write_json(marker, identity)
    extension = source.suffix if source.suffix and len(source.suffix) <= 12 else '.img'
    target = _guard(textures / (digest + extension.lower()))
    if not target.exists():
        with source.open('rb') as reader, target.open('xb') as writer:
            shutil.copyfileobj(reader, writer)
    if source_sha256(target) != digest:
        raise ValueError("Сохранённая текстура не прошла проверку целостности")
    return target


def dependencies_current(entries):
    """Check only local file fingerprints captured by the native worker."""
    import os
    import re
    if not isinstance(entries, list) or len(entries) > 256: return False
    try:
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {'path', 'exists', 'bytes', 'sha256'}: return False
            raw = entry['path']
            if not isinstance(raw, str) or not re.match(r'^[A-Za-z]:[\\/]', raw): return False
            if os.name == 'nt':
                import ctypes
                kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
                if kernel.GetDriveTypeW(str(Path(raw).anchor)) == 4: return False
            path = _guard(raw)
            if type(entry['exists']) is not bool or type(entry['bytes']) is not int or entry['bytes'] < 0: return False
            try:
                size = path.stat().st_size
                if not entry['exists'] or size != entry['bytes'] or source_sha256(path) != entry['sha256']: return False
            except (FileNotFoundError, NotADirectoryError):
                if entry['exists'] or entry['bytes'] != 0 or entry['sha256'] != '': return False
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False
