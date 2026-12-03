from pathlib import Path
import sys,unittest,tempfile,copy,json
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
NAME='tds_auto.session'
from tds_auto import session as module
from tds_auto.inventory_xp import TowerExperience as XP
from tds_auto.control import StopRun

class CollectorTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.session=object.__new__(module.Session);s=self.session
  s.output=Path(self.temp.name)
  s.optional_tower_profile=SimpleNamespace(name='Enforcer',key='enforcer',revision=1,perk=None)
  s._optional_tower_xp_before=XP('enforcer',10,114,154)
  s.control=SimpleNamespace(finish_after_match_requested=lambda:False,direct_replays=0)
  s.driver=SimpleNamespace(wait=Mock())
  s.status=Mock();s.transition=Mock();s.save_frame=Mock();s.ocr=object()
  s.navigator=SimpleNamespace(search_tower=Mock(return_value=('enforcer','unequip')))
  s.frame=Mock(return_value=Image.new('RGB',(1920,991)))
  s.observer=SimpleNamespace(observe=Mock(return_value=SimpleNamespace(state='inventory_list')))
 def result(self):
  return {'status':'result_verified','outcome':'defeat','result_wave':30,'wave':30,'match_seconds':463,'displayed_gems':137,'optional_tower_placed':True,'optional_xp_tower':'Enforcer','confirmed_actions':76,'core_confirmed_actions':75,'required_levels_verified':True,'target_wave_verified':True}
 def test_preflight_reuses_the_existing_optional_frames_and_named_progress_identity(self):
  s=self.session;s.auto_equip=False;s.strategy_id=module.PLAN_V2_XP_ID
  s.hardcore_plan=SimpleNamespace(required_loadout=((1,'Boomerang'),(2,'Crook Boss'),(3,'Farm')))
  s.observer.observe.return_value.state='lobby';s.lobby=Mock();s.enter_survival_menu=Mock();s.select_hardcore_solo=Mock()
  s.transition.side_effect=lambda name:'inventory_list' if name=='open_inventory' else 'lobby'
  current=[''];calls=[]
  def search(name):current[0]=name;return name,'unequip'
  s.navigator.search_tower.side_effect=search;s.navigator.verify_regular_crook_boss=Mock(return_value='disabled_golden_control')
  def selected(*_):calls.append(current[0]);return current[0],'unequip'
  before=XP('enforcer',11,66,166)
  with patch(NAME+'.read_selected_tower',side_effect=selected),patch(NAME+'.read_inventory_experience',return_value=before) as progress:
   s.preflight_hardcore()
  self.assertEqual(progress.call_count,2);self.assertEqual(calls,['boomerang']*2+['crook boss']*2+['farm']*2)
  self.assertEqual(s._optional_tower_xp_before,before)
 def test_positive_rollover_uses_existing_return_search_and_close_flow(self):
  result=self.result();s=self.session
  with patch(NAME+'.read_inventory_experience',return_value=XP('enforcer',11,66,166)) as read:
   self.assertTrue(s.verify_optional_tower_experience(result))
  self.assertEqual([call.args[0] for call in s.transition.call_args_list],['return_lobby','open_inventory','close_inventory'])
  self.assertEqual(read.call_count,2);self.assertEqual(result['tower_xp_gain'],106)
  self.assertTrue(result['tower_xp_verified']);self.assertEqual(result['post_result_state'],'lobby')
  self.assertTrue((s.output/'tower_xp_evidence.json').is_file())
 def test_failed_inventory_close_does_not_publish_completed_xp_evidence(self):
  s=self.session
  def transition(name,**_):
   if name=='close_inventory':raise StopRun('F2 during close',kind='user_stop')
  s.transition.side_effect=transition
  with patch(NAME+'.read_inventory_experience',return_value=XP('enforcer',11,66,166)):
   with self.assertRaises(StopRun):s.verify_optional_tower_experience(self.result())
  self.assertFalse((s.output/'tower_xp_evidence.json').exists())
 def test_unknown_after_disagreement_wrong_tower_and_reset_never_credit_xp(self):
  for samples in ((None,None),(XP('enforcer',11,66,166),XP('enforcer',11,67,166)),(XP('operator',11,66,166),)*2,(XP('enforcer',9,1,100),)*2):
   with self.subTest(samples=samples),patch(NAME+'.read_inventory_experience',side_effect=samples):
    self.session._optional_tower_xp_before=XP('enforcer',10,114,154)
    result=self.result();self.assertTrue(self.session.verify_optional_tower_experience(result));self.assertFalse(result['tower_xp_verified']);self.assertIsNone(result['tower_xp_gain'])
 def test_unplaced_unreadable_threshold_and_finish_request_send_no_ui_input(self):
  s=self.session
  for reason in ('unplaced','unknown','threshold','finish'):
   s.transition.reset_mock();result=self.result();s._optional_tower_xp_before=XP('enforcer',10,114,154);s.control.finish_after_match_requested=lambda:False
   if reason=='unplaced':result['optional_tower_placed']=False
   if reason=='unknown':s._optional_tower_xp_before=None
   if reason=='threshold':s._optional_tower_xp_before=XP('enforcer',20,280,280)
   if reason=='finish':s.control.finish_after_match_requested=lambda:True
   self.assertFalse(s.verify_optional_tower_experience(result));s.transition.assert_not_called();self.assertFalse(result['tower_xp_verified'])
   self.assertIsNone(s._optional_tower_xp_before,'A skipped cycle must not leave an XP baseline for a later match.')
 def test_wrong_equipped_tower_and_changed_inventory_stop_without_close(self):
  s=self.session;s.navigator.search_tower.return_value=('enforcer','equip')
  with self.assertRaises(StopRun):s.verify_optional_tower_experience(self.result())
  self.assertNotIn('close_inventory',[c.args[0] for c in s.transition.call_args_list])
  s.navigator.search_tower.return_value=('enforcer','unequip');s.observer.observe.return_value.state='lobby'
  s._optional_tower_xp_before=XP('enforcer',10,114,154)
  with self.assertRaises(StopRun):s.verify_optional_tower_experience(self.result())
 def prepare_loop(self):
  s=self.session;s.strategy_id=module.PLAN_V2_XP_ID;s.rotation=None
  s.hardcore_plan=SimpleNamespace(map_name='Wretched Front',finish_wave=30)
  s.now=lambda:0;s.totals={'attempts':0,'matches_completed':0,'wins':0,'coins_total':0}
  s.check_strategy_profile=Mock();s.preflight_hardcore=Mock();s.choose_map=Mock();s.prepare_hardcore_match=Mock();s.verify_hardcore_hotbar=Mock()
  return s
 def test_two_xp_cycles_reenter_verified_lobby_setup_without_restart_click(self):
  s=self.prepare_loop();results=[self.result(),self.result()]
  def collect(result):result.update(tower_xp_verified=True,tower_xp_gain=106,post_result_state='lobby');return True
  s.verify_optional_tower_experience=Mock(side_effect=collect)
  with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
   runner.return_value.run.side_effect=results
   summary=s.play_hardcore_v2(2)
  self.assertEqual(summary['gems_total'],274);self.assertEqual(summary['tower_xp_total'],212)
  self.assertEqual(s.preflight_hardcore.call_count,2);self.assertEqual(s.choose_map.call_count,2);s.transition.assert_not_called()
 def test_cancellation_during_xp_ui_preserves_durable_gem_receipt_and_totals(self):
  s=self.prepare_loop();s.verify_optional_tower_experience=Mock(side_effect=StopRun('F2',kind='user_stop'))
  with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
   runner.return_value.run.return_value=self.result()
   with self.assertRaises(StopRun):s.play_hardcore_v2(1)
  self.assertEqual(s.totals['gems_total'],137);self.assertEqual(s.totals['gem_cycles'],1)
  self.assertEqual(s.totals['tower_xp_total'],0)
  saved=json.loads((Path(self.temp.name)/'hardcore_cycle_001/result.json').read_text())
  self.assertEqual(saved['displayed_gems'],137);s.transition.assert_not_called()
if __name__=='__main__':unittest.main()
