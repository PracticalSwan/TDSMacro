"""Focused recovery contract tests for the Gems + placed tower objective."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from test_control import FakeOS
from tds_auto import recovery
from tds_auto.registry import STRATEGY_PROFILES


class PlacementObjectiveRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.platform = FakeOS()
        hidden = patch.object(recovery, 'client_window_hidden', return_value=False)
        hidden.start()
        self.addCleanup(hidden.stop)

    def test_objective_success_signal_is_placement_cycles_not_numeric_xp(self):
        strategy = STRATEGY_PROFILES['hardcore_gems_xp']
        totals = {'wins': 2, 'gem_cycles': 3, 'gems_total': 411,
                  'xp_reward_cycles': 2, 'xp_placement_cycles': 0}
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems_and_placement'), 0)
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems'), 3)
        totals['xp_placement_cycles'] = 1
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems_and_placement'), 1)

    def test_gem_only_deferral_does_not_reset_the_placement_streak(self):
        strategy = STRATEGY_PROFILES['hardcore_gems_xp']
        attempts = []
        restarts = []

        def attempt(path, control, totals):
            attempts.append(path)
            totals['gem_cycles'] += 1
            totals['gems_total'] += 137
            return {'status': 'stopped', 'stop_kind': 'failure',
                    'reason': 'The optional tower was safely deferred.'}

        result = recovery.supervise(self.path, self.platform, None,
                                    strategy_id=strategy.engine_id,
                                    strategy_profile=strategy,
                                    objective='gems_and_placement', attempt=attempt,
                                    restart=lambda *args: restarts.append(1),
                                    locate=lambda: self.platform.window, max_recoveries=1)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(restarts, [1])
        self.assertEqual((result['gem_cycles'], result['gems_total']), (2, 274))
        self.assertIn('Gems + placed tower cycle', result['reason'])


if __name__ == '__main__':
    unittest.main()
