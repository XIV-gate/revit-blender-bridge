import unittest
from xivgate_revit_bridge.core import texture_roles
from xivgate_revit_bridge.core.texture_roles import height_map_descriptor


class BitmapScaleTests(unittest.TestCase):
    def test_each_bitmap_uses_its_own_physical_dimensions(self):
        color = 'generic_diffuse/0/'
        height = 'generic_bump_map/0/'
        material = {
            'properties': {'generic_bump_amount': 1},
            'textures': {color + 'unifiedbitmap_Bitmap': 'textures/brick.jpg',
                         height + 'unifiedbitmap_Bitmap': 'textures/brick.jpg'},
            'bitmap_sizes_ft': {color + 'texture_RealWorldScaleX': 42.52 / 12,
                                color + 'texture_RealWorldScaleY': 47.24 / 12,
                                height + 'texture_RealWorldScaleX': 2,
                                height + 'texture_RealWorldScaleY': 4},
        }
        scale = texture_roles.bitmap_uv_scale(material, color + 'unifiedbitmap_Bitmap')
        self.assertAlmostEqual(scale[0] / 0.3048, 1 / (42.52 * 0.0254))
        self.assertAlmostEqual(scale[1] / 0.3048, 1 / (47.24 * 0.0254))
        self.assertEqual(height_map_descriptor(material)['uv_scale'], (0.5, 0.25))

    def test_unknown_units_missing_or_invalid_dimensions_keep_original_uv(self):
        key = 'generic_diffuse/0/unifiedbitmap_Bitmap'
        prefix = key.rsplit('/', 1)[0] + '/texture_RealWorldScale'
        material = {'properties': {prefix + 'X': 42.52, prefix + 'Y': 47.24}}
        self.assertIsNone(texture_roles.bitmap_uv_scale(material, key))
        for value in (None, 0, -1, float('inf'), float('nan'), True, '2', 1e-40):
            with self.subTest(value=value):
                material['bitmap_sizes_ft'] = {prefix + 'X': 2, prefix + 'Y': value}
                self.assertIsNone(texture_roles.bitmap_uv_scale(material, key))
        material['bitmap_sizes_ft'] = {prefix + 'X': 2, prefix + 'Y': 2}
        self.assertIsNone(texture_roles.bitmap_uv_scale(material, 'generic_bump_map/0/unifiedbitmap_Bitmap'))


class HeightTextureTests(unittest.TestCase):
    def material(self, amount=1):
        return {'textures': {'concrete_bump_map/0/unifiedbitmap_Bitmap': 'textures/height.png'},
                'properties': {'concrete_bump_amount': amount,
                               'concrete_bump_map/0/unifiedbitmap_Invert': False,
                               'concrete_bump_map/0/unifiedbitmap_RGBAmount': 0.865}}

    def test_active_height_uses_explicit_source_amount(self):
        descriptor = height_map_descriptor(self.material())
        self.assertTrue(descriptor['active'])
        self.assertEqual(descriptor['amount'], 1)
        self.assertEqual(descriptor['path'], 'textures/height.png')
        self.assertEqual(descriptor['rgb_amount'], 0.865)

    def test_zero_disabled_unknown_or_unsupported_amount_never_assumed(self):
        for amount in (0, -1, 2, None, float('nan'), True):
            with self.subTest(amount=amount):
                self.assertFalse(height_map_descriptor(self.material(amount))['active'])
        material = self.material()
        material['properties']['concrete_bump_toggle'] = False
        self.assertFalse(height_map_descriptor(material)['active'])

    def test_normal_map_and_ambiguous_height_maps_are_not_guessed(self):
        self.assertIsNone(height_map_descriptor({'textures': {'normal_map/0/unifiedbitmap_Bitmap': 'normal.png'}}))
        material = self.material()
        material['textures']['generic_bump_map/0/unifiedbitmap_Bitmap'] = 'other.png'
        self.assertFalse(height_map_descriptor(material)['active'])

    def test_explicit_bitmap_modes_are_conservatively_not_interpreted_as_height(self):
        for mode in (0, 1, 'normal', None):
            material = self.material()
            material['properties']['concrete_bump_map/0/unifiedbitmap_BumpmapType'] = mode
            with self.subTest(mode=mode):
                descriptor = height_map_descriptor(material)
                self.assertFalse(descriptor['active'])
                self.assertEqual(descriptor['reason'], 'unsupported_explicit_map_type')


if __name__ == '__main__':
    unittest.main()
