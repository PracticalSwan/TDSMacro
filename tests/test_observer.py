"""Sanitized real UI frames and adversarial variants; observer never imports input."""
import sys
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
try:
    from tds_auto.observer import Observer, StableState
except ImportError:
    Observer = StableState = None


class ObserverTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Observer, "visual observer is not implemented")
        self.observer = Observer(ROOT / "assets" / "ui_2191" / "manifest.json")

    def test_current_survival_menu_reuses_three_complete_native_labels(self):
        with Image.open(ROOT/'tests/fixtures/survival_menu_dec5_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'survival_menu_current')
        for box in ((100,108,202,136),(114,528,172,555),(115,816,212,848)):
            missing=frame.copy();missing.paste('black',box)
            self.assertEqual(self.observer.observe(missing).state,'unknown')


    def test_native_restart_hover_requires_both_defeat_anchors(self):
        frame=Image.open(ROOT/'tests/fixtures/hardcore_restart_hover_dec3_native.png')
        observer=Observer()
        self.assertEqual(observer.observe(frame).state,'defeat')
        for box in ((825,365,1095,410),(726,754,951,786)):
            missing=frame.copy();missing.paste((0,0,0),box)
            self.assertNotEqual(observer.observe(missing).state,'defeat')

    def test_native_hardcore_squad_keeps_mode_and_solo_caption_requirements(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_squad_dec3_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'squad_hardcore')
        for box in ((826,49,1101,75),(752,197,996,217),(550,515,595,535)):
            missing=frame.copy();missing.paste('black',box)
            self.assertEqual(self.observer.observe(missing).state,'unknown')

    def test_native_lobby_play_caption_requires_both_existing_anchors(self):
        with Image.open(ROOT/'tests/fixtures/lobby_play_dec3_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'lobby')
        for box in ((909,767,1014,800),(118,420,215,451)):
            masked=frame.copy();masked.paste('black',box)
            self.assertEqual(self.observer.observe(masked).state,'unknown')

    def test_native_relaunched_inventory_requires_both_current_toolbar_captions(self):
        with Image.open(ROOT/'tests/fixtures/inventory_headers_dec3_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'inventory_list_2192')
        for box in ((1011,88,1103,116),(929,88,1006,116)):
            obscured=frame.copy();obscured.paste('black',box)
            self.assertEqual(self.observer.observe(obscured).state,'unknown')

    def test_each_current_frame_masks_each_region_once_across_template_alternatives(self):
        from unittest.mock import patch
        from tds_auto.observer import ink

        unique={(box,colored) for anchors in self.observer.anchors.values()
                for boxes,templates,colored in anchors for box in boxes}
        # More alternatives must not repeat pixel transforms for the same ROI.
        for anchors in self.observer.anchors.values():
            for boxes,templates,colored in anchors:
                templates.append(templates[0])
        with Image.open(ROOT/'tests/fixtures/in_match.png') as source:
            frame=source.copy()
        with patch.object(self.observer,'result_location',return_value=None), \
                patch('tds_auto.observer.ink',wraps=ink) as transform:
            self.assertEqual(self.observer.observe(frame).state,'in_match')
            self.assertEqual(transform.call_count,len(unique))
            self.assertEqual(self.observer.observe(Image.new('RGB',frame.size)).state,'unknown')
            self.assertEqual(transform.call_count,2*len(unique),'A new frame requires fresh masks.')

    def test_mask_lookup_tables_preserve_every_channel_threshold(self):
        from tds_auto.observer import ink

        colors=[(value,value,value) for value in range(256)]
        colors += [(red,green,blue) for red in (180,181,205,206,240,255)
                   for green in range(max(0,red-36),min(256,red+37))
                   for blue in (max(0,red-35),max(0,red-34),red)]
        image=Image.new('RGB',(len(colors),1));image.putdata(colors)
        gray=list(image.convert('L').get_flattened_data())
        expected=bytes(255 if abs(r-g)<35 and abs(r-b)<35 and light>205 else 0
                       for (r,g,b),light in zip(colors,gray))
        self.assertEqual(ink(image).tobytes(),expected)
        self.assertEqual(ink(image,True).tobytes(),bytes(255 if max(color)>180 else 0 for color in colors))

    def test_encountered_states_on_independent_sanitized_frames(self):
        for name in ("lobby", "play_menu", "survival_menu", "squad_easy", "map_vote", "settings", "inventory_scout", "loading", "vip_maps", "match_ready", "in_match", "defeat", "disconnect", "victory", "login_rewards"):
            with self.subTest(name=name):
                with Image.open(ROOT / "tests" / "fixtures" / f"{name}.png") as frame:
                    self.assertEqual(self.observer.observe(frame).state, name)

    def test_native_easy_squad_not_blocked_by_subthreshold_hardcore_similarity(self):
        with Image.open(ROOT/'tests/fixtures/squad_easy_2201_conflict_labels.png') as frame:
            observed=self.observer.observe(frame)
        self.assertGreater(observed.scores['squad_easy'],.99)
        self.assertLess(observed.scores['squad_hardcore'],.90)
        self.assertEqual(observed.state,'squad_easy')

    def test_holiday_vip_selector_requires_two_tabs_and_exact_exit_caption(self):
        for name in ('menu','menu_shadow'):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_{name}_dec5_roi.png') as source:
                frame=source.copy()
            self.assertEqual(self.observer.observe(frame).state,'vip_maps',name)
            for box in ((629,263,701,288),(784,263,857,288),(745,820,1175,850)):
                missing=frame.copy();missing.paste('black',box)
                self.assertNotEqual(self.observer.observe(missing).state,'vip_maps')

    def test_holiday_vip_exit_caption_recovers_bright_glyphs_not_background(self):
        with Image.open(ROOT/'tests/fixtures/holiday_vip_exit_bright_dec7_roi.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'vip_maps')
        for box in ((629,263,701,288),(784,263,857,288),(745,820,1175,850),
                    (920,827,1000,846)):
            missing=frame.copy()
            missing.paste('black',box)
            self.assertNotEqual(self.observer.observe(missing).state,'vip_maps',box)

    def test_current_vip_selector_keeps_all_three_existing_anchor_checks(self):
        samples = (((629,263,701,288),'all_maps'), ((784,263,857,288),'normal'),
                   ((757,827,1164,846),'exit'))
        frame = Image.new('RGB', (1920,991))
        for box, suffix in samples:
            with Image.open(ROOT/'assets/ui_2191'/f'vip_maps_dec3_{suffix}.png') as crop:
                frame.paste(crop,box)
        self.assertEqual(self.observer.observe(frame).state,'vip_maps')
        for box, _ in samples:
            missing=frame.copy()
            missing.paste('black',box)
            self.assertNotEqual(self.observer.observe(missing).state,'vip_maps')

    def test_v2202_vip_selector_all_three_independent_text_labels(self):
        with Image.open(ROOT/'tests/fixtures/vip_maps_2202_labels.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'vip_maps')
        for box in ((629,263,701,288),(784,263,857,288),(757,827,1164,846)):
            partial=frame.copy()
            partial.paste('black',box)
            with self.subTest(box=box):
                self.assertNotEqual(self.observer.observe(partial).state,'vip_maps')

    def test_native_survival_2200_menu_requires_three_independent_labels(self):
        path=ROOT/'tests/fixtures/survival_menu_2200_labels.png'
        with Image.open(path) as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'survival_menu_2200')
        for box in ((100,108,202,136),(114,509,172,536),(115,798,212,830)):
            masked=frame.copy()
            masked.paste('black',box)
            with self.subTest(missing=box):
                self.assertNotEqual(self.observer.observe(masked).state,'survival_menu_2200')

    def test_blank_unfamiliar_and_resized_images_are_unknown(self):
        for frame in (Image.new("RGB", (1920, 991)), Image.new("RGB", (1920, 991), "white"),
                      Image.new("RGB", (1002, 750), "green")):
            self.assertEqual(self.observer.observe(frame).state, "unknown")

    def test_lobby_normal_button_and_hover_button_are_both_supported(self):
        for name in ("lobby", "lobby_normal"):
            with Image.open(ROOT / "tests/fixtures" / f"{name}.png") as frame:
                self.assertEqual(self.observer.observe(frame).state,"lobby")

    def test_current_inventory_scout_title_variant(self):
        with Image.open(ROOT/'tests/fixtures/inventory_scout_slot1.png') as frame:
            self.assertEqual(self.observer.observe(frame).state,'inventory_scout')

    def test_inventory_list_and_scout_details_are_distinct(self):
        with Image.open(ROOT/'tests/fixtures/inventory_list.png') as frame:
            self.assertEqual(self.observer.observe(frame).state,'inventory_list')
        with Image.open(ROOT/'tests/fixtures/inventory_list_farm_filter.png') as frame:
            self.assertEqual(self.observer.observe(frame).state,'inventory_list')
        from PIL import ImageChops
        with Image.open(ROOT/'tests/fixtures/inventory_list.png') as a, Image.open(ROOT/'tests/fixtures/inventory_scout_slot1.png') as b:
            frame=a.copy()
            for boxes,_,_ in self.observer.anchors['inventory_scout']:
                for box in boxes:
                    frame.paste(b.crop(box),box[:2])
            self.assertEqual(self.observer.observe(frame).state,'inventory_scout')

    def test_one_anchor_is_insufficient(self):
        with Image.open(ROOT / "tests" / "fixtures" / "lobby.png") as source:
            frame = source.copy()
        ImageDraw.Draw(frame).rectangle((100, 400, 250, 480), fill="black")
        self.assertEqual(self.observer.observe(frame).state, "unknown")

    def test_wrong_mode_does_not_pass_easy_precondition(self):
        with Image.open(ROOT / "tests" / "fixtures" / "squad_easy.png") as source:
            frame = source.copy()
        ImageDraw.Draw(frame).rectangle((752, 190, 970, 220), fill="black")
        self.assertEqual(self.observer.observe(frame).state, "unknown")

    def test_conflicting_states_are_unknown(self):
        from PIL import ImageChops
        with Image.open(ROOT / "tests" / "fixtures" / "lobby.png") as a:
            with Image.open(ROOT / "tests" / "fixtures" / "squad_easy.png") as b:
                frame = ImageChops.lighter(a, b)
        self.assertEqual(self.observer.observe(frame).state, "unknown")

    def test_state_must_repeat_and_unknown_resets_confirmation(self):
        stable = StableState(2)
        self.assertEqual(stable.update("lobby"), "unknown")
        self.assertEqual(stable.update("lobby"), "lobby")
        self.assertEqual(stable.update("unknown"), "unknown")
        self.assertEqual(stable.update("lobby"), "unknown")

    def test_vip_overlay_blocks_underlying_map_vote_state(self):
        from PIL import ImageChops
        with Image.open(ROOT / "tests/fixtures/map_vote.png") as a:
            with Image.open(ROOT / "tests/fixtures/vip_maps.png") as b:
                frame = ImageChops.lighter(a, b)
        self.assertEqual(self.observer.observe(frame).state, "vip_maps")

    def test_defeat_blocks_underlying_active_match_hud(self):
        from PIL import ImageChops
        with Image.open(ROOT / "tests/fixtures/in_match.png") as a:
            with Image.open(ROOT / "tests/fixtures/defeat.png") as b:
                self.assertEqual(self.observer.observe(ImageChops.lighter(a,b)).state, "defeat")

    def test_victory_blocks_underlying_active_match_hud(self):
        from PIL import ImageChops
        with Image.open(ROOT/'tests/fixtures/in_match.png') as a, Image.open(ROOT/'tests/fixtures/victory.png') as b:
            self.assertEqual(self.observer.observe(ImageChops.lighter(a,b)).state,'victory')

    def test_login_rewards_blocks_underlying_lobby(self):
        from PIL import ImageChops
        with Image.open(ROOT/'tests/fixtures/lobby.png') as a, Image.open(ROOT/'tests/fixtures/login_rewards.png') as b:
            frame=a.copy()
            # Modal controls replace the underlying Play lettering; adding the
            # two text images would create an impossible ghosted Claim/Play UI.
            for boxes,_,_ in self.observer.anchors['login_rewards']:
                for box in boxes:
                    frame.paste(b.crop(box),box[:2])
            self.assertEqual(self.observer.observe(frame).state,'login_rewards')

    def test_login_rewards_accepts_claim_and_close_but_requires_both_anchors(self):
        for name in ('login_rewards.png','login_rewards_current.png','login_rewards_claim_hover.png'):
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertEqual(self.observer.observe(frame).state,'login_rewards')
                for missing in ((667,338,955,381),(910,773,1010,806)):
                    incomplete=frame.copy();incomplete.paste('black',missing)
                    self.assertNotEqual(self.observer.observe(incomplete).state,'login_rewards')



    def test_live_items_hover_uses_explicit_font_variant(self):
        with Image.open(ROOT/'tests/fixtures/lobby_items_hover.png') as frame:
            self.assertEqual(Observer().observe(frame).state,'lobby')


    def test_saved_native_items_hover_frame_keeps_lobby_recognition(self):
        with Image.open(ROOT/'tests/fixtures/lobby_native_items_hover_20261118.png') as frame:
            result=self.observer.observe(frame)
        self.assertEqual(result.state,'lobby')
        self.assertGreaterEqual(result.scores['lobby'],.90)


    def test_profile_tooltip_obscuring_play_is_rejected_and_upper_padding_is_clear(self):
        for name,expected in [('lobby_tooltip_obscured','unknown'),('lobby_tooltip_clear','lobby')]:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as frame:
                self.assertEqual(Observer().observe(frame).state,expected)


    def test_map_vote_buttons_survive_white_world_background_behind_the_title(self):
        with Image.open(ROOT/'tests/fixtures/map_vote_bright_background.png') as frame:
            self.assertEqual(Observer().observe(frame).state,'map_vote')


    def test_ready_hover_can_shift_the_neighbour_inventory_caption(self):
        with Image.open(ROOT/'tests/fixtures/map_vote_ready_hover_layout.png') as frame:
            self.assertEqual(Observer().observe(frame).state,'map_vote')


    def test_map_vote_still_requires_both_buttons_within_the_small_search_band(self):
        with Image.open(ROOT/'tests/fixtures/map_vote.png') as image:frame=image.copy()
        frame.paste('black',(650,760,835,805))
        self.assertEqual(Observer().observe(frame).state,'unknown')
        with Image.open(ROOT/'assets/ui_2191/map_vote_1.png') as label:
            frame.paste(label,(650,765))
        self.assertEqual(Observer().observe(frame).state,'unknown')


    def test_wave_counter_pulse_does_not_cover_the_static_wave_label(self):
        with Image.open(ROOT/'tests/fixtures/in_match_wave_pulse.png') as frame:
            self.assertEqual(Observer().observe(frame).state,'in_match')

    def test_normal_play_again_font_recognizes_victory_over_the_active_hud(self):
        for name in ['victory_normal_small','victory_hover_small']:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as image:frame=image.copy()
            self.assertEqual(Observer().observe(frame).state,'victory')
            frame.paste('black',(1008,752,1188,790))
            self.assertEqual(Observer().observe(frame).state,'unknown')


    def test_current_victory_panel_blocks_match_hud_when_title_font_changes(self):
        with Image.open(ROOT/'tests/fixtures/result_victory_current_panel.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.result_banner(frame),'victory')
        self.assertEqual(self.observer.observe(frame).state,'victory')
        frame.paste('black',(997,733,1213,799))
        self.assertEqual(self.observer.result_banner(frame),'victory')
        self.assertEqual(self.observer.observe(frame).state,'unknown')

    def test_actual_replay_hover_keeps_result_recognized_without_font_variants(self):
        with Image.open(ROOT/'tests/fixtures/victory_hover_animated.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'victory')

    def test_actual_hardcore_return_hover_requires_banner_and_exact_caption(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_return_lobby_hover.png') as source:
            frame = source.copy()
        self.assertEqual(self.observer.observe(frame).state, 'defeat')
        frame.paste((0, 0, 0), (701, 745, 968, 790))
        self.assertNotEqual(self.observer.observe(frame).state, 'defeat')
        # A known banner cannot replace the missing action control.
        frame.paste('black',(1008,744,1188,798))
        self.assertEqual(self.observer.observe(frame).state,'unknown')

    def test_native_easy_squad_keeps_header_exact_mode_and_solo_required(self):
        anchors = {'header': (826,49,1101,75), 'mode': (752,197,996,217),
                   'solo': (550,515,595,535)}
        frame = Image.new('RGB', (1920,991))
        for name, box in anchors.items():
            with Image.open(ROOT/'assets/ui_2191'/f'squad_easy_dec3_{name}.png') as roi:
                frame.paste(roi, box)
        self.assertEqual(self.observer.observe(frame).state,'squad_easy_2203')
        for box in anchors.values():
            missing = frame.copy()
            missing.paste('black',box)
            self.assertNotEqual(self.observer.observe(missing).state,'squad_easy_2203')
        with Image.open(ROOT/'assets/ui_2191'/'hardcore_mode_dec3.png') as mode:
            frame.paste(mode, anchors['mode'])
        self.assertNotEqual(self.observer.observe(frame).state,'squad_easy_2203')

    def test_hardcore_squad_requires_hardcore_mode_and_solo_anchors(self):
        with Image.open(ROOT/'tests/fixtures/squad_hardcore.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'squad_hardcore')
        for box in ((752,197,996,217),(550,515,595,535)):
            incomplete=frame.copy()
            incomplete.paste('black',box)
            with self.subTest(missing=box):
                self.assertEqual(self.observer.observe(incomplete).state,'unknown')
        with Image.open(ROOT/'tests/fixtures/squad_easy.png') as easy:
            self.assertEqual(self.observer.observe(easy).state,'squad_easy')

    def test_native_ready_and_active_hud_keep_all_shared_caption_requirements(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_ready_dec3_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'match_ready')
        for box in ((823,168,931,194),(901,37,1018,60),(1000,195,1070,218)):
            missing=frame.copy();missing.paste('black',box)
            with self.subTest(missing_ready=box):
                self.assertNotEqual(self.observer.observe(missing).state,'match_ready')
        active=frame.copy();active.paste('black',(800,150,1130,225))
        self.assertEqual(self.observer.observe(active).state,'in_match')
        for box in ((901,37,1018,60),(578,54,646,74)):
            missing=active.copy();missing.paste('black',box)
            with self.subTest(missing_active=box):
                self.assertEqual(self.observer.observe(missing).state,'unknown')

    def test_native_disconnect_requires_both_anchors_and_all_action_captions(self):
        from tds_auto.recovery import disconnect_prompt
        with Image.open(ROOT/'tests/fixtures/disconnect_dec3_native.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'disconnect')
        self.assertTrue(disconnect_prompt(frame))
        for box in ((710,344,1215,398),(735,582,954,628),(967,582,1185,628)):
            missing=frame.copy();missing.paste('black',box)
            with self.subTest(missing=box):
                self.assertFalse(disconnect_prompt(missing))

    def test_current_inventory_state_requires_starter_cosmetics_and_items_anchors(self):
        with Image.open(ROOT/'tests/fixtures/inventory_list_2192.png') as source:
            frame=source.copy()
        self.assertEqual(self.observer.observe(frame).state,'inventory_list_2192')
        for box in ((327,239,438,267),(1011,88,1103,116),(929,88,1006,116)):
            incomplete=frame.copy()
            incomplete.paste('black',box)
            with self.subTest(missing=box):
                self.assertEqual(self.observer.observe(incomplete).state,'unknown')

    def test_saved_native_preclick_frame_recognizes_current_inventory_state(self):
        with Image.open(ROOT/'tests/fixtures/inventory_list_2192_preclick_live_20261118.png') as frame:
            result=self.observer.observe(frame)
        self.assertEqual(result.state,'inventory_list_2192')
        self.assertGreaterEqual(result.scores['inventory_list_2192'],.90)

    def test_current_inventory_search_shell_is_recognized_without_results(self):
        with Image.open(ROOT/'tests/fixtures/inventory_search_shell_2192.png') as frame:
            self.assertEqual(self.observer.observe(frame).state,'inventory_search_2192')

if __name__ == "__main__":
    unittest.main()
