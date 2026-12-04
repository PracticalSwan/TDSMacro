"""Rotation editing preserves exact tower identity and the requested reward."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

REPO_ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO_ROOT/'src'))
from tds_auto import app,registry
from tds_auto.run_config import LegConfig

class Value:
    def __init__(self,value=''):self.value=value
    def get(self):return self.value
    def set(self,value):self.value=value


class Tree:
    def __init__(self):self.rows={};self.selected=()
    def selection(self):return self.selected
    def delete(self,*items):self.rows={}
    def get_children(self):return tuple(self.rows)
    def insert(self,parent,index,**kwargs):self.rows[kwargs['iid']]=kwargs['values']
    def selection_set(self,item):self.selected=(item,)
    def see(self,item):pass


class RotationEditorTests(unittest.TestCase):
    def panel(self):
        panel=app.App.__new__(app.App)
        panel.controller=SimpleNamespace(running=False)
        panel.rotation_tree=Tree()
        panel.rotation_legs=[]
        panel.rotation_strategy=Value(app.XP_STRATEGY_LABEL)
        panel.rotation_quota=Value('2')
        panel.rotation_preset=Value()
        panel.rotation_tickets=Value(False)
        panel.rotation_slot4=Value('Enforcer')
        panel.rotation_objective=Value('Gems + placed tower')
        panel.rotation_error=Value()
        panel.run_mode=Value('single')
        panel.repeat_rotation=Value(False)
        panel.manual_rotation=Value(False)
        panel.auto_recover=Value(True)
        panel.loadout_bindings=Value()
        panel.rotation_commands=object()
        panel.rotation_slot4_row=SimpleNamespace(pack=lambda **kwargs:None,pack_forget=lambda:None)
        panel.rotation_objective_selector=SimpleNamespace(configure=lambda **kwargs:None)
        panel._render_rotation=lambda index:None
        return panel

    def live_panel(self):
        panel=self.panel()
        panel._render_rotation=app.App._render_rotation.__get__(panel)
        return panel

    def test_golden_ticket_option_round_trips_per_leg_and_cannot_spill_into_hardcore(self):
        panel=self.live_panel()
        golden=registry.STRATEGY_PROFILES['golden_scout_ten']
        panel.rotation_strategy.set(golden.label)
        panel.rotation_tickets.set(True)
        panel._edit_rotation('add')
        self.assertTrue(panel.rotation_legs[0].use_time_scale_tickets)
        self.assertIn('2×',panel.rotation_tree.rows['0'][3])
        panel.rotation_tree.selection_set('0');panel.rotation_tickets.set(False)
        panel._read_rotation_row(None)
        self.assertTrue(panel.rotation_tickets.get())
        panel.rotation_strategy.set(registry.STRATEGY_PROFILES['hardcore_gems_three'].label)
        panel._edit_rotation('add')
        self.assertEqual(len(panel.rotation_legs),1)
        self.assertTrue(panel.rotation_error.get())

    def test_exact_preset_is_preserved_per_leg_and_round_trips(self):
        panel=self.live_panel()
        enforcer=replace(registry.OPTIONAL_TOWERS['enforcer'],qualified=True,xp_qualified=True)
        with patch.object(registry,'OPTIONAL_TOWERS',{'enforcer':enforcer}), \
                patch.object(app,'OPTIONAL_TOWERS',{'enforcer':enforcer}), \
                patch.object(app,'SLOT4_BY_LABEL',{'Enforcer':enforcer}):
            panel.rotation_preset.set('Golden 10 exact')
            panel._edit_rotation('add')
            self.assertEqual(panel.rotation_legs[0].preset_name,'Golden 10 exact')
            self.assertEqual(panel.rotation_tree.rows['0'][1],'Golden 10 exact')
            self.assertEqual(panel.rotation_tree.selected,('0',))

            panel.rotation_preset.set('Hardcore Gems exact')
            panel._edit_rotation('add')
            self.assertEqual(panel.rotation_legs[1].preset_name,'Hardcore Gems exact')
            panel.rotation_tree.selected=('0',)
            panel._read_rotation_row(None)
            self.assertEqual(panel.rotation_preset.get(),'Golden 10 exact')
            panel.rotation_preset.set('Renamed Golden 10 exact')
            panel._edit_rotation('update')
            self.assertEqual(panel.rotation_legs[0].preset_name,'Renamed Golden 10 exact')
            self.assertEqual(panel.rotation_legs[1].preset_name,'Hardcore Gems exact')

            panel._edit_rotation('down')
            self.assertEqual(
                [leg.preset_name for leg in panel.rotation_legs],
                ['Hardcore Gems exact','Renamed Golden 10 exact'])
            self.assertEqual(panel.rotation_tree.rows['1'][1],'Renamed Golden 10 exact')
            self.assertIn('Preset: Hardcore Gems exact',panel.loadout_bindings.get())

    def test_blank_preset_remains_a_manual_readout(self):
        panel=self.live_panel()
        panel.rotation_strategy.set(app.DEFAULT_STRATEGY_LABEL)
        panel.rotation_slot4.set('')
        panel.rotation_objective.set('')
        with patch.object(app,'SLOT4_BY_LABEL',{}), \
                patch.object(app,'OPTIONAL_TOWERS',{}), \
                patch.object(registry,'OPTIONAL_TOWERS',{}):
            panel._edit_rotation('add')
        self.assertIsNone(panel.rotation_legs[0].preset_name)
        self.assertIn('Preset: Manual handoff (blank)',panel.loadout_bindings.get())

    def test_invalid_or_stale_preset_binding_never_creates_a_leg(self):
        panel=self.live_panel()
        panel.rotation_preset.set('x'*65)
        panel._edit_rotation('add')
        self.assertEqual(panel.rotation_legs,[])
        self.assertTrue(panel.rotation_error.get())

    def test_headless_readout_updates_without_the_scrollable_widget(self):
        panel=self.live_panel()
        golden=registry.STRATEGY_PROFILES['golden_scout_ten']
        panel.rotation_legs=[LegConfig(golden.key,golden.revision,preset_name='Owner exact')]
        panel._refresh_loadout_bindings()
        self.assertIn('Preset: Owner exact',panel.loadout_bindings.get())
        self.assertIn('1. Golden Scout',panel.loadout_bindings.get())
        self.assertIn('5 Empty',panel.loadout_bindings.get())

    def test_stale_saved_strategy_still_requires_fresh_selection(self):
        panel=self.panel()
        def load_stale():
            raise ValueError('Golden Scout 9 was retired. Select a supported variant explicitly.')

        panel.start_error=None
        panel.strategy=Value('')
        panel.run_mode=Value('single')
        panel.rotation_legs=[]
        panel.repeat_rotation=Value(False)
        panel.manual_rotation=Value(False)
        panel.auto_recover=Value(False)
        panel._render_rotation=lambda:None
        panel._restore_saved_run_preferences(load_stale)
        self.assertEqual(panel.strategy.get(),'')
        self.assertIn('Golden Scout 9 was retired',panel.start_error)

    def test_add_and_update_keep_exact_profile_and_xp_objective(self):
        panel=self.panel()
        enforcer=replace(registry.OPTIONAL_TOWERS['enforcer'],qualified=True,xp_qualified=True)
        operator=replace(registry.OPTIONAL_TOWERS['operator'],qualified=True,xp_qualified=True)
        with patch.object(registry,'OPTIONAL_TOWERS',{'enforcer':enforcer,'operator':operator}), \
                patch.object(app,'SLOT4_BY_LABEL',{'Enforcer':enforcer,'Operator':operator}):
            panel._edit_rotation('add')
            leg=panel.rotation_legs[0]
            self.assertEqual((leg.optional_tower_key,leg.optional_tower_revision,leg.objective,leg.successful_runs),
                             ('enforcer',1,'gems_and_placement',2))
            panel.rotation_tree.selection=lambda:('0',)
            panel.rotation_slot4.set('Operator')
            panel.rotation_objective.set('Gems')
            panel._edit_rotation('update')
            updated=panel.rotation_legs[0]
            self.assertEqual((updated.optional_tower_key,updated.objective),('operator','gems'))
            panel._rotation_strategy_changed=lambda:None
            panel._read_rotation_row(None)
            self.assertEqual((panel.rotation_slot4.get(),panel.rotation_objective.get()),('Operator','Gems'))

    def test_unqualified_or_missing_tower_and_unverified_xp_never_create_a_leg(self):
        unqualified=replace(registry.OPTIONAL_TOWERS['enforcer'],qualified=False)
        qualified=replace(unqualified,qualified=True)
        for towers,selection,objective in (({},'','Gems'),({'Enforcer':unqualified},'Enforcer','Gems'),
                                          ({'Enforcer':qualified},'Enforcer','Gems + Tower XP')):
            panel=self.panel();panel.rotation_slot4.set(selection);panel.rotation_objective.set(objective)
            with self.subTest(selection=selection,towers=towers),patch.object(app,'SLOT4_BY_LABEL',towers), \
                    patch.object(registry,'OPTIONAL_TOWERS',{tower.key:tower for tower in towers.values()}):
                panel._edit_rotation('add')
                self.assertEqual(panel.rotation_legs,[])
                self.assertTrue(panel.rotation_error.get())

    def test_active_run_locks_the_edit_boundary(self):
        panel=self.panel();panel.controller.running=True
        panel._edit_rotation('add')
        self.assertEqual(panel.rotation_legs,[])
        self.assertEqual(panel.rotation_error.get(),'')

    def test_qualified_profile_offers_placement_without_numeric_xp_proof(self):
        panel=self.panel()
        panel.rotation_slot4_row=SimpleNamespace(pack=lambda **kwargs:None)
        panel.rotation_commands=object()
        values=[]
        panel.rotation_objective_selector=SimpleNamespace(configure=lambda **kwargs:values.append(kwargs['values']))
        tower=replace(registry.OPTIONAL_TOWERS['enforcer'],qualified=True)
        with patch.object(app,'SLOT4_BY_LABEL',{'Enforcer':tower}):
            panel._rotation_strategy_changed()
        self.assertEqual(values,[('Gems','Gems + placed tower')])
        self.assertEqual(panel.rotation_objective.get(),'Gems + placed tower')


if __name__=='__main__':unittest.main()
