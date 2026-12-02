from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
import unittest
from unittest.mock import patch
from PIL import Image
from tds_auto.inventory_xp import TowerExperience as XP,experience_gain,read_inventory_experience
class InventoryExperienceTests(unittest.TestCase):
 def test_saved_native_progress_is_bound_to_the_exact_equipped_tower(self):
  with Image.open(ROOT/'tests/fixtures/enforcer_inventory_xp114_native.png') as source:
   frame=source.copy()
  with patch('tds_auto.loadout._inventory_list_open',return_value=True):
   self.assertEqual(read_inventory_experience(frame,'enforcer'),XP('enforcer',10,114,154))
   self.assertIsNone(read_inventory_experience(frame,'operator'))
   for box in ((1076,160,1370,215),(1120,735,1320,790),(1118,561,1185,590),(1496,562,1535,591)):
    missing=frame.copy();missing.paste('black',box)
    self.assertIsNone(read_inventory_experience(missing,'enforcer'))
 def test_positive_same_level_and_one_observed_rollover(self):
  self.assertEqual(experience_gain(XP('enforcer',10,10,154),XP('enforcer',10,109,154)),99)
  self.assertEqual(experience_gain(XP('enforcer',10,114,154),XP('enforcer',11,59,165)),99)
 def test_unknown_reset_cap_identity_and_invalid_progress_never_credit(self):
  before=XP('enforcer',10,114,154)
  for after in (None,XP('operator',10,120,154),before,XP('enforcer',10,100,154),XP('enforcer',12,4,177),XP('enforcer',10,150,155),XP('enforcer',9,3,140),XP('enforcer',11,-1,165),XP('enforcer',11,166,165),XP('enforcer',True,4,165)):
   with self.subTest(after=after):self.assertIsNone(experience_gain(before,after))
  self.assertIsNone(experience_gain(XP('scout',20,280,280),XP('scout',20,280,280)))
 def test_exact_named_equipped_bar_reads_and_rejects_bad_numbers_or_units(self):
  class OCR:
   def __init__(self,values):self.values=iter(values)
   def read(self,image):return next(self.values)
  frame=Image.new('RGB',(1920,991))
  with patch('tds_auto.inventory_xp.read_selected_tower',return_value=('enforcer','unequip')):
   self.assertEqual(read_inventory_experience(frame,'enforcer',OCR(('10','114 Exp','154'))),XP('enforcer',10,114,154))
   for values in (('I0','114 Exp','154'),('10','114 XP','154'),('10','114','154'),('10','155 Exp','154'),('10','114 Exp','0'),('10','114 Exp','154 165')):
    with self.subTest(values=values):self.assertIsNone(read_inventory_experience(frame,'enforcer',OCR(values)))
  for detail in (None,('enforcer','equip'),('scout','unequip')):
   with patch('tds_auto.inventory_xp.read_selected_tower',return_value=detail):
    self.assertIsNone(read_inventory_experience(frame,'enforcer',OCR(())))
if __name__=='__main__':unittest.main()
