"""Causal inventory outcomes; fake input never registers native hotkeys."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from tds_auto import loadout_proof as proof
from tds_auto.control import StopRun


class World:
    def __init__(self,towers):
        self.towers=list(towers);self.selected='farm';self.clock=0
        self.ui='inventory_list';self.golden=True;self.regular=True
        self.ignore_action=False;self.stopped=False
        self.stale_after_index=0;self._pending_details=[]
        self.stale_after_action=0;self.action_started=None
        self.clicks=[];self.actions=[];self.searches=[];self.before_click=None

    def details(self):
        if self.selected is None:return None
        return self.selected,('unequip' if self.selected in self.towers else 'equip')

    def check(self):
        if self.stopped:raise StopRun('Emergency stop.',kind='user_stop')

    def wait(self,seconds):
        self.check();self.clock+=seconds

    def click(self,x,y):
        self.check()
        if self.before_click:self.before_click()
        self.check();self.clicks.append((x,y))
        if y>780:
            before=self.details()
            index=min(range(5),key=lambda i:abs(x-(1157,1241,1324,1407,1490)[i]))
            if index<len(self.towers):self.selected=self.towers[index]
            self._pending_details=[before]*self.stale_after_index
            return
        name,action=self.details();self.actions.append((name,action));self.action_started=self.clock
        if self.ignore_action:return
        if action=='unequip':self.towers.remove(name)
        else:
            if len(self.towers)==5:self.towers.pop(0)
            self.towers.append(name)
        self._pending_details=[(name,action)]*self.stale_after_action

    def search_tower(self,name):
        self.check();self.searches.append(name);self.selected=name
        return self.details()

    def frame(self,**_kwargs):
        self.check()
        details=self._pending_details.pop(0) if self._pending_details else self.details()
        return SimpleNamespace(details=details,state=self.ui,
                               golden=self.golden,regular=self.regular)


class LoadoutProofTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)/'proof.jsonl'
        replacements={
            'read_selected_tower':lambda frame,ocr=None:frame.details,
            'named_inventory_action_point':lambda frame,name,action,ocr=None:
                (1250,700) if frame.details==(name,action) else None,
            'scout_golden_enabled':lambda frame:frame.golden,
            'crook_golden_disabled':lambda frame:frame.regular,
        }
        for name,value in replacements.items():
            mocked=patch.object(proof,name,value);mocked.start();self.addCleanup(mocked.stop)

    def make(self,towers,**changes):
        world=World(towers)
        for name,value in changes.items():setattr(world,name,value)
        session=SimpleNamespace(driver=world,auto_equip=False,ocr=object(),frame=world.frame,
                                now=lambda:world.clock,
                                observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state=frame.state)))
        verifier=proof.CausalLoadoutProver(session,world,self.path,scope=proof.AUTHORIZED_SCOPE)
        return world,verifier

    def test_hardcore_proof_restores_exact_loadout_with_golden_scout_sentinel(self):
        world,verifier=self.make(['boomerang','crook boss','farm'])
        result=verifier.prove(proof.LoadoutProofPlan.for_strategy('hardcore_gems_three'))
        self.assertEqual(result,('boomerang','crook boss','farm','',''))
        self.assertEqual(world.towers,list(result[:3]))
        self.assertEqual(world.actions,[('operator','equip'),('scout','equip'),
                                        ('scout','unequip'),('operator','unequip')])
        rows=[json.loads(line) for line in self.path.read_text().splitlines()]
        self.assertTrue(any(row['event']=='proof_completed_runtime_only' for row in rows))
        with self.assertRaises(StopRun):verifier.prove(proof.LoadoutProofPlan.for_strategy('hardcore_gems_three'))

    def test_golden_proof_does_not_apply_perk_guards_to_temporary_sentinels(self):
        world,verifier=self.make(['scout'],regular=False)
        self.assertEqual(verifier.prove(proof.LoadoutProofPlan.for_strategy('golden_scout_ten')),
                         ('scout','','','',''))
        self.assertEqual(world.towers,['scout'])

    def test_wrong_required_perks_stop_before_equipment_changes(self):
        for towers,plan,changes in ((['scout'],'golden_scout_ten',{'golden':False}),
                                   (['boomerang','crook boss','farm'],'hardcore_gems_three',{'regular':False})):
            with self.subTest(plan=plan):
                world,verifier=self.make(towers,**changes)
                with self.assertRaises(StopRun):verifier.prove(proof.LoadoutProofPlan.for_strategy(plan))
                self.assertEqual(world.actions,[])

    def test_empty_slot_cannot_reuse_the_already_selected_expected_identity(self):
        world,verifier=self.make(['scout'])
        world.selected='boomerang';verifier._last_identity=('boomerang','equip')
        verifier._plan=proof.LoadoutProofPlan.for_strategy('hardcore_gems_three')
        with self.assertRaises(StopRun):verifier._indexed(2,'boomerang')
        self.assertEqual(world.searches,['farm'])
        self.assertEqual(world.actions,[])

    def test_indexed_selection_waits_only_for_the_exact_previous_identity(self):
        world,verifier=self.make(['scout'],stale_after_index=2)
        verifier._plan=proof.LoadoutProofPlan.for_strategy('golden_scout_ten')
        self.assertEqual(verifier._indexed(1,'scout',1),('scout','unequip'))
        self.assertEqual(len(world.clicks),1)
        self.assertEqual(world.actions,[])

    def test_unselected_inventory_uses_one_exact_different_base_search(self):
        world,verifier=self.make(['scout'],selected=None)
        verifier._plan=proof.LoadoutProofPlan.for_strategy('golden_scout_ten')
        self.assertEqual(verifier._indexed(1,'scout',1),('scout','unequip'))
        self.assertEqual(world.searches,['boomerang'])
        self.assertEqual(len(world.clicks),1)
        self.assertEqual(world.actions,[])

    def test_persistent_previous_identity_times_out_without_another_click(self):
        world,verifier=self.make(['scout'],stale_after_index=100)
        verifier._plan=proof.LoadoutProofPlan.for_strategy('golden_scout_ten')
        with self.assertRaises(StopRun):verifier._indexed(1,'scout',1)
        self.assertEqual(len(world.clicks),1)
        self.assertLessEqual(world.clock,5.4)

    def test_unrelated_readable_identity_during_indexed_transition_stops_immediately(self):
        world,verifier=self.make(['scout'])
        verifier._plan=proof.LoadoutProofPlan.for_strategy('golden_scout_ten')
        original=world.frame
        def changed(**kwargs):
            frame=original(**kwargs)
            if world.clicks:frame.details=('enforcer','unequip')
            return frame
        verifier.session.frame=changed
        with self.assertRaises(StopRun):verifier._indexed(1,'scout',1)
        self.assertLess(world.clock,1)
        self.assertEqual(len(world.clicks),1)

    def test_stop_during_indexed_transition_cancels_without_more_input(self):
        world,verifier=self.make(['scout'],stale_after_index=100)
        verifier._plan=proof.LoadoutProofPlan.for_strategy('golden_scout_ten')
        original=world.wait
        def stop(seconds):
            original(seconds)
            if world.clicks:world.stopped=True
        world.wait=stop
        with self.assertRaises(StopRun) as caught:verifier._indexed(1,'scout',1)
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertEqual(len(world.clicks),1)

    def test_unexpected_extra_tower_stops_after_one_fill_without_repair(self):
        world,verifier=self.make(['boomerang','crook boss','farm','sniper'])
        with self.assertRaises(StopRun):verifier.prove(proof.LoadoutProofPlan.for_strategy('hardcore_gems_three'))
        self.assertEqual(world.actions,[('operator','equip')])
        self.assertIn('sniper',world.towers)

    def test_ambiguous_equipment_action_is_never_retried(self):
        world,verifier=self.make(['boomerang','crook boss','farm'],ignore_action=True)
        with self.assertRaises(StopRun):verifier.prove(proof.LoadoutProofPlan.for_strategy('hardcore_gems_three'))
        self.assertEqual(world.actions,[('operator','equip')])
        self.assertLessEqual(world.clock-world.action_started,5.150001)

    def test_delayed_equipment_caption_requires_two_new_postconditions_without_retry(self):
        world,verifier=self.make(['boomerang','crook boss','farm'],stale_after_action=2)
        result=verifier.prove(proof.LoadoutProofPlan.for_strategy('hardcore_gems_three'))
        self.assertEqual(result,('boomerang','crook boss','farm','',''))
        self.assertEqual(world.actions,[('operator','equip'),('scout','equip'),
                                        ('scout','unequip'),('operator','unequip')])

    def test_actual_preclick_name_change_blocks_input_and_restores_prior_gate(self):
        world,verifier=self.make([])
        world.selected='boomerang'
        def previous():world.selected='farm'
        world.before_click=previous
        with self.assertRaises(StopRun):verifier._action('boomerang','equip')
        self.assertEqual(world.clicks,[])
        self.assertIs(world.before_click,previous)

    def test_unknown_ui_emergency_stop_and_storage_failure_send_no_input(self):
        for changes in ({'ui':'unknown'},{'stopped':True}):
            world,verifier=self.make(['scout'],**changes)
            with self.assertRaises(StopRun):verifier.prove(proof.LoadoutProofPlan.for_strategy('golden_scout_ten'))
            self.assertEqual(world.clicks,[])
        world,verifier=self.make(['scout'])
        with patch.object(proof,'append_jsonl',side_effect=OSError('disk full')):
            with self.assertRaises(StopRun) as caught:
                verifier.prove(proof.LoadoutProofPlan.for_strategy('golden_scout_ten'))
        self.assertEqual(caught.exception.kind,'storage')
        self.assertEqual(world.clicks,[])

    def test_profile_boundary_rejects_wrong_slots_perks_retired_and_deferred_towers(self):
        for strategy,optional in (('golden_scout_nine',None),('hardcore_gems_xp','mecha base'),
                                  ('hardcore_gems_xp','minigunner')):
            with self.subTest(strategy=strategy,optional=optional),self.assertRaises(StopRun):
                proof.LoadoutProofPlan.for_strategy(strategy,optional)
        with self.assertRaises(StopRun):
            proof.LoadoutProofPlan(proof.CORE_LOADOUT+((5,'operator'),),('scout',),((2,'regular'),))
        with self.assertRaises(StopRun):
            proof.LoadoutProofPlan(proof.CORE_LOADOUT+((4,'operator'),),('farm',),())

    def test_optional_registry_keys_map_to_exact_recognized_names_and_perks(self):
        golden=proof.LoadoutProofPlan.for_strategy('hardcore_gems_xp','golden_scout')
        self.assertEqual(golden.required[-1],(4,'scout'))
        self.assertEqual(golden.perk_for(4),'golden')
        base=proof.LoadoutProofPlan.for_strategy('hardcore_gems_xp','military_base')
        self.assertEqual(base.required[-1],(4,'military base'))
        self.assertIsNone(base.perk_for(4))
        mecha=proof.LoadoutProofPlan.for_strategy('hardcore_gems_xp','mecha_base')
        self.assertEqual(mecha.required[-1],(4,'mecha base'))
        self.assertIsNone(mecha.perk_for(4))
        for name in ('scout','military base','mecha base'):
            with self.subTest(name=name),self.assertRaises(StopRun):
                proof.LoadoutProofPlan.for_strategy('hardcore_gems_xp',name)
