from dataclasses import replace
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))

from tds_auto import recovery, registry, run_config, rotation_journal
from tds_auto.app import dashboard_summary
from tds_auto.control import StopRun
from tds_auto.inventory_xp import TowerExperience
from tds_auto.session import Session, SessionControl


def admitted(name='Enforcer', key='enforcer', *, xp=False):
    return replace(registry.OPTIONAL_TOWERS[key], name=name,
                   qualified=True, xp_qualified=xp)


def xp_config(tower):
    with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
        return run_config.RunConfig.from_dict({
            'version': 1, 'mode': 'single', 'legs': [{
                'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
                'optional_tower_key': tower.key,
                'optional_tower_revision': tower.revision,
                'objective': 'gems_and_tower_xp',
            }]
        }, root=REPO)


def hardcore_levels(**extra):
    levels = {**{f'F{i}': 3 for i in range(1, 11)},
              **{f'B{i}': 4 for i in range(1, 4)},
              **{f'C{i}': 3 for i in range(1, 6)}}
    levels.update(extra)
    return levels


def xp_proof(tower, *, placed=True, gain=106, after=TowerExperience('Enforcer', 11, 66, 166)):
    result = {
        'status': 'result_verified', 'outcome': 'defeat', 'result_wave': 30,
        'match_seconds': 463, 'displayed_gems': 137,
        'target_wave_verified': True, 'required_levels_verified': True,
        'core_confirmed_actions': 75, 'confirmed_actions': 75 + int(placed),
        'optional_tower_placed': placed, 'optional_xp_tower': tower.name,
        'levels': hardcore_levels(**({'X1': 0} if placed else {})),
        'tower_xp_profile_key': tower.key, 'tower_xp_profile_revision': tower.revision,
        'tower_xp_verified': gain is not None and placed,
        'post_result_state':'lobby',
        'tower_xp_gain': gain,
        'tower_xp_before': {'tower_name': tower.name, 'level': 10,
                            'current': 114, 'threshold': 154},
        'tower_xp_after': None if after is None else {
            'tower_name': after.tower_name, 'level': after.level,
            'current': after.current, 'threshold': after.threshold},
    }
    proof = {
        'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
        'map_name': 'Wretched Front', 'mode': 'Hardcore',
        'solo_verified': True, 'loadout_verified': True,
        'perk_verified': True, 'profile_verified': True,
        'optional_tower_key': tower.key, 'optional_tower_revision': tower.revision,
    }
    return result, proof


class TowerXpObjectiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_all_production_slot4_flags_stay_blocked(self):
        for key, tower in registry.OPTIONAL_TOWERS.items():
            with self.subTest(key=key):
                self.assertFalse(tower.qualified)
                self.assertFalse(tower.xp_qualified)

    def test_exact_profile_admission_and_objective_gates(self):
        tower = admitted(xp=True)
        config = xp_config(tower)
        self.assertEqual(config.legs[0].objective, 'gems_and_tower_xp')
        placement_only = admitted(xp=False)
        with self.assertRaisesRegex(ValueError, 'not qualified for the Tower XP objective'):
            with patch.object(registry, 'OPTIONAL_TOWERS', {placement_only.key: placement_only}):
                xp_config(placement_only)
        with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
            with self.assertRaisesRegex(ValueError, 'Preset switching'):
                run_config.resolve_worker_profile(run_config.RunConfig.from_dict({
                    'version': 1, 'mode': 'single', 'legs': [{
                        'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
                        'optional_tower_key': tower.key,
                        'optional_tower_revision': tower.revision,
                        'preset_name': 'Enforcer', 'objective': 'gems_and_tower_xp',
                    }]
                }, root=REPO))
            with self.assertRaisesRegex(ValueError, 'Slot-4 rotation'):
                run_config.resolve_worker_profile(run_config.RunConfig.from_dict({
                    'version': 1, 'mode': 'rotation', 'manual_loadout_changes': True,
                    'legs': [{
                        'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
                        'optional_tower_key': tower.key,
                        'optional_tower_revision': tower.revision,
                        'objective': 'gems_and_tower_xp',
                    }]
                }, root=REPO))

    def test_worker_digest_rejection_still_happens_before_native_hooks(self):
        config = run_config.RunConfig.from_dict({
            'version': 1, 'legs': [{'strategy_key': 'golden_scout_ten',
                                    'strategy_revision': 1}]
        }, root=REPO)
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            path = output / 'run.run.json'
            path.write_text(config.to_json(), encoding='utf-8')
            with patch('tds_auto.session.WindowsOS') as platform:
                with self.assertRaisesRegex(ValueError, 'changed before worker startup'):
                    run_config.load_worker_config(path, 'b' * 64, root=REPO)
            platform.assert_not_called()

    def journal(self, tower, root):
        with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
            config = self.rotation_config(tower)
            return rotation_journal.RotationJournal(
                root / 'rotation.jsonl', 'xp_proposal', config, root=REPO)

    def rotation_config(self, tower):
        leg = run_config.LegConfig('hardcore_gems_xp', 1,
                                   optional_tower_key=tower.key,
                                   optional_tower_revision=tower.revision,
                                   objective='gems_and_tower_xp')
        return run_config.RunConfig('rotation', (leg,), manual_loadout_changes=True)

    def test_recomputed_106_gain_credits_once_and_tampering_does_not(self):
        tower = admitted(xp=True)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result, proof = xp_proof(tower)
            path = root / 'receipt.json'
            path.write_text(json.dumps(result), encoding='utf-8')
            with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
                journal = self.journal(tower, root)
                credited = journal.record(match_id='m1', loop_index=0, leg_index=0,
                                          evidence='receipt.json', result=result,
                                          preflight=proof).credited
            self.assertTrue(credited)
            self.assertEqual(journal.progress.successful_runs, 1)
            for index, changes in enumerate((
                {'tower_xp_profile_key': 'operator'},
                {'tower_xp_profile_revision': 2},
                {'optional_xp_tower': 'Operator'},
                {'tower_xp_gain': 105},
                {'tower_xp_after': None},
            )):
                with self.subTest(changes=changes):
                    wrong = root / f'wrong-{index}'
                    wrong.mkdir()
                    bad, proof = xp_proof(tower)
                    bad.update(changes)
                    (wrong / 'receipt.json').write_text(json.dumps(bad), encoding='utf-8')
                    with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
                        journal2 = self.journal(tower, wrong)
                        outcome = journal2.record(match_id='m1', loop_index=0, leg_index=0,
                                                  evidence='receipt.json', result=bad, preflight=proof)
                    self.assertFalse(outcome.credited)
                    self.assertEqual(journal2.progress.successful_runs, 0)

    def test_unplaced_gem_is_durable_but_not_xp_quota(self):
        tower = admitted(xp=True)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result, proof = xp_proof(tower, placed=False, gain=None, after=None)
            path = root / 'gem-only.json'
            path.write_text(json.dumps(result), encoding='utf-8')
            with patch.object(registry, 'OPTIONAL_TOWERS', {tower.key: tower}):
                journal = self.journal(tower, root)
                outcome = journal.record(match_id='gem1', loop_index=0, leg_index=0,
                                         evidence='gem-only.json', result=result, preflight=proof)
            self.assertFalse(outcome.credited)
            self.assertEqual(journal.progress.successful_runs, 0)
            self.assertEqual(len((root / 'rotation.jsonl').read_text().splitlines()), 1)

    def prepare_loop(self):
        session = Session.__new__(Session)
        session.output = Path(self.temp.name) / f"run-{id(session):x}"
        session.output.mkdir(parents=True)
        session.control = SessionControl(session.output)
        session.strategy_id = 'hardcore_gem_xp_wretched_front_v2'
        session.totals = {'attempts': 0, 'matches_completed': 0,
                          'wins': 0, 'coins_total': 0}
        session.hardcore_plan = Mock(map_name='Wretched Front', finish_wave=30)
        session.check_strategy_profile = Mock()
        session.preflight_hardcore = Mock()
        session.choose_map = Mock()
        session.prepare_hardcore_match = Mock(return_value={'status': 'prepared'})
        session.verify_hardcore_hotbar = Mock()
        session.status = Mock()
        session.transition = Mock()
        return session

    def test_unknown_after_and_cancellation_preserve_gem_totals_not_xp(self):
        cases = (
            lambda result, session: result.update(
                tower_xp_verified=False, tower_xp_gain=None,
                tower_xp_reason='after_progress_or_gain_unverified'),
            lambda result, session: (_ for _ in ()).throw(
                StopRun('F2 during XP inventory', kind='user_stop')),
        )
        for index, mutate in enumerate(cases):
            with self.subTest(case=index):
                session = self.prepare_loop()
                result = {'status': 'result_verified', 'displayed_gems': 137,
                          'optional_tower_placed': True}
                def collect(value):
                    mutate(value, session)
                    return value.get('tower_xp_verified') is True
                session.verify_optional_tower_experience = Mock(side_effect=collect)
                with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
                    runner.return_value.run.return_value = result
                    if index == 1:
                        with self.assertRaises(StopRun):
                            session.play_hardcore_v2(1)
                    else:
                        summary = session.play_hardcore_v2(1)
                        self.assertEqual(summary['gems_total'], 137)
                self.assertEqual(session.totals['gems_total'], 137)
                self.assertEqual(session.totals['gem_cycles'], 1)
                self.assertEqual(session.totals.get('tower_xp_total'), 0)
                self.assertEqual(session.totals.get('xp_reward_cycles'), 0)
                saved = json.loads((session.output / 'hardcore_cycle_001' / 'result.json').read_text())
                self.assertEqual(saved['displayed_gems'], 137)

    def test_recovery_budget_ignores_gem_only_for_exact_xp_objective(self):
        tower = admitted(xp=True)
        totals = {'wins': 2, 'gem_cycles': 3, 'xp_reward_cycles': 0}
        strategy = registry.STRATEGY_PROFILES['hardcore_gems_xp']
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems_and_tower_xp'), 0)
        totals['xp_reward_cycles'] = 1
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems_and_tower_xp'), 1)
        self.assertEqual(recovery._objective_successes(totals, strategy, 'gems'), 3)

    def test_xp_journal_still_requires_full_core_actions_levels_and_named_progress(self):
        tower=admitted(xp=True)
        result,proof=xp_proof(tower)
        import copy
        for change in ({'confirmed_actions':75},{'levels':{}},{'optional_tower_placed':False},
                       {'post_result_state':'inventory_list'},{'tower_xp_profile_revision':True},
                       {'tower_xp_before':{'tower_name':'Operator','level':10,'current':114,'threshold':154},
                        'tower_xp_after':{'tower_name':'Operator','level':11,'current':66,'threshold':166}}):
            bad=copy.deepcopy(result);bad.update(change)
            with patch.object(registry,'OPTIONAL_TOWERS',{tower.key:tower}):
                leg=self.rotation_config(tower).legs[0]
                self.assertFalse(rotation_journal.verified_success(leg,bad,proof,root=REPO),change)

    def test_real_supervisor_passes_single_xp_context_without_recursion_or_input(self):
        from test_control import FakeOS
        platform=FakeOS();tower=admitted(xp=True)
        profile=registry.STRATEGY_PROFILES['hardcore_gems_xp']
        (Path(self.temp.name)/'supervisor').mkdir()
        with patch('tds_auto.recovery.Session') as session:
            session.return_value.run.return_value={'status':'stopped','stop_kind':'user_stop'}
            result=recovery.supervise(Path(self.temp.name)/'supervisor',platform,'profile',
                locate=lambda:platform.window,initial_expected=platform.window,
                strategy_id=profile.engine_id,strategy_profile=profile,
                optional_tower_profile=tower,objective='gems_and_tower_xp')
        self.assertEqual(result['stop_kind'],'user_stop')
        self.assertEqual(session.call_args.kwargs['optional_tower_profile'],tower)
        self.assertEqual(session.call_args.kwargs['objective'],'gems_and_tower_xp')
        self.assertEqual(platform.events,[])

    def test_xp_objective_does_not_reset_direct_replay_budget_on_gem_only_cycles(self):
        import copy
        session=self.prepare_loop();session.objective='gems_and_tower_xp';session.rotation=None
        result,_=xp_proof(admitted(xp=True))
        def collect(value):
            value.update(tower_xp_verified=False,tower_xp_gain=None)
            return False
        session.verify_optional_tower_experience=Mock(side_effect=collect)
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.side_effect=[copy.deepcopy(result) for _ in range(3)]
            summary=session.play_hardcore_v2(1,continuous=True)
        self.assertEqual(summary['gems_total'],411)
        self.assertEqual(summary['xp_reward_cycles'],0)
        self.assertEqual(summary['uncredited_cycles'],3)
        self.assertEqual(summary['stop_kind'],'uncredited_cycle')
        self.assertEqual(summary['status'],'stopped')
        self.assertEqual(session.control.direct_replays,2)
        self.assertEqual(session.transition.call_count,2)

    def test_real_recovery_stops_after_three_relaunches_without_requested_xp(self):
        from test_control import FakeOS
        platform=FakeOS();profile=registry.STRATEGY_PROFILES['hardcore_gems_xp']
        output=Path(self.temp.name)/'xp-recovery';output.mkdir()
        def attempt(path,control,totals):
            totals['gem_cycles']+=1
            return {'status':'stopped','stop_kind':'uncredited_cycle','reason':'XP unverified'}
        restart=Mock()
        outcome=recovery.supervise(output,platform,'profile',attempt=attempt,restart=restart,
            locate=lambda:platform.window,initial_expected=platform.window,
            strategy_id=profile.engine_id,strategy_profile=profile,objective='gems_and_tower_xp')
        self.assertEqual(outcome['recoveries'],3)
        self.assertEqual(outcome['gem_cycles'],4)
        self.assertEqual(restart.call_count,3)
        self.assertIn('without a verified tower XP cycle',outcome['reason'])
        self.assertEqual(platform.events,[])

    def test_gui_offers_xp_objective_only_for_exact_qualified_tower(self):
        from tds_auto.app import slot4_objectives
        self.assertEqual(slot4_objectives(admitted(xp=False)),('Gems',))
        self.assertEqual(slot4_objectives(admitted(xp=True)),('Gems','Gems + Tower XP'))

    def test_gui_distinguishes_verified_xp_from_optional_placements(self):
        data={'gem_cycles':2,'gems_total':274,'xp_placement_cycles':2,'tower_xp_total':212,'xp_reward_cycles':2}
        text=dashboard_summary(data,'Hardcore Gems + Tower XP — Slot 4 / Solo')
        self.assertIn('274 Gems displayed',text)
        self.assertIn('212 Tower XP verified',text)
        self.assertIn('2 verified optional placements',text)


if __name__ == '__main__':
    unittest.main()
