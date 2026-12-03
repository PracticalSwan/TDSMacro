"""Placement objectives retain strict worker, recovery and GUI boundaries without XP OCR."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys,tempfile,unittest
from unittest.mock import Mock,patch
REPO=Path(__file__).resolve().parents[1];sys.path.insert(0,str(REPO/'src'))
from tds_auto import recovery,registry,run_config,session,app
from test_control import FakeOS

class PlacementObjectiveTests(unittest.TestCase):
    def test_rotation_compares_exact_optional_profile_even_with_the_same_strategy(self):
        current=session.Session.__new__(session.Session)
        current.strategy_profile=registry.STRATEGY_PROFILES['hardcore_gems_xp']
        current.optional_tower_profile=registry.OPTIONAL_TOWERS['enforcer']
        def rotation(key,revision=1,objective='gems'):
            leg=SimpleNamespace(optional_tower_key=key,optional_tower_revision=revision,objective=objective)
            return SimpleNamespace(config=SimpleNamespace(legs=[leg]),progress=SimpleNamespace(leg_index=0),
                                   current_profile=lambda:current.strategy_profile)
        self.assertFalse(current.rotation_loadout_changed(rotation('enforcer')))
        self.assertFalse(current.rotation_loadout_changed(rotation('enforcer',objective='gems_and_placement')))
        self.assertTrue(current.rotation_loadout_changed(rotation('operator')))
        self.assertTrue(current.rotation_loadout_changed(rotation('enforcer',revision=2)))

    def test_only_native_qualified_profiles_are_admitted_without_numeric_xp_flags(self):
        for key,tower in registry.OPTIONAL_TOWERS.items():
            with self.subTest(key=key):
                self.assertEqual(tower.qualified,key in {'enforcer','operator'})
                self.assertFalse(tower.xp_qualified)

    def test_worker_digest_rejection_precedes_native_hooks(self):
        config=run_config.RunConfig.from_dict({'version':1,'legs':[
            {'strategy_key':'golden_scout_ten','strategy_revision':1}]},root=REPO)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'run.run.json';path.write_text(config.to_json(),encoding='utf8')
            with patch.object(session,'WindowsOS') as platform:
                with self.assertRaisesRegex(ValueError,'changed before worker startup'):
                    run_config.load_worker_config(path,'b'*64,root=REPO)
            platform.assert_not_called()

    def test_real_supervisor_passes_placement_context_without_native_input(self):
        platform=FakeOS();tower=registry.OPTIONAL_TOWERS['enforcer']
        profile=registry.STRATEGY_PROFILES['hardcore_gems_xp']
        with tempfile.TemporaryDirectory() as temp,patch.object(recovery,'Session') as worker:
            worker.return_value.run.return_value={'status':'stopped','stop_kind':'user_stop'}
            result=recovery.supervise(Path(temp),platform,'profile',locate=lambda:platform.window,
                initial_expected=platform.window,strategy_id=profile.engine_id,strategy_profile=profile,
                optional_tower_profile=tower,objective='gems_and_placement')
        self.assertEqual(result['stop_kind'],'user_stop')
        self.assertEqual(worker.call_args.kwargs['optional_tower_profile'],tower)
        self.assertEqual(worker.call_args.kwargs['objective'],'gems_and_placement')
        self.assertEqual(platform.events,[])

    def test_real_recovery_stops_after_three_relaunches_without_required_placement(self):
        platform=FakeOS();profile=registry.STRATEGY_PROFILES['hardcore_gems_xp']
        def attempt(path,control,totals):
            totals['gem_cycles']+=1
            return {'status':'stopped','stop_kind':'uncredited_cycle','reason':'Optional tower deferred'}
        restart=Mock()
        with tempfile.TemporaryDirectory() as temp:
            outcome=recovery.supervise(Path(temp),platform,'profile',attempt=attempt,restart=restart,
                locate=lambda:platform.window,initial_expected=platform.window,
                strategy_id=profile.engine_id,strategy_profile=profile,objective='gems_and_placement')
        self.assertEqual((outcome['recoveries'],outcome['gem_cycles'],restart.call_count),(3,4,3))
        self.assertIn('without a verified Gems + placed tower cycle',outcome['reason'])
        self.assertEqual(platform.events,[])

    def test_cli_requires_a_typed_positive_placement_count_with_or_without_recovery(self):
        for recover in (False,True):
            for count,expected in ((0,2),(True,2),(1,0)):
                with self.subTest(recover=recover,count=count),tempfile.TemporaryDirectory() as temp:
                    output=Path(temp)/'run'
                    config=run_config.RunConfig.from_dict({'version':1,'auto_recover':recover,'legs':[
                        {'strategy_key':'hardcore_gems_xp','strategy_revision':1,'optional_tower_key':'enforcer',
                         'optional_tower_revision':1,'objective':'gems_and_placement'}]},root=REPO)
                    run_config.worker_config_path(output).write_text(config.to_json(),encoding='utf8')
                    result={'status':'result_verified','xp_placement_cycles':count,'xp_reward_cycles':9}
                    platform=FakeOS();platform.close=Mock()
                    with patch.object(session,'WindowsOS',return_value=platform),patch.object(session,'Session') as worker, \
                         patch.object(session,'locate_roblox',return_value=platform.window), \
                         patch.object(session,'_write_session_pointer'),patch.object(recovery,'supervise',return_value=result):
                        worker.return_value.run.return_value=result
                        code=session.main(['start','--output',str(output),'--confirm-start','--continuous',
                                           '--run-config-sha256',config.config_hash])
                    self.assertEqual(code,expected)
                    self.assertEqual(platform.events,[])

    def test_gui_offers_placement_for_qualified_profile_without_xp_measurement(self):
        tower=registry.OPTIONAL_TOWERS['enforcer']
        self.assertFalse(tower.xp_qualified)
        self.assertEqual(app.slot4_objectives(tower),('Gems','Gems + placed tower'))
        self.assertEqual(app.slot4_objectives(replace(tower,qualified=False)),('Gems',))
        data={'gem_cycles':2,'gems_total':274,'xp_placement_cycles':2,'tower_xp_total':0,'xp_reward_cycles':0}
        text=app.dashboard_summary(data,app.XP_STRATEGY_LABEL)
        self.assertIn('274 Gems displayed',text);self.assertIn('2 verified optional placements',text)
        self.assertNotIn('Tower XP verified',text)
        # Historical measured positive amounts remain distinctly labelled.
        data.update(tower_xp_total=106,xp_reward_cycles=1)
        self.assertIn('106 Tower XP verified',app.dashboard_summary(data,app.XP_STRATEGY_LABEL))

if __name__=='__main__':unittest.main()
