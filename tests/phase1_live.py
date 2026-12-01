"""Explicit disposable-stack canary acceptance and real retrieval benchmark.

Run with --live and SEARCHIFY_RUN_LIVE_E2E=1. Requires only test-stack variables
accepted by live_pipeline.live_configuration; never uses application credentials.
Models are local Ollama; canary tests replace only model HTTP with synthetic data.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
import uuid

from live_pipeline import live_configuration


def run(url, anon, service, output):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import httpx
    from supabase import create_client, ClientOptions
    from pipeline_support import PipelineWorkspace, FakeOllama
    from corpus import CorpusConfig, synthetic_corpus
    from privacy_support import audit_local, audit_remote
    from searchify.ai.ollama_client import OllamaClient
    from searchify.config.settings import settings
    from searchify.evaluation.benchmark import evaluate
    from searchify.services.sync_service import SyncService
    from searchify.core.file_registry import FileRegistry

    result = {'status': 'execution_failed', 'canary_scenarios': [], 'cleanup': 'not started'}
    owners = []; clients = []
    creation_uncertain = False
    run_id = uuid.uuid4().hex
    case = unittest.TestCase()
    with ExitStack() as stack:
        def client(key):
            transport = stack.enter_context(httpx.Client(trust_env=False, follow_redirects=False, timeout=30))
            return create_client(url, key, options=ClientOptions(persist_session=False, auto_refresh_token=False, httpx_client=transport))
        admin = client(service)
        try:
            # Every record belongs to a freshly generated, test-only account.
            email = 'searchify-phase1-' + run_id + '@example.invalid'
            password = secrets.token_urlsafe(36)
            creation_uncertain = True
            owner = admin.auth.admin.create_user({'email': email, 'password': password, 'email_confirm': True,
                'user_metadata': {'searchify_phase1_run': run_id}}).user.id
            owners.append(owner)
            creation_uncertain = False
            authenticated = client(anon); clients.append(authenticated)
            login = authenticated.auth.sign_in_with_password({'email': email, 'password': password})
            del password
            case.assertEqual(login.user.id, owner)
            for failure in ('success', 'embedding', 'echo', 'persistence'):
                with synthetic_corpus(CorpusConfig(seed=42, files_per_group=10, include_size_boundaries=False)) as corpus:
                    http = FakeOllama(); local = OllamaClient(retries=0); local.opener = http
                    w = PipelineWorkspace(authenticated, owner, local)
                    try:
                        w.root = corpus.root; w.canaries = list(corpus.canaries); w.audit.canaries = w.canaries
                        w.register_and_index()
                        if failure == 'embedding':
                            http.fail_embedding_for = 'weather'
                        if failure == 'echo':
                            w.summarizer.summarize = lambda content, filename: next(marker for marker in corpus.canaries if marker in content)
                        if failure == 'persistence':
                            # Intercept a real repository write once, before transmission.
                            original = w.summaries.save_embedding
                            def fail_once(*args, **kwargs):
                                w.summaries.save_embedding = original
                                raise RuntimeError('SYNTHETIC_PERSISTENCE_FAILURE')
                            w.summaries.save_embedding = fail_once
                        first = w.sync.sync()
                        case.assertGreater(first['completed'] if failure == 'success' else first['failed'], 0)
                        if failure == 'echo':
                            case.assertTrue(all(row['error']['stage'] == 'summarization'
                                for row in first['report']['outcomes'] if row['outcome'] == 'failed'))
                        audit_local(case, w.registry, w.base/'reports', corpus.canaries)
                        audit_remote(case, authenticated, owner, corpus.canaries)
                        if failure != 'success':
                            from searchify.ai.summarizer import Summarizer
                            w.summarizer.summarize = Summarizer(local).summarize
                            http.fail_embedding_for = None
                            case.assertEqual(w.sync.sync(retry_failed=True, retry_permanent=True)['failed'], 0)
                        audit_remote(case, authenticated, owner, corpus.canaries)
                        result['canary_scenarios'].append({'scenario': failure, 'status': 'passed'})
                    finally:
                        for error in http.errors:
                            error.close()
                        w.close()
                        # Only remove this scenario's synthetic root, not another run's rows.
                        authenticated.table('directories').delete().eq('owner_id', owner).eq('path', str(corpus.root)).execute()
            # Curated descriptions + real summary/query embeddings + real pgvector RPC.
            # This evaluates retrieval, not nondeterministic model summarization quality.
            dataset = json.loads((Path(__file__).resolve().parents[1]/'searchify/evaluation/dataset.json').read_text())
            local = OllamaClient(); local.check_available()
            with tempfile.TemporaryDirectory(prefix='searchify-evaluation-') as temporary:
                root = Path(temporary).resolve(); source = root/'sources'; source.mkdir()
                descriptions = {}
                for file in dataset['files']:
                    path = source/file['filename']; path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(file['content'])
                    descriptions[path.name] = file['summary']
                from pipeline_support import repositories
                from searchify.ai.embeddings import Embeddings
                from searchify.intelligence.embeddings import QueryEmbeddings
                from searchify.retrieval.semantic_search import SemanticSearch
                from searchify.services.search_service import SearchService
                registry = FileRegistry(root/'metadata.db'); registry.register(source)
                files, summaries = repositories(authenticated, owner, registry.path)
                class CuratedDescriptions:
                    model_name = 'synthetic-curated-descriptions-v1'
                    def summarize(self, content, filename):
                        return descriptions[filename]
                sync = SyncService(db_path=registry.path, files=files, summaries=summaries,
                    summarizer=CuratedDescriptions(), embeddings=Embeddings(local), reports_dir=root/'reports')
                case.assertEqual(sync.sync()['completed'], len(dataset['files']))
                directory = next(row for row in files.list_directories() if row['path'] == str(source))
                remote = {row['relative_path']: row['id'] for row in files.list_files(directory['id'])}
                ids = {file['id']: remote[file['filename']] for file in dataset['files']}
                search = SearchService(QueryEmbeddings(local), SemanticSearch(summaries))
                benchmark = evaluate(search, dataset, ids, k=3)
                import importlib.metadata
                import platform
                from urllib.request import Request
                with local.opener.open(Request(local.host+'/api/tags'), timeout=5) as response:
                    model_inventory = json.load(response)['models']
                with local.opener.open(Request(local.host+'/api/version'), timeout=5) as response:
                    runtime_version = json.load(response)['version']
                benchmark['configuration'].update(
                    python_version=platform.python_version(),
                    supabase_sdk_version=importlib.metadata.version('supabase'),
                    ollama_version=runtime_version,
                    embedding_model_digest=next(row['digest'] for row in model_inventory if row['name'] == settings.EMBEDDING_MODEL),
                    persistence='disposable Supabase PostgreSQL / pgvector',
                    summaries='fixed synthetic descriptions v1; actual SummaryService persistence',
                    ai_policy='local-only', database_migrations=sorted(path.name for path in (Path(__file__).resolve().parents[1]/'supabase/migrations').glob('*.sql')))
                # Repeat real retrieval to establish ranking/metric repeatability.
                repeated = evaluate(search, dataset, ids, k=3)
                case.assertEqual(benchmark['metrics'], repeated['metrics'])
                case.assertEqual(benchmark.get('queries'), repeated.get('queries'))
                benchmark['repeatability_verified'] = True
                Path(output).write_text(json.dumps(benchmark, indent=2)+'\n')
                result['benchmark_status'] = benchmark['status']
                result['status'] = 'passed' if benchmark['status'] == 'passed' else benchmark['status']
        except Exception as error:
            result['error_type'] = type(error).__name__
        finally:
            cleanup_errors = []
            for authenticated in clients:
                try:
                    authenticated.auth.sign_out()
                except Exception:
                    cleanup_errors.append('test session cleanup failed')
            for owner in owners:
                try:
                    admin.auth.admin.delete_user(owner)
                    for table in ('directories', 'files', 'file_summaries', 'file_summary_embeddings', 'file_chunks', 'file_embeddings'):
                        case.assertEqual(admin.table(table).select('owner_id').eq('owner_id', owner).execute().data, [])
                except Exception:
                    cleanup_errors.append('test-owned row cleanup failed')
            if creation_uncertain:
                cleanup_errors.append('test user creation response uncertain; inspect run marker ' + run_id)
            result['cleanup'] = 'passed' if not cleanup_errors else 'failed'
            if cleanup_errors:
                result['status'] = 'execution_failed'
                result['cleanup_errors'] = cleanup_errors
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--output', default='docs/phase1-evaluation-baseline.json')
    args = parser.parse_args()
    try:
        config = live_configuration(os.environ, args.live)
        result = run(*config, args.output)
    except Exception as error:
        result = {'status': 'execution_failed', 'error_type': type(error).__name__}
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
