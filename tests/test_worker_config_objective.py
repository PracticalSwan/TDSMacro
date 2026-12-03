"""Focused worker-boundary tests for the Gems + placed tower objective."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import run_config
from tds_auto.registry import OPTIONAL_TOWERS


class WorkerPlacementObjectiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'run.json'

    def load(self, config):
        self.path.write_text(config.to_json(), encoding='utf-8')
        load = getattr(run_config, 'load_worker_config', None)
        self.assertTrue(callable(load), 'worker-boundary configuration validation is required')
        return load(self.path, config.config_hash, root=ROOT)

    def leg(self, objective='gems_and_placement', **changes):
        return {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
                'optional_tower_key': 'enforcer', 'optional_tower_revision': 1,
                'objective': objective, **changes}

    def test_single_placement_worker_accepts_qualified_enforcer_without_xp_flag(self):
        self.assertTrue(OPTIONAL_TOWERS['enforcer'].qualified)
        self.assertFalse(OPTIONAL_TOWERS['enforcer'].xp_qualified)
        config = run_config.RunConfig.from_dict(
            {'version': 1, 'legs': [self.leg()]}, root=ROOT)
        loaded, profile = self.load(config)
        self.assertEqual(loaded, config)
        self.assertEqual(loaded.legs[0].objective, 'gems_and_placement')
        self.assertEqual(profile.key, 'hardcore_gems_xp')

    def test_retired_xp_objective_is_rejected_before_native_input(self):
        with self.assertRaisesRegex(ValueError, 'retired.*Select.*Gems \\+ placed tower'):
            run_config.RunConfig.from_dict(
                {'version': 1, 'legs': [self.leg('gems_and_tower_xp')]}, root=ROOT)

    def test_unqualified_tower_is_rejected_for_the_placement_objective(self):
        with self.assertRaisesRegex(ValueError, 'not yet qualified'):
            run_config.RunConfig.from_dict(
                {'version': 1, 'legs': [self.leg(optional_tower_key='juggernaut')]},
                root=ROOT)

    def test_slot4_rotation_gate_stays_blocked(self):
        config = run_config.RunConfig.from_dict(
            {'version': 1, 'mode': 'rotation', 'manual_loadout_changes': True,
             'legs': [self.leg()]}, root=ROOT)
        with self.assertRaisesRegex(ValueError, 'Slot-4 rotation requires native qualification'):
            self.load(config)


if __name__ == '__main__':
    unittest.main()
