"""Read-only OCR integration checks on small account-free HUD fixtures."""
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from PIL import Image,ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
try:
    from tds_auto.resources import HudReader, parse_cash, parse_count, parse_level, parse_wave
except ImportError:
    HudReader = None


class ResourceTests(unittest.TestCase):


    def test_native_ready_zero_fraction_stops_before_a_polarity_invents_wave_ten(self):
        from tds_auto.resources import read_hardcore_wave, LocalOCR
        frame=Image.open(ROOT/'tests/fixtures/hardcore_ready_zero_wave_dec3_native.png')
        ocr=LocalOCR();calls=[];original=ocr.read
        def read(crop):
            calls.append(crop.size)
            return original(crop)
        ocr.read=read
        self.assertIsNone(read_hardcore_wave(frame,ocr))
        self.assertEqual(len(calls),1,'The complete 0/45 read must not be thrown away.')

    def test_native_count_three_reuses_complete_agreement_from_distinct_bounds(self):
        frame=Image.open(ROOT/'tests/fixtures/hardcore_count3_dec3_native.png')
        reader=HudReader(hardcore=True)
        self.assertIsNone(reader.count_from_pixels(frame))
        calls=[]
        original=reader.ocr.read
        def read(crop):
            calls.append(crop.size)
            return original(crop)
        reader.ocr.read=read
        self.assertEqual(reader.read(frame).tower_count,3)
        self.assertNotIn((67,30),calls,'Two existing bounds must avoid the redundant slash-clipping read.')
        missing=frame.copy()
        missing.paste((0,0,0),(1301,930,1415,987))
        self.assertIsNone(HudReader(hardcore=True).read(missing).tower_count)

    def test_native_farm_placement_requires_the_current_complete_level_zero_glyph(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_farm_level0_dec3_native.png') as source:
            frame=source.copy()
        reader=HudReader(hardcore=True)
        result=reader.read(frame)
        self.assertEqual((result.cash,result.tower_count,result.tower_name,result.level,result.upgrade_cost),
                         (950,1,'Farm',0,200))
        missing=frame.copy();missing.paste('black',(85,440,130,480))
        self.assertIsNone(reader.level_from_pixels(missing))
        missing=frame.copy();missing.paste('black',(92,451,101,473))
        self.assertIsNone(reader.level_from_pixels(missing))

    def test_native_zero43_whole_fraction_retains_strict_pixel_evidence(self):
        for name in ('hardcore_ready_dec3_native.png','hardcore_ready_dec3_relaunch_native.png'):
            with Image.open(ROOT/'tests/fixtures'/name) as source:
                frame=source.copy()
            for reader in (HudReader(),HudReader(hardcore=True)):
                self.assertEqual(reader.count_from_pixels(frame),0)
                for box in ((1274,940,1289,974),(1300,940,1370,974)):
                    missing=frame.copy();missing.paste('black',box)
                    with self.subTest(frame=name,missing=box):
                        self.assertIsNone(reader.count_from_pixels(missing))

    def test_local_ocr_reuses_one_thread_loop_across_instances_and_propagates_errors(self):
        import asyncio,threading
        from tds_auto import resources
        loops=[]
        async def read(_):
            loops.append(asyncio.get_running_loop())
            if len(loops)==2:
                raise OSError('observed OCR failure')
            return 'exact text'
        async def lines(_):
            loops.append(asyncio.get_running_loop())
            return [('exact text',(1,2,3,4))]
        first=object.__new__(resources.LocalOCR);first._read=read
        second=object.__new__(resources.LocalOCR);second._read_lines=lines
        runtime=threading.local()
        with patch.object(resources,'_OCR_RUNTIME',runtime,create=True):
            try:
                self.assertEqual(first.read(None),'exact text')
                with self.assertRaisesRegex(OSError,'observed OCR failure'):
                    first.read(None)
                self.assertEqual(second.read_lines(None),[('exact text',(1,2,3,4))])
                self.assertEqual(len(set(loops)),1,'OCR must not allocate an event loop/socketpair for every read.')
            finally:
                runner=getattr(runtime,'runner',None)
                if runner is not None:
                    runner.close()

    def setUp(self):
        self.assertIsNotNone(HudReader, "cash/count/level reader has not been implemented")

    def test_real_hud_cash_and_count_before_and_after_placement(self):
        reader = HudReader()
        for file, cash, count in (("hud_750", 750, 0), ("hud_500", 500, 1), ("hud_350", 350, 1)):
            with self.subTest(file=file), Image.open(ROOT / "tests/fixtures" / f"{file}.png") as frame:
                result = reader.read(frame)
                self.assertEqual((result.cash, result.tower_count), (cash, count))

    def test_golden_pixel_count_ten_requires_the_complete_registered_fraction(self):
        golden,hardcore=HudReader(),HudReader(hardcore=True)
        for value in (9,10,11,18):
            with self.subTest(value=value):
                frame=Image.new('RGB',(1920,991))
                with Image.open(ROOT/'assets/ui_2191'/f'count_{value}.png') as glyphs:
                    frame.paste(glyphs,(1274,940))
                self.assertEqual(golden.count_from_pixels(frame),value if value<=10 else None)
                self.assertEqual(hardcore.count_from_pixels(frame),value)
        with Image.open(ROOT/'assets/ui_2191/count_10.png') as glyphs:
            frame=Image.new('RGB',(1920,991))
            frame.paste(glyphs,(1274,940))
            frame.paste('black',(1301,943,1310,971))
            self.assertNotEqual(golden.count_from_pixels(frame),10)
            frame=Image.new('RGB',(1920,991))
            frame.paste(glyphs,(1280,940))
            self.assertNotEqual(golden.count_from_pixels(frame),10)

    def test_native_optional_tower_count_requires_both_crops_to_read_19_over_40(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v052_hardcore_optional_count19.png') as counter:
            frame.paste(counter,(1260,930))
        reader=HudReader(hardcore=True)
        self.assertEqual(reader.read(frame).tower_count,19)
        frame.paste('black',(1315,942,1370,974))
        self.assertIsNone(reader.read(frame).tower_count)

    def test_selected_level_and_next_cost_change_after_upgrade(self):
        reader = HudReader()
        for file, level, cost in (("hud_500", 0, 150), ("hud_350", 1, 600)):
            with self.subTest(file=file), Image.open(ROOT / "tests/fixtures" / f"{file}.png") as frame:
                result = reader.read(frame)
                self.assertEqual((result.tower_name, result.level, result.upgrade_cost), ("Scout", level, cost))

    def test_unambiguous_higher_level_text_is_supported(self):
        for level in (2,3,4):
            with Image.open(ROOT/'tests/fixtures'/f'hud_level{level}_synthetic.png') as frame:
                self.assertEqual(HudReader().read(frame).level,level)

    def test_live_level2_cash_517_survives_ocr_polarity_error(self):
        with Image.open(ROOT/'tests/fixtures/hud_517_level2.png') as frame:
            result=HudReader().read(frame)
            self.assertEqual((result.cash,result.level,result.upgrade_cost),(517,2,1800))

    def test_hardcore_native_farm_level1_in_tight_labeled_crop(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_f2_level1_narrow_crop_20261120.png') as frame:
            result=HudReader(hardcore=True).read(frame)
        self.assertEqual((result.tower_name,result.level),('Farm',1))

    def test_hardcore_selected_farm_uses_mask_when_native_title_ocr_is_empty(self):
        reader = HudReader(hardcore=True)
        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT/'tests/fixtures/hardcore_farm_title_native_blank_ocr.png') as title:
            frame.paste(title, reader.title_box[:2])
        self.assertEqual(reader.read(frame).tower_name, 'Farm')
        frame.paste('black', reader.title_box)
        self.assertIsNone(reader.read(frame).tower_name)

    def test_hardcore_second_native_farm_level1_uses_bounded_variant(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_f2_level1_offset_20261120.png') as frame:
            result=HudReader(hardcore=True).read(frame)
        self.assertEqual((result.tower_name,result.level),('Farm',1))

    def test_preview_count_ocr_uses_alternate_polarity_without_guessing(self):
        with Image.open(ROOT/'tests/fixtures/hud_preview_count1.png') as frame:
            self.assertEqual(HudReader().read(frame).tower_count,1)

    def test_cash_digits_are_read_when_dollar_sign_confuses_ocr(self):
        with Image.open(ROOT/'tests/fixtures/hud_cash355.png') as frame:
            self.assertEqual(HudReader().read(frame).cash,355)

    def test_cash_uses_conservative_lower_amount_when_displays_differ(self):
        with Image.open(ROOT/'tests/fixtures/hud_cash626_agreement.png') as frame:
            self.assertEqual(HudReader().read(frame).cash,626)
        with Image.open(ROOT/'tests/fixtures/hud_cash_disagreement.png') as frame:
            self.assertEqual(HudReader().read(frame).cash,626)
        with Image.open(ROOT/'tests/fixtures/hud_dollar_as5_379.png') as frame:
            self.assertEqual(HudReader().read(frame).cash,379)
        with Image.open(ROOT/'tests/fixtures/hud_cash_animation43_45.png') as frame:
            self.assertEqual(HudReader().read(frame).cash,43)

    def test_green_upgrade_cost_1800_uses_color_mask_and_enabled_background(self):
        with Image.open(ROOT/'tests/fixtures/hud_green1800.png') as frame:
            h=HudReader().read(frame)
            self.assertEqual((h.level,h.upgrade_cost,h.upgrade_affordable),(2,1800,True))

    def test_live_maxed_scout_requires_full_upgrade_label(self):
        with Image.open(ROOT/'tests/fixtures/hud_max4.png') as frame:
            h=HudReader().read(frame)
            self.assertEqual(h.level,4)
            self.assertTrue(h.maxed)
            self.assertFalse(h.upgrade_affordable)

    def test_level_glyph_tolerates_observed_single_pixel_horizontal_layout_shift(self):
        for name in ('hud_shifted_level0','hud_xy_shift_level0'):
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as frame:
                self.assertEqual(HudReader().read(frame).level,0)

    def test_hovered_scout_tooltip_proves_only_a_selection_target(self):
        from tds_auto import resources
        self.assertTrue(hasattr(resources,'hovered_scout_at'))
        with Image.open(ROOT/'tests/fixtures/scout_hover_no_selection.png') as frame:
            self.assertTrue(resources.hovered_scout_at(frame,(1020,328)))
            frame=frame.copy()
        frame.paste('black',(1030,254,1180,335))
        self.assertFalse(resources.hovered_scout_at(frame,(1020,328)))
        self.assertFalse(resources.hovered_scout_at(frame,(1800,300)))

    def test_native_hover_border_cannot_hide_the_exact_owner_and_scout_text(self):
        from tds_auto.resources import LocalOCR,hovered_scout_at
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_owned_hover_border_roi.png') as crop:
            frame.paste(crop,(1045,240))
        ocr=LocalOCR()
        self.assertTrue(hovered_scout_at(frame,(1035,325),ocr))
        for box in ((1045,250,1200,290),(1054,294,1125,330)):
            obscured=frame.copy();obscured.paste('black',box)
            with self.subTest(missing=box):
                self.assertFalse(hovered_scout_at(obscured,(1035,325),ocr))
        self.assertFalse(hovered_scout_at(frame,(500,500),ocr))

    def test_native_hardcore_nineteen_requires_exact_fraction_and_agreeing_views(self):
        from unittest.mock import patch
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/hardcore_count19_native_roi.png') as crop:
            frame.paste(crop,(1260,930))
        reader=HudReader(hardcore=True)
        self.assertEqual(reader.read(frame).tower_count,19)
        missing=frame.copy();missing.paste('black',(1306,943,1340,974))
        self.assertIsNone(reader.read(missing).tower_count)
        original=reader.ocr.read
        with patch.object(reader.ocr,'read',side_effect=lambda image:
                          '18 / 40' if image.size==crop.size and image.tobytes()==crop.tobytes()
                          else original(image)):
            self.assertIsNone(reader.read(frame).tower_count)

    def test_unreadable_hud_does_not_invent_resources(self):
        result = HudReader().read(Image.new("RGB", (1920, 991)))
        self.assertIsNone(result.cash)
        self.assertIsNone(result.tower_count)
        self.assertIsNone(result.level)

    def test_golden_native_nine_count_requires_full_glyph_and_capacity(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_nine_of43_native_roi.png') as crop:
            frame.paste(crop,(1260,930))
        r=HudReader()
        self.assertEqual(r.count_from_pixels(frame),9)
        invalid=frame.copy()
        invalid.paste('black',(1308,940,1342,974))
        self.assertIsNone(r.count_from_pixels(invalid))
        self.assertIsNone(r.read(invalid).tower_count)

    def test_golden_wave15_uses_two_complete_matching_native_crops(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_wave15_native_roi.png') as crop:
            frame.paste(crop,(542,69))
        reader=HudReader()
        self.assertEqual(reader.read(frame).wave,15)
        missing=frame.copy()
        missing.paste('black',(587,77,650,120))
        self.assertIsNone(reader.read(missing).wave)
        broad=frame.crop((542,69,700,133))
        original=reader.ocr.read
        with patch.object(reader.ocr,'read',side_effect=lambda image:
                          '16/20' if image.size==broad.size else original(image)):
            self.assertIsNone(reader.read(frame).wave)

    def test_golden_count_of43_reuses_exact_agreeing_native_bounds(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_two_of43_native_roi.png') as crop:
            frame.paste(crop,(1260,930))
        reader=HudReader()
        with patch.object(reader,'count_from_pixels',return_value=None):
            self.assertEqual(reader.read(frame).tower_count,2)
            clipped=frame.copy()
            clipped.paste('black',(1307,940,1341,974))
            self.assertIsNone(reader.read(clipped).tower_count)
            broad=ImageOps.invert(frame.crop((1260,930,1415,987)).convert('RGB'))
            original=reader.ocr.read
            with patch.object(reader.ocr,'read',side_effect=lambda image:
                              '3/43' if image.size==broad.size and image.tobytes()==broad.tobytes()
                              else original(image)):
                self.assertIsNone(reader.read(frame).tower_count)

    def test_native_43_capacity_requires_the_complete_observed_fraction(self):
        frame=Image.new('RGB',(1920,991))
        reader=HudReader(hardcore=True)
        for name in ('hardcore_zero_of43_native_roi.png','hardcore_zero_of43_shadow_roi.png'):
            with Image.open(ROOT/'tests/fixtures'/name) as source:
                frame.paste(source,(1260,930))
            self.assertEqual(reader.read(frame).tower_count,0)
            with patch.object(reader,'count_from_pixels',return_value=None):
                self.assertEqual(reader.read(frame).tower_count,0)
        with Image.open(ROOT/'tests/fixtures/hardcore_ten_of43_native_roi.png') as source:
            frame.paste(source,(1260,930))
        self.assertEqual(reader.read(frame).tower_count,10)
        broad=ImageOps.invert(frame.crop((1260,930,1415,987)).convert('RGB'))
        original=reader.ocr.read
        for conflict in ('11/43','10/40'):
            with patch.object(reader,'count_from_pixels',return_value=None), \
                 patch.object(reader.ocr,'read',side_effect=lambda image:
                              conflict if image.size==broad.size and image.tobytes()==broad.tobytes()
                              else original(image)):
                self.assertIsNone(reader.read(frame).tower_count)
        for text,value in (('0/43',0),('19 / 43',19),('43/43',43)):
            self.assertEqual(parse_count(text),value)
        for text in ('44/43','19/41','19/42','19/4','19/4S','19 43','19/43 40'):
            self.assertIsNone(parse_count(text))

    def test_native_juggernaut_zero44_and_complete_capacity_remain_exact(self):
        for text,value in (('0/44',0),('19 / 44',19),('44/44',44)):
            self.assertEqual(parse_count(text),value)
        for text in ('45/44','19/42','19/4','O/44','19/44 43'):
            self.assertIsNone(parse_count(text))
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/hardcore_zero_of44_native_roi.png') as source:
            frame.paste(source,(1260,930))
        reader=HudReader(hardcore=True)
        self.assertEqual(reader.count_from_pixels(frame),0)
        for missing in ((1274,940,1289,974),(1300,940,1370,974)):
            incomplete=frame.copy();incomplete.paste('black',missing)
            self.assertIsNone(reader.count_from_pixels(incomplete))

    def test_whole_native_44_bank_preserves_strategy_limits_and_missing_suffix_rejection(self):
        hardcore=HudReader(hardcore=True);golden=HudReader()
        for count in range(1,19):
            frame=Image.new('RGB',(1920,991))
            with Image.open(ROOT/'assets/ui_2191'/f'count_44_{count}.png') as glyph:
                frame.paste(glyph,(1274,940))
            with self.subTest(count=count):
                self.assertEqual(hardcore.count_from_pixels(frame),count)
                self.assertEqual(golden.count_from_pixels(frame),count if count<=10 else None)
                frame.paste('black',(1300,940,1370,974))
                self.assertIsNone(hardcore.count_from_pixels(frame))

    def test_golden_count43_recovers_when_both_initial_views_are_blank(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_count7_of43_native_roi.png') as crop:
            frame.paste(crop,(1260,930))
        reader=HudReader()
        self.assertIsNone(reader.count_from_pixels(frame))
        self.assertEqual(reader.read(frame).tower_count,7)
        broad=ImageOps.invert(frame.crop((1260,930,1415,987)).convert('RGB'))
        original=reader.ocr.read
        for conflict in ('8/43','7/40'):
            with patch.object(reader.ocr,'read',side_effect=lambda image:
                              conflict if image.size==broad.size and image.tobytes()==broad.tobytes()
                              else original(image)):
                self.assertIsNone(reader.read(frame).tower_count)
        frame.paste('black',(1301,930,1415,987))
        self.assertIsNone(reader.read(frame).tower_count)

    def test_native_golden_zero46_requires_complete_fraction(self):
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/golden_zero_of46_native_roi.png') as crop:
            frame.paste(crop,(1260,930))
        for reader in (HudReader(),HudReader(hardcore=True)):
            self.assertEqual(reader.count_from_pixels(frame),0)
            self.assertEqual(reader.read(frame).tower_count,0)
            for box in ((1274,940,1289,974),(1300,940,1370,974)):
                missing=frame.copy();missing.paste('black',box)
                self.assertIsNone(reader.count_from_pixels(missing))
                self.assertIsNone(reader.read(missing).tower_count)
        self.assertEqual(parse_count('0/46'),0)
        self.assertEqual(parse_count('46/46'),46)
        for text in ('47/46','0/45','0/47','O/46','0 46'):
            self.assertIsNone(parse_count(text))

    def test_golden_saved_count_failures_require_distinct_complete_bounds(self):
        for attempt, count in ((4,4),(5,3),(6,7),(11,7),(13,7)):
            frame=Image.new('RGB',(1920,991))
            with Image.open(ROOT/f'tests/fixtures/golden_count_dec4_{attempt}_{count}_roi.png') as crop:
                frame.paste(crop,(1260,930))
            reader=HudReader()
            with self.subTest(attempt=attempt):
                self.assertEqual(reader.read(frame).tower_count,count)
                erased=frame.copy(); erased.paste('black',(1301,930,1415,987))
                self.assertIsNone(reader.read(erased).tower_count)

    def test_golden_unresolved_count_needs_independent_bounds_and_rejects_conflicts(self):
        frame=Image.new('RGB',(1920,991))
        reader=HudReader()
        # Two polarities of one crop are not two independent bounds.
        for wide in ('', '8/43', '7/40', '7/43'):
            def read(view):
                if view.size==(67,30): return '7/43'
                if view.size==(84,43): return wide
                return ''
            with self.subTest(wide=wide), patch.object(reader,'count_from_pixels',return_value=None), patch.object(reader.ocr,'read',side_effect=read):
                self.assertEqual(reader.read(frame).tower_count,7 if wide=='7/43' else None)

    def test_whole_native_43_glyphs_keep_count_limits_and_reject_the_false_fourteen(self):
        hardcore=HudReader(hardcore=True);golden=HudReader()
        for count in range(20):
            frame=Image.new('RGB',(1920,991))
            with Image.open(ROOT/'assets/ui_2191'/f'count_43_{count}.png') as glyph:
                frame.paste(glyph,(1274,940))
            self.assertEqual(hardcore.count_from_pixels(frame),count if count<=18 else None)
            self.assertEqual(golden.count_from_pixels(frame),count if count<=10 else None)
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/hardcore_twelve_of43_native_roi.png') as source:
            frame.paste(source,(1260,930))
        self.assertEqual(hardcore.read(frame).tower_count,12)
        # The inverted tight OCR says 14 on this native 12/43. When pixel
        # evidence is unavailable, conflicting full fractions must stay unknown.
        with patch.object(hardcore,'count_from_pixels',return_value=None):
            self.assertIsNone(hardcore.read(frame).tower_count)

    def test_cash_parser_rejects_guessing_and_ambiguous_values(self):
        for text in ("$I50", "$1.2K", "$-2", "$1,20", "150 600", "", "$10000000"):
            self.assertIsNone(parse_cash(text))
        self.assertEqual(parse_cash("$1,250"), 1250)
        self.assertEqual(parse_cash("$0"), 0)

    def test_tower_count_rejects_other_limits_or_overflow(self):
        self.assertEqual(parse_count("1 / 40"), 1)
        for text in ("41/40", "1/6", "I/40", "40", ""):
            self.assertIsNone(parse_count(text))

    def test_level_parser_requires_explicit_label(self):
        self.assertEqual(parse_level("Level: 1"), 1)
        for text in ("Cost: 150", "Level: I", "Level: 99", ""):
            self.assertIsNone(parse_level(text))

    def test_hardcore_wave11_requires_two_independently_valid_crops(self):
        from tds_auto.resources import read_hardcore_wave
        with Image.open(ROOT/'tests/fixtures/hardcore_wave11_native_ui_crop.png') as crop:
            frame=Image.new('RGB',(1920,991))
            frame.paste(crop,(542,69))
        ocr=HudReader(hardcore=True).ocr
        self.assertEqual(read_hardcore_wave(frame,ocr),11)
        frame.paste('black',(595,83,669,117))
        self.assertIsNone(read_hardcore_wave(frame,ocr))

    def test_live_easy_wave_fraction_is_read_without_confusing_total(self):
        with Image.open(ROOT / "tests/fixtures/hud_wave4.png") as frame:
            self.assertEqual(HudReader().read(frame).wave, 4)
        with Image.open(ROOT/'tests/fixtures/hud_wave12.png') as frame:
            self.assertEqual(HudReader().read(frame).wave,12)
        with Image.open(ROOT/'tests/fixtures/hud_wave9.png') as frame:
            self.assertEqual(HudReader().read(frame).wave,9)
        self.assertEqual(parse_wave("4 / 20"), 4)
        for text in ("4 / 40", "21 / 20", "--", "I / 20", "20"):
            self.assertIsNone(parse_wave(text))

    def test_seventh_tower_counter_is_confirmed_from_its_ui_glyphs(self):
        with Image.open(ROOT/'tests/fixtures/hud_count_seven.png') as frame:
            hud=HudReader().read(frame)
            self.assertEqual((hud.cash,hud.tower_count),(3293,7))
            frame.paste('black',(1294,940,1370,974))
            self.assertIsNone(HudReader().read(frame).tower_count)
