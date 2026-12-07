"""Exercise the hosted image's 6-K fixture natively, with the same assertions."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from tests.support.container import (ENV, HARNESS, ROOT, command_environment,
                                     assert_complete_six_k_result)


def test_native_six_k_fixture_publishes_complete_content_and_stops(tmp_path):
    state = tmp_path / 'fixture'
    env = {**command_environment(tmp_path), **ENV,
        'PYTHONPATH': os.pathsep.join((str(HARNESS), str(ROOT))),
        'FINBOT_TEST_SCENARIO': 'six_k', 'FINBOT_TEST_STATE': str(state),
        'FINBOT_TEST_FIXTURES': str(ROOT / 'tests/fixtures/sec_package')}
    with (tmp_path / 'stdout').open('w+') as stdout, (tmp_path / 'stderr').open('w+') as stderr:
        process = subprocess.Popen([sys.executable, '-m', 'finbot_ingestion.main'],
            env=env, cwd=ROOT, stdout=stdout, stderr=stderr)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                trace = state / 'trace.jsonl'
                if trace.exists() and any(json.loads(line).get('operation') == 'Publish'
                    for line in trace.read_text().splitlines() if line.endswith('}')):
                    break
                if process.poll() is not None:
                    break
                time.sleep(.05)
            else:
                raise AssertionError('native 6-K fixture did not publish within its time bound')
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            process.wait(timeout=15)
            stdout.seek(0); stderr.seek(0)
            output, errors = stdout.read(), stderr.read()
            assert process.returncode == 0, errors
            results = [json.loads(line.removeprefix('FINBOT_FIXTURE_RESULT='))
                for line in output.splitlines() if line.startswith('FINBOT_FIXTURE_RESULT=')]
            assert len(results) == 1, errors
            assert_complete_six_k_result(results[0])
            assert not Path(env['RUNTIME_HEALTH_PATH']).exists()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
