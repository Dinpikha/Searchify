"""Deterministic persistence checks shared by offline and disposable live tests."""
import json


def assert_no_canaries(case, canaries, value):
    encoded = value if isinstance(value, bytes) else json.dumps(value).encode()
    case.assertFalse(any(marker.encode() in encoded for marker in canaries),
                     'Source canary persisted in a prohibited location.')


def audit_local(case, registry, reports, canaries):
    with registry.connection() as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        case.assertNotIn('file_search', tables, 'Legacy content FTS cache survived processing.')
        assert_no_canaries(case, canaries, '\n'.join(connection.iterdump()).encode())
    for path in registry.path.parent.glob(registry.path.name + '*'):
        if path.is_file():
            assert_no_canaries(case, canaries, path.read_bytes())
    for path in reports.glob('*.json'):
        assert_no_canaries(case, canaries, json.loads(path.read_text()))


def audit_remote(case, client, owner, canaries):
    # Read all owner-scoped columns, including vector/JSON/provenance fields.
    for table in ('directories', 'files', 'file_summaries', 'file_summary_embeddings',
                  'file_chunks', 'file_embeddings', 'query_history', 'query_file_matches', 'index_jobs'):
        rows = client.table(table).select('*').eq('owner_id', owner).execute().data or []
        assert_no_canaries(case, canaries, rows)
        if table in ('file_chunks', 'file_embeddings'):
            case.assertEqual(rows, [], 'Historical raw-content tables must remain empty.')
