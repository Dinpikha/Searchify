"""Synthetic, metadata-only discovery: no user folders or network required."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from searchify.cli.actions import PlanError, action_from_data, explicit_command
from searchify.cli.discovery import inspect_folder, locate_folder
from searchify.cli.location import DirectoryContext, folder_name, overview_request
from searchify.core.directory_discovery import DirectoryIndex


class DirectoryDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.cwd = self.base/'Searchify'; self.cwd.mkdir()
        self.index = DirectoryIndex(cwd=self.cwd, home=self.base, roots=[self.base])

    def test_current_location_and_name_are_available_without_registration(self):
        context = DirectoryContext(self.index)
        with redirect_stdout(io.StringIO()):
            data = context.prepare('i am right here at the path!', ())
        self.assertEqual(data['resolved_directory'], str(self.cwd))
        self.assertEqual(data['working_directory'], str(self.cwd))
        self.assertEqual(folder_name('Which file in my searchify folder is most important?'), 'searchify')
        self.assertTrue(overview_request('I am here', [{'request': 'most important file'}]))
        self.assertFalse(overview_request('hi', [{'request': 'most important file'}]))

    def test_duplicate_names_require_choice_and_cancel_does_not_guess(self):
        other = self.base/'other'/'Searchify'; other.mkdir(parents=True)
        context = DirectoryContext(self.index)
        with patch('builtins.input', return_value='2') as choose, redirect_stdout(io.StringIO()):
            data = context.prepare('inspect my searchify folder', ())
        choose.assert_called_once()
        self.assertIn(data['resolved_directory'], [str(other), str(self.cwd)])
        with patch('builtins.input', return_value=''), redirect_stdout(io.StringIO()), self.assertRaises(PlanError):
            context.prepare('inspect my searchify folder', ())

    def test_protected_paths_dependencies_and_symlinks_are_not_traversed(self):
        for name in ('.aws', '.ssh', 'node_modules', 'Library'):
            (self.base/name/'target').mkdir(parents=True)
        outside = self.base/'outside'; (outside/'target').mkdir(parents=True)
        (self.cwd/'shortcut').symlink_to(outside, target_is_directory=True)
        result = self.index.find('target', roots=[self.cwd])
        self.assertEqual(result.matches, ())
        result = self.index.find('target', roots=[self.base])
        self.assertEqual(result.matches, (outside/'target',))
        from searchify.core.directory_discovery import permitted
        self.assertFalse(permitted(self.cwd/'shortcut'/'target'))

    def test_exact_names_take_precedence_over_partial_matches(self):
        (self.base/'Searchify-backup').mkdir()
        self.assertEqual(self.index.find('searchify').matches, (self.cwd,))
        self.assertIn(self.cwd, self.index.find('search').matches)

    def test_limits_and_explicit_root_scope(self):
        for n in range(8):
            (self.cwd/f'level{n}'/'deep'/'target').mkdir(parents=True)
        result = self.index.find('target', max_dirs=2)
        self.assertLessEqual(result.visited, 2)
        self.assertTrue(result.limited)
        root = self.base/'unrelated'; root.mkdir()
        self.assertEqual(self.index.find('Searchify', roots=[root]).matches, ())
        self.assertEqual(self.index.find('target', seconds=0).visited, 0)
        with self.assertRaises(ValueError):
            self.index.find('target', depth=100)

    def test_listing_cache_is_bounded_and_revalidates_removed_matches(self):
        target = self.cwd/'target'; target.mkdir()
        self.assertIn(target, self.index.find('target').matches)
        target.rmdir()
        self.assertNotIn(target, self.index.find('target').matches)
        self.assertLessEqual(len(self.index.cache), 2000)

    def test_discovery_and_overview_never_read_file_contents(self):
        (self.cwd/'README.md').write_text('SYNTHETIC_CONTENT_CANARY_12345')
        (self.cwd/'.env').write_text('SYNTHETIC_SECRET_12345')
        (self.cwd/'credentials.json').write_text('SYNTHETIC_SECRET_12345')
        with patch.object(Path, 'read_text', side_effect=AssertionError('File read')), \
             patch.object(Path, 'read_bytes', side_effect=AssertionError('File read')), \
             patch('builtins.open', side_effect=AssertionError('File read')), \
             redirect_stdout(io.StringIO()) as stream:
            self.index.find('Searchify')
            self.assertEqual(inspect_folder(SimpleNamespace(directory=str(self.cwd), limit=30)), 0)
        text = stream.getvalue()
        self.assertIn('README.md', text)
        self.assertIn('conventional starting point', text)
        self.assertNotIn('SYNTHETIC_CONTENT', text)
        self.assertNotIn('.env', text)
        self.assertNotIn('credentials.json', text)

    def test_relative_actions_and_native_commands_use_existing_dispatcher(self):
        context = DirectoryContext(self.index)
        action = context.resolve_action(action_from_data('inspect_folder', {'directory': 'here'}), ())
        self.assertEqual(action.get('directory'), str(self.cwd))
        self.assertEqual(explicit_command('searchify inspect').action.name, 'inspect_folder')
        self.assertEqual(explicit_command('searchify locate Searchify --depth 2').action.get('depth'), 2)
        with patch('searchify.cli.discovery.DirectoryIndex', return_value=self.index), redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(locate_folder(SimpleNamespace(name='Searchify', root=str(self.base), depth=3)), 0)
        self.assertIn(str(self.cwd), stream.getvalue())
        self.assertIn('not a whole-computer inventory', stream.getvalue())
