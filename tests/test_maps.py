import unittest,sys
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
try:
    from tds_auto.maps import read_boards,find_target,Board
except ImportError:
    read_boards=None

class MapTests(unittest.TestCase):
    def test_holiday_platform_depth_discriminates_equal_board_spacing(self):
        from tds_auto.maps import holiday_rail_depth,holiday_rail_entry,holiday_landing_clear
        for name,expected in (('depth_good',True),('depth_short',False),('depth_early',False)):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_{name}_dec6_roi.png') as source:
                frame=source.copy()
            self.assertIs(holiday_rail_depth(frame),expected,name)
            if name=='depth_short':
                self.assertTrue(holiday_rail_entry(frame))
                self.assertTrue(holiday_landing_clear(frame))
            if expected:
                frame.paste('black',(1044,450,1092,653))
                self.assertIsNone(holiday_rail_depth(frame))
        self.assertIsNone(holiday_rail_depth(Image.new('RGB',(1920,991))))

    def test_holiday_rail_staging_uses_alternate_strip_only_with_two_top_occlusions(self):
        from tds_auto.maps import holiday_rail_depth
        with Image.open(ROOT/'tests/fixtures/holiday_rail_staging_occlusion_dec6_roi.png') as source:
            frame=source.copy()
        self.assertIsNone(holiday_rail_depth(frame))
        self.assertIs(holiday_rail_depth(frame,staging=True),True)
        for box in ((1044,450,1068,653),(1089,450,1113,653),(1113,450,1137,653)):
            changed=frame.copy()
            changed.paste('black',box)
            self.assertIsNone(holiday_rail_depth(changed,staging=True))
        with Image.open(ROOT/'tests/fixtures/holiday_rail_depth_short_dec6_roi.png') as short:
            self.assertIs(holiday_rail_depth(short,staging=True),False)

    def test_holiday_rail_mixed_post_occlusion_is_staging_only(self):
        from tds_auto.maps import holiday_rail_depth,holiday_rail_entry
        with Image.open(ROOT/'tests/fixtures/holiday_rail_mixed_depth_dec6_2036_roi.png') as source:
            frame=source.copy()
        self.assertTrue(holiday_rail_entry(frame))
        self.assertIsNone(holiday_rail_depth(frame))
        self.assertIs(holiday_rail_depth(frame,staging=True),True)
        for box in ((1044,450,1068,653),(1068,450,1092,653),
                    (1089,450,1113,653),(1113,450,1137,653)):
            missing=frame.copy();missing.paste('black',box)
            self.assertIsNone(holiday_rail_depth(missing,staging=True),box)
        with Image.open(ROOT/'tests/fixtures/holiday_rail_depth_short_dec6_roi.png') as short:
            self.assertIs(holiday_rail_depth(short,staging=True),False)

    def test_holiday_vip_gift_shadow_keeps_both_independent_stripe_witnesses(self):
        from tds_auto.maps import voting_floor
        def supported(frame):
            return voting_floor(frame,holiday=True,vip=True,for_strafe=True)
        for n,expected in ((8,False),(9,True),(10,True)):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_gift_shadow_dec6_{n:02}_roi.png') as frame:
                self.assertEqual(supported(frame),expected)
                if expected:
                    for b in ((1340,835,1400,875),(1460,875,1520,915),(835,680,875,735)):
                        missing=frame.copy();missing.paste('black',b)
                        self.assertFalse(supported(missing),b)

    def test_holiday_vip_early_curved_rim_requires_both_high_pad_anchors(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_early_curved_rim_dec6_roi.png') as source:
            frame=source.copy()
        def verified(im):
            return voting_floor(im,holiday=True,vip=True,for_strafe=True)
        self.assertFalse(voting_floor(frame,holiday=True,for_strafe=True))
        self.assertTrue(verified(frame))
        for box in ((835,680,875,735),(1280,640,1340,680),(1520,680,1580,720)):
            changed=frame.copy();changed.paste('black',box)
            self.assertFalse(verified(changed),box)
        changed=frame.copy();changed.paste((253,0,0),(1020,680,1080,735))
        self.assertFalse(verified(changed))

    def test_holiday_rail_fixed_post_variations_keep_three_snow_witnesses(self):
        from tds_auto.maps import holiday_landing_clear
        for name,expected in (('post_shift_clear',True),('post_full_clear',True),
                              ('post_shift_train_right',False),('post_other_train_left',False),
                              ('post_full_train_left',False)):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_{name}_dec6_roi.png') as source:
                frame=source.copy()
            self.assertIs(holiday_landing_clear(frame),expected,name)
            if expected:
                for box in ((835,435,875,490),(1020,435,1055,490),
                            (1135,435,1175,490),(1085,382,1140,411),
                            (1085,505,1140,530)):
                    changed=frame.copy();changed.paste('black',box)
                    self.assertFalse(holiday_landing_clear(changed),box)

    def test_holiday_far_right_post_requires_both_adjacent_clear_snow_patches(self):
        from tds_auto.maps import holiday_landing_clear
        root=ROOT/'tests/fixtures'
        with Image.open(root/'holiday_rail_far_post_clear_dec7_roi.png') as clean,              Image.open(root/'holiday_rail_far_post_blocked_dec7_roi.png') as blocked:
            self.assertTrue(holiday_landing_clear(clean))
            self.assertFalse(holiday_landing_clear(blocked))
            for box in ((835,435,875,490),(1020,435,1055,490),(1065,435,1105,490),
                        (1160,435,1200,490),(1105,382,1154,411),(1105,505,1154,530)):
                changed=clean.copy()
                changed.paste('black',box)
                self.assertFalse(holiday_landing_clear(changed),box)

    def test_holiday_left_post_keeps_evidence_on_both_sides_and_the_opposite_lane(self):
        from tds_auto.maps import holiday_landing_clear
        for name,expected in (('clear',True),('train',False),('wide',False)):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_left_post_{name}_dec7_1328_roi.png') as frame:
                self.assertEqual(holiday_landing_clear(frame),expected,name)
                if expected:
                    for box in ((782,435,828,490),(908,435,928,490),(1020,435,1055,490),
                                (1090,435,1130,490),(832,382,912,411),(832,505,912,530)):
                        changed=frame.copy()
                        changed.paste('black',box)
                        self.assertFalse(holiday_landing_clear(changed),box)

    def test_holiday_middle_post_requires_three_snow_regions_and_a_full_shaft(self):
        from tds_auto.maps import holiday_landing_clear
        with Image.open(ROOT/'tests/fixtures/holiday_rail_middle_post_dec7_roi.png') as frame:
            self.assertTrue(holiday_landing_clear(frame))
            for box in ((835,435,875,490),(1020,435,1055,490),(1108,435,1148,490),
                        (1135,435,1175,490),(1054,382,1107,411),(1054,505,1107,530)):
                changed=frame.copy()
                changed.paste('black',box)
                self.assertFalse(holiday_landing_clear(changed),box)
            with Image.open(ROOT/'tests/fixtures/holiday_rail_post_shift_train_right_dec6_roi.png') as train:
                box=(1108,435,1175,490)
                changed=frame.copy()
                changed.paste(train.crop(box),box[:2])
                self.assertFalse(holiday_landing_clear(changed))

    def test_holiday_middle_post_shift_requires_independent_snow_and_wood(self):
        from tds_auto.maps import holiday_landing_clear
        with Image.open(ROOT/'tests/fixtures/holiday_rail_middle_post_shift_dec7_1406_roi.png') as frame:
            self.assertTrue(holiday_landing_clear(frame))
            for box in ((835,435,875,490),(1020,435,1055,490),(1108,435,1148,490),
                        (1135,435,1175,490),(1054,382,1107,411),(1054,505,1107,530)):
                changed=frame.copy()
                changed.paste('black',box)
                self.assertFalse(holiday_landing_clear(changed),box)

    def test_holiday_near_left_vote_grayscale_requires_full_literal(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/holiday_vote_left_gray_dec7_roi.png') as frame:
            self.assertIsNone(visible_target(frame,holiday=True))
            target=visible_target(frame,holiday=True,near_left_vote=True)
            self.assertEqual((target.index,target.title),(1,'Dead Ahead'))
            partial=frame.copy()
            partial.paste('black',(876,257,938,287))
            self.assertIsNone(visible_target(partial,holiday=True,near_left_vote=True))

    def test_holiday_train_cart_pair_vetoes_two_apparently_clear_snow_patches(self):
        from tds_auto.maps import holiday_landing_clear
        for attempt,expected in (('006',True),('007',False)):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_cart_corridor_dec6_{attempt}_roi.png') as frame:
                self.assertEqual(holiday_landing_clear(frame),expected,attempt)

    def test_holiday_near_edge_fragment_cannot_invalidate_three_complete_titles(self):
        from tds_auto.maps import _holiday_header_boxes,visible_target,read_boards
        with Image.open(ROOT/'tests/fixtures/holiday_near_right_fragment_dec6_roi.png') as source:
            frame=source.copy()
        boxes=_holiday_header_boxes(frame)
        self.assertEqual(len(boxes),3)
        self.assertEqual(visible_target(frame,'Dead Ahead',holiday=True).title,'Dead Ahead')
        self.assertEqual(read_boards(frame,holiday=True),())
        frame.paste('black',boxes[0])
        self.assertIsNone(visible_target(frame,'Dead Ahead',holiday=True))

    def test_holiday_vip_complete_caption_fallback_keeps_exact_keycap_gate(self):
        from tds_auto.maps import _vip_prompt_evidence
        for step,x in ((11,1222),(12,1107)):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_full_caption_dec6_{step}.png') as source:
                frame=source.copy()
            detail=_vip_prompt_evidence(frame,holiday=True)
            self.assertGreaterEqual(detail['keycap_score'],.93)
            self.assertTrue(detail['confirmed'])
            frame.paste('black',(x-80,538,x+181,621))
            self.assertFalse(_vip_prompt_evidence(frame,holiday=True)['confirmed'])

    def test_holiday_clearance_excludes_fixed_post_but_rejects_train_on_either_side(self):
        from tds_auto.maps import holiday_landing_clear
        for stage,expected in (('post_clear',True),('post_train_right',False),('post_train_left',False)):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_{stage}_dec5_roi.png') as source:
                frame=source.copy()
            self.assertEqual(holiday_landing_clear(frame),expected,stage)
            if expected:
                for box in ((835,435,875,490),(1090,435,1130,490)):
                    changed=frame.copy();changed.paste('black',box)
                    self.assertFalse(holiday_landing_clear(changed),box)

    def test_holiday_entry_rejects_distance_that_left_the_native_avatar_on_track(self):
        from tds_auto.maps import holiday_rail_entry,holiday_platform
        for name,expected in (('too_far_post',False),('verified_landing',True)):
            with Image.open(ROOT/f'tests/fixtures/holiday_entry_{name}_dec5_roi.png') as frame:
                self.assertTrue(holiday_platform(frame))
                self.assertEqual(holiday_rail_entry(frame),expected,name)

    def test_entry_spacing_rejects_early_poses_without_a_verified_landing(self):
        from tds_auto.maps import holiday_rail_entry,holiday_platform
        for name,expected in (('holiday_entry_before_spacing_dec5_roi.png',False),
                              ('holiday_entry_spacing_variance_dec5_roi.png',False),
                              ('holiday_entry_replay_spawn_dec5_roi.png',False),
                              ('holiday_entry_replay_step_dec5_roi.png',False),
                              ('holiday_entry_post_before_dec5_roi.png',False),
                              ('holiday_entry_post_at_rail_dec5_roi.png',False),
                              ('holiday_entry_buried_at_rail_dec5_roi.png',False)):
            with Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertTrue(holiday_platform(frame))
                self.assertEqual(holiday_rail_entry(frame),expected,name)

    def test_holiday_rail_uses_real_lower_panel_not_a_projected_missing_board(self):
        from tds_auto.maps import holiday_rail_entry
        with Image.open(ROOT/'tests/fixtures/holiday_entry_buried_spawn_dec5_roi.png') as spawn:
            self.assertFalse(holiday_rail_entry(spawn))
        with Image.open(ROOT/'tests/fixtures/holiday_entry_buried_verified_landing_dec5_roi.png') as source:
            frame=source.copy()
        self.assertTrue(holiday_rail_entry(frame))
        frame.paste('black',(1020,285,1115,315))
        self.assertFalse(holiday_rail_entry(frame))

    def test_rail_stationary_recenter_requires_real_panels_and_verified_depth(self):
        from tds_auto.maps import holiday_rail_recenter,holiday_rail_entry
        with Image.open(ROOT/'tests/fixtures/holiday_rail_center_right_dec6_1727_roi.png') as src:
            frame=src.copy()
        self.assertFalse(holiday_rail_entry(frame))
        self.assertEqual(holiday_rail_recenter(frame),11)
        frame.paste('black',(1050,240,1150,315))
        self.assertIsNone(holiday_rail_recenter(frame))
        with Image.open(ROOT/'tests/fixtures/holiday_rail_center_short_dec6_1727_roi.png') as frame:
            self.assertIsNone(holiday_rail_recenter(frame))

    def test_rail_stationary_recenter_can_use_the_verified_narrow_post_row(self):
        from tds_auto.maps import holiday_rail_recenter,holiday_rail_entry
        for name,expected in (('short_post',None),('right_post',6),('wide_post',None)):
            with self.subTest(name=name), Image.open(ROOT/f'tests/fixtures/holiday_rail_recenter_{name}_dec6_1800_roi.png') as source:
                frame=source.copy()
                self.assertFalse(holiday_rail_entry(frame))
                self.assertEqual(holiday_rail_recenter(frame),expected)
                frame.paste('black',(915,290,1015,315))
                self.assertIsNone(holiday_rail_recenter(frame))

    def test_rail_narrow_post_recovers_a_real_panel_without_accepting_a_column(self):
        from tds_auto.maps import _holiday_header_boxes,holiday_rail_entry
        root=ROOT/'tests/fixtures'
        with Image.open(root/'holiday_rail_narrow_post_dec6_1647_roi.png') as frame:
            self.assertEqual(len(_holiday_header_boxes(frame)),3)
            self.assertEqual(len(_holiday_header_boxes(frame,camera=True)),3)
            self.assertTrue(holiday_rail_entry(frame))
            missing=frame.copy()
            missing.paste('black',(900,290,979,315))
            self.assertFalse(holiday_rail_entry(missing))
        for name in ('short','wide_post'):
            with Image.open(root/f'holiday_rail_{name}_dec6_1647_roi.png') as frame:
                self.assertFalse(holiday_rail_entry(frame),name)

    def test_holiday_vip_wider_caption_reads_exactly_on_two_native_frames(self):
        from tds_auto.maps import _vip_prompt_evidence
        for n in (12,13):
            with Image.open(ROOT/'tests/fixtures'/f'holiday_vip_wider_exact_caption_{n}_dec5_roi.png') as source:
                frame=source.copy()
            self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'])
            frame.paste('black',(1030,580,1290,630))
            proof=_vip_prompt_evidence(frame,holiday=True)
            self.assertFalse(proof['confirmed'])
            self.assertGreaterEqual(proof['keycap_score'],.93)

    def test_holiday_vip_literal_caption_survives_left_oblique_view(self):
        from tds_auto.maps import _vip_prompt_evidence
        for n in ('003_11','003_12','005_10','005_11'):
            with self.subTest(frame=n), Image.open(ROOT/f'tests/fixtures/holiday_vip_caption_oblique_{n}_dec6_roi.png') as source:
                frame=source.copy()
                self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'])
                frame.paste('black',(1190,519,1465,600))
                proof=_vip_prompt_evidence(frame,holiday=True)
                self.assertGreaterEqual(proof['keycap_score'],.93)
                self.assertFalse(proof['confirmed'])

    def test_holiday_vip_literal_caption_uses_the_tighter_middle_oblique_region(self):
        from tds_auto.maps import _vip_prompt_evidence
        for n in (10,11):
            with self.subTest(n=n), Image.open(ROOT/f'tests/fixtures/holiday_vip_caption_middle_oblique_{n}_dec6_1847_roi.png') as source:
                frame=source.copy()
                self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'])
                frame.paste('black',(1220,522,1505,610))
                proof=_vip_prompt_evidence(frame,holiday=True)
                self.assertGreaterEqual(proof['keycap_score'],.93)
                self.assertFalse(proof['confirmed'])

    def test_holiday_midway_oblique_caption_requires_keycap_and_literal(self):
        from tds_auto.maps import _vip_prompt_evidence
        with Image.open(ROOT/'tests/fixtures/holiday_vip_caption_middle_dec7_1310_roi.png') as frame:
            self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'])
            no_caption=frame.copy()
            no_caption.paste('black',(1220,520,1480,592))
            proof=_vip_prompt_evidence(no_caption,holiday=True)
            self.assertGreaterEqual(proof['keycap_score'],.93)
            self.assertFalse(proof['confirmed'])
            no_key=frame.copy()
            no_key.paste('black',(1300,467,1355,518))
            self.assertFalse(_vip_prompt_evidence(no_key,holiday=True)['confirmed'])

    def test_holiday_near_oblique_caption_uses_the_same_bounded_hud_trim(self):
        from tds_auto.maps import _vip_prompt_evidence
        for n in (11,12):
            with self.subTest(n=n), Image.open(ROOT/f'tests/fixtures/holiday_vip_caption_near_oblique_{n}_dec6_1917_roi.png') as source:
                frame=source.copy()
                self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'])
                frame.paste('black',(1190,517,1490,610))
                proof=_vip_prompt_evidence(frame,holiday=True)
                self.assertGreaterEqual(proof['keycap_score'],.93)
                self.assertFalse(proof['confirmed'])

    def test_native_post_vote_full_title_survives_resized_glyph_antialiasing(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/holiday_post_vote_title_dec5_roi.png') as frame:
            target=visible_target(frame,'Dead Ahead',after_vote=True,holiday=True)
            self.assertIsNotNone(target)
            self.assertEqual((target.index,target.title),(1,'Dead Ahead'))

    def test_clipped_outer_caption_parts_keep_the_four_physical_panels(self):
        from tds_auto.maps import _holiday_header_boxes,visible_target
        with Image.open(ROOT/'tests/fixtures/holiday_near_split_clipped_dec5_roi.png') as frame:
            boxes=_holiday_header_boxes(frame)
            self.assertEqual(len(boxes),4)
            self.assertEqual(boxes[-1],(1848,240,1920,306))
            target=visible_target(frame,'Dead Ahead',holiday=True)
            self.assertIsNotNone(target)
            self.assertEqual((target.index,target.title),(1,'Dead Ahead'))

    def test_spawn_camera_excludes_post_above_caption_without_changing_title_reader(self):
        from tds_auto.maps import _holiday_header_boxes,spawn_board_row,read_boards
        for name in ('holiday_spawn_post_dec5_roi.png','holiday_post_caption_join_dec5_roi.png'):
            with Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertEqual(len(_holiday_header_boxes(frame)),3,name)
                self.assertEqual(len(_holiday_header_boxes(frame,camera=True)),4,name)
                self.assertIsNotNone(spawn_board_row(frame,holiday=True),name)
                self.assertEqual(read_boards(frame,holiday=True),(),name)

    def test_holiday_full_title_pixels_reject_other_names_and_incomplete_words(self):
        import numpy as np
        from tds_auto.maps import _holiday_header_boxes,holiday_dead_ahead_title,visible_target
        from unittest.mock import patch
        for name in ('decorated','near'):
            with Image.open(ROOT/f'tests/fixtures/holiday_dead_ahead_{name}_dec5_roi.png') as source:
                frame=source.copy()
            boxes=_holiday_header_boxes(frame)
            masks=[np.uint8(np.asarray(frame.crop(box)).max(axis=2)<100)*255 for box in boxes]
            self.assertTrue(holiday_dead_ahead_title(masks[0]),name)
            for mask in masks[1:]:
                self.assertFalse(holiday_dead_ahead_title(mask),name)
            with patch('tds_auto.maps.LocalOCR') as ocr:
                ocr.return_value.read.return_value=''
                target=visible_target(frame,holiday=True)
                self.assertEqual(target.title,'Dead Ahead')
                self.assertEqual(ocr.return_value.read.call_count,len(boxes)-1)
            erased=masks[0].copy();erased[:,:erased.shape[1]//2]=0
            self.assertFalse(holiday_dead_ahead_title(erased))
        self.assertFalse(holiday_dead_ahead_title(np.zeros((40,160),dtype=np.uint8)))

    def test_native_holiday_vote_title_survives_bounded_ink_variation(self):
        from tds_auto.maps import _holiday_header_boxes,read_headers,visible_target
        from unittest.mock import patch
        with Image.open(ROOT/'tests/fixtures/holiday_vote_title_dec6_1603_roi.png') as source:
            frame=source.copy()
        boxes=_holiday_header_boxes(frame)
        self.assertEqual(len(boxes),4)
        with patch('tds_auto.maps.LocalOCR') as ocr:
            ocr.return_value.read.return_value=''
            target=visible_target(frame,holiday=True)
            self.assertEqual((getattr(target,'index',None),getattr(target,'title',None)),(1,'Dead Ahead'))
            self.assertEqual([b.title for b in read_headers(frame,holiday=True)[1:]],['','',''])
            frame.paste('black',(800,257,840,280))
            self.assertIsNone(visible_target(frame,holiday=True))

    def test_native_holiday_vip_return_preserves_four_real_panels_at_far_edge(self):
        from tds_auto.maps import _holiday_header_boxes
        with Image.open(ROOT/'tests/fixtures/holiday_vip_fourth_caption_dec6_1607_roi.png') as source:
            frame=source.copy()
        self.assertEqual(len(_holiday_header_boxes(frame)),3)
        boxes=_holiday_header_boxes(frame,vip_return=True)
        self.assertEqual(boxes,((0,270,217,315),(321,275,514,315),(575,270,753,315),(821,268,995,315)))
        frame.paste('black',(805,240,1005,315))
        self.assertLess(len(_holiday_header_boxes(frame,vip_return=True)),4)

    def test_native_vip_return_recognizes_a_more_clipped_but_real_left_caption(self):
        from tds_auto.maps import _holiday_header_boxes
        with Image.open(ROOT/'tests/fixtures/holiday_vip_high_clip_dec6_1654_roi.png') as source:
            frame=source.copy()
        self.assertEqual(len(_holiday_header_boxes(frame)),3)
        panels=_holiday_header_boxes(frame,vip_return=True)
        self.assertEqual(panels,((0,270,178,315),(281,276,469,311),(528,272,696,309),(758,271,914,310)))
        frame.paste('black',(0,240,190,315))
        self.assertEqual(_holiday_header_boxes(frame,vip_return=True),panels[1:])

    def test_vip_approach_left_rim_requires_measured_shape_and_two_alternate_stripes(self):
        from tds_auto.maps import voting_floor
        for sample in (12,13,14):
            with self.subTest(sample=sample), Image.open(
                    ROOT/f'tests/fixtures/holiday_vip_left_rim_approach_dec6_{sample}_roi.png') as src:
                options=dict(for_strafe=True,holiday=True,vip=True)
                self.assertTrue(voting_floor(src,**options))
                self.assertFalse(voting_floor(src,**options,vip_return=True))
                for missing in ((1370,765,1430,805),(1510,785,1570,825),(1045,680,1085,735),(835,680,875,735)):
                    negative=src.copy()
                    negative.paste('black',missing)
                    self.assertFalse(voting_floor(negative,**options),missing)

    def test_vip_approach_narrow_rim_needs_both_independent_higher_stripes(self):
        from tds_auto.maps import voting_floor
        options=dict(holiday=True,vip=True,for_strafe=True)
        for sample in (11,12):
            with self.subTest(sample=sample), Image.open(ROOT/f'tests/fixtures/holiday_vip_approach_higher_stripes_{sample}_dec6_1820_roi.png') as source:
                frame=source.copy()
                self.assertTrue(voting_floor(frame,**options))
                for box in ((1280,640,1340,680),(1520,680,1580,720),(835,680,875,735)):
                    damaged=frame.copy();damaged.paste('black',box)
                    self.assertFalse(voting_floor(damaged,**options))

    def test_holiday_left_return_narrow_rim_requires_both_original_pad_anchors(self):
        from tds_auto.maps import voting_floor
        options=dict(holiday=True,vip=True,for_strafe=True)
        with Image.open(ROOT/'tests/fixtures/holiday_vip_left_return_narrow_dec7_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,**options))
        self.assertTrue(voting_floor(frame,vip_return=True,**options))
        for box in ((1340,835,1400,875),(1460,835,1520,875),(1045,680,1085,735)):
            damaged=frame.copy()
            damaged.paste('black',box)
            self.assertFalse(voting_floor(damaged,vip_return=True,**options),box)
        wide=frame.copy()
        wide.paste((253,0,0),(835,680,870,735))
        self.assertFalse(voting_floor(wide,vip_return=True,**options))

    def test_vip_return_narrow_rim_reuses_both_higher_pad_anchors(self):
        from tds_auto.maps import voting_floor
        options=dict(holiday=True,vip=True,for_strafe=True)
        with Image.open(ROOT/'tests/fixtures/holiday_vip_return_higher_stripes_dec7_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,**options))
        self.assertTrue(voting_floor(frame,vip_return=True,**options))
        for box in ((1280,640,1340,680),(1520,680,1580,720),
                    (835,680,875,735),(1045,680,1085,735)):
            damaged=frame.copy()
            damaged.paste('black',box)
            self.assertFalse(voting_floor(damaged,vip_return=True,**options),box)
        wide=frame.copy()
        wide.paste((253,0,0),(1020,680,1080,735))
        self.assertFalse(voting_floor(wide,vip_return=True,**options))

    def test_vip_return_bright_bevel_requires_this_return_and_two_pad_stripes(self):
        from tds_auto.maps import voting_floor
        options=dict(holiday=True,vip=True,for_strafe=True)
        with Image.open(ROOT/'tests/fixtures/holiday_vip_return_pink_bevel_dec6_1731_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,**options))
        self.assertTrue(voting_floor(frame,vip_return=True,**options))
        for box in ((1370,765,1430,805),(1510,785,1570,825),(835,680,875,735)):
            damaged=frame.copy();damaged.paste('black',box)
            self.assertFalse(voting_floor(damaged,vip_return=True,**options))

    def test_holiday_ice_is_a_supported_lane_and_dark_machinery_is_not(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_ice_lane_dec5_roi.png') as source:
            frame=source.copy()
        self.assertTrue(voting_floor(frame,holiday=True))
        self.assertTrue(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertFalse(voting_floor(frame))
        for color in ((80,123,181),(240,35,40),(0,0,0)):
            changed=frame.copy();changed.paste(color,(835,680,875,735))
            self.assertFalse(voting_floor(changed,holiday=True),color)

    def test_holiday_post_vote_clipped_edge_preserves_exact_visible_title(self):
        from tds_auto.maps import _holiday_header_boxes, visible_target
        with Image.open(ROOT/'tests/fixtures/holiday_post_vote_clipped_dec7_roi.png') as source:
            frame=source.copy()
        self.assertEqual(_holiday_header_boxes(frame),())
        self.assertEqual(read_boards(frame,holiday=True),())
        pre_vote={}
        self.assertIsNone(visible_target(frame,'Wretched Front',holiday=True,diagnostics=pre_vote))
        self.assertEqual(pre_vote['header_count'],0)
        diagnostics={}
        target=visible_target(frame,after_vote=True,holiday=True,diagnostics=diagnostics)
        self.assertIsNotNone(target)
        self.assertEqual(target.title,'Dead Ahead')
        self.assertEqual(target.box,(798,247,1025,306))
        self.assertEqual(diagnostics['header_count'],3)
        for box in ((798,247,1025,306),(1128,251,1350,315),(1444,246,1705,306)):
            damaged=frame.copy()
            damaged.paste('black',box)
            self.assertIsNone(visible_target(damaged,after_vote=True,holiday=True),box)
        # A real fourth panel, not the observed narrow decorative strip,
        # must never be discarded by the new post-vote exception.
        wide=frame.copy()
        wide.paste((150,70,30),(1835,283,1920,306))
        self.assertIsNone(visible_target(wide,after_vote=True,holiday=True))

    def test_near_clipped_panel_keeps_geometry_but_cannot_establish_initial_indices(self):
        from tds_auto.maps import _holiday_header_boxes
        with Image.open(ROOT/'tests/fixtures/holiday_near_clipped_panel_dec5_roi.png') as frame:
            self.assertEqual(len(_holiday_header_boxes(frame)),4)
            self.assertEqual(read_boards(frame,holiday=True),())

    def test_holiday_vip_left_return_curved_rim_requires_independent_pad_proof(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_left_return_dec5_roi.png') as source:
            frame=source.copy()
        def verified(image):
            return voting_floor(image,for_strafe=True,holiday=True,vip=True)
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertTrue(verified(frame))
        for box in ((1045,680,1085,735),(1340,835,1400,875),(1460,835,1520,875),(835,680,875,735)):
            changed=frame.copy()
            changed.paste('black',box)
            self.assertFalse(verified(changed),box)
        changed=frame.copy()
        changed.paste((253,0,0),(835,680,875,735))
        self.assertFalse(verified(changed))

    def test_holiday_vip_right_rim_accepts_shifted_pad_only_with_both_anchors(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_shifted_pad_dec5_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertTrue(voting_floor(frame,for_strafe=True,holiday=True,vip=True))
        for box in ((835,680,875,735),(1370,765,1430,805),(1510,785,1570,825)):
            altered=frame.copy()
            altered.paste('black',box)
            self.assertFalse(voting_floor(altered,for_strafe=True,holiday=True,vip=True))

    def test_holiday_vip_one_pixel_core_variation_does_not_accept_a_wide_prop(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_bevel_width_dec5_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertTrue(voting_floor(frame,for_strafe=True,holiday=True,vip=True))
        frame.paste((253,0,0),(1020,680,1072,735))
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True,vip=True))

    def test_holiday_vip_highlighted_rim_needs_saturated_core_and_pad_anchors(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_highlighted_rim_dec5_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertTrue(voting_floor(frame,for_strafe=True,holiday=True,vip=True))
        for box in ((835,680,875,735),(1340,835,1400,875),(1460,835,1520,875)):
            changed=frame.copy()
            changed.paste('black',box)
            self.assertFalse(voting_floor(changed,for_strafe=True,holiday=True,vip=True))
        # A highlighted red prop with no adjacent saturated rim is not support.
        cut=frame.crop((1020,680,1120,735))
        cut.putdata([(255,120,124) if r>180 and g<100 and b<110 and r>2*g and r>2*b
                     else (r,g,b) for r,g,b in cut.get_flattened_data()])
        frame.paste(cut,(1020,680))
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True,vip=True))

    def test_holiday_vip_border_requires_both_contacts_and_two_striped_pad_patches(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/holiday_vip_border_dec5_roi.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame,for_strafe=True,holiday=True))
        self.assertTrue(voting_floor(frame,for_strafe=True,holiday=True,vip=True))
        with Image.open(ROOT/'tests/fixtures/holiday_vip_border_return_dec5_roi.png') as returning:
            self.assertTrue(voting_floor(returning,for_strafe=True,holiday=True,vip=True))
        with Image.open(ROOT/'tests/fixtures/holiday_vip_border_lane_dec5_roi.png') as lane:
            self.assertTrue(voting_floor(lane,for_strafe=True,holiday=True,vip=True))
        with Image.open(ROOT/'tests/fixtures/holiday_vip_body_margin_dec5_roi.png') as body:
            self.assertTrue(voting_floor(body,for_strafe=True,holiday=True,vip=True))
        with Image.open(ROOT/'tests/fixtures/holiday_vip_border_left_dec5_roi.png') as left:
            self.assertTrue(voting_floor(left,for_strafe=True,holiday=True,vip=True))
            changed=left.copy();changed.paste('black',(835,680,875,735))
            self.assertFalse(voting_floor(changed,for_strafe=True,holiday=True,vip=True))
        for box in ((835,680,875,735),(1045,680,1085,735),(1340,835,1400,875),(1460,835,1520,875)):
            changed=frame.copy();changed.paste('black',box)
            self.assertFalse(voting_floor(changed,for_strafe=True,holiday=True,vip=True),box)
        red_prop=frame.copy();red_prop.paste((240,35,40),(1045,680,1085,735))
        self.assertFalse(voting_floor(red_prop,for_strafe=True,holiday=True,vip=True))

    def test_native_holiday_panels_join_letter_splits_without_losing_physical_indices(self):
        from tds_auto.maps import _holiday_header_boxes,spawn_board_row
        from unittest.mock import patch
        for stage in ('spawn','rail_clear','landing','boards_return','overlapping_panel'):
            with Image.open(ROOT/f'tests/fixtures/holiday_{stage}_dec5_roi.png') as source:
                frame=source.copy()
            with self.subTest(stage=stage):
                boxes=_holiday_header_boxes(frame)
                self.assertEqual(len(boxes),4)
                self.assertLessEqual(max(b[1] for b in boxes)-min(b[1] for b in boxes),12)
                with patch('tds_auto.maps.LocalOCR') as ocr:
                    ocr.return_value.read.return_value='Other map'
                    self.assertEqual([b.index for b in read_boards(frame,holiday=True)],[1,2,3,4])
                    self.assertEqual(ocr.return_value.read.call_count,3 if stage=='overlapping_panel' else 4)
                if stage=='spawn':
                    self.assertIsNotNone(spawn_board_row(frame,holiday=True))
                frame.paste('black',boxes[1])
                with patch('tds_auto.maps.LocalOCR'):
                    self.assertEqual(read_boards(frame,holiday=True),())

    def test_holiday_crossing_requires_entry_pose_both_margins_and_clear_landing(self):
        from tds_auto.maps import holiday_crossing,holiday_platform
        with Image.open(ROOT/'tests/fixtures/holiday_rail_clear_dec5_roi.png') as source:
            clear=source.copy()
        self.assertTrue(holiday_platform(clear))
        self.assertTrue(holiday_crossing(clear))
        with Image.open(ROOT/'tests/fixtures/holiday_rail_blocked_dec5_roi.png') as blocked:
            self.assertTrue(holiday_platform(blocked))
            self.assertFalse(holiday_crossing(blocked))
        # The clear left landing is above the fixed rail, not the rail itself.
        with Image.open(ROOT/'tests/fixtures/holiday_rail_fixed_track_dec5_roi.png') as fixed_track:
            self.assertTrue(holiday_crossing(fixed_track))
        with Image.open(ROOT/'tests/fixtures/holiday_rail_train_left_dec5_roi.png') as train_left:
            self.assertFalse(holiday_crossing(train_left))
        for box in ((835,680,875,735),(1045,680,1085,735),(835,435,875,490),(1090,435,1130,490),(0,240,900,315)):
            changed=clear.copy();changed.paste('black',box)
            self.assertFalse(holiday_crossing(changed),box)
        with Image.open(ROOT/'tests/fixtures/holiday_landing_dec5_roi.png') as landing:
            self.assertFalse(holiday_crossing(landing))

    def test_holiday_entry_uses_four_panel_centers_across_different_map_cards(self):
        from tds_auto.maps import holiday_rail_entry
        for stage in ('rail_clear','entry_other_cards','entry_title_variance'):
            with Image.open(ROOT/f'tests/fixtures/holiday_{stage}_dec5_roi.png') as source:
                frame=source.copy()
            self.assertTrue(holiday_rail_entry(frame),stage)
            shifted=frame.copy();shifted.paste('black',(0,240,1920,315))
            shifted.paste(frame.crop((0,240,1850,315)),(70,240))
            self.assertFalse(holiday_rail_entry(shifted))
        with Image.open(ROOT/'tests/fixtures/holiday_spawn_dec5_roi.png') as spawn:
            self.assertFalse(holiday_rail_entry(spawn))

    def test_native_near_wretched_title_requires_the_complete_glyph_baseline(self):
        from tds_auto.maps import visible_target
        for name in ('wretched_near_title_dec3_native.png','wretched_postvote_title_dec3_native.png'):
            with Image.open(ROOT/'tests/fixtures'/name) as source:
                frame=source.copy()
            target=visible_target(frame,'Wretched Front')
            self.assertIsNotNone(target,name)
            self.assertEqual(target.title,'Wretched Front')
            self.assertIsNone(visible_target(frame,'Dead Ahead'))
            missing=frame.copy();missing.paste('black',(1042,310,1165,410))
            self.assertIsNone(visible_target(missing,'Wretched Front'))

    def test_v2200_vote_one_at_two_angles_does_not_match_zero(self):
        from tds_auto.maps import badge_is_one
        for name,expected in (
            ('clear',True),('close',True),
            ('zero_left',False),('zero_right',False),
        ):
            with self.subTest(name=name):
                with Image.open(ROOT/'tests/fixtures'/f'vote_badge_2200_{name}.png') as image:
                    self.assertEqual(
                        badge_is_one(image,(0,0,image.width,image.height)),expected)

    def test_board_detection_only_processes_its_header_bands_and_keeps_screen_coordinates(self):
        from tds_auto import maps
        from unittest.mock import patch
        import numpy as np
        convert=np.asarray
        for name,read in (('vote_spawn_row.png',maps.spawn_board_row),('boards_read_distance.png',maps.read_boards)):
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as frame:
                areas=[]
                def measured(image,*args,**kwargs):
                    if isinstance(image,Image.Image):areas.append(image.width*image.height)
                    return convert(image,*args,**kwargs)
                with patch('tds_auto.maps.np.asarray',side_effect=measured):result=read(frame)
                if read is maps.spawn_board_row:
                    self.assertTrue(980<result[0]<1020 and 295<result[1]<320)
                else:
                    self.assertEqual(len(result),4)
                    self.assertEqual(find_target(result).index,1)
                    self.assertTrue(all(180<=board.box[1]<315 for board in result))
                self.assertLessEqual(max(areas),1920*135,'Unused world/HUD pixels must not enter header color analysis.')

    def test_tight_header_read_recovers_complete_phrase_but_never_guesses_partial(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/boards_title_raw_partial.png') as frame:
            target=visible_target(frame)
            self.assertIsNotNone(target,'The complete Dead Ahead phrase is visible in this real frame.')
            self.assertEqual(target.index,1)
            frame.paste('black',(554,254,642,283))
            self.assertIsNone(visible_target(frame),'Dead alone cannot authorize more walking.')

    def test_word_crops_recover_second_actual_partial_header_view(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/boards_title_raw_partial_2.png') as frame:
            target=visible_target(frame)
            self.assertIsNotNone(target)
            self.assertEqual(target.index,1)
            frame.paste('black',(560,254,650,285))
            self.assertIsNone(visible_target(frame))

    def test_vip_override_prompt_requires_keycap_and_literal_caption(self):
        from tds_auto import maps
        self.assertTrue(callable(getattr(maps,'vip_prompt',None)),'VIP approach has no proximity checkpoint.')
        with Image.open(ROOT/'tests/fixtures/vip_override_prompt.png') as frame:
            self.assertTrue(maps.vip_prompt(frame))
            frame.paste('black',(1030,550,1280,605))
            self.assertFalse(maps.vip_prompt(frame))
        with Image.open(ROOT/'tests/fixtures/vote_prompt.png') as frame:
            self.assertFalse(maps.vip_prompt(frame))

    def test_holiday_vip_prompt_spans_both_observed_heights(self):
        from tds_auto.maps import _vip_prompt_evidence
        for name in ('middle','settled'):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_{name}_dec5_roi.png') as frame:
                self.assertTrue(_vip_prompt_evidence(frame,holiday=True)['confirmed'],name)
        with Image.open(ROOT/'tests/fixtures/vote_prompt.png') as frame:
            self.assertFalse(_vip_prompt_evidence(frame,holiday=True)['confirmed'])

    def test_native_low_right_vip_prompt_requires_complete_keycap_and_caption(self):
        from tds_auto.maps import vip_prompt
        for step,x,y in ((7,1654,689),(8,1445,691)):
            with self.subTest(step=step),Image.open(ROOT/'tests/fixtures'/f'vip_override_low_{step:02}_roi.png') as source:
                frame=source.copy()
                self.assertTrue(vip_prompt(frame))
                frame.paste('black',(x-80,y+55,x+180,y+105))
                self.assertFalse(vip_prompt(frame))

    def test_recorded_vip_failure_roi_keeps_both_exact_prompt_cues_required(self):
        from tds_auto.maps import vip_prompt
        with Image.open(ROOT/'tests/fixtures/vip_override_b_roi.png') as source:
            frame=source.copy()
        self.assertTrue(vip_prompt(frame),'The recorded final approach frame contains a complete E keycap and Override Map label.')
        frame.paste('black',(1117,717,1290,752))
        self.assertFalse(vip_prompt(frame),'A detected E keycap without its literal caption cannot authorize VIP interaction.')
        with Image.open(ROOT/'tests/fixtures/vip_override_b_roi.png') as source:
            clipped=source.copy()
        clipped.paste('black',(1182,700,1237,713))
        self.assertFalse(vip_prompt(clipped),'A clipped E keycap is not a proximity confirmation.')
        with Image.open(ROOT/'tests/fixtures/vote_prompt.png') as frame:
            self.assertFalse(vip_prompt(frame),'A generic Vote E prompt is not Override Map.')
        self.assertFalse(vip_prompt(Image.new('RGB',(1000,750))))

    def test_recorded_post_vote_a_and_c_rois_recover_only_the_complete_title(self):
        from tds_auto.maps import read_headers,visible_target
        for name in ('post_vote_header_a_roi.png','post_vote_header_c_roi.png'):
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as source:
                frame=source.copy()
                headers=read_headers(frame,after_vote=True)
                self.assertEqual(len(headers),1)
                self.assertEqual(headers[0].title,'Dead Ahead')
                target=visible_target(frame,after_vote=True)
                self.assertIsNotNone(target)
                self.assertEqual(target.title,'Dead Ahead')
                frame.paste('black',target.box)
                self.assertIsNone(visible_target(frame,after_vote=True),'A partial or removed title must remain unreadable.')

    def test_post_vote_diagnostics_keep_only_whitelisted_title_tokens(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/post_vote_header_a_roi.png') as source:
            frame=source.copy()
        diagnostics={}
        target=visible_target(frame,after_vote=True,diagnostics=diagnostics)
        self.assertEqual(target.title,'Dead Ahead')
        self.assertEqual(diagnostics,{'header_count':1,'title_tokens':['dead','ahead']})

    def test_voting_floor_requires_stone_on_both_sides_of_the_avatar(self):
        from tds_auto import maps
        self.assertTrue(callable(getattr(maps,'voting_floor',None)),'Voting approach has no floor checkpoint.')
        for name,expected in [('stone',True),('grass',False),('decoration',False)]:
            with Image.open(ROOT/'tests/fixtures'/f'vote_floor_{name}.png') as frame:
                self.assertEqual(maps.voting_floor(frame),expected,name)
                if expected:
                    frame.paste('black',(835,680,875,725))
                    self.assertFalse(maps.voting_floor(frame),'One stone patch is insufficient.')
        self.assertFalse(maps.voting_floor(Image.new('RGB',(1000,750))))

    def test_walkway_edge_retains_one_stone_support_but_decoration_does_not(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/vote_floor_edge.png') as frame:
            self.assertFalse(voting_floor(frame))
            self.assertTrue(voting_floor(frame,require_both=False))
        with Image.open(ROOT/'tests/fixtures/vote_floor_decoration.png') as frame:
            self.assertFalse(voting_floor(frame,require_both=False))

    def test_strafe_requires_margin_before_the_curved_grass_edge(self):
        from tds_auto.maps import voting_floor
        for name,expected in [('vote_floor_margin_safe.png',True),('vote_floor_margin_edge.png',False)]:
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertTrue(voting_floor(frame))
                self.assertEqual(voting_floor(frame,for_strafe=True),expected)

    def test_wretched_front_dark_stone_uses_its_live_calibrated_threshold(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_floor.png') as source:
            frame=source.copy()
        self.assertFalse(voting_floor(frame),'Golden Scout threshold must stay unchanged.')
        self.assertTrue(voting_floor(frame,map_name='Wretched Front'))
        self.assertTrue(voting_floor(frame,require_both=False,map_name='Wretched Front'))
        frame.paste('black',(1045,680,1085,725))
        self.assertFalse(voting_floor(frame,map_name='Wretched Front'))
        self.assertTrue(voting_floor(frame,require_both=False,map_name='Wretched Front'))

    def test_wretched_front_shadowed_stone_retains_bilateral_and_strafe_support(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_floor_shadow.png') as frame:
            self.assertTrue(voting_floor(frame,map_name='Wretched Front'))
            self.assertTrue(voting_floor(frame,require_both=False,map_name='Wretched Front'))
            self.assertTrue(voting_floor(frame,for_strafe=True,map_name='Wretched Front'))
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_floor_deep_shadow.png') as frame:
            self.assertFalse(voting_floor(frame),'Golden Scout keeps its original threshold.')
            self.assertTrue(voting_floor(frame,map_name='Wretched Front'))
            self.assertTrue(voting_floor(frame,for_strafe=True,map_name='Wretched Front'))
        with Image.open(ROOT/'tests/fixtures/vote_floor_edge.png') as frame:
            self.assertFalse(voting_floor(frame,map_name='Wretched Front'))
            self.assertTrue(voting_floor(frame,require_both=False,map_name='Wretched Front'))
        with Image.open(ROOT/'tests/fixtures/vote_floor_decoration.png') as frame:
            self.assertFalse(voting_floor(frame,require_both=False,map_name='Wretched Front'))

    def test_wretched_front_near_board_purple_stone_keeps_bilateral_floor_support(self):
        from tds_auto.maps import voting_floor
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_near_floor.png') as frame:
            self.assertFalse(voting_floor(frame),'Golden Scout must keep its neutral-stone threshold.')
            self.assertTrue(voting_floor(frame,map_name='Wretched Front'))
            self.assertTrue(voting_floor(frame,for_strafe=True,map_name='Wretched Front'))
        for name in ('vote_floor_edge.png','vote_floor_decoration.png'):
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertFalse(voting_floor(frame,map_name='Wretched Front'))
                self.assertEqual(voting_floor(frame,require_both=False,map_name='Wretched Front'),name=='vote_floor_edge.png')

    def test_post_vote_backstep_keeps_the_entire_lower_header(self):
        from tds_auto.maps import visible_target
        for name in ['boards_post_vote_low_3.png','boards_post_vote_low_4.png']:
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertIsNone(visible_target(frame))
                target=visible_target(frame,after_vote=True)
                self.assertIsNotNone(target)
                self.assertEqual(target.title,'Dead Ahead')
                # The second word must remain independently present.
                frame.paste('black',(target.box[0]+(target.box[2]-target.box[0])//2,target.box[1],target.box[2],target.box[3]))
                self.assertIsNone(visible_target(frame,after_vote=True))

    def test_read_distance_keeps_four_physical_headers_visible(self):
        with Image.open(ROOT/'tests/fixtures/boards_close_clipped.png') as frame:
            self.assertEqual(read_boards(frame),())
        with Image.open(ROOT/'tests/fixtures/boards_read_distance.png') as frame:
            boards=read_boards(frame)
            self.assertEqual(len(boards),4)
            self.assertEqual(find_target(boards).index,1)

    def test_distant_board_row_requires_four_aligned_banners(self):
        from tds_auto.maps import spawn_board_row
        with Image.open(ROOT/'tests/fixtures/vote_spawn_row.png') as frame:
            center=spawn_board_row(frame)
            self.assertIsNotNone(center)
            self.assertTrue(980<center[0]<1020)
            self.assertTrue(295<center[1]<320)
            frame.paste('black',(895,290,990,325))
            self.assertIsNone(spawn_board_row(frame))
        with Image.open(ROOT/'tests/fixtures/vote_spawn_water.png') as frame:
            self.assertIsNone(spawn_board_row(frame))

    def test_real_spawn_connected_red_header_still_detects_four_boards(self):
        from tds_auto.maps import spawn_board_row
        with Image.open(ROOT/'tests/fixtures/vote_spawn_connected_header.png') as source:
            frame=source.copy()
        row=spawn_board_row(frame)
        self.assertIsNotNone(row,'Four physical headers were visible despite one connected thumbnail.')
        self.assertTrue(905<row[0]<930, row)
        self.assertTrue(300<row[1]<312, row)
        frame.paste('black',(932,285,1015,318))
        self.assertIsNone(spawn_board_row(frame),'Three remaining headers must not pass.')

    def test_narrow_wretched_ribbons_preserve_the_four_physical_board_indices(self):
        from tds_auto.maps import read_boards,find_target,spawn_board_row
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_board_row.png') as frame:
            self.assertIsNotNone(spawn_board_row(frame),'The four-banner row must be present.')
            boards=read_boards(frame)
            self.assertEqual(len(boards),4,[(board.index,board.title) for board in boards])
            target=find_target(boards,'Wretched Front')
            self.assertIsNotNone(target,[(board.index,board.title) for board in boards])
            self.assertEqual(target.index,4)

    def test_wretched_front_title_recovers_from_the_live_low_contrast_banner(self):
        from tds_auto.maps import read_boards,find_target
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_board_row_ocr_fallback.png') as frame:
            boards=read_boards(frame)
            self.assertEqual(len(boards),4,[(board.index,board.title) for board in boards])
            target=find_target(boards,'Wretched Front')
            self.assertIsNotNone(target,[(board.index,board.title) for board in boards])
            self.assertEqual(target.index,4)

    def test_target_replaced_first_board_and_already_present_second_board(self):
        self.assertIsNotNone(read_boards,'read-only map board identification is missing')
        for name,index in [('boards_target1',1),('boards_target2',2),('boards_target4',4)]:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as frame:
                boards=read_boards(frame)
                self.assertEqual(len(boards),4)
                self.assertEqual(find_target(boards).index,index)

    def test_no_target_or_ambiguous_target_never_defaults_to_first(self):
        self.assertIsNotNone(read_boards)
        self.assertIsNone(find_target([Board(i,(0,0,200,40),'Unknown') for i in range(1,5)]))
        self.assertIsNone(find_target([Board(i,(0,0,200,40),'Dead Ahead') for i in range(1,5)]))
        self.assertIsNone(find_target([Board(1,(0,0,200,40),'Dead Ahead')]))

    def test_blank_and_wrong_geometry_have_no_boards(self):
        self.assertIsNotNone(read_boards)
        for frame in (Image.new('RGB',(1920,991)),Image.new('RGB',(1000,750))):
            self.assertEqual(read_boards(frame),())

    def test_visible_tracking_does_not_invent_physical_board_indices(self):
        from tds_auto.maps import visible_target
        with Image.open(ROOT/'tests/fixtures/boards_target2.png') as source:
            boards=read_boards(source)
            target=find_target(boards)
            frame=Image.new('RGB',source.size)
            x1,y1,x2,y2=target.box
            whole_header=(x1,y1,x2,y1+round((y2-y1)/.66)+3)
            frame.paste(source.crop(whole_header),whole_header[:2])
            self.assertEqual(read_boards(frame),())
            self.assertEqual(visible_target(frame).title,'Dead Ahead')

    def test_vip_requires_actual_target_card_not_query_rendering(self):
        from tds_auto.maps import vip_target_matches
        with Image.open(ROOT/'tests/fixtures/vip_search_target.png') as frame:
            self.assertTrue(vip_target_matches(frame))
            frame.paste('black',(660,217,796,252))
            self.assertTrue(vip_target_matches(frame))
            frame.paste('black',(635,350,752,398))
            self.assertFalse(vip_target_matches(frame))

    def test_search_caret_does_not_become_a_trailing_letter(self):
        from tds_auto.maps import vip_target_matches
        with Image.open(ROOT/'tests/fixtures/vip_search_caret.png') as frame:
            self.assertTrue(vip_target_matches(frame))

    def test_exact_vote_prompt_is_read_from_local_neutral_text(self):
        from tds_auto.maps import vote_prompt
        with Image.open(ROOT/'tests/fixtures/vote_prompt.png') as frame:
            self.assertTrue(vote_prompt(frame))
        self.assertFalse(vote_prompt(Image.new('RGB',(1920,991))))

    def test_vote_digit_template_distinguishes_one_from_real_zero_badges(self):
        from tds_auto.maps import badge_is_one
        with Image.open(ROOT/'tests/fixtures/vote_badges.png') as frame:
            self.assertTrue(badge_is_one(frame,(974,397,1023,446)))
            self.assertFalse(badge_is_one(frame,(1262,390,1313,437)))
            self.assertFalse(badge_is_one(frame,(1549,391,1611,439)))

    def test_board4_perspective_digit_is_one_and_its_neighbour_badges_are_zero(self):
        from tds_auto.maps import badge_is_one
        with Image.open(ROOT/'tests/fixtures/vote_board4_badges.png') as frame:
            self.assertTrue(badge_is_one(frame,(1052,391,1103,441)))
            for box in [(210,388,272,433),(526,382,572,425),(784,383,827,427)]:
                self.assertFalse(badge_is_one(frame,box))
            frame.paste('black',(1052,391,1103,441))
            self.assertFalse(badge_is_one(frame,(1052,391,1103,441)))

    def test_solo_player_count_is_read_without_names(self):
        from tds_auto.maps import solo_vote
        from unittest.mock import patch
        with Image.open(ROOT/'tests/fixtures/solo_vote_count.png') as frame:
            self.assertTrue(solo_vote(frame))
        with patch('tds_auto.maps.LocalOCR') as ocr:
            ocr.return_value.read.return_value='PLAYERS (2/6)'
            self.assertFalse(solo_vote(Image.new('RGB',(1920,991))))

    def test_current_hardcore_solo_header_uses_wide_fallback_when_narrow_ocr_is_ambiguous(self):
        from tds_auto.maps import vote_players
        with Image.open(ROOT/'tests/fixtures/hardcore_solo_player_count.png') as frame:
            self.assertEqual(vote_players(frame),1)

    def test_solo_count_accepts_exact_token_with_ocr_noise_and_rejects_conflicting_reads(self):
        from tds_auto.maps import vote_players
        from unittest.mock import patch
        frame=Image.new('RGB',(1920,991))
        with patch('tds_auto.maps.LocalOCR') as ocr:
            ocr.return_value.read.side_effect=['PLAYERS (V6)','PLAYERS (1/6) IIP']
            self.assertEqual(vote_players(frame),1)
        with patch('tds_auto.maps.LocalOCR') as ocr:
            ocr.return_value.read.side_effect=['PLAYERS (1/6)','PLAYERS (2/6)']
            self.assertIsNone(vote_players(frame))

    def test_solo_count_uses_bounded_grayscale_fallback_after_raw_reads_fail(self):
        from tds_auto.maps import vote_players
        from unittest.mock import patch
        frame=Image.new('RGB',(1920,991))
        with patch('tds_auto.maps.LocalOCR') as ocr:
            ocr.return_value.read.side_effect=[
                'PLAYEYSN6)','', 'PLAYERS (1/6)', 'PLAYERS (116)', 'PLAYERS (1/6)'
            ]
            self.assertEqual(vote_players(frame),1)

    def test_vote_prompt_follows_keycap_when_camera_distance_changes(self):
        from tds_auto.maps import vote_prompt
        with Image.open(ROOT/'tests/fixtures/vote_prompt_lower.png') as frame:
            self.assertTrue(vote_prompt(frame))

    def test_vote_prompt_must_belong_to_the_target_header(self):
        from tds_auto.maps import vote_prompt,visible_target,Board
        with Image.open(ROOT/'tests/fixtures/vote_approach_ready.png') as frame:
            target=visible_target(frame)
            self.assertIsNotNone(target)
            self.assertTrue(vote_prompt(frame,target))
            wrong=Board(3,(target.box[0]+700,target.box[1],target.box[2]+700,target.box[3]),'Dead Ahead')
            self.assertFalse(vote_prompt(frame,wrong))

    def test_wretched_front_close_vote_prompt_uses_target_anchored_low_contrast_read(self):
        from tds_auto.maps import Board,read_headers,title_matches,vote_prompt,visible_target
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_close_vote_prompt.png') as frame:
            target=visible_target(frame,'Wretched Front')
            self.assertIsNotNone(target)
            self.assertEqual(target.index,4)
            self.assertTrue(vote_prompt(frame,target))
            self.assertFalse(vote_prompt(frame),'Wretched-specific sensitivity requires an identified target.')
            wrong=Board(3,(634,253,879,293),'Wretched Front')
            self.assertFalse(vote_prompt(frame,wrong))

    def test_wretched_front_close_title_uses_the_lower_header_band(self):
        from tds_auto.maps import read_headers,visible_target
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_header_below_normal_band.png') as frame:
            self.assertFalse(any(board.title=='Wretched Front' for board in read_headers(frame)))
            target=visible_target(frame,'Wretched Front')
            self.assertIsNotNone(target)
            self.assertEqual(target.index,4)

    def test_wretched_front_close_target_remains_identifiable_when_board_one_is_clipped(self):
        from tds_auto.maps import read_headers,visible_target
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_vote_prompt_clipped_board1.png') as frame:
            headers=read_headers(frame,after_vote=True)
            self.assertEqual(len(headers),3)
            target=visible_target(frame,'Wretched Front')
            self.assertIsNotNone(target)
            self.assertEqual(target.title,'Wretched Front')
            self.assertEqual(target.index,3,'This index is view-relative and must be replaced by the stored physical index.')

    def test_map_vote_hover_fallback_requires_the_independent_vote_room_labels(self):
        from tds_auto.maps import map_vote_screen
        with Image.open(ROOT/'tests/fixtures/map_vote_hover_inventory.png') as frame:
            self.assertTrue(map_vote_screen(frame))
            frame=frame.copy()
        with Image.open(ROOT/'tests/fixtures/map_vote_red_instruction.png') as instruction:
            frame.paste(instruction,(560,170))
        self.assertTrue(map_vote_screen(frame),'Red live instruction text must remain readable.')
        frame.paste((0,0,0),(560,170,1370,225))
        self.assertFalse(map_vote_screen(frame),'The title alone cannot establish map-vote state.')
        self.assertFalse(map_vote_screen(Image.new('RGB',(1920,991))))
        self.assertFalse(map_vote_screen(Image.new('RGB',(1000,750))))

    def test_caret_inside_the_search_crop_does_not_break_exact_query_verification(self):
        from tds_auto.maps import vip_target_matches
        with Image.open(ROOT/'tests/fixtures/vip_search_caret_edge.png') as frame:
            self.assertTrue(vip_target_matches(frame))

    def test_red_map_thumbnail_is_not_a_fifth_board_header(self):
        with Image.open(ROOT/'tests/fixtures/boards_red_thumbnail.png') as frame:
            boards=read_boards(frame)
            self.assertEqual(len(boards),4)
            self.assertEqual([b.index for b in boards],[1,2,3,4])
            self.assertIsNone(find_target(boards))

    def test_scene_edge_beneath_query_is_not_an_extra_letter(self):
        from tds_auto.maps import vip_target_matches
        with Image.open(ROOT/'tests/fixtures/vip_query_scene_noise.png') as frame:
            self.assertTrue(vip_target_matches(frame))

    def test_unique_target_returns_canonical_title_for_guarded_voting(self):
        for name,raw in [('Dead Ahead','C Dead Ahead'),('Dead Ahead','i, Dead Ahead'),
                         ('Wretched Front','Wretched Front')]:
            with self.subTest(raw=raw):
                boards=[Board(i,(i*200,0,i*200+180,40),'Other') for i in range(1,5)]
                boards[0]=Board(1,(200,0,380,40),raw)
                self.assertEqual(find_target(boards,name),Board(1,(200,0,380,40),name))
        self.assertIsNone(find_target([Board(i,(0,0,200,40),'C Dead Ahead') for i in range(1,5)]))
        self.assertIsNone(find_target([Board(i,(0,0,200,40),'Other') for i in range(1,5)],'Other'))

    def test_title_phrase_tolerates_small_ocr_noise_but_not_another_map(self):
        from tds_auto.maps import title_matches
        for text in ('Dead Ahead','DeadAhead','Dead Ahead i','l Dead Ahead!','Dead Aheadi'):
            self.assertTrue(title_matches(text),text)
        for text in ('Undead Ahead','Dead Aheadish','Dead End','unknown'):
            self.assertFalse(title_matches(text),text)
        boards=[Board(i,(0,0,200,40),'Other') for i in range(1,5)]
        boards[2]=Board(3,(0,0,200,40),'l Dead Ahead!')
        self.assertEqual(find_target(boards).index,3)
        boards[3]=Board(4,(0,0,200,40),'Dead Aheadi')
        self.assertIsNone(find_target(boards))
