import itertools
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from xivgate_revit_bridge.core.model_lifecycle import preparation_options, preparation_key, retain_texture
from xivgate_revit_bridge.core.jobs import JobSession

class ModelLifecycleTests(unittest.TestCase):
    def test_external_dependencies_invalidate_blender_snapshot_on_content_and_presence_changes(self):
        import hashlib
        from xivgate_revit_bridge.core.model_lifecycle import dependencies_current
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder).resolve() / 'reference.dwg'
            file.write_bytes(b'old')
            entry = {'path':str(file), 'exists':True, 'bytes':3, 'sha256':hashlib.sha256(b'old').hexdigest()}
            self.assertTrue(dependencies_current([entry]))
            file.write_bytes(b'new')
            self.assertFalse(dependencies_current([entry]))
            file.unlink()
            self.assertFalse(dependencies_current([entry]))
            missing = {'path':str(file),'exists':False,'bytes':0,'sha256':''}
            self.assertTrue(dependencies_current([missing]))
            file.write_bytes(b'new')
            self.assertFalse(dependencies_current([missing]))
            self.assertFalse(dependencies_current([dict(missing,path='https://example.invalid/ref')]))

    def test_legacy_flags_never_override_automatic_policy(self):
        keys = set()
        for overwrite, reuse, keep, pack in itertools.product((False, True), repeat=4):
            props = SimpleNamespace(overwrite_source=overwrite, reuse_prepared_model=reuse,
                                    keep_temporary_data=keep, pack_images=pack)
            self.assertEqual(preparation_options(props), dict(overwrite_source=False,
                reuse_prepared_model=True, keep_temporary_data=True))
            keys.add(preparation_key(props))
        self.assertEqual(len(keys), 1)

    def test_unpacked_texture_is_retained_without_modifying_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            job = JobSession.create(root)
            texture = job.directory / 'output' / 'wall.png'
            texture.write_bytes(b'texture bytes')
            target = retain_texture(root, texture)
            self.assertEqual(target.parent, root / 'textures')
            self.assertEqual(target.read_bytes(), b'texture bytes')
            self.assertEqual(texture.read_bytes(), b'texture bytes')
            self.assertEqual(retain_texture(root, texture), target)
            foreign = root / 'foreign.png'
            foreign.write_bytes(b'user file')
            with self.assertRaises(ValueError):
                retain_texture(root, foreign)
