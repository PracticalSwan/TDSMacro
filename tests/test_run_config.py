"""Untrusted run preferences must never silently change a strategy."""
from dataclasses import FrozenInstanceError
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import run_config


def golden(**changes):
    return {'strategy_key': 'golden_scout_ten', 'strategy_revision': 1, **changes}


def hardcore(**changes):
    return {'strategy_key': 'hardcore_gems_three', 'strategy_revision': 1, **changes}


class RunConfigTests(unittest.TestCase):
    def config_type(self):
        cls = getattr(run_config, 'RunConfig', None)
        self.assertTrue(callable(cls), 'a versioned run configuration is required')
        return cls

    def parse(self, data):
        return self.config_type().from_dict(data, root=ROOT)

    def test_round_trip_preserves_ordered_rotation_and_frozen_options(self):
        source = {'version': 1, 'mode': 'rotation', 'repeat': True,
                  'auto_recover': True,
                  'legs': [golden(successful_runs=5, preset_name='Golden'),
                           hardcore(successful_runs=3, preset_name='Gems')]}
        config = self.parse(source)
        self.assertEqual([leg.strategy_key for leg in config.legs],
                         ['golden_scout_ten', 'hardcore_gems_three'])
        self.assertEqual([leg.successful_runs for leg in config.legs], [5, 3])
        self.assertEqual([leg.objective for leg in config.legs], ['victory', 'gems'])
        self.assertEqual(config, self.config_type().from_json(config.to_json(), root=ROOT))
        reordered = json.loads(json.dumps(source, sort_keys=True))
        self.assertEqual(config.config_hash, self.parse(reordered).config_hash)
        with self.assertRaises(FrozenInstanceError):
            config.legs[0].successful_runs = 6

    def test_unknown_stale_and_malformed_values_are_rejected(self):
        invalid = [
            {'version': True, 'legs': [golden()]},
            {'version': 2, 'legs': [golden()]},
            {'version': 1, 'legs': []},
            {'version': 1, 'mode': 'unknown', 'legs': [golden()]},
            {'version': 1, 'legs': [golden(strategy_key='unknown')]},
            {'version': 1, 'legs': [golden(strategy_revision=2)]},
            {'version': 1, 'legs': [golden(strategy_revision=True)]},
            {'version': 1, 'legs': [golden(successful_runs=0)]},
            {'version': 1, 'legs': [golden(successful_runs=101)]},
            {'version': 1, 'legs': [golden(successful_runs=True)]},
            {'version': 1, 'legs': [golden(unrecognized=True)]},
            {'version': 1, 'legs': [golden()], 'unknown': True},
            {'version': 1, 'legs': [golden()], 'auto_recover': 1},
            {'version': 1, 'mode': 'single', 'repeat': True, 'legs': [golden()]},
            {'version': 1, 'mode': 'single', 'legs': [golden(), hardcore()]},
        ]
        for source in invalid:
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.parse(source)

    def test_ticket_option_is_explicit_and_hardcore_cannot_request_it(self):
        config = self.parse({'version': 1, 'legs': [golden()]})
        self.assertFalse(config.legs[0].use_time_scale_tickets)
        opted = self.parse({'version': 1, 'legs': [golden(use_time_scale_tickets=True)]})
        self.assertTrue(opted.legs[0].use_time_scale_tickets)
        with self.assertRaises(ValueError):
            self.parse({'version': 1, 'legs': [hardcore(use_time_scale_tickets=True)]})
        with self.assertRaises(ValueError):
            self.parse({'version': 1, 'legs': [golden(use_time_scale_tickets=1)]})

    def test_unqualified_optional_towers_and_wrong_objectives_are_rejected(self):
        invalid_legs = [
            golden(optional_tower_key='juggernaut', optional_tower_revision=1),
            hardcore(objective='victory'),
            golden(objective='gems'),
            {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1},
            {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
             'optional_tower_key': 'juggernaut', 'optional_tower_revision': 1},
        ]
        for leg in invalid_legs:
            with self.subTest(leg=leg), self.assertRaises(ValueError):
                self.parse({'version': 1, 'legs': [leg]})

    def test_placement_objective_uses_ordinary_profile_qualification(self):
        from tds_auto.registry import OPTIONAL_TOWERS
        self.assertTrue(OPTIONAL_TOWERS['enforcer'].qualified)
        self.assertFalse(OPTIONAL_TOWERS['enforcer'].xp_qualified)
        leg = {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
               'optional_tower_key': 'enforcer', 'optional_tower_revision': 1,
               'objective': 'gems_and_placement'}
        config = self.parse({'version': 1, 'legs': [leg]})
        self.assertEqual(config.legs[0].objective, 'gems_and_placement')
        self.assertIs(config.validate(root=ROOT), config)

    def test_default_gems_objective_accepts_a_qualified_deferred_profile(self):
        leg = {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
               'optional_tower_key': 'enforcer', 'optional_tower_revision': 1}
        config = self.parse({'version': 1, 'legs': [leg]})
        self.assertEqual(config.legs[0].objective, 'gems')

    def test_retired_numeric_xp_objective_requires_explicit_reselection(self):
        leg = {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
               'optional_tower_key': 'enforcer', 'optional_tower_revision': 1,
               'objective': 'gems_and_tower_xp'}
        with self.assertRaisesRegex(ValueError, 'retired.*Select.*Gems \\+ placed tower'):
            self.parse({'version': 1, 'legs': [leg]})

    def test_placement_objective_still_requires_a_qualified_profile(self):
        leg = {'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
               'optional_tower_key': 'juggernaut', 'optional_tower_revision': 1,
               'objective': 'gems_and_placement'}
        with self.assertRaisesRegex(ValueError, 'not yet qualified'):
            self.parse({'version': 1, 'legs': [leg]})

    def test_duplicate_json_keys_and_invalid_preset_names_are_rejected(self):
        cls = self.config_type()
        with self.assertRaises(ValueError):
            cls.from_json('{"version":1,"version":1,"legs":[]}', root=ROOT)
        for name in ('', '  Golden', 'Golden\nOther', 'x' * 65):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.parse({'version': 1, 'legs': [golden(preset_name=name)]})

    def test_legacy_golden_requires_exact_profile_and_never_defaults_to_ten(self):
        cls = self.config_type()
        old = {'strategy_id': 'golden_scout',
               'profile_name': 'dead_ahead_vertical_nine_v4.json', 'auto_recover': False}
        with self.assertRaisesRegex(ValueError, 'retired.*Select a supported strategy'):
            cls.from_legacy(old, root=ROOT)
        with self.assertRaisesRegex(ValueError, 'retired.*Select a supported strategy'):
            self.parse({'version': 1, 'legs': [golden(strategy_key='golden_scout_nine')]})
        old['profile_name'] = 'dead_ahead_vertical_ten_v031_v2202_trial.json'
        migrated = cls.from_legacy(old, root=ROOT)
        self.assertEqual(migrated.legs[0].strategy_key, 'golden_scout_ten')
        self.assertFalse(migrated.auto_recover)
        with self.assertRaises(ValueError):
            cls.from_legacy({'strategy_id': 'golden_scout'}, root=ROOT)


if __name__ == '__main__':
    unittest.main()
