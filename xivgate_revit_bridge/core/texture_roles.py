"""Interpret only explicit supported Revit height maps; never infer normal maps."""
import math


def bitmap_uv_scale(material, bitmap_key):
    """Convert face UV lengths in Revit feet to bitmap periods per axis."""
    if not isinstance(bitmap_key, str):
        return None
    prefix, separator, name = bitmap_key.rpartition('/')
    if name.lower() != 'unifiedbitmap_bitmap':
        return None
    sizes = material.get('bitmap_sizes_ft', {})
    if not isinstance(sizes, dict):
        return None
    width = sizes.get(prefix + separator + 'texture_RealWorldScaleX')
    height = sizes.get(prefix + separator + 'texture_RealWorldScaleY')
    # USD and Blender both store the mapping multipliers in float32.
    if not all(type(size) in (int, float) and 1e-38 <= size <= 1e38 for size in (width, height)):
        return None
    return 1.0 / width, 1.0 / height


def height_map_descriptor(material):
    properties = material.get('properties', {})
    candidates = [(key, path) for key, path in material.get('textures', {}).items()
                  if key.split('/')[0] in ('concrete_bump_map', 'generic_bump_map')
                  and key.lower().endswith('/unifiedbitmap_bitmap')]
    if not candidates:
        return None
    if len(candidates) != 1:
        return {'active': False, 'reason': 'ambiguous_height_maps'}
    key, path = candidates[0]
    schema = key.split('/')[0].split('_')[0]
    amount = properties.get(schema + '_bump_amount')
    prefix = key.rsplit('/', 1)[0]
    mode_keys = {'unifiedbitmapbumpmaptype', 'bumpmaptype', 'normalmode', 'normalmap',
                 'isnormalmap', 'unifiedbitmapisnormalmap', 'unifiedbitmapnormalmode'}
    if any(key.lower().startswith(prefix.lower() + '/') and key.rsplit('/', 1)[-1].replace('_', '').lower() in mode_keys for key in properties):
        # BumpMap.BumpmapType is documented, but arbitrary UnifiedBitmap mode
        # fields are not established here. Explicit modes are never guessed.
        return {'active': False, 'reason': 'unsupported_explicit_map_type'}
    supported = type(amount) in (int, float) and math.isfinite(amount) and 0 < amount <= 1
    disabled = any(properties.get(schema + '_bump_' + flag) is False for flag in ('toggle', 'enabled', 'on'))
    return {'active': bool(supported and not disabled), 'path': path, 'amount': amount,
            'invert': properties.get(prefix + '/unifiedbitmap_Invert', False) is True,
            'rgb_amount': properties.get(prefix + '/unifiedbitmap_RGBAmount'),
            'uv_scale': bitmap_uv_scale(material, key),
            'reason': '' if supported and not disabled else 'source_height_inactive' if disabled or amount == 0 else 'unsupported_source_amount'}
