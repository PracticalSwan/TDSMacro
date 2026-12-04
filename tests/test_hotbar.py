import sys
import unittest
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
try:
    from tds_auto.hotbar import tower_hotbar
except ImportError:
    tower_hotbar=None


class HotbarTests(unittest.TestCase):
    def test_native_price_crop_recovers_exact_quote_and_rejects_extra_price(self):
        from tds_auto.hotbar import Hotbar, read_hotbar

        for name in ('golden_ready_quote_roi.png', 'golden_prepared_quote_roi.png',
                     'golden_live_border_quote_roi.png', 'golden_live_border_baseline_quote_roi.png',
                     'golden_live_border_shadow_quote_roi.png'):
            with self.subTest(name=name):
                frame = Image.new('RGB', (1920, 991))
                with Image.open(ROOT / 'tests/fixtures' / name) as crop:
                    frame.paste(crop, (729, 944))
                self.assertEqual(read_hotbar(frame), Hotbar(True, 250))
                with Image.open(ROOT / 'assets/ui_2191/hotbar_price_1.png') as price:
                    frame.paste(price, (833, 947))
                self.assertFalse(read_hotbar(frame).valid)

    def test_native_dec4_quote_agrees_in_existing_mask_and_tight_inverse(self):
        from tds_auto.hotbar import Hotbar, read_hotbar
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_hotbar_border_dec4_native_roi.png') as crop:
            frame.paste(crop,(729,944))
        self.assertEqual(read_hotbar(frame),Hotbar(True,250))
        with Image.open(ROOT/'assets/ui_2191/hotbar_price_1.png') as price:
            frame.paste(price,(833,947))
        self.assertFalse(read_hotbar(frame).valid)

    def test_native_wide_consensus_cannot_override_complete_green_quote(self):
        from tds_auto.hotbar import Hotbar, read_hotbar
        for attempt in (4,5,10,13):
            with self.subTest(attempt=attempt):
                frame=Image.new('RGB',(1920,991))
                with Image.open(ROOT/f'tests/fixtures/golden_hotbar_wide_border_dec4_{attempt}.png') as crop:
                    frame.paste(crop,(729,944))
                self.assertEqual(read_hotbar(frame),Hotbar(True,250))
                with Image.open(ROOT/'assets/ui_2191/hotbar_price_1.png') as price:
                    frame.paste(price,(833,947))
                self.assertFalse(read_hotbar(frame).valid)

    def test_wide_consensus_conflict_with_green_tail_cannot_authorize_price(self):
        from unittest.mock import Mock, patch
        from tds_auto.hotbar import Hotbar, read_hotbar
        frame=Image.new('RGB',(1920,991))
        ImageDraw.Draw(frame).rectangle((790,950,792,970),fill=(0,255,0))
        ocr=Mock();ocr.read.side_effect=['$2501','$250','$2501','$250','$250']
        with patch('tds_auto.hotbar.LocalOCR',return_value=ocr):
            self.assertEqual(read_hotbar(frame),Hotbar(False))

    def test_tight_quote_cannot_discard_a_price_digit_in_the_wide_crop(self):
        from unittest.mock import Mock, patch
        from tds_auto.hotbar import Hotbar, read_hotbar

        frame = Image.new('RGB', (1920, 991))
        ImageDraw.Draw(frame).rectangle((790, 950, 792, 970), fill=(0, 255, 0))
        ocr = Mock()
        ocr.read.side_effect = ['$2501', '$250', '$250)', '$250', '$250']
        with patch('tds_auto.hotbar.LocalOCR', return_value=ocr):
            self.assertEqual(read_hotbar(frame), Hotbar(False))

    def test_large_ui_empty_slots_ignore_dim_green_terrain_but_reject_a_second_price(self):
        with Image.open(ROOT/'tests/fixtures/hotbar_settings_large.png') as source:
            frame=source.copy()
        self.assertTrue(tower_hotbar(frame))
        with Image.open(ROOT/'assets/ui_2191/hotbar_price_1.png') as price:
            frame.paste(price,(833,947))
        self.assertFalse(tower_hotbar(frame))

    def test_towers_and_consumables_are_distinguished_before_slot_keys(self):
        self.assertIsNotNone(tower_hotbar,"hotbar mode gate has not been implemented")
        for name, expected in (("hotbar_towers",True),("hotbar_items",False)):
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as frame:
                self.assertEqual(tower_hotbar(frame,slot=2),expected)
        self.assertFalse(tower_hotbar(Image.new('RGB',(1920,991))))

    def test_new_baseline_accepts_only_scout_slot1_with_other_slots_empty(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'assets/ui_2191/hotbar_price_1.png') as price:
            frame.paste(price,(733,947))
            self.assertTrue(tower_hotbar(frame))
            frame.paste(price,(833,947))
            self.assertFalse(tower_hotbar(frame))
        with Image.open(ROOT/'tests/fixtures/hotbar_towers.png') as old:
            self.assertFalse(tower_hotbar(old))

    def test_actual_price_changes_are_read_without_tower_icons(self):
        from tds_auto.hotbar import read_hotbar
        for cost in (175,250,300):
            frame=Image.new('RGB',(1920,991))
            draw=ImageDraw.Draw(frame)
            draw.text((734,947),f'${cost}',font=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',20),fill=(0,255,0))
            draw.rectangle((720,890,805,940),fill='magenta')
            result=read_hotbar(frame)
            self.assertTrue(result.valid)
            self.assertEqual(result.price,cost)
