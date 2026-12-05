"""Local runtime adapter. Durable desired state in PostgreSQL, atomic graph writes.

Run --once for recovery/acceptance or without arguments for polling every 60s.
No credentials or customer payloads are logged. Windows file lock prevents overlap.
"""
import argparse
import json
import msvcrt
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
API = 'lumiere-rebuild-test-business-api-1'
AI = 'lumiere-rebuild-test-ai-api-1'


def invoke(container, arguments, data=None):
    result = subprocess.run(['docker', 'exec', '-i', container, 'python', '-B', *arguments],
                            input=data, capture_output=True, encoding='utf-8', timeout=120)
    if result.returncode:
        raise RuntimeError('Worker stage failed: ' + arguments[-1])
    return result.stdout


def cycle():
    payload = invoke(API, ['atelier_tasks.py', 'reconcile'])
    entries = json.loads(payload)
    if entries:
        ack = invoke(AI, ['/srv/AI/knowledge_graph/customer_projection.py'], payload)
        invoke(API, ['atelier_tasks.py', 'ack'], ack)
    return len(entries)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    state = ROOT / '.local-tmp/atelier-phase31'
    state.mkdir(exist_ok=True)
    with (state / 'worker.lock').open('a+b') as handle:
        handle.seek(0)
        handle.write(b'0')
        handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        while True:
            try:
                count = cycle()
                status = {'ok': True, 'projected_profiles': count, 'unix_time': time.time()}
            except Exception as exc:
                status = {'ok': False, 'error_type': type(exc).__name__, 'unix_time': time.time()}
                if args.once:
                    raise
            (state / 'worker-status.json').write_text(json.dumps(status), encoding='utf-8')
            if args.once:
                print(json.dumps(status))
                return
            time.sleep(60)


if __name__ == '__main__':
    main()
