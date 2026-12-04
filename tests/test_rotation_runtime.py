"""Rotation receipts and explicit lobby handoffs control match input."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from tds_auto.hardcore_plan_v2 import load_hardcore_plan_v2
from tds_auto.registry import resolve_strategy
from tds_auto.recording import write_json
from tds_auto.rotation_journal import RotationJournal
from tds_auto.run_config import RunConfig
from tds_auto.session import Session


class RotationRuntimeTests(unittest.TestCase):
    def test_mixed_rotation_checks_lobby_after_explicit_resume_and_credits_both_engines(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            golden = 'golden_scout_ten'
            hardcore = 'hardcore_gems_three'
            config = RunConfig.from_dict({'version': 1, 'mode': 'rotation', 'manual_loadout_changes': True,
                                          'legs': [{'strategy_key': key, 'strategy_revision': 1}
                                                   for key in (golden, hardcore, golden)]})
            journal = RotationJournal(output/'rotation.jsonl', 'rotation_test', config)
            first = resolve_strategy(golden, 1)
            events = []
            states = iter(('inventory_list', 'inventory_list', 'lobby', 'lobby', 'lobby', 'lobby'))

            def release_pause(_seconds):
                self.assertTrue((output/'pause').exists())
                events.append('resume')
                (output/'pause').unlink()

            driver = SimpleNamespace(wait=lambda _seconds: None, check=lambda: None,
                                     platform=SimpleNamespace(sleep=release_pause, stop_requested=lambda: False))
            session = Session(driver, output, ROOT/first.profile_path, strategy_profile=first,
                              rotation=journal)

            def return_to_lobby(active, route, *, uncredited_result):
                self.assertIn(uncredited_result['status'], ('victory', 'result_verified'))
                events.append((route, len((output/'rotation.jsonl').read_text().splitlines())))
                self.assertIs(active.driver, driver)
                self.assertIs(active.control, session.control)

            def golden_runner(path, _driver, folder, **_kwargs):
                digest = dict(first.artifacts)[next(p for p, _ in first.artifacts if p.endswith('.strat'))]
                receipt = {'status': 'victory', 'coins': 450, 'difficulty': 'Easy', 'map_name': 'Dead Ahead',
                           'duration_seconds': 437, 'wave': 20, 'full_strategy_verified': True,
                           'strategy_sha256': digest, 'progress': {'count': 10, 'next_step': 50,
                               'levels': {str(index): 4 for index in range(1, 11)}}}
                folder.mkdir()

                def play(**_kwargs):
                    events.append(golden)
                    write_json(folder/'result.json', receipt)
                    return receipt

                return SimpleNamespace(output=folder, profile={'strategy_sha256': digest}, play=play)

            def hardcore_runner(active):
                self.assertIs(active.driver, driver)

                def run():
                    events.append(hardcore)
                    return {'status': 'result_verified', 'outcome': 'defeat', 'result_wave': 30,
                            'match_seconds': 600, 'displayed_gems': 137, 'target_wave_verified': True,
                            'required_levels_verified': True, 'core_confirmed_actions': 75,
                            'confirmed_actions': 75, 'levels': dict(load_hardcore_plan_v2().final_required_levels)}

                return SimpleNamespace(run=run)

            observer = SimpleNamespace(observe=lambda _frame: SimpleNamespace(state=next(states)))
            with patch('tds_auto.session.Observer', return_value=observer), \
                    patch.object(session, 'observer', observer), patch.object(Session, 'frame'), \
                    patch.object(Session, 'status'), patch.object(Session, 'wait_state', return_value='lobby'), \
                    patch.object(Session, 'preflight'), patch.object(Session, 'preflight_hardcore'), \
                    patch.object(Session, 'transition', autospec=True, side_effect=return_to_lobby), \
                    patch.object(Session, 'choose_map'), patch.object(Session, 'prepare_camera'), \
                    patch.object(Session, 'prepare_hardcore_match'), patch.object(Session, 'verify_hardcore_hotbar'), \
                    patch('tds_auto.session.Playback', side_effect=golden_runner), \
                    patch('tds_auto.hardcore_match.HardcoreMatchV2', side_effect=hardcore_runner):
                result = session.run(continuous=True)

            self.assertEqual(result['status'], 'rotation_complete')
            self.assertEqual((result['attempts'], result['wins'], result['gem_cycles']), (3, 2, 1))
            self.assertEqual((result['coins_total'], result['gems_total']), (900, 137))
            self.assertEqual(events, [golden, ('return_victory', 1), 'resume', 'resume',
                                      hardcore, ('return_lobby', 2), 'resume', golden])
            entries = [json.loads(row) for row in (output/'rotation.jsonl').read_text().splitlines()]
            self.assertEqual([entry['strategy_key'] for entry in entries], [golden, hardcore, golden])
            self.assertTrue(all(entry['credited'] for entry in entries))

    def test_two_golden_legs_use_one_worker_and_finish_on_the_last_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)
            config=RunConfig.from_dict({'version':1,'mode':'rotation','legs':[
                {'strategy_key':'golden_scout_ten','strategy_revision':1},
                {'strategy_key':'golden_scout_ten','strategy_revision':1,'use_time_scale_tickets':True},
            ]})
            journal=RotationJournal(output/'rotation.jsonl','rotation_test',config)
            first=resolve_strategy('golden_scout_ten',1)
            session=Session(SimpleNamespace(wait=lambda seconds: None),output,ROOT/first.profile_path,
                            strategy_profile=first,rotation=journal)
            events=[]
            session.status=lambda *args,**kwargs: None
            session.preflight=lambda: events.append(('preflight',session.strategy_profile.key))
            session.choose_map=lambda: events.append(('map',session.strategy_profile.key))
            session.prepare_camera=lambda **kwargs: None
            def transition(route,**kwargs):
                count=len((output/'rotation.jsonl').read_text(encoding='utf-8').splitlines())
                events.append((route,count))
                self.assertEqual(kwargs['uncredited_result']['status'],'victory')
                return 'lobby'
            session.transition=transition

            def playback(path,driver,folder,**kwargs):
                self.assertEqual('speed_activation' in kwargs,journal.progress.leg_index==1)
                actions=len(session.strategy.steps)
                digest=session.profile['strategy_sha256']
                count=10
                levels={str(i):4 for i in range(1,count+1)}
                folder.mkdir()
                receipt={'status':'victory','coins':450,'difficulty':'Easy','map_name':'Dead Ahead',
                         'duration_seconds':600,'wave':20,'full_strategy_verified':True,
                         'strategy_sha256':digest,
                         'progress':{'next_step':actions,'count':count,'levels':levels}}
                def play(**kwargs):
                    events.append(('play',actions))
                    write_json(folder/'result.json',receipt)
                    return receipt
                return SimpleNamespace(profile=session.profile,output=folder,play=play)

            with patch('tds_auto.session.Playback',side_effect=playback), \
                    patch('tds_auto.ticket_runtime.GoldenTickets',return_value=SimpleNamespace(
                        actual_speed=None,pending=None,summary=lambda:{'requested':True,'actual_speed':None})):
                result=session.run(continuous=True)
            self.assertEqual(result['status'],'rotation_complete')
            self.assertEqual(result['wins'],2)
            self.assertEqual(result['coins_total'],900)
            self.assertEqual(events,[('preflight','golden_scout_ten'),('map','golden_scout_ten'),
                                    ('play',50),('return_victory',1),('preflight','golden_scout_ten'),
                                    ('map','golden_scout_ten'),('play',50)])
            records=[json.loads(row) for row in (output/'rotation.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([entry['strategy_key'] for entry in records],['golden_scout_ten'] * 2)

    def test_disabled_leg_retains_pending_debit_without_reporting_a_ticket_request(self):
        session=Session.__new__(Session);session.strategy_id='golden_scout'
        runtime=SimpleNamespace(pending=object(),summary=lambda:{'requested':True,'actual_speed':2,
            'pending_match':'previous','confirmed_uses':0})
        session.control=SimpleNamespace(context={},golden_tickets=runtime)
        session.configure_tickets(False)
        self.assertFalse(session.control.context['time_scale']['requested'])
        self.assertIsNone(session.control.context['time_scale']['actual_speed'])
        self.assertEqual(session.control.context['time_scale']['pending_match'],'previous')
        runtime.pending=None;session.configure_tickets(False)
        self.assertNotIn('time_scale',session.control.context)
