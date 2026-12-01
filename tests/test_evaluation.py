"""Metric correctness and execution failure separation through SearchService."""
import unittest
from unittest.mock import Mock

from searchify.evaluation.benchmark import evaluate
from searchify.services.search_service import SearchService


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.dataset = {'version': 1, 'files': [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}],
                        'queries': [{'id': 'q', 'text': 'Synthetic question', 'relevant': ['b', 'c']}]}
        self.ids = {'a': 'db-a', 'b': 'db-b', 'c': 'db-c'}
        self.embeddings = Mock(model_name='synthetic-local-model')
        self.embeddings.embed.return_value = [1.0] + [0.0]*767
        self.retrieval = Mock()
        self.retrieval.search.return_value = [{'file_id': 'db-a'}, {'file_id': 'db-b'}]
        self.search = SearchService(self.embeddings, self.retrieval)

    def test_hand_calculated_metrics_and_actual_service_delegation(self):
        result = evaluate(self.search, self.dataset, self.ids, k=2)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['metrics'], {'precision_at_k': 0.5, 'recall_at_k': 0.5, 'mrr': 0.5})
        self.embeddings.embed.assert_called_once_with('Synthetic question')
        self.retrieval.search.assert_called_once_with(self.embeddings.embed.return_value, limit=2, model_name='synthetic-local-model')
        self.assertEqual(evaluate(self.search, self.dataset, self.ids, k=2), result)

    def test_quality_failure_differs_from_execution_failure(self):
        self.dataset['thresholds'] = {'recall_at_k': 1.0}
        self.assertEqual(evaluate(self.search, self.dataset, self.ids, 2)['status'], 'evaluation_failed')
        self.retrieval.search.side_effect = ConnectionError('SYNTHETIC_PRIVATE_PROVIDER_DETAILS')
        report = evaluate(self.search, self.dataset, self.ids, 2)
        self.assertEqual(report['status'], 'execution_failed')
        self.assertIsNone(report['metrics'])
        self.assertNotIn('SYNTHETIC_PRIVATE_PROVIDER_DETAILS', str(report))

    def test_empty_results_duplicate_ids_and_invalid_labels(self):
        self.retrieval.search.return_value = []
        self.assertEqual(evaluate(self.search, self.dataset, self.ids, 3)['metrics'],
                         {'precision_at_k': 0, 'recall_at_k': 0, 'mrr': 0})
        self.retrieval.search.return_value = [{'file_id': 'db-a'}]*2
        self.assertEqual(evaluate(self.search, self.dataset, self.ids, 2)['status'], 'execution_failed')
        self.assertEqual(evaluate(self.search, self.dataset, {'a': 'db-a'}, 2)['status'], 'execution_failed')
        self.dataset['queries'][0]['relevant'] = []
        self.assertEqual(evaluate(self.search, self.dataset, self.ids, 2)['status'], 'execution_failed')
