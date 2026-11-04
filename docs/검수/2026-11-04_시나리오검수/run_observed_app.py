"""Launch the unchanged app with diagnostic-only provider observations."""
from pathlib import Path
import json
import runpy
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
LOG = Path(__file__).with_name('provider_observations.jsonl')

def record(event, **values):
    with LOG.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'time': time.time(), 'event': event, **values}, ensure_ascii=False) + '\n')

import httpx
from backend.services import orchestrator
from backend.adapters import market_client

original_post = httpx.AsyncClient.post
async def observed_post(self, url, *args, **kwargs):
    response = await original_post(self, url, *args, **kwargs)
    if 'api.groq.com/' in str(url):
        record('groq_http', model=(kwargs.get('json') or {}).get('model'),
               status=response.status_code, retry_after=response.headers.get('retry-after'))
    return response
httpx.AsyncClient.post = observed_post

original_generate = orchestrator.generate_groq_response
async def observed_generate(*args, **kwargs):
    started = time.monotonic()
    result = await original_generate(*args, **kwargs)
    record('generation', question=kwargs.get('user_message'), intent=kwargs.get('intent'),
           elapsed_seconds=round(time.monotonic() - started, 3),
           engine='groq' if result else 'rule_fallback',
           model=result.get('model') if result else None,
           raw_answer=result.get('text') if result else None)
    return result
orchestrator.generate_groq_response = observed_generate

original_fetch = market_client._fetch_json_async
async def observed_fetch(url, *args, **kwargs):
    started = time.monotonic()
    value = await original_fetch(url, *args, **kwargs)
    record('market', url=url, returned=value is not None,
           elapsed_seconds=round(time.monotonic() - started, 3))
    return value
market_client._fetch_json_async = observed_fetch

record('diagnostic_start', root=str(ROOT))
runpy.run_path(str(ROOT / 'main.py'), run_name='__main__')
