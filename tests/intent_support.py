"""Synthetic semantic-model responses shared by planner tests."""
import json


def meaning(goal, kind, reference='none', value=None, *, information='none', scope=None,
            request_type='question', number=None, question=None):
    subject = {'kind': kind, 'reference': reference}
    if value is not None:
        subject['value'] = value
    if number is not None:
        subject['number'] = number
    result = {'request_type': request_type, 'goal': goal, 'subject': subject,
              'information_needed': [information] if isinstance(information, str) else information}
    if scope is not None:
        result['scope'] = scope
    if question is not None:
        result['question'] = question
    return result


def response(value):
    return {'done': True, 'response': json.dumps(value)}


CURRENT = {'kind': 'directory', 'reference': 'current'}
