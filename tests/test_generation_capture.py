import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from scripts.verify_saved_generation import OneRequestCapture, final_answer_mode, load_saved_turn, run


class CaptureTests(unittest.TestCase):
    def test_postprocessed_answer_is_not_certified_as_raw_groq(self):
        self.assertEqual(final_answer_mode('model draft', 'calculated answer'), 'postprocessed')
        self.assertEqual(final_answer_mode('same text', 'same text'), 'groq')
        self.assertEqual(final_answer_mode(None, 'fallback'), 'rule_based')

    def test_programmatic_run_requires_live_and_existing_output_is_preserved(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'source.jsonl', Path(directory) / 'report.json'
            source.write_text(json.dumps({'question': 'q', 'response': {'result': {'id': 'r'}}}), encoding='utf-8')
            output.write_text('previous proof', encoding='utf-8')
            args = SimpleNamespace(live=False, source=source, output=output, record_index=0)
            with self.assertRaises(ValueError):
                asyncio.run(run(args))
            args.live = True
            with self.assertRaises(FileExistsError):
                asyncio.run(run(args))
            self.assertEqual(output.read_text(encoding='utf-8'), 'previous proof')

    def test_timeout_still_reserves_budget_without_logging_headers(self):
        calls = []

        async def timeout(client, *args, **kwargs):
            calls.append(1)
            raise TimeoutError('private exception detail')

        async def scenario():
            capture = OneRequestCapture(timeout)
            for model in ('first', 'second'):
                with self.assertRaises((TimeoutError, RuntimeError)):
                    await capture(None, headers={'Authorization': 'secret'}, json={'model': model})
            self.assertEqual(len(calls), 1)
            self.assertEqual(capture.blocked, ['second'])
            self.assertEqual(capture.attempts[0]['errorType'], 'TimeoutError')
            self.assertNotIn('secret', json.dumps(capture.attempts))
            self.assertNotIn('private exception', json.dumps(capture.attempts))
        asyncio.run(scenario())

    def test_success_keeps_draft_and_exact_messages(self):
        class Response:
            status_code = 200

            def json(self):
                return {'choices': [{'message': {'content': 'raw rejected draft'},
                                     'finish_reason': 'stop'}], 'usage': {'total_tokens': 10}}

        async def post(client, *args, **kwargs):
            return Response()

        async def scenario():
            capture = OneRequestCapture(post)
            messages = [{'role': 'user', 'content': 'public evidence prompt'}]
            await capture(None, json={'model': 'test', 'messages': messages},
                          headers={'Authorization': 'secret'})
            self.assertEqual(capture.attempts[0]['messages'], messages)
            self.assertEqual(capture.attempts[0]['draft'], 'raw rejected draft')
            self.assertNotIn('secret', json.dumps(capture.attempts))
        asyncio.run(scenario())

    def test_record_selection_requires_evidence_and_preserves_question(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'saved.jsonl'
            good = {'question': 'question untouched', 'response': {'result': {'id': 'saved'}}}
            path.write_text(json.dumps(good) + '\n' + json.dumps({'event': 'start'}), encoding='utf-8')
            self.assertEqual(load_saved_turn(path, 0), good)
            with self.assertRaises(ValueError):
                load_saved_turn(path, 1)


if __name__ == '__main__':
    unittest.main()
