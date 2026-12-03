"""Optional placement uses the receipt; normal sessions never inspect XP progress."""
from pathlib import Path
import sys, unittest, tempfile, copy, json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tds_auto import session as module, inventory_xp
from tds_auto.registry import OPTIONAL_TOWERS, STRATEGY_PROFILES
from tds_auto.control import StopRun


def receipt(placed=True,**changes):
    levels={**{f'F{i}':3 for i in range(1,11)},**{f'B{i}':4 for i in range(1,4)},
            **{f'C{i}':3 for i in range(1,6)},**({'X1':0} if placed else {})}
    return {'status':'result_verified','outcome':'defeat','result_wave':30,
            'match_seconds':463,'displayed_gems':137,'target_wave_verified':True,
            'required_levels_verified':True,'core_confirmed_actions':75,
            'confirmed_actions':75+int(placed),'levels':levels,
            'optional_tower_placed':placed,'optional_xp_tower':'Enforcer',**changes}


class PlacementSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        s=self.session=module.Session.__new__(module.Session)
        s.output=Path(self.temp.name);s.optional_tower_profile=OPTIONAL_TOWERS['enforcer']
        s.strategy_profile=STRATEGY_PROFILES['hardcore_gems_xp']
        s.control=module.SessionControl(s.output)
        s.driver=SimpleNamespace(wait=Mock());s.status=Mock();s.transition=Mock();s.save_frame=Mock()
        s.ocr=object();s.navigator=SimpleNamespace(search_tower=Mock(return_value=('enforcer','unequip')))
        s.frame=Mock(return_value=Image.new('RGB',(1920,991)))
        s.observer=SimpleNamespace(observe=Mock(return_value=SimpleNamespace(state='inventory_list')))

    def prepare_loop(self,objective='gems_and_placement'):
        s=self.session;s.strategy_id=module.PLAN_V2_XP_ID;s.rotation=None;s.objective=objective
        s.hardcore_plan=SimpleNamespace(map_name='Wretched Front',finish_wave=30)
        s.now=lambda:0;s.totals={'attempts':0,'matches_completed':0,'wins':0,'coins_total':0}
        s.check_strategy_profile=Mock();s.preflight_hardcore=Mock();s.choose_map=Mock()
        s.prepare_hardcore_match=Mock(return_value={});s.verify_hardcore_hotbar=Mock()
        return s

    def test_preflight_verifies_identity_without_xp_or_duplicate_name_reads(self):
        s=self.session;s.auto_equip=False;s.strategy_id=module.PLAN_V2_XP_ID
        s.hardcore_plan=SimpleNamespace(required_loadout=((1,'Boomerang'),(2,'Crook Boss'),(3,'Farm')))
        s.observer.observe.return_value.state='lobby';s.lobby=Mock()
        s.enter_survival_menu=Mock();s.select_hardcore_solo=Mock()
        s.transition.side_effect=lambda name:'inventory_list' if name=='open_inventory' else 'lobby'
        s.navigator.search_tower.side_effect=lambda name:(name,'unequip')
        s.navigator.verify_regular_crook_boss=Mock(return_value='disabled_golden_control')
        with patch.object(inventory_xp,'read_inventory_experience') as xp,patch.object(module,'read_selected_tower') as names:
            s.preflight_hardcore()
        xp.assert_not_called();names.assert_not_called()
        self.assertEqual([call.args[0] for call in s.navigator.search_tower.call_args_list],
                         ['boomerang','crook boss','farm','enforcer'])
        s.navigator.verify_regular_crook_boss.assert_called_once_with()

    def test_two_placed_cycles_replay_without_xp_inventory_detours(self):
        s=self.prepare_loop()
        with patch.object(inventory_xp,'read_inventory_experience') as xp,patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.side_effect=[receipt(),receipt()]
            summary=s.play_hardcore_v2(2)
        xp.assert_not_called()
        self.assertEqual(summary['gems_total'],274);self.assertEqual(summary['xp_placement_cycles'],2)
        self.assertNotIn('tower_xp_total',summary);self.assertNotIn('xp_reward_cycles',summary)
        self.assertEqual(s.preflight_hardcore.call_count,1)
        self.assertEqual([c.args[0] for c in s.transition.call_args_list],['restart_match'])
        replay=s.transition.call_args.kwargs['uncredited_result']
        self.assertEqual((replay['result_wave'],replay['displayed_gems'],replay['confirmed_actions']),(30,137,76))
        saved=json.loads((s.output/'hardcore_cycle_002/result.json').read_text(encoding='utf8'))
        self.assertEqual((saved['optional_tower_key'],saved['optional_tower_revision']),('enforcer',1))
        self.assertNotIn('tower_xp_gain',saved)

    def test_gem_objective_credits_a_safe_optional_deferral(self):
        s=self.prepare_loop('gems')
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.return_value=receipt(False)
            summary=s.play_hardcore_v2(1)
        self.assertEqual((summary['gem_cycles'],summary['xp_placement_cycles'],summary['xp_unplaced_cycles']),(1,0,1))
        self.assertEqual(summary['status'],'result_verified');s.transition.assert_not_called()

    def test_required_placement_deferral_keeps_currency_but_not_success_or_replay_reset(self):
        s=self.prepare_loop()
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.side_effect=[receipt(False) for _ in range(3)]
            summary=s.play_hardcore_v2(1,continuous=True)
        self.assertEqual((summary['gem_cycles'],summary['xp_placement_cycles']),(3,0))
        self.assertEqual(summary['status'],'stopped');self.assertEqual(summary['stop_kind'],'uncredited_cycle')
        self.assertEqual(s.control.direct_replays,2);self.assertEqual(s.transition.call_count,2)

    def test_complete_receipt_and_preflight_are_required_for_the_placement_counter(self):
        s=self.prepare_loop();s._rotation_preflight=True
        full=receipt(optional_tower_key='enforcer',optional_tower_revision=1)
        self.assertTrue(s.verified_optional_placement(full))
        for changes in ({'confirmed_actions':75},{'core_confirmed_actions':74},
                        {'levels':{}},{'optional_tower_revision':True},
                        {'optional_tower_key':'operator'},{'optional_xp_tower':'Operator'},
                        {'displayed_gems':127},{'result_wave':29}):
            with self.subTest(changes=changes):
                self.assertFalse(s.verified_optional_placement({**full,**changes}))
        s._rotation_preflight=False
        self.assertFalse(s.verified_optional_placement(full))

    def test_unqualified_profile_never_increments_the_production_placement_quota(self):
        s=self.prepare_loop();s.optional_tower_profile=OPTIONAL_TOWERS['operator']
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.return_value=receipt(optional_xp_tower='Operator')
            summary=s.play_hardcore_v2(1)
        self.assertEqual(summary['xp_placement_cycles'],0);self.assertEqual(summary['gem_cycles'],1)
        self.assertEqual(summary['status'],'stopped')

    def test_safe_stop_at_receipt_preserves_currency_and_placement_without_replay(self):
        s=self.prepare_loop();(s.control.path/'finish_after_match').touch()
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.return_value=receipt()
            summary=s.play_hardcore_v2(1)
        self.assertEqual((summary['gems_total'],summary['xp_placement_cycles']),(137,1))
        self.assertEqual(summary['stop_kind'],'user_stop');s.transition.assert_not_called()

if __name__=='__main__':unittest.main()
