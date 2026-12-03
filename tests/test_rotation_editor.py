"""Rotation editing preserves exact tower identity and the requested reward."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from tds_auto import app,registry


class Value:
    def __init__(self,value=''):self.value=value
    def get(self):return self.value
    def set(self,value):self.value=value


class RotationEditorTests(unittest.TestCase):
    def panel(self):
        panel=app.App.__new__(app.App)
        panel.controller=SimpleNamespace(running=False)
        panel.rotation_tree=SimpleNamespace(selection=lambda:())
        panel.rotation_legs=[]
        panel.rotation_strategy=Value(app.XP_STRATEGY_LABEL)
        panel.rotation_quota=Value('2')
        panel.rotation_slot4=Value('Enforcer')
        panel.rotation_objective=Value('Gems + placed tower')
        panel.rotation_error=Value()
        panel._render_rotation=lambda index:None
        return panel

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
