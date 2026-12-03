import json
"""The worker must reject stale or unqualified options before native input."""
from pathlib import Path
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from contextlib import redirect_stderr
from io import StringIO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import run_config


class WorkerConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'run.json'

    def load(self, config, *, expected_hash=None):
        load = getattr(run_config, 'load_worker_config', None)
        self.assertTrue(callable(load), 'worker-boundary configuration validation is required')
        self.path.write_text(config.to_json(), encoding='utf-8')
        return load(self.path, config.config_hash if expected_hash is None else expected_hash, root=ROOT)

    def config(self, key='golden_scout_ten', **leg_options):
        return run_config.RunConfig.from_dict({'version': 1, 'legs': [
            {'strategy_key': key, 'strategy_revision': 1, **leg_options}]}, root=ROOT)

    def test_exact_golden_profile_and_hash_are_bound_at_the_worker(self):
        config, profile = self.load(self.config())
        self.assertEqual(config.legs[0].strategy_key, 'golden_scout_ten')
        self.assertEqual(profile.engine_id, 'golden_scout')
        self.assertEqual(profile.profile_path, 'calibrations/dead_ahead_vertical_ten_v031_v2202_trial.json')

    def test_modified_configuration_or_invalid_digest_is_rejected(self):
        config = self.config()
        for digest in ('a' * 64, '', 'invalid', True):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                self.load(config, expected_hash=digest)

    def test_unqualified_ticket_and_preset_stop_before_gameplay(self):
        for config in (self.config(use_time_scale_tickets=True),
                       self.config(preset_name='Golden'), self.config(successful_runs=5)):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.load(config)

    def test_single_hardcore_loadout_keeps_its_exact_pinned_worker_profile(self):
        config, profile = self.load(self.config('hardcore_gems_three'))
        self.assertIsNone(config.legs[0].preset_name)
        self.assertEqual(profile.loadout, ('Boomerang', 'regular Crook Boss', 'Farm', '', ''))
        self.assertEqual(profile.profile_path, 'calibrations/wretched_front_hardcore_v2.json')

    def test_single_xp_worker_preserves_an_admitted_exact_slot4_profile(self):
        from tds_auto.registry import OPTIONAL_TOWERS
        from tds_auto.session import main

        tower = replace(OPTIONAL_TOWERS['golden_scout'], qualified=True)
        output = self.path.parent/'run'
        with patch('tds_auto.registry.OPTIONAL_TOWERS', {tower.key: tower}):
            config = self.config('hardcore_gems_xp', optional_tower_key=tower.key,
                                 optional_tower_revision=tower.revision)
            output.with_suffix('.run.json').write_text(config.to_json(), encoding='utf-8')
            with patch('tds_auto.session.WindowsOS'), patch('tds_auto.session._write_session_pointer'), \
                    patch('tds_auto.recovery.supervise', return_value={'status': 'result_verified'}) as supervise:
                self.assertEqual(main(['start', '--confirm-start', '--continuous', '--output', str(output),
                                       '--run-config-sha256', config.config_hash]), 0)
            self.assertIs(supervise.call_args.kwargs['optional_tower_profile'], tower)
            with self.assertRaisesRegex(ValueError, 'not qualified for the Tower XP objective'):
                xp_leg = replace(config.legs[0], objective='gems_and_tower_xp')
                self.load(replace(config, legs=(xp_leg,)))

    def test_worker_accepts_golden_rotation_and_rejects_unqualified_loadout_change(self):
        legs=[{'strategy_key':'golden_scout_ten','strategy_revision':1,'successful_runs':2},
              {'strategy_key':'golden_scout_ten','strategy_revision':1}]
        config=run_config.RunConfig.from_dict({'version':1,'mode':'rotation','legs':legs},root=ROOT)
        loaded,profile=self.load(config)
        self.assertEqual(loaded,config)
        self.assertEqual(profile.key,'golden_scout_ten')
        legs[1]={'strategy_key':'hardcore_gems_three','strategy_revision':1}
        config=run_config.RunConfig.from_dict({'version':1,'mode':'rotation','legs':legs},root=ROOT)
        with self.assertRaises(ValueError):
            self.load(config)
        opted_in = replace(config, manual_loadout_changes=True)
        loaded, profile = self.load(opted_in)
        self.assertEqual(loaded, opted_in)
        self.assertEqual(profile.key, 'golden_scout_ten')
        with self.assertRaisesRegex(ValueError, 'Preset switching requires positive'):
            self.load(replace(opted_in, legs=(replace(opted_in.legs[0], preset_name='Golden'),
                                            opted_in.legs[1])))

    def test_retired_cli_id_or_profile_is_rejected_before_native_hooks(self):
        from tds_auto import run, session

        cases = [
            (session, ['start', '--strategy', 'golden_scout_nine']),
            (session, ['start', '--profile', 'dead_ahead_vertical_nine_v4.json']),
            (run, ['--profile', 'dead_ahead_vertical_nine_v4.json', '--calibration-trial']),
        ]
        for module, options in cases:
            with self.subTest(module=module.__name__, options=options):
                errors = StringIO()
                with patch.object(module, 'WindowsOS') as platform, redirect_stderr(errors), self.assertRaises(SystemExit):
                    module.main([*options, '--confirm-start', '--output', str(self.path)])
                self.assertIn('Golden Scout 9 was retired', errors.getvalue())
                platform.assert_not_called()
                self.assertFalse(self.path.exists())

    def test_xp_objective_without_recovery_preserves_gems_but_requires_actual_xp_for_success(self):
        from tds_auto.registry import OPTIONAL_TOWERS
        from tds_auto.session import main
        from test_control import FakeOS
        tower=replace(OPTIONAL_TOWERS['enforcer'],qualified=True,xp_qualified=True)
        with patch('tds_auto.registry.OPTIONAL_TOWERS',{tower.key:tower}):
            leg=run_config.LegConfig('hardcore_gems_xp',1,optional_tower_key=tower.key,
                optional_tower_revision=tower.revision,objective='gems_and_tower_xp')
            config=run_config.RunConfig('single',(leg,),auto_recover=False)
            for cycles,expected in ((0,2),(1,0)):
                output=self.path.parent/f'xp-without-recovery-{cycles}'
                output.with_suffix('.run.json').write_text(config.to_json(),encoding='utf-8')
                result={'status':'result_verified','gems_total':137,'xp_reward_cycles':cycles,'matches':[]}
                with patch('tds_auto.session.WindowsOS') as os_api,patch('tds_auto.session.Session') as session,                      patch('tds_auto.session.GuardedInput') as driver,patch('tds_auto.session.locate_roblox',return_value=FakeOS().window),                      patch('tds_auto.session._write_session_pointer'):
                    os_api.return_value.stop_requested.return_value=False
                    driver.return_value.expected=FakeOS().window
                    session.return_value.run.return_value=result
                    self.assertEqual(main(['start','--confirm-start','--continuous','--output',str(output),
                        '--run-config-sha256',config.config_hash]),expected)
                    driver.return_value.key.assert_not_called();driver.return_value.click.assert_not_called()
                saved=json.loads((output/'result.json').read_text())
                self.assertEqual(saved['gems_total'],137);self.assertEqual(saved['xp_reward_cycles'],cycles)

    def test_unconfigured_xp_route_requires_an_explicit_qualified_profile_before_native_hooks(self):
        from tds_auto.hardcore_plan_v2 import XP_PLAN_ID
        from tds_auto.session import main
        output=self.path.parent/'unconfigured-xp';errors=StringIO()
        with patch('tds_auto.session.WindowsOS') as platform,redirect_stderr(errors),self.assertRaises(SystemExit):
            main(['start','--strategy',XP_PLAN_ID,'--continuous','--confirm-start','--output',str(output)])
        self.assertIn('explicit qualified slot-4 profile',errors.getvalue())
        platform.assert_not_called();self.assertFalse(output.exists())

    def test_retired_hardcore_prepare_only_route_is_rejected_before_native_hooks(self):
        from tds_auto.hardcore_plan import PLAN_ID
        from tds_auto.session import main

        errors = StringIO()
        with patch('tds_auto.session.WindowsOS') as platform, redirect_stderr(errors), self.assertRaises(SystemExit):
            main(['start', '--strategy', PLAN_ID, '--prepare-only', '--confirm-start', '--output', str(self.path)])
        self.assertIn('Choose a supported --strategy', errors.getvalue())
        platform.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_missing_or_oversized_configuration_is_rejected(self):
        load = getattr(run_config, 'load_worker_config', None)
        self.assertTrue(callable(load), 'worker-boundary configuration validation is required')
        with self.assertRaises(ValueError):
            load(self.path, 'a' * 64, root=ROOT)
        self.path.write_bytes(b' ' * (run_config.MAX_CONFIG_BYTES + 1))
        with self.assertRaises(ValueError):
            load(self.path, 'a' * 64, root=ROOT)

    def test_worker_cli_rejects_a_tampered_snapshot_before_native_hooks(self):
        from tds_auto.session import main
        output = self.path.parent / 'run'
        output.with_suffix('.run.json').write_text(self.config().to_json(), encoding='utf-8')
        errors = StringIO()
        with patch('tds_auto.session.WindowsOS') as platform, redirect_stderr(errors), self.assertRaises(SystemExit):
            main(['start', '--confirm-start', '--continuous', '--output', str(output),
                  '--run-config-sha256', 'a' * 64])
        self.assertIn('Run configuration changed before worker startup', errors.getvalue())
        platform.assert_not_called()
        self.assertFalse(output.exists())

    def test_worker_cli_selects_the_frozen_profile_and_recovery_preference(self):
        from tds_auto.session import main
        output = self.path.parent / 'run'
        config = self.config('golden_scout_ten')
        output.with_suffix('.run.json').write_text(config.to_json(), encoding='utf-8')
        with patch('tds_auto.session.WindowsOS') as platform, \
             patch('tds_auto.session._write_session_pointer', create=True) as pointer, \
             patch('tds_auto.recovery.supervise', return_value={'status': 'prepared'}) as supervise:
            self.assertEqual(main(['start', '--confirm-start', '--continuous', '--output', str(output),
                                   '--run-config-sha256', config.config_hash]), 0)
        platform.assert_called_once_with(stop_hotkey=True)
        self.assertEqual(supervise.call_args.args[2].name, 'dead_ahead_vertical_ten_v031_v2202_trial.json')
        self.assertEqual(supervise.call_args.kwargs['strategy_profile'].key, 'golden_scout_ten')
        pointer.assert_called_once_with(output)


if __name__ == '__main__':
    unittest.main()
