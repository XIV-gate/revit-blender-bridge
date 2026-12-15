import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from xivgate_revit_bridge.core import cache_management
from xivgate_revit_bridge.core.jobs import JobSession, JOB_MARKER, FINISH_MARKER


class CacheManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cache-maintenance-', dir=os.environ['XIVGATE_TEST_ROOT'])
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_only_discard_explicitly_nonreusable_owned_export(self):
        for packed, reusable, referenced in [(True, False, False), (False, False, False),
                                             (True, True, False), (True, False, True)]:
            job = JobSession.create(self.root)
            directory = job.directory
            revision = directory / 'output' / str(uuid.uuid4())
            (revision / 'textures').mkdir(parents=True)
            image = revision / 'textures' / ('a' * 64 + '.jpg')
            mesh = revision / 'geometry.bin'
            manifest = revision / 'manifest.json'
            note = revision / 'textures' / 'user.jpg'
            for item in (mesh, image, note):
                item.write_bytes(b'data')
            manifest.write_text(json.dumps({'cache_reusable': reusable}))
            (directory / cache_management.IMPORTED_MARKER).write_text(json.dumps(cache_management.job_identity(job.session_id)))
            job.finish()
            result = cache_management.compact_finished_job(directory, [image] if referenced else [],
                                                           disposable_manifest=manifest, packed=packed)
            self.assertFalse(result['errors'])
            self.assertEqual(mesh.exists(), reusable or referenced)
            self.assertEqual(image.exists(), reusable or referenced or not packed)
            self.assertTrue(note.exists())

    def finished(self):
        session = JobSession.create(self.root)
        (session.directory / 'data.bin').write_bytes(b'cache payload')
        session.finish()
        return session

    def test_compact_only_successful_finished_job_keeps_outputs_and_unknown_root_files(self):
        from xivgate_revit_bridge.core.cache_management import compact_finished_job
        session = JobSession.create(self.root)
        (session.directory / 'input/model.rvt').write_bytes(b'copy')
        (session.directory / 'input/model_backup').mkdir()
        (session.directory / 'input/model_backup/old.rws').write_bytes(b'backup')
        (session.directory / 'tmp').mkdir()
        (session.directory / 'tmp/revittemp').write_bytes(b'temporary')
        (session.directory / 'output/mesh.usdc').write_bytes(b'mesh')
        (session.directory / 'notes.txt').write_bytes(b'unknown preserve')
        imported = session.directory / '.agr_revit_bridge_imported.json'
        imported.write_text(json.dumps({'schema':1,'package_id':'xivgate_revit_bridge','session_id':session.session_id}))
        self.assertEqual(compact_finished_job(session.directory)['deleted_bytes'], 0)
        session.finish()
        result = compact_finished_job(session.directory)
        self.assertGreater(result['deleted_bytes'], 0)
        self.assertFalse((session.directory / 'input').exists())
        self.assertFalse((session.directory / 'tmp').exists())
        self.assertTrue((session.directory / 'output/mesh.usdc').is_file())
        self.assertTrue((session.directory / 'notes.txt').is_file())
        self.assertEqual(compact_finished_job(session.directory)['deleted_bytes'], 0)

    def test_compact_refuses_unsuccessful_job_and_protects_external_references(self):
        from xivgate_revit_bridge.core.cache_management import compact_finished_job
        session = self.finished()
        (session.directory / 'input/used.png').write_bytes(b'image')
        self.assertEqual(compact_finished_job(session.directory)['deleted_bytes'], 0)
        (session.directory / '.agr_revit_bridge_imported.json').write_text(json.dumps({'schema':1,'package_id':'xivgate_revit_bridge','session_id':session.session_id}))
        compact_finished_job(session.directory, protected_paths=[session.directory/'input/used.png'])
        self.assertTrue((session.directory / 'input/used.png').is_file())

    def test_scratch_junction_is_unlinked_without_traversing_foreign_target(self):
        import subprocess
        from xivgate_revit_bridge.core.cache_management import compact_finished_job
        session = self.finished()
        (session.directory / '.agr_revit_bridge_imported.json').write_text(json.dumps({'schema':1,'package_id':'xivgate_revit_bridge','session_id':session.session_id}))
        scratch = session.directory / 'tmp'
        scratch.mkdir()
        target = self.root / 'foreign-shared-data'
        target.mkdir()
        protected = target / 'keep.bin'
        protected.write_bytes(b'foreign data must survive')
        link = scratch / 'AdskCRS'
        result = subprocess.run(['cmd.exe','/c','mklink','/J',str(link),str(target)],capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        result = compact_finished_job(session.directory)
        self.assertEqual(result['errors'],[])
        self.assertEqual(result['deleted_bytes'],0)
        self.assertFalse(scratch.exists())
        self.assertEqual(protected.read_bytes(),b'foreign data must survive')

    def prepared(self):
        root = self.root / 'prepared_models'
        root.mkdir(exist_ok=True)
        (root / '.agr_revit_bridge_prepared_root.json').write_text(json.dumps({
            'schema': 1, 'package_id': 'xivgate_revit_bridge', 'kind': 'prepared_model_cache'}))
        directory = root / uuid.uuid4().hex
        directory.mkdir()
        (directory / 'model.rvt').write_bytes(b'prepared RVT')
        marker = {'schema': 1, 'package_id': 'xivgate_revit_bridge', 'kind': 'prepared_model',
                  'entry_id': directory.name, 'policy': 1, 'source_sha256': 'a' * 64,
                  'revit_version': '2025', 'revit_build': '25.4', 'source_format': '2020',
                  'model_file': 'model.rvt', 'model_sha256': 'b' * 64, 'model_bytes': 12,
                  'created_utc': '2026-11-10T12:00:00Z', 'warnings': [], 'warning_records': []}
        (directory / '.agr_revit_bridge_prepared.json').write_text(json.dumps(marker))
        return directory

    def test_prepared_models_count_and_clear_alongside_jobs(self):
        job = self.finished()
        model = self.prepared()
        size = sum(path.stat().st_size for path in model.iterdir())
        summary = cache_management.cache_summary(self.root)
        self.assertEqual(summary['prepared_models'], 1)
        self.assertEqual(summary['prepared_bytes'], size)
        self.assertEqual(summary['eligible_prepared_models'], 1)
        self.assertEqual(summary['eligible_prepared_directories'], [str(model)])
        self.assertEqual(summary['eligible_jobs'], 1)
        self.assertEqual(summary['total_bytes'], summary['eligible_bytes'])
        result = cache_management.clear_completed(self.root)
        self.assertEqual(result['deleted_models'], 1)
        self.assertEqual(result['deleted_jobs'], 1)
        self.assertEqual(result['deleted_bytes'], summary['eligible_bytes'])
        self.assertFalse(model.exists())
        self.assertFalse(job.directory.exists())
        self.assertTrue(model.parent.is_dir())

    def test_prepared_unknown_contents_missing_and_invalid_markers_are_preserved(self):
        models = []
        for change in ('extra', 'missing', 'broken', 'foreign', 'path'):
            model = self.prepared()
            models.append(model)
            marker = model / '.agr_revit_bridge_prepared.json'
            if change == 'extra':
                (model / 'original.blend').write_bytes(b'keep')
            elif change == 'missing':
                marker.unlink()
            elif change == 'broken':
                marker.write_text('{broken')
            else:
                value = json.loads(marker.read_text())
                value.update({'package_id': 'foreign'} if change == 'foreign' else {'model_file': '../outside.rvt'})
                marker.write_text(json.dumps(value))
        result = cache_management.clear_completed(self.root)
        self.assertEqual(result['deleted_models'], 0)
        self.assertTrue(result['errors'])
        self.assertTrue(all(path.exists() for path in models))

    def test_prepared_unmarked_or_malformed_root_is_never_deleted(self):
        model = self.prepared()
        marker = model.parent / '.agr_revit_bridge_prepared_root.json'
        for content in ('{}', '{broken'):
            marker.write_text(content)
            result = cache_management.clear_completed(self.root)
            self.assertEqual(result['deleted_models'], 0)
            self.assertTrue(result['errors'])
        marker.unlink()
        self.assertEqual(cache_management.clear_completed(self.root)['deleted_models'], 0)
        self.assertTrue(model.exists())

    def test_prepared_large_warning_descriptor_can_be_cleaned(self):
        model = self.prepared()
        marker = model / cache_management.PREPARED_MARKER
        value = json.loads(marker.read_text())
        value['warnings'] = ['x' * (2 * 1024 * 1024)]
        marker.write_text(json.dumps(value))
        self.assertEqual(cache_management.cache_summary(self.root)['eligible_prepared_models'], 1)
        self.assertEqual(cache_management.clear_completed(self.root)['deleted_models'], 1)
        self.assertFalse(model.exists())

    def test_prepared_locked_model_preserves_ownership_marker(self):
        model = self.prepared()
        original = Path.unlink
        def locked(path, *args, **kwargs):
            if path == model / 'model.rvt':
                raise PermissionError('in use')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'unlink', locked):
            result = cache_management.clear_completed(self.root)
        self.assertEqual(result['deleted_models'], 0)
        self.assertTrue(result['errors'])
        self.assertTrue((model / '.agr_revit_bridge_prepared.json').exists())

    def test_prepared_reparse_and_protected_models_are_preserved(self):
        model = self.prepared()
        original = Path.lstat
        def junction(path):
            if path == model / 'model.rvt':
                return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
            return original(path)
        with patch.object(Path, 'lstat', junction):
            self.assertEqual(cache_management.clear_completed(self.root)['deleted_models'], 0)
        self.assertEqual(cache_management.clear_completed(self.root, protected_directories=[model / 'model.rvt'])['deleted_models'], 0)
        self.assertTrue(model.exists())

    def test_prepared_rechecks_marker_and_refuses_nested_or_outside_summary_paths(self):
        model = self.prepared()
        nested = model / uuid.uuid4().hex
        nested.mkdir()
        outside = self.root / 'original.rvt'
        outside.write_bytes(b'original')
        original = cache_management.cache_summary
        def changed(*args, **kwargs):
            summary = original(*args, **kwargs)
            summary['eligible_prepared_directories'] = [str(model), str(nested), str(outside)]
            (model / '.agr_revit_bridge_prepared.json').unlink()
            return summary
        with patch.object(cache_management, 'cache_summary', changed):
            result = cache_management.clear_completed(self.root)
        self.assertEqual(result['deleted_models'], 0)
        self.assertTrue(result['errors'])
        self.assertTrue(nested.exists())
        self.assertEqual(outside.read_bytes(), b'original')

    def test_prepared_root_and_entry_reparse_are_never_followed(self):
        model = self.prepared()
        original = Path.lstat
        for blocked in (model.parent, model):
            def junction(path):
                if path == blocked:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
                return original(path)
            with patch.object(Path, 'lstat', junction):
                result = cache_management.clear_completed(self.root)
                self.assertEqual(result['deleted_models'], 0)
                self.assertTrue(result['errors'])
        self.assertTrue((model / 'model.rvt').exists())

    def test_saved_project_cache_is_deterministic_and_never_creates_directories(self):
        blend = self.root / 'scene.blend'
        blend.write_bytes(b'scene')
        expected = self.root / 'Data/Cache/RevitBridge'
        self.assertEqual(cache_management.project_cache(blend), expected)
        self.assertFalse(expected.exists())
        with self.assertRaises(ValueError):
            cache_management.project_cache('')
        override = self.root / 'explicit-cache'
        self.assertEqual(cache_management.project_cache('', str(override)), override)
        self.assertFalse(override.exists())
        with self.assertRaises(ValueError):
            cache_management.project_cache('', '../relative-cache')

    def test_source_cache_is_shared_across_unsaved_and_different_blender_scenes(self):
        source = self.root / 'Building.rvt'
        source.write_bytes(b'RVT')
        expected = self.root / 'Building.Data'
        self.assertEqual(cache_management.source_cache(source), expected)
        self.assertFalse(expected.exists())
        self.assertEqual(cache_management.source_cache(source, str(self.root / 'custom')), self.root / 'custom/Building.Data')
        with self.assertRaises(ValueError):
            cache_management.source_cache(self.root / 'missing.rvt')
        with self.assertRaises(ValueError):
            cache_management.source_cache('../relative.rvt')

    def test_job_markers_identify_owner_and_finished_sessions(self):
        session = JobSession.create(self.root)
        marker = json.loads((session.directory / JOB_MARKER).read_text())
        self.assertEqual(marker['session_id'], session.directory.name)
        self.assertEqual(marker['package_id'], 'xivgate_revit_bridge')
        self.assertFalse((session.directory / FINISH_MARKER).exists())
        session.finish()
        self.assertEqual(json.loads((session.directory / FINISH_MARKER).read_text())['session_id'], session.session_id)
        with self.assertRaises(ValueError):
            session.request('shutdown')

    def test_summary_and_clear_preserve_active_unfinished_and_unknown(self):
        finished = self.finished()
        active = self.finished()
        unfinished = JobSession.create(self.root)
        unknown = self.root / str(uuid.uuid4())
        unknown.mkdir()
        (unknown / 'user.blend').write_bytes(b'original')
        (self.root / 'unmanaged.txt').write_bytes(b'keep')
        summary = cache_management.cache_summary(self.root, active.directory)
        self.assertEqual(summary['eligible_jobs'], 1)
        expected_size = sum(path.stat().st_size for path in finished.directory.rglob('*') if path.is_file())
        self.assertEqual(summary['eligible_bytes'], expected_size)
        self.assertGreaterEqual(summary['total_bytes'], expected_size)
        result = cache_management.clear_completed(self.root, active.directory)
        self.assertEqual(result['deleted_jobs'], 1)
        self.assertEqual(result['deleted_bytes'], expected_size)
        self.assertFalse(finished.directory.exists())
        self.assertTrue(active.directory.exists())
        self.assertTrue(unfinished.directory.exists())
        self.assertEqual((unknown / 'user.blend').read_bytes(), b'original')
        self.assertTrue((self.root / 'unmanaged.txt').exists())

    def test_foreign_broken_or_mismatched_markers_never_authorize_deletion(self):
        for mutate in (lambda value: value.update(package_id='foreign'),
                       lambda value: value.update(session_id=str(uuid.uuid4())),
                       lambda value: value.update(schema=99)):
            session = self.finished()
            marker_path = session.directory / JOB_MARKER
            marker = json.loads(marker_path.read_text())
            mutate(marker)
            marker_path.write_text(json.dumps(marker))
        broken = self.finished()
        (broken.directory / FINISH_MARKER).write_text('{broken')
        fake = self.root / 'not-a-uuid'
        fake.mkdir()
        identity = {'schema': 1, 'package_id': 'xivgate_revit_bridge', 'session_id': fake.name}
        for name in (JOB_MARKER, FINISH_MARKER):
            (fake / name).write_text(json.dumps(identity))
        with patch.object(cache_management.shutil, 'rmtree') as delete:
            self.assertEqual(cache_management.clear_completed(self.root)['deleted_jobs'], 0)
        delete.assert_not_called()

    def test_external_active_path_and_reparse_descendants_stop_deletion(self):
        session = self.finished()
        with self.assertRaises(ValueError):
            cache_management.clear_completed(self.root, self.root.parent)
        original = Path.lstat

        def junction(path):
            if path == session.directory / 'input':
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return original(path)

        with patch.object(Path, 'lstat', junction), patch.object(cache_management.shutil, 'rmtree') as delete:
            self.assertEqual(cache_management.cache_summary(self.root)['eligible_jobs'], 0)
            self.assertEqual(cache_management.clear_completed(self.root)['deleted_jobs'], 0)
        delete.assert_not_called()
        self.assertTrue(session.directory.exists())

    def test_recheck_before_delete_preserves_a_session_with_removed_finish_marker(self):
        session = self.finished()
        original = cache_management.cache_summary

        def changed(*args, **kwargs):
            summary = original(*args, **kwargs)
            (session.directory / FINISH_MARKER).unlink()
            return summary

        with patch.object(cache_management, 'cache_summary', side_effect=changed):
            result = cache_management.clear_completed(self.root)
        self.assertEqual(result['deleted_jobs'], 0)
        self.assertTrue(session.directory.exists())

    def test_nonexistent_cache_is_empty_and_finish_refuses_foreign_ownership(self):
        missing = self.root / 'does-not-exist'
        self.assertEqual(cache_management.cache_summary(missing)['total_bytes'], 0)
        self.assertEqual(cache_management.clear_completed(missing)['deleted_jobs'], 0)
        self.assertFalse(missing.exists())
        session = JobSession.create(self.root)
        (session.directory / JOB_MARKER).write_text('{}')
        with self.assertRaises(ValueError):
            session.finish()
        self.assertFalse((session.directory / FINISH_MARKER).exists())

    def test_completed_jobs_referenced_by_scene_are_preserved(self):
        protected = self.finished()
        removable = self.finished()
        reference = protected.directory / 'output' / 'image.png'
        reference.write_bytes(b'scene texture')
        outside = self.root.parent / 'unrelated-textures'
        summary = cache_management.cache_summary(self.root, protected_directories=[reference, outside])
        self.assertEqual(summary['eligible_jobs'], 1)
        self.assertEqual(summary['eligible_directories'], [str(removable.directory)])
        result = cache_management.clear_completed(self.root, protected_directories=(path for path in [reference, outside]))
        self.assertEqual(result['deleted_jobs'], 1)
        self.assertTrue(protected.directory.exists())
        self.assertEqual(reference.read_bytes(), b'scene texture')
        self.assertFalse(removable.directory.exists())


if __name__ == '__main__':
    unittest.main()
