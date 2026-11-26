"""Capture one Groq draft against a saved public-data snapshot.

Requires explicit --live. Writes the exact evidence, sent messages, raw draft,
validation findings and final answer together. Never records request headers or
environment values; never changes the production response contract. Existing
reports cannot be overwritten. No financial-data endpoints are called.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_saved_turn(source: Path, index: int) -> dict:
    records = [json.loads(line) for line in source.read_text(encoding='utf-8').splitlines()
               if line.strip()]
    saved = records[index]
    if not saved.get('question') or not (saved.get('response') or {}).get('result'):
        raise ValueError('Selected record must contain a question and response.result')
    return saved


class OneRequestCapture:
    """Reserve the attempt before I/O, so even a timeout cannot spend twice."""

    def __init__(self, post):
        self.post = post
        self.attempts: list[dict] = []
        self.blocked: list[str] = []

    async def __call__(self, client, *args, **kwargs):
        payload = kwargs.get('json') or {}
        if self.attempts:
            self.blocked.append(payload.get('model', 'unknown'))
            raise RuntimeError('Probe external request budget exhausted')
        entry = {'model': payload.get('model'), 'messages': payload.get('messages'),
                 'temperature': payload.get('temperature'),
                 'maxTokens': payload.get('max_tokens')}
        self.attempts.append(entry)
        try:
            response = await self.post(client, *args, **kwargs)
            entry['status'] = response.status_code
            if response.status_code == 200:
                data = response.json()
                choice = (data.get('choices') or [{}])[0]
                entry['draft'] = (choice.get('message') or {}).get('content', '')
                entry['finishReason'] = choice.get('finish_reason')
                entry['usage'] = data.get('usage')
            return response
        except Exception as exc:
            entry['errorType'] = type(exc).__name__
            raise


async def run(args):
    if not args.live:
        raise ValueError('Explicit live authorization is required')
    # Validate input and reserve the destination before any external request.
    saved = load_saved_turn(args.source, args.record_index)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as output:
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')
        import httpx
        from backend.llm import groq_engine
        from backend.llm.groq_engine import generate_groq_response
        from backend.llm.answer_validation import validate_generated_answer
        from backend.services.chat.orchestrator import (
            synthesize_dynamic_financial_answer, verify_and_refine_answer,
        )
        if not groq_engine.HAS_HTTPX:
            raise RuntimeError('This probe captures httpx only; urllib inference is disabled')
        evidence, question = saved['response']['result'], saved['question']
        capture = OneRequestCapture(httpx.AsyncClient.post)

        async def observed(client, *a, **kw):
            return await capture(client, *a, **kw)

        start = time.monotonic()
        with patch.object(httpx.AsyncClient, 'post', observed):
            generated = await generate_groq_response(question, args.intent, False, evidence, history=[])
        accepted = (generated or {}).get('text')
        final = accepted or synthesize_dynamic_financial_answer(question, args.intent, False, evidence)
        final = verify_and_refine_answer(final, question, args.intent, evidence)
        for attempt in capture.attempts:
            if attempt.get('draft'):
                attempt['validationFindings'] = validate_generated_answer(attempt['draft'], evidence)
        report = {
            'checkedAt': datetime.now(timezone(timedelta(hours=9))).isoformat(),
            'method': 'Real Groq with saved evidence; no new financial API calls; empty history',
            'source': str(args.source.resolve()), 'sourceRecordIndex': args.record_index,
            'savedResultId': evidence.get('id') or evidence.get('resultId'),
            'question': question, 'intent': args.intent, 'evidence': evidence,
            'elapsedSeconds': round(time.monotonic() - start, 3),
            'externalRequestBudget': 1, 'attempts': capture.attempts,
            'blockedForBudget': capture.blocked, 'generation': generated,
            # Do not certify a rewritten/calculated answer as the raw model draft.
            'finalMode': final_answer_mode(accepted, final),
            'postprocessChangedAcceptedDraft': bool(accepted and accepted != final),
            'finalAnswer': final,
        }
        output.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'file': str(args.output), 'attemptCount': len(capture.attempts),
                      'generationMode': (generated or {}).get('mode'),
                      'finalMode': report['finalMode'],
                      'validationFindings': (generated or {}).get('validationErrors', []),
                      'elapsedSeconds': report['elapsedSeconds'], 'answer': final}, ensure_ascii=False))


def final_answer_mode(accepted: str | None, final: str) -> str:
    if not accepted:
        return 'rule_based'
    return 'groq' if accepted == final else 'postprocessed'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--record-index', required=True, type=int)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--intent', default='analyze')
    args = parser.parse_args()
    if not args.live:
        parser.error('--live is required to permit the one external request')
    asyncio.run(run(args))
