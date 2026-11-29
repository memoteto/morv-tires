"""Replay the exact previously crashing shard without modifying any test assertions."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.ci_shards import TrackingResult

ids = json.loads(Path(__file__).with_name('w1_replay_ids.json').read_text())
assert len(ids) == 339 and len(set(ids)) == 339
suite = unittest.defaultTestLoader.loadTestsFromNames(ids)
result = unittest.TextTestRunner(verbosity=2, resultclass=TrackingResult).run(suite)
complete = result.started == ids and result.testsRun == 339
Path('w1-replay-result.json').write_text(json.dumps({
    'started_ids': result.started, 'expected_ids': ids,
    'success': result.wasSuccessful() and complete,
}))
sys.stdout.flush()
sys.stderr.flush()
os._exit(0 if result.wasSuccessful() and complete else 1)
