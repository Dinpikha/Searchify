"""Opt-in real local-Ollama session smoke test; temporary synthetic workspace only.

Run with PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/intent_live.py
"""
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from searchify.config.settings import settings
from searchify.cli import session
from searchify.cli.location import DirectoryContext
from searchify.core.directory_discovery import DirectoryIndex
from searchify import indexer

def main():
    with TemporaryDirectory() as root, ExitStack() as stack:
        base = Path(root).resolve()
        cwd = base / 'Project'; cwd.mkdir()
        desktop = base / 'Desktop'; desktop.mkdir()
        (desktop / 'sample.py').write_text('# Synthetic fixture only\n')
        db = base / 'test.sqlite'
        config = replace(settings, LOCAL_DB_PATH=db, REPORTS_DIR=base/'reports',
                         REVIEWS_DIR=base/'reviews', PLANS_DIR=base/'plans',
                         SUPABASE_URL='', SUPABASE_KEY='', CLOUD_AI_ENABLED='false', SUMMARY_PROVIDER='ollama')
        for target, value in (
            ('searchify.config.settings.settings', config),
            ('searchify.cli.workspace.local_paths', lambda: (db, base/'reports')),
            ('searchify.cli.directories.local_paths', lambda: (db, base/'reports')),
            ('searchify.cli.output.is_interactive', lambda: True),
            ('searchify.cli.session.DirectoryContext', lambda: DirectoryContext(DirectoryIndex(cwd=cwd, home=base, roots=[base]))),
            ('searchify.cli.session._read_request', lambda: next(requests)),
            ('builtins.input', lambda prompt: 'y'),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.object(indexer, 'DB_PATH', db))
        requests = iter(('can you tell me about my Desktop directory?', 'can you tell me about the inspect command?', '/exit'))
        output = StringIO()
        with redirect_stdout(output):
            code = session.run(SimpleNamespace())
        text = output.getvalue()
        checks = {'exit_zero': code == 0, 'actual_synthetic_file_reported': 'sample.py' in text,
                  'real_path_present': str(desktop) in text, 'before_after_review': 'One level only' in text and 'Done.' in text,
                  'no_old_classification_error': 'That command explanation is not supported' not in text}
        print(checks)
        if not all(checks.values()):
            print(text)
            raise SystemExit(1)


if __name__ == '__main__':
    main()
