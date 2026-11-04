"""Run the real app, observing final responses without changing generation rules."""
from pathlib import Path
import json
import runpy
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
LOCAL = ROOT / '_local' / 'verification' / '2026-11-04_41407f3_재검수'
LOCAL.mkdir(parents=True, exist_ok=True)
LOG = LOCAL / 'final_responses.jsonl'

def record(event, **data):
    with LOG.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'event': event, 'time': time.time(), **data}, ensure_ascii=False) + '\n')

from backend.services import orchestrator
original = orchestrator.process_chat_message

async def observed(*args, **kwargs):
    start = time.monotonic()
    result = await original(*args, **kwargs)
    record('response', question=kwargs.get('message', args[0] if args else ''),
           elapsed=round(time.monotonic() - start, 3), response=result)
    return result

orchestrator.process_chat_message = observed
record('start', revision='41407f3 + review fixes')
runpy.run_path(str(ROOT / 'main.py'), run_name='__main__')
