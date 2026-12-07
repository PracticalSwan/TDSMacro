"""Controller boundary tests: fake OS and state frames, no live game input."""
import sys,unittest,tempfile,contextlib,io,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tds_auto.control import GuardedInput,StopRun
from tds_auto.session import Session,SessionControl,_parse_expected_window
from tds_auto.run import Playback,MatchFinished
from tds_auto.results import GameResult
from test_control import FakeOS

def vip_evidence(confirmed,score=None):
    return {'confirmed':confirmed,'keycap_score':score,'literal_caption':confirmed}

class SessionTests(unittest.TestCase):

    def test_replay_waits_only_for_unreadable_receipt_within_the_existing_read_bound(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        from tds_auto.results import HardcoreResult
        session=self.session;session.strategy_id=PLAN_ID
        session.frame=Mock(return_value=Image.new('RGB',(1920,991)))
        session.observer=Mock();session.observer.result_location.return_value=('defeat',0)
        session.ocr=Mock();session.ocr.read.return_value='Restart Match (0/1)'
        expected={'outcome':'defeat','result_wave':30,'match_seconds':463,'displayed_gems':137}
        good=HardcoreResult('defeat',30,463,137)
        with patch('tds_auto.session.read_hardcore_result',side_effect=[None,good]) as reader:
            session.verify_result_replay('restart_match',expected)
        self.assertEqual(reader.call_count,2)
        with patch('tds_auto.session.read_hardcore_result',side_effect=[HardcoreResult('defeat',29,450,127),good]) as reader:
            with self.assertRaisesRegex(StopRun,'receipt changed'):
                session.verify_result_replay('restart_match',expected)
        self.assertEqual(reader.call_count,1)
        started=self.platform.now()
        with patch('tds_auto.session.read_hardcore_result',return_value=None):
            with self.assertRaisesRegex(StopRun,'receipt changed'):
                session.verify_result_replay('restart_match',expected)
        self.assertLessEqual(self.platform.now()-started,6)
        self.assertEqual(self.platform.events,[])

    def test_compact_accepted_jpeg_evidence_keeps_ui_pixels_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            session=Session.__new__(Session)
            session.output=Path(tmp)
            source=Image.new('RGB',(64,64))
            for y in range(64):
                for x in range(64):
                    source.putpixel((x,y),(240,30,30) if (x+y)%2==0 else (20,40,230))
            session.save_frame(source,'accepted_action.jpg')
            with Image.open(session.output/'accepted_action.jpg') as saved:
                self.assertEqual(saved.format,'JPEG')
                pixel=saved.getpixel((20,20))
                self.assertLess(sum(abs(a-b) for a,b in zip(pixel,(240,30,30))),50)

    def test_normal_lobby_skips_the_login_rewards_click(self):
        self.state='lobby'
        readings=[]
        self.session.ocr=SimpleNamespace(read=lambda frame:readings.append(frame.size) or '')
        self.session.lobby()
        self.assertEqual(self.platform.events,[])
        self.assertEqual(readings,[])

    def test_login_claim_is_clicked_once_then_close_and_lobby_are_confirmed(self):
        self.state='login_rewards'
        readings=iter(['CLAIM','Claim','claim','Close','Close','Close',''])
        self.session.ocr=SimpleNamespace(read=lambda frame:next(readings,''))
        original=self.platform.emit
        def emit(kind,*args):
            original(kind,*args)
            if kind=='left_up':
                if self.platform.events.count(('left_down',))==2: self.state='lobby'
        self.platform.emit=emit
        self.session.lobby()
        self.assertEqual(self.platform.events.count(('left_down',)),2)
        self.assertEqual([e[1:] for e in self.platform.events if e[0]=='move'],[(1045,816),(1718,71)])
        self.assertEqual(self.state,'lobby')
        self.assertEqual(self.session.driver.before_click,self.session.click_gate)

    def test_already_claimed_login_overlay_dismisses_without_claiming(self):
        self.state='login_rewards'
        readings=iter(['Close','Close','Close'])
        self.session.ocr=SimpleNamespace(read=lambda frame:next(readings,''))
        original=self.platform.emit
        def emit(kind,*args):
            original(kind,*args)
            if kind=='left_up': self.state='lobby'
        self.platform.emit=emit
        self.session.lobby()
        self.assertEqual([e[1:] for e in self.platform.events if e[0]=='move'],[(1718,71)])
        self.assertEqual(self.platform.events.count(('left_down',)),1)
        self.assertEqual(self.state,'lobby')

    def test_claim_can_close_the_popup_directly_without_a_dismiss_click(self):
        self.state='login_rewards'
        self.session.ocr=SimpleNamespace(read=lambda frame:'CLAIM')
        original=self.platform.emit
        def emit(kind,*args):
            original(kind,*args)
            if kind=='left_up':self.state='lobby'
        self.platform.emit=emit
        self.session.lobby()
        self.assertEqual(self.platform.events.count(('left_down',)),1)
        self.assertEqual(self.state,'lobby')

    def test_changed_claim_label_before_click_is_refused(self):
        self.state='login_rewards'
        readings=iter(['Claim','Claim','close'])
        self.session.ocr=SimpleNamespace(read=lambda frame:next(readings,''))
        def refuse_transition(name):
            raise AssertionError('An uncertain claim must not dismiss the overlay.')
        self.session.transition=refuse_transition
        gate=self.session.driver.before_click
        with self.assertRaisesRegex(StopRun,'Claim label changed'):
            self.session.lobby()
        self.assertNotIn(('left_down',),self.platform.events)
        self.assertEqual(self.session.driver.before_click,gate)

    def test_delayed_claim_observation_never_sends_a_second_claim(self):
        self.state='login_rewards'
        readings=iter(['Claim','Claim'])
        self.session.ocr=SimpleNamespace(read=lambda frame:next(readings,'Claim'))
        original=self.platform.emit
        def emit(kind,*args):
            original(kind,*args)
            if kind=='left_up': self.state='login_rewards'
        self.platform.emit=emit
        def refuse_transition(name):
            raise AssertionError('A delayed claim must not be clicked or dismissed again.')
        self.session.transition=refuse_transition
        with self.assertRaisesRegex(StopRun,'login reward action did not settle'):
            self.session.lobby()
        self.assertEqual(self.platform.events.count(('left_down',)),1)
        self.assertEqual([e[1:] for e in self.platform.events if e[0]=='move'],[(1045,816)])
        self.assertGreaterEqual(self.platform.clock,8)

    def test_uncertain_login_caption_waits_bounded_and_never_clicks(self):
        self.state='login_rewards'
        self.session.ocr=SimpleNamespace(read=lambda frame:'')
        def refuse_transition(name):
            raise AssertionError('An unreadable caption must not dismiss the overlay.')
        self.session.transition=refuse_transition
        with self.assertRaisesRegex(StopRun,'unreadable'):
            self.session.lobby()
        self.assertEqual(self.platform.events,[])
        self.assertGreaterEqual(self.platform.clock,8)

    def test_claim_requires_green_button_and_exact_real_caption(self):
        for name,expected in (('login_rewards.png','claim'),('login_rewards_current.png','close')):
            with Image.open(ROOT/'tests/fixtures'/name) as frame:
                self.assertEqual(self.session._login_caption(frame),expected)
                if expected=='claim':
                    self.assertIsNone(self.session._login_caption(frame.convert('L').convert('RGB')))

    def test_unreadable_caption_breaks_the_claim_confirmation_sequence(self):
        self.state='login_rewards';readings=iter(['Claim','','Claim',''])
        self.session.ocr=SimpleNamespace(read=lambda frame:next(readings,''))
        with self.assertRaises(StopRun):self.session.lobby()
        self.assertEqual(self.platform.events,[])

    def test_a_brief_reward_overlay_restarts_the_lobby_stability_wait(self):
        def capture():
            frame=Image.new('RGB',(1920,991))
            reward=1.59<=self.platform.now()<1.79
            frame.info['state']='login_rewards' if reward else 'lobby'
            if reward:frame.paste((100,220,120),Session.LOGIN_CAPTION_BOX)
            return frame
        self.session.capture=capture
        self.session.ocr=SimpleNamespace(read=lambda frame:'Claim')
        self.session.lobby()
        self.assertGreaterEqual(self.platform.now(),3.79)
        self.assertEqual(self.platform.events,[])

    def test_recovery_attempt_uses_root_controls_and_shared_totals(self):
        child=self.path/'attempt_001';child.mkdir()
        control=SessionControl(self.path,context={'attempt_folder':'attempt_001'})
        totals={'attempts':2,'matches_completed':2,'wins':2,'coins_total':900}
        session=Session(self.driver,child,control=control,totals=totals,read_frame=lambda:Image.new('RGB',(1920,991)),now=self.platform.now)
        self.assertIs(session.totals,totals)
        session.status('starting')
        import json
        self.assertEqual(json.loads((self.path/'status.json').read_text())['attempt_folder'],'attempt_001')
        (self.path/'stop').touch()
        with self.assertRaises(StopRun):self.driver.key('W')
        self.assertEqual(self.platform.events,[])
    def test_transient_missing_title_is_reobserved_without_any_movement(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        target=Board(1,(750,220,1100,270),'Dead Ahead')
        with patch('tds_auto.session.visible_target',side_effect=[None,target]), \
             patch('tds_auto.session.vote_prompt',side_effect=[False,True]), \
             patch('tds_auto.session.voting_floor',return_value=True):
            self.session.approach_target()
        self.assertEqual(self.platform.events,[])

    def test_curved_floor_margin_moves_forward_before_the_next_strafe(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        images=[]
        for name in ['vote_floor_margin_edge.png','vote_floor_margin_safe.png','vote_floor_margin_safe.png']:
            with Image.open(ROOT/'tests/fixtures'/name) as f:images.append(f.copy())
        for f in images:f.info['state']='map_vote'
        frames=iter(images);self.session.capture=lambda:next(frames,images[-1])
        far=Board(1,(710,249,950,283),'Dead Ahead')
        near=Board(1,(840,249,1080,283),'Dead Ahead')
        with patch('tds_auto.session.visible_target',side_effect=[far,far,near]), \
             patch('tds_auto.session.vote_prompt',side_effect=[False,False,True]):
            self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W'),('key_down','A')])

    def test_target_approach_stops_when_both_floor_supports_are_lost_after_one_side(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        target=Board(1,(840,249,1080,283),'Dead Ahead')
        with patch('tds_auto.session.visible_target',return_value=target), \
             patch('tds_auto.session.vote_prompt',return_value=False), \
             patch('tds_auto.session.voting_floor',side_effect=[False,False,False,True,False,False]):
            with self.assertRaisesRegex(StopRun,'Lost the verified voting floor'):
                self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],
                         [('key_down','W'),('key_down','W')])

    def test_vote_validation_keeps_the_lower_post_vote_header_and_physical_index(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        with Image.open(ROOT/'tests/fixtures/boards_post_vote_low_4.png') as image:frame=image.copy()
        frame.info['state']='map_vote';self.session.capture=lambda:frame
        original=Board(4,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch.object(self.session,'vote_count',return_value=1),patch.object(self.session,'wait_state'), \
             patch.object(self.session.driver,'key',wraps=self.session.driver.key) as key_press:
            self.session.vote_target(original)
        self.assertEqual(self.session.board_index,4)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual([entry.args for entry in key_press.call_args_list],[('E',.8),('S',.15)])
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_recorded_a_and_c_badges_stay_distinct_from_recovered_titles(self):
        from tds_auto.maps import visible_target
        for name,expected in (('post_vote_header_a_roi.png',None),('post_vote_header_c_roi.png',1)):
            with self.subTest(name=name),Image.open(ROOT/'tests/fixtures'/name) as source:
                frame=source.copy()
                target=visible_target(frame,after_vote=True)
                self.assertIsNotNone(target)
                self.assertEqual(self.session.vote_count(frame,target),expected)

    def test_recorded_a_unknown_badge_stops_without_ready_after_one_safe_view_clear(self):
        from tds_auto.maps import Board,visible_target
        self.state='map_vote';self.session.allowed={'map_vote'}
        with Image.open(ROOT/'tests/fixtures/post_vote_header_a_roi.png') as source:
            frame=source.copy();frame.info['state']='map_vote'
        visible=visible_target(frame,after_vote=True)
        original=Board(4,visible.box,visible.title)
        self.session.capture=lambda:frame.copy()
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch('tds_auto.session.voting_floor',return_value=True):
            with self.assertRaisesRegex(StopRun,'does not show one solo vote') as caught:
                self.session.vote_target(original)
        self.assertEqual(self.session.board_index,4)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual(self.platform.events.count(('key_down','D')),1)
        self.assertNotIn(('left_down',),self.platform.events)
        self.assertIn('title_tokens=dead,ahead',str(caught.exception))
        status=json.loads((self.path/'status.json').read_text())
        self.assertEqual(status['title_header_count'],1)
        self.assertEqual(status['title_tokens'],['dead','ahead'])

    def test_recorded_c_exact_badge_one_allows_ready_for_original_board(self):
        from tds_auto.maps import Board,visible_target
        self.state='map_vote';self.session.allowed={'map_vote'}
        with Image.open(ROOT/'tests/fixtures/post_vote_header_c_roi.png') as source:
            frame=source.copy();frame.info['state']='map_vote'
        visible=visible_target(frame,after_vote=True)
        original=Board(3,visible.box,visible.title)
        self.session.capture=lambda:frame.copy()
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch.object(self.session,'wait_state'):
            self.session.vote_target(original)
        self.assertEqual(self.session.board_index,3)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_holiday_post_vote_clipped_edge_requires_exact_title_and_one_badge(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        self.session.holiday_voting=True
        with Image.open(ROOT/'tests/fixtures/holiday_post_vote_clipped_dec7_roi.png') as source:
            original_frame=source.copy()
        original=Board(1,(783,240,1030,306),'Dead Ahead')
        for case in ('valid','missing_title','missing_badge'):
            with self.subTest(case=case):
                self.platform.events.clear()
                frame=original_frame.copy()
                if case=='missing_title':
                    frame.paste('black',(798,247,1025,306))
                elif case=='missing_badge':
                    frame.paste('black',(800,320,1182,650))
                frame.info['state']='map_vote'
                self.session.capture=lambda:frame.copy()
                with patch.object(self.session,'approach_holiday_target',return_value=(frame,original)), \
                     patch.object(self.session,'wait_state'):
                    if case=='valid':
                        self.session.vote_target(original)
                    else:
                        with self.assertRaises(StopRun):
                            self.session.vote_target(original)
                self.assertEqual(self.session.board_index,1)
                self.assertEqual(self.platform.events.count(('key_down','E')),1)
                self.assertEqual(self.platform.events.count(('left_down',)),int(case=='valid'))

    def test_post_vote_stationary_reread_recovers_title_without_repeating_vote(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        original=Board(4,(780,237,1042,277),'Dead Ahead')
        current=Board(1,(780,237,1042,277),'Dead Ahead')
        saved=[];save_frame=self.session.save_frame
        def save(image,name):
            saved.append(name);save_frame(image,name)
        self.session.save_frame=save
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch('tds_auto.session.visible_target',side_effect=[None,None,None,current]), \
             patch.object(self.session,'vote_count',return_value=1),patch.object(self.session,'wait_state'):
            self.session.vote_target(original)
        self.assertEqual(self.session.board_index,4,'Post-vote view-relative numbering cannot replace the original physical board.')
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual(self.platform.events.count(('key_down','S')),1)
        self.assertEqual(self.platform.events.count(('left_down',)),1)
        self.assertEqual(saved.count('latest.png'),4,'Repeated reads coalesce to one final latest-frame write.')

    def test_post_vote_title_timeout_never_repeats_vote_or_clicks_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        original=Board(2,(780,237,1042,277),'Dead Ahead')
        self.session.frame=lambda **kwargs:frame.copy()
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch('tds_auto.session.visible_target',return_value=None):
            with self.assertRaisesRegex(StopRun,'Target identity was lost after voting'):
                self.session.vote_target(original)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertNotIn(('left_down',),self.platform.events)
        self.assertGreaterEqual(self.platform.clock,3.2)
        self.assertLessEqual(self.platform.clock,3.5)
        status=json.loads((self.path/'status.json').read_text())
        self.assertEqual(status['phase'],'post_vote_title_unconfirmed')
        self.assertEqual(status['physical_board'],2)
        self.assertIs(status['target_recognized'],False)
        self.assertIs(status['badge_read'],False)
        self.assertGreater(status['title_observations'],1)
        self.assertNotIn('ocr_text',status)

    def test_f2_interrupts_post_vote_stationary_reread_before_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        original=Board(3,(780,237,1042,277),'Dead Ahead')
        self.platform.on_sleep=lambda os:(self.path/'stop').touch() if os.clock>1.7 else None
        with patch.object(self.session,'approach_target',return_value=(frame,original)), \
             patch('tds_auto.session.visible_target',return_value=None):
            with self.assertRaises(StopRun) as caught:self.session.vote_target(original)
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertNotIn(('left_down',),self.platform.events)

    def test_post_vote_unknown_badge_needs_safe_floor_for_its_single_view_clear(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(2,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch.object(self.session,'vote_count',return_value=None), \
             patch('tds_auto.session.voting_floor',return_value=False):
            with self.assertRaisesRegex(StopRun,'floor margin'):
                self.session.vote_target(target)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual([event for event in self.platform.events if event[0]=='key_down' and event[1]=='D'],[])
        self.assertNotIn(('left_down',),self.platform.events)

    def test_wretched_unknown_vote_badge_uses_wretched_floor_for_single_view_clear(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(1,(780,237,1042,277),'Wretched Front')
        floor_calls=[]
        def floor(image,require_both=True,for_strafe=False,map_name='Dead Ahead'):
            floor_calls.append((require_both,for_strafe,map_name))
            return map_name=='Wretched Front'
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch.object(self.session,'vote_count',side_effect=[None,1]), \
             patch('tds_auto.session.voting_floor',side_effect=floor), \
             patch.object(self.session,'wait_state'):
            self.session.vote_target(target)
        self.assertEqual(floor_calls,[(True,True,'Wretched Front')]*2)
        keys=[event for event in self.platform.events if event[0]=='key_down']
        self.assertEqual(keys,[('key_down','E'),('key_down','S'),('key_down','D')])
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_unknown_vote_badge_uses_one_guarded_forward_correction_before_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(2,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target) as reread, \
             patch.object(self.session,'vote_count',side_effect=[None,1]), \
             patch('tds_auto.session.voting_floor',side_effect=[False,True]), \
             patch.object(self.session,'wait_state'):
            self.session.vote_target(target)
        keys=[event for event in self.platform.events if event[0]=='key_down']
        self.assertEqual(keys,[('key_down','E'),('key_down','S'),('key_down','W')])
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertNotIn(('key_down','D'),self.platform.events)
        self.assertEqual(reread.call_count,2)
        self.assertEqual(json.loads((self.path/'status.json').read_text())['phase'],'target_voted')

    def test_unknown_vote_badge_uses_at_most_one_clear_step_then_stops(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(1,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch.object(self.session,'vote_count',side_effect=[None,None]), \
             patch('tds_auto.session.voting_floor',return_value=True):
            with self.assertRaisesRegex(StopRun,'does not show one solo vote'):
                self.session.vote_target(target)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertEqual(self.platform.events.count(('key_down','D')),1)
        self.assertNotIn(('left_down',),self.platform.events)
        status=json.loads((self.path/'status.json').read_text())
        self.assertEqual(status['phase'],'post_vote_badge_unconfirmed')
        self.assertEqual(status['physical_board'],1)
        self.assertIs(status['target_recognized'],True)
        self.assertIs(status['badge_read'],False,'Unknown is not a recognized numeric badge value.')
        self.assertIsNone(status['badge_count'])
        self.assertEqual(status['view_clear_steps'],1)

    def test_post_vote_state_change_during_stationary_read_stops_before_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frames=[]
        for state in ('map_vote','map_vote','in_match'):
            frame=Image.new('RGB',(1920,991));frame.info['state']=state;frames.append(frame)
        target=Board(3,(780,237,1042,277),'Dead Ahead')
        self.session.frame=lambda **kwargs:frames.pop(0)
        with patch.object(self.session,'approach_target',return_value=(frames[0],target)), \
             patch('tds_auto.session.visible_target',return_value=None):
            with self.assertRaisesRegex(StopRun,'Map-vote state changed after voting'):
                self.session.vote_target(target)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertNotIn(('left_down',),self.platform.events)

    def test_zero_vote_badge_stops_without_view_clear_or_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(1,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch.object(self.session,'vote_count',return_value=0), \
             patch('tds_auto.session.voting_floor',side_effect=AssertionError('A zero badge must not cause movement')):
            with self.assertRaisesRegex(StopRun,'does not show one solo vote'):
                self.session.vote_target(target)
        self.assertEqual(self.platform.events.count(('key_down','E')),1)
        self.assertNotIn(('key_down','D'),self.platform.events)
        self.assertNotIn(('left_down',),self.platform.events)
        status=json.loads((self.path/'status.json').read_text())
        self.assertIs(status['badge_read'],True)
        self.assertEqual(status['badge_count'],0)

    def test_persistent_missing_title_remains_a_bounded_no_movement_stop(self):
        self.state='map_vote'
        with patch('tds_auto.session.visible_target',return_value=None), \
             patch('tds_auto.session.vote_prompt',return_value=False):
            with self.assertRaises(StopRun):self.session.approach_target()
        self.assertEqual(self.platform.events,[])
        self.assertLessEqual(self.platform.clock,6)

    def test_vip_walk_stops_on_confirmed_prompt_and_measures_the_return(self):
        self.state='map_vote'
        self.assertTrue(callable(getattr(self.session,'approach_vip',None)))
        with patch('tds_auto.session._vip_prompt_evidence',side_effect=[vip_evidence(False,.12),vip_evidence(False,.13),vip_evidence(True,.996),vip_evidence(True,.995)]):
            duration=self.session.approach_vip()
        self.assertAlmostEqual(duration,.30)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','D')]*2)

    def test_holiday_vip_prompt_may_settle_without_any_unsafe_step(self):
        from tds_auto.maps import voting_floor, _vip_prompt_evidence
        self.state='map_vote'
        self.session.holiday_voting=True
        frames=[]
        for name in ('animating','settled','settled'):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_{name}_dec5_roi.png') as source:
                frame=source.copy();frame.info['state']='map_vote';frames.append(frame)
        self.assertFalse(voting_floor(frames[0],for_strafe=True,holiday=True))
        self.assertFalse(_vip_prompt_evidence(frames[0],holiday=True)['confirmed'])
        self.assertTrue(_vip_prompt_evidence(frames[1],holiday=True)['confirmed'])
        self.session.capture=lambda:frames.pop(0)
        self.assertEqual(self.session.approach_vip(),0)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_holiday_vip_last_budgeted_prompt_gets_one_stationary_confirmation(self):
        self.state='map_vote';self.session.holiday_voting=True
        # Reproduce the Dec 6 14:32 session: 11 D steps, one turn,
        # three settling samples, then the first exact caption at read 16.
        first=[vip_evidence(False,.91)]*12+[vip_evidence(False,.95909)]*3+[vip_evidence(True,.96092)]
        for confirmed in (True,False):
            with self.subTest(confirmed=confirmed):
                self.platform.events.clear()
                prompts=first+[vip_evidence(confirmed,.96092)]
                with patch('tds_auto.session.voting_floor',return_value=True),                      patch('tds_auto.session._vip_prompt_evidence',side_effect=prompts) as observe:
                    if confirmed:
                        self.assertAlmostEqual(self.session.approach_vip(),1.65)
                    else:
                        with self.assertRaisesRegex(StopRun,'VIP proximity'):self.session.approach_vip()
                self.assertEqual(observe.call_count,17)
                self.assertEqual(self.platform.events.count(('key_down','D')),11)
                self.assertNotIn(('key_down','E'),self.platform.events)

    def test_holiday_vip_lost_snow_without_prompt_never_walks(self):
        self.state='map_vote';self.session.holiday_voting=True
        with patch('tds_auto.session.voting_floor',return_value=False),              patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(False,.90)):
            with self.assertRaisesRegex(StopRun,'snow margins'):
                self.session.approach_vip()
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_holiday_vip_rim_requalifies_once_only_after_two_stationary_native_frames(self):
        from tds_auto.maps import voting_floor
        for stable in (True, False):
            with self.subTest(stable=stable):
                self.state='map_vote';self.session.holiday_voting=True
                frames=[]
                for n in (8,9,10):
                    with Image.open(ROOT/f'tests/fixtures/holiday_vip_rim_settle_dec6_{n:02}_roi.png') as src:
                        frame=src.copy()
                    frame.info['state']='map_vote';frames.append(frame)
                self.assertEqual([voting_floor(f,holiday=True,vip=True,for_strafe=True) for f in frames],
                                 [False,True,True])
                if not stable:
                    frames[2].paste('black',(140,240,450,315))
                self.platform.events.clear()
                sequence=iter([frames[1]]*7+frames)
                self.session.capture=lambda:next(sequence,frames[2])
                def prompt(*args,**kwargs):
                    moves=self.platform.events.count(('key_down','D'))
                    return vip_evidence(moves>=7,.96 if moves>=7 else .58)
                with patch('tds_auto.session._vip_prompt_evidence',side_effect=prompt):
                    if stable:
                        self.assertAlmostEqual(self.session.approach_vip(),1.05)
                    else:
                        with self.assertRaisesRegex(StopRun,'snow margins'):
                            self.session.approach_vip()
                self.assertEqual(self.platform.events.count(('key_down','D')),7 if stable else 6)

    def test_holiday_vip_fifth_step_requires_two_restored_snow_samples_before_turn(self):
        from tds_auto.maps import voting_floor
        self.state='map_vote';self.session.holiday_voting=True
        for stable in (True,False):
            with self.subTest(stable=stable):
                frames=[]
                for n in (5,6,7):
                    with Image.open(ROOT/f'tests/fixtures/holiday_vip_pre_turn_settle_{n}_dec6_roi.png') as src:
                        frame=src.copy()
                    frame.info['state']='map_vote';frames.append(frame)
                self.assertEqual([voting_floor(f,holiday=True,vip=True,for_strafe=True) for f in frames],
                                 [False,True,True])
                if not stable:
                    frames[2].paste('black',(400,240,610,315))
                self.platform.events.clear()
                sequence=iter([frames[1]]*5+frames)
                self.session.capture=lambda:next(sequence,frames[2])
                def prompt(*args,**kwargs):
                    moves=self.platform.events.count(('key_down','D'))
                    return vip_evidence(moves>=6,.96 if moves>=6 else .58)
                with patch('tds_auto.session._vip_prompt_evidence',side_effect=prompt):
                    if stable:
                        self.assertAlmostEqual(self.session.approach_vip(),.90)
                    else:
                        with self.assertRaisesRegex(StopRun,'snow margins'):
                            self.session.approach_vip()
                self.assertEqual(self.platform.events.count(('key_down','D')),6 if stable else 5)
                self.assertNotIn(('key_down','E'),self.platform.events)

    def test_missing_vip_prompt_never_sends_e_or_walks_past_the_budget(self):
        self.state='map_vote'
        self.assertTrue(callable(getattr(self.session,'approach_vip',None)))
        with patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(False,0.0)):
            with self.assertRaisesRegex(StopRun,'VIP proximity'):
                self.session.approach_vip()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','D')]*12)
        status=json.loads((self.path/'status.json').read_text())
        self.assertEqual(status['phase'],'vip_prompt_unconfirmed')
        self.assertEqual(status['steps'],12)
        self.assertEqual(status['observation_count'],13)
        self.assertEqual(status['keycap_score'],0.0)
        self.assertIs(status['literal_caption'],False)
        self.assertNotIn('ocr_text',status)

    def test_recorded_vip_failure_frame_confirms_only_after_two_stationary_reads(self):
        self.state='map_vote'
        frames=[]
        for _ in range(12):
            frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote';frames.append(frame)
        with Image.open(ROOT/'tests/fixtures/vip_override_b_roi.png') as source:
            for _ in range(2):
                frame=source.copy();frame.info['state']='map_vote';frames.append(frame)
        self.session.capture=lambda:frames.pop(0)
        self.assertAlmostEqual(self.session.approach_vip(),1.8)
        self.assertEqual(self.platform.events.count(('key_down','D')),12)
        self.assertNotIn(('key_down','E'),self.platform.events)
        self.assertEqual(len(list(self.path.glob('vip_step_*.png'))),14)

    def test_vip_prompt_at_final_position_confirms_without_a_thirteenth_step(self):
        self.state='map_vote'
        prompts=[vip_evidence(False,0.0)]*12+[vip_evidence(True,.996),vip_evidence(True,.995)]
        with patch('tds_auto.session._vip_prompt_evidence',side_effect=prompts):
            self.assertAlmostEqual(self.session.approach_vip(),1.8)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','D')]*12)

    def test_f2_during_last_vip_approach_hold_never_sends_an_extra_step(self):
        self.state='map_vote'
        self.platform.on_sleep=lambda os:(self.path/'stop').touch() if os.events.count(('key_down','D'))>=12 else None
        with patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(False,0.0)):
            with self.assertRaises(StopRun) as caught:self.session.approach_vip()
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertEqual(self.platform.events.count(('key_down','D')),12)
        self.assertNotIn(('key_down','E'),self.platform.events)

    def test_approach_reaches_voting_floor_before_strafing_toward_outer_board(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        far=Board(1,(450,255,790,290),'Dead Ahead')
        near=Board(1,(750,220,1100,270),'Dead Ahead')
        with patch('tds_auto.session.voting_floor',side_effect=[False,False,True],create=True), \
             patch('tds_auto.session.visible_target',side_effect=[far,near]), \
             patch('tds_auto.session.vote_prompt',side_effect=[False,True]):
            self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W')])

    def test_wretched_approach_uses_the_lower_header_and_walks_forward_until_vote_prompt(self):
        from tds_auto.maps import Board
        frames=[]
        for path in ('hardcore_wretched_header_below_normal_band.png','hardcore_wretched_close_vote_prompt.png'):
            with Image.open(ROOT/'tests/fixtures'/path) as image:frame=image.copy()
            frame.info['state']='map_vote';frames.append(frame)
        sequence=iter(frames)
        self.session.capture=lambda:next(sequence,frames[-1])
        with patch('tds_auto.session.voting_floor',return_value=True):
            frame,target=self.session.approach_target('Wretched Front')
        self.assertEqual(target.title,'Wretched Front')
        self.assertEqual(target.index,4)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W')])

    def test_wretched_target_bound_vote_prompt_stops_before_unneeded_strafe(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_close_vote_prompt.png') as image:
            frame=image.copy()
        frame.info['state']='map_vote'
        self.session.capture=lambda:frame.copy()
        with patch('tds_auto.session.voting_floor',return_value=True):
            _,target=self.session.approach_target('Wretched Front')
        self.assertEqual(target.title,'Wretched Front')
        self.assertEqual(target.index,4)
        self.assertEqual(self.platform.events,[])

    def test_wretched_approach_preserves_physical_board_four_when_near_view_clips_board_one(self):
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_vote_prompt_clipped_board1.png') as image:
            frame=image.copy()
        frame.info['state']='map_vote'
        self.session.board_index=4
        self.session.capture=lambda:frame.copy()
        with patch('tds_auto.session.voting_floor',return_value=True):
            _,target=self.session.approach_target('Wretched Front')
        self.assertEqual(target.title,'Wretched Front')
        self.assertEqual(target.index,4)
        self.assertEqual(self.platform.events,[])

    def test_wretched_vote_uses_target_name_and_original_physical_index(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        target=Board(4,(900,240,1230,320),'Wretched Front')
        current=Board(3,(910,250,1200,325),'Wretched Front')
        with Image.open(ROOT/'tests/fixtures/hardcore_wretched_vote_prompt_clipped_board1.png') as source:
            frame=source.copy();frame.info['state']='map_vote'
        self.session.capture=lambda:frame.copy()
        with patch.object(self.session,'approach_target',return_value=(frame,current)) as approach, \
             patch('tds_auto.session.visible_target',return_value=current) as visible, \
             patch.object(self.session,'vote_count',return_value=1), \
             patch.object(self.session,'wait_state'):
            self.session.vote_target(target)
        approach.assert_called_once_with('Wretched Front')
        self.assertTrue(any(call.args[1]=='Wretched Front' for call in visible.call_args_list))
        self.assertEqual(self.session.board_index,4)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'][:2],[('key_down','E'),('key_down','S')])
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_unknown_fullscreen_state_can_pass_only_the_complete_hovered_map_vote_labels(self):
        self.state='unknown';self.session.allowed={'map_vote'}
        with Image.open(ROOT/'tests/fixtures/map_vote_hover_inventory.png') as source:
            frame=source.copy()
        frame.info['state']='unknown';self.session.capture=lambda:frame.copy()
        self.session.click_gate()
        self.assertEqual(self.platform.events,[])

    def test_unknown_click_state_without_map_vote_labels_remains_blocked(self):
        self.state='unknown';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='unknown'
        self.session.capture=lambda:frame.copy()
        with self.assertRaisesRegex(StopRun,'Click precondition changed: unknown'):
            self.session.click_gate()
        self.assertEqual(self.platform.events,[])

    def test_unknown_lobby_hover_state_remains_blocked_at_click_gate(self):
        self.state='unknown';self.session.allowed={'lobby'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='unknown'
        self.session.capture=lambda:frame.copy()
        with self.assertRaisesRegex(StopRun,'Click precondition changed: unknown'):
            self.session.click_gate()
        self.assertEqual(self.platform.events,[])

    def test_outer_golden_board_with_wide_header_centers_before_backing_off(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        # Nov 29 native approach_09: target width 430, center 319,
        # both floor supports and the extended strafe margin passed.
        far=Board(1,(104,219,534,270),'Dead Ahead')
        near=Board(1,(719,229,1018,274),'Dead Ahead')
        with (patch('tds_auto.session.visible_target',side_effect=[far,near]),
              patch('tds_auto.session.vote_prompt',side_effect=[False,True]),
              patch('tds_auto.session.voting_floor',return_value=True)):
            self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_wide_golden_board_without_strafe_margin_still_backs_off(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        far=Board(1,(104,219,534,270),'Dead Ahead')
        near=Board(1,(719,229,1018,274),'Dead Ahead')
        with (patch('tds_auto.session.visible_target',side_effect=[far,near]),
              patch('tds_auto.session.vote_prompt',side_effect=[False,True]),
              patch('tds_auto.session.voting_floor',side_effect=[True,False,True])):
            self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','S')])

    def test_losing_the_verified_floor_stops_before_more_strafing(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        target=Board(1,(450,230,790,280),'Dead Ahead')
        with patch('tds_auto.session.voting_floor',side_effect=[True,True,False,False],create=True), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch('tds_auto.session.vote_prompt',return_value=False):
            with self.assertRaisesRegex(StopRun,'voting floor'):
                self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_walkway_edge_advances_inward_before_resuming_alignment(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        far=Board(1,(450,230,790,280),'Dead Ahead')
        near=Board(1,(750,220,1100,270),'Dead Ahead')
        with patch('tds_auto.session.voting_floor',side_effect=[True,True,False,True,True]), \
             patch('tds_auto.session.visible_target',side_effect=[far,far,near]), \
             patch('tds_auto.session.vote_prompt',side_effect=[False,False,True]):
            self.session.approach_target()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A'),('key_down','W')])

    def test_board_read_walk_and_vip_return_use_the_verified_distance(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        unknown=tuple(Board(i,(0,0,200,40),'Other') for i in range(1,5))
        target=tuple(Board(i,(0,0,200,40),'Dead Ahead' if i==1 else 'Other') for i in range(1,5))
        self.session.face_boards=lambda:None
        self.session.boards=lambda:next(boards)
        boards=iter((unknown,target))
        self.session.wait_state=lambda target,*args:setattr(self,'state',target)
        self.session.approach_vip=lambda:.6
        self.session.vote_target=lambda target:None
        self.driver.before_click=None
        original_key=self.driver.key
        movements=[]
        def key(name,seconds=.1):
            movements.append((name,seconds))
            original_key(name,seconds)
        self.driver.key=key
        def card_matches(frame):
            moves=[e for e in self.platform.events if e[0]=='move']
            x,y=moves[-1][1],moves[-1][2]-self.driver.expected.y
            self.assertFalse(635<=x<752 and 350<=y<398,
                             'VIP hover must leave the complete map title clear for OCR.')
            return True
        with patch('tds_auto.session.vip_target_matches',side_effect=card_matches):
            self.session.choose_map()
        # Matching forward/back duration preserves the existing VIP spawn route.
        self.assertEqual(movements[:2],[('W',2.8),('S',2.8)])
        self.assertEqual(movements[-1],('W',.9))
        self.assertIn(('A',.6),movements)

    def test_wretched_target_is_selected_without_dead_ahead_vip_fallback(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        boards=tuple(Board(i,(700+i*100,280,780+i*100,330),
                           'Wretched Front' if i==2 else 'Other Map') for i in range(1,5))
        self.session.face_boards=lambda:None
        self.session.boards=lambda:boards
        selected=[]
        self.session.vote_target=lambda target:selected.append(target)
        self.session.choose_map('Wretched Front')
        self.assertEqual(selected,[boards[1]])
        self.assertEqual([event for event in self.platform.events if event[:2]==('key_down','W')],
                         [('key_down','W')])

    def test_unreadable_wretched_target_stops_instead_of_opening_vip_maps(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        boards=tuple(Board(i,(700+i*100,280,780+i*100,330),'Other Map') for i in range(1,5))
        self.session.face_boards=lambda:None
        self.session.boards=lambda:boards
        self.session.approach_vip=lambda:(_ for _ in ()).throw(AssertionError('VIP fallback is forbidden'))
        with self.assertRaisesRegex(StopRun,'Wretched Front target'):
            self.session.choose_map('Wretched Front')
        self.assertEqual([event for event in self.platform.events if event[0]=='key_down'],
                         [('key_down','W')])

    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)
        self.platform=FakeOS()
        self.driver=GuardedInput(self.platform.window,self.platform)
        self.state='lobby'
        def frame():
            image=Image.new('RGB',(1920,991))
            if self.state=='login_rewards':
                image.paste((100,220,120),Session.LOGIN_CAPTION_BOX)
            image.info['state']=self.state
            return image
        self.session=Session(self.driver,self.path,read_frame=frame,now=self.platform.now)
        self.session.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state=frame.info['state']))
        self.session.navigator.observer=self.session.observer

    def test_preflight_window_anchor_requires_supported_client_and_complete_fields(self):
        from tds_auto.phase1 import Window
        anchor={'hwnd':10,'pid':20,'x':0,'y':29,'width':1920,'height':991,
                'dpi':120,'foreground':True}
        self.assertEqual(_parse_expected_window(json.dumps(anchor)),Window(**anchor))
        for invalid in (
            {**anchor,'dpi':96},
            {**anchor,'foreground':False},
            {**anchor,'unknown':1},
            {**anchor,'hwnd':True},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError,'preflight anchor'):
                    _parse_expected_window(json.dumps(invalid))

    def test_gui_start_hands_the_preflight_anchor_to_recovery_supervisor(self):
        from tds_auto.phase1 import Window
        from tds_auto.session import main
        expected=Window(10,20,0,29,1920,991,120,True)
        platform=SimpleNamespace(close=lambda:None)
        output=self.path/'expected_window_run'
        with patch('tds_auto.session.ROOT',self.path), \
             patch('tds_auto.session.WindowsOS',return_value=platform), \
             patch('tds_auto.recovery.supervise',return_value={'status':'prepared'}) as supervise:
            result=main(['start','--confirm-start','--continuous','--auto-recover',
                         '--output',str(output),'--expected-window',json.dumps(expected.__dict__)])
        self.assertEqual(result,0)
        self.assertEqual(supervise.call_args.kwargs['initial_expected'],expected)

    def test_idle_lobby_monitor_confirms_exact_disconnect_without_sending_input(self):
        self.platform.on_sleep=lambda os:setattr(self,'state','disconnect') if os.now()>=.6 else None
        original_wait=self.driver.wait
        wait_count=[0]
        def advance(seconds):
            wait_count[0]+=1
            if wait_count[0]==1:
                return original_wait(seconds)
            self.driver.check()
            self.platform.clock+=seconds*400
            if self.platform.on_sleep:self.platform.on_sleep(self.platform)
            self.driver.check()
        self.driver.wait=advance
        with patch('tds_auto.recovery.disconnect_prompt',side_effect=[False,True,True]) as exact_prompt:
            with self.assertRaisesRegex(StopRun,'natural Roblox disconnect') as caught:
                self.session.wait_for_afk_disconnect(1200)
        self.assertEqual(caught.exception.kind,'failure')
        self.assertEqual(exact_prompt.call_count,3)
        self.assertEqual(self.platform.events,[])
        self.assertEqual(json.loads((self.path/'status.json').read_text())['phase'],'idle_disconnect_confirmed')
        self.assertTrue(self.session.control.context['idle_lobby_disconnect_confirmed'])

    def test_idle_lobby_monitor_resolves_pending_disconnect_after_its_deadline(self):
        self.platform.on_sleep=lambda os:setattr(self,'state','disconnect') if os.now()>=.6 else None
        original_wait=self.driver.wait
        wait_count=[0]
        def advance(seconds):
            wait_count[0]+=1
            if wait_count[0]==1:
                return original_wait(seconds)
            self.driver.check()
            self.platform.clock+=seconds*1200
            if self.platform.on_sleep:self.platform.on_sleep(self.platform)
            self.driver.check()
        self.driver.wait=advance
        with patch('tds_auto.recovery.disconnect_prompt',return_value=True) as exact_prompt:
            with self.assertRaisesRegex(StopRun,'natural Roblox disconnect'):
                self.session.wait_for_afk_disconnect(1200)
        self.assertEqual(exact_prompt.call_count,2)
        self.assertEqual(self.platform.events,[])
        self.assertTrue(self.session.control.context['idle_lobby_disconnect_confirmed'])

    def test_idle_lobby_monitor_marks_completed_interval_without_input(self):
        original_wait=self.driver.wait
        wait_count=[0]
        def advance(seconds):
            wait_count[0]+=1
            if wait_count[0]==1:
                return original_wait(seconds)
            self.driver.check()
            self.platform.clock+=seconds*1200
            self.driver.check()
        self.driver.wait=advance
        self.session.wait_for_afk_disconnect(1200)
        self.assertTrue(self.session.control.context['idle_lobby_monitor_completed'])
        self.assertFalse(self.session.control.context.get('idle_lobby_disconnect_confirmed',False))
        self.assertEqual(self.platform.events,[])
        self.assertEqual(json.loads((self.path/'status.json').read_text())['phase'],'idle_lobby_monitor_complete')

    def test_pause_on_final_idle_lobby_read_stops_before_monitor_start(self):
        original=self.session.observer.observe
        lobby_reads=[0]
        def observe(frame):
            result=original(frame)
            if result.state=='lobby':
                lobby_reads[0]+=1
                if lobby_reads[0]==2:(self.path/'pause').touch()
            return result
        self.session.observer=SimpleNamespace(observe=observe)
        with self.assertRaises(StopRun) as caught:self.session.wait_for_afk_disconnect(1200)
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertFalse((self.path/'status.json').exists())
        self.assertEqual(self.platform.events,[])

    def test_idle_request_settles_login_rewards_before_no_input_monitor(self):
        calls=[]
        self.session.lobby=lambda:calls.append('settle_lobby')
        self.session.wait_for_afk_disconnect=lambda seconds:calls.append(('idle',seconds))
        self.session.preflight=lambda:calls.append('preflight')
        self.session.choose_map=lambda:calls.append('choose_map')
        self.session.prepare_camera=lambda retained=False:calls.append(('camera',retained))
        self.session.play_matches=lambda *args:{'status':'victory'}
        result=self.session.run(continuous=True,idle_lobby_seconds=1200)
        self.assertEqual(calls[:3],['settle_lobby',('idle',1200),'preflight'])
        self.assertEqual(result['status'],'victory')

    def test_login_overlay_is_dismissed_once_then_lobby_is_confirmed(self):
        self.state='login_rewards'
        self.session.ocr=SimpleNamespace(read=lambda frame:'Close')
        original=self.platform.emit
        def emit(kind,*args):
            original(kind,*args)
            if kind=='left_up': self.state='lobby'
        self.platform.emit=emit
        self.session.lobby()
        self.assertEqual(self.platform.events.count(('left_down',)),1)
        self.assertIn(('move',1718,71),self.platform.events)
        self.assertEqual(self.state,'lobby')

    def test_delayed_login_overlay_blocks_the_play_click(self):
        self.session.allowed={'lobby'}
        self.state='login_rewards'
        with self.assertRaises(StopRun):self.driver.click(960,785)
        self.assertNotIn(('left_down',),self.platform.events)

    def test_stop_file_interrupts_a_hold_and_releases_the_key(self):
        self.platform.on_sleep=lambda os:(self.path/'stop').touch()
        with self.assertRaises(StopRun):self.driver.key('W',.95)
        self.assertEqual(self.platform.events,[('key_down','W'),('key_up','W')])

    def test_navigation_diagnostic_write_failure_is_a_storage_stop(self):
        with patch.object(Image.Image,'save',side_effect=PermissionError('Evidence is not writable')):
            with self.assertRaises(StopRun) as caught:self.session.frame()
        self.assertEqual(caught.exception.kind,'storage')
        self.assertEqual(self.platform.events,[])

    def test_unverified_loadout_is_a_setup_stop_after_bounded_observation(self):
        self.session.lobby=lambda:None
        self.session.transition=lambda name:'inventory_scout'
        with patch('tds_auto.session.verify_inventory',return_value='Golden Scout is not equipped'):
            with self.assertRaises(StopRun) as caught:self.session.preflight()
        self.assertEqual(caught.exception.kind,'setup')
        self.assertGreaterEqual(self.platform.now(),5)
        self.assertEqual(self.platform.events,[])

    def test_golden_ten_verifies_inventory_text_and_live_hotbar(self):
        from PIL import ImageDraw
        from tds_auto.hotbar import Hotbar, read_hotbar
        from tds_auto.registry import resolve_strategy

        profile = resolve_strategy('golden_scout_ten', 1)
        self.assertEqual(self.session.profile_path, ROOT / profile.profile_path)
        self.session.strategy_profile = profile
        self.session.lobby = lambda: None
        transitions = []
        def transition(name):
            transitions.append(name)
            if name == 'solo':
                self.state = 'map_vote'
            return 'inventory_scout' if name == 'open_inventory' else 'lobby'
        self.session.transition = transition
        self.session.enter_survival_menu = lambda: None
        with Image.open(ROOT / 'tests/fixtures/inventory_scout_slot1.png') as source:
            frame = source.copy()
        ImageDraw.Draw(frame).rectangle((1180, 720, 1208, 754), fill='black')
        self.session.frame = lambda: frame

        # The live hotbar guard is still required after the exact Scout and
        # Golden text and the equipped control have all been confirmed.
        def vote_frame(name):
            image = Image.new('RGB', (1920, 991))
            with Image.open(ROOT / 'tests/fixtures' / name) as crop:
                image.paste(crop, (550, 940))
            image.info['state'] = 'map_vote'
            return image
        early = vote_frame('golden_vote_hotbar_settled_roi.png')
        # The native glow frame is now readable when three quotes agree and
        # the glow covers no green digits. Model an actual unreadable seed.
        ImageDraw.Draw(early).rectangle((730, 944, 799, 974), fill='black')
        settled = vote_frame('golden_vote_hotbar_settled_roi.png')
        glow = vote_frame('golden_vote_hotbar_glow_roi.png')
        snapshots = iter([early, settled, early, settled, settled])
        self.session.frame = lambda: next(snapshots) if self.state == 'map_vote' else frame
        self.assertEqual(read_hotbar(early), Hotbar(False))
        self.assertEqual(read_hotbar(glow), Hotbar(True, 250))
        self.assertEqual(read_hotbar(settled), Hotbar(True, 250))
        self.session.preflight()
        self.assertEqual(transitions, ['open_inventory', 'scout_details', 'close_inventory', 'easy', 'solo'])
        self.assertIsNone(next(snapshots, None))
        self.assertEqual(json.loads((self.path/'status.json').read_text())['placement_price'], 250)
        self.assertEqual(self.platform.events, [])

    def test_scout_details_transition_delegates_to_search_first_selection(self):
        self.state='inventory_list_2192'
        with patch.object(self.session.navigator,'search_tower',return_value=('scout','unequip')) as search:
            self.assertEqual(self.session.transition('scout_details'),('scout','unequip'))
        search.assert_called_once_with('scout')
        self.assertEqual(self.platform.events,[])

    def test_pause_sends_no_input_and_focus_loss_stops_it(self):
        from dataclasses import replace
        (self.path/'pause').touch()
        self.platform.on_sleep=lambda os:setattr(os,'window',replace(os.window,foreground=False))
        with self.assertRaises(StopRun):self.session.pause()
        self.assertEqual(self.platform.events,[])

    def test_clean_restart_accepts_different_cash_and_never_repeats_movement(self):
        self.state='match_ready'
        with patch('tds_auto.session.HudReader') as hud,patch('tds_auto.session.CameraGate') as gate,patch('tds_auto.session.read_hotbar',return_value=SimpleNamespace(valid=True,price=175)):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0,cash=250)
            gate.return_value.bind.return_value=True
            self.session.prepare_camera(retained=True)
        self.assertEqual(self.platform.events,[])

    def test_v2202_candidate_fresh_camera_uses_only_two_preapproved_moves(self):
        self.state='match_ready'
        self.session.profile['calibration_method']={'version_observed':'TDS v2.20.2'}
        self.session.profile['setup']['post_alignment_moves']=[['S',750],['D',100]]
        with patch('tds_auto.session.HudReader') as hud, patch('tds_auto.session.CameraGate') as gate, \
             patch('tds_auto.session.read_hotbar',return_value=SimpleNamespace(valid=True,price=250)):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            gate.return_value.bind.side_effect=[False,False,True,True]
            self.session.prepare_camera()
        keys=[event for event in self.platform.events if event[0]=='key_down']
        self.assertEqual([event[1] for event in keys],['W','S','D'])
        self.assertFalse(any(event[0]=='left_down' for event in self.platform.events))

    def test_golden_candidate_disallows_unapproved_camera_actions(self):
        self.state='match_ready'
        self.session.profile['calibration_method']={'version_observed':'TDS v2.20.2'}
        self.session.profile['setup']['post_alignment_moves']=[['W',2500]]
        with patch('tds_auto.session.HudReader') as hud, patch('tds_auto.session.CameraGate'):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            with self.assertRaises(StopRun):
                self.session.prepare_camera()
        self.assertNotIn(('key_down','S'),self.platform.events)
        self.assertNotIn(('key_down','D'),self.platform.events)
        self.assertFalse(any(e[0]=='left_down' for e in self.platform.events))

    def test_fresh_camera_can_correct_zoom_only_before_any_tower_exists(self):
        self.state='match_ready'
        from unittest.mock import Mock
        gate=Mock();gate.bind.side_effect=[False,True];gate.zoom_step.return_value=-10
        gate.fresh_south_nudge.return_value=False
        with patch('tds_auto.session.HudReader') as hud:
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            self.session.align_fresh_camera(gate)
        self.assertEqual([e for e in self.platform.events if e[0]=='wheel'],[('wheel',-10)])
        self.assertFalse(any(e[0] in {'key_down','left_down','right_down'} for e in self.platform.events))
        self.platform.events.clear();gate.reset_mock();gate.bind.side_effect=None;gate.bind.return_value=False
        with patch('tds_auto.session.HudReader') as hud:
            hud.return_value.read.return_value=SimpleNamespace(tower_count=1)
            with self.assertRaises(StopRun):self.session.align_fresh_camera(gate)
        self.assertEqual(self.platform.events,[])
        gate.zoom_step.assert_not_called()

    def test_fresh_camera_adjustments_are_bounded_and_retained_restarts_never_adjust(self):
        self.state='match_ready'
        from unittest.mock import Mock
        gate=Mock();gate.bind.return_value=False;gate.zoom_step.return_value=-10
        gate.fresh_south_nudge.return_value=False
        with patch('tds_auto.session.HudReader') as hud:
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            with self.assertRaises(StopRun):self.session.align_fresh_camera(gate)
        self.assertEqual([e for e in self.platform.events if e[0]=='wheel'],[('wheel',-10)]*6)
        self.platform.events.clear()
        with patch('tds_auto.session.HudReader') as hud,patch('tds_auto.session.CameraGate',return_value=gate):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            with self.assertRaises(StopRun):self.session.prepare_camera(retained=True)
        self.assertEqual(self.platform.events,[])

    def test_fresh_golden_south_correction_requires_two_samples_and_a_strict_bind(self):
        from unittest.mock import Mock

        self.state='match_ready'
        gate=Mock()
        gate.bind.return_value=False
        gate.fresh_south_nudge.return_value=True
        with (patch('tds_auto.session.HudReader') as hud,
              patch('tds_auto.session.golden_ten_enabled',return_value=True)):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            with self.assertRaisesRegex(StopRun,'did not match'):
                self.session.align_fresh_camera(gate)
        self.assertEqual(gate.fresh_south_nudge.call_count,2)
        self.assertEqual(gate.bind.call_count,7)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','S')])
        gate.zoom_step.assert_not_called()

        self.platform.events.clear()
        gate.reset_mock()
        gate.fresh_south_nudge.side_effect=[True,False]
        gate.bind.side_effect=[False,False,True]
        gate.zoom_step.return_value=None
        with (patch('tds_auto.session.HudReader') as hud,
              patch('tds_auto.session.golden_ten_enabled',return_value=True)):
            hud.return_value.read.return_value=SimpleNamespace(tower_count=0)
            self.session.align_fresh_camera(gate)
        self.assertEqual(self.platform.events,[])

    def test_result_banner_interrupts_playback_before_any_click(self):
        playback=object.__new__(Playback)
        playback.full_evidence=True
        playback.driver=self.driver
        playback.output=self.path
        playback.frame=self.session.frame
        playback.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state='victory'))
        expected=GameResult('victory','Dead Ahead','Easy',20,484,450)
        playback.results=SimpleNamespace(read=lambda frame:expected)
        self.driver.before_click=playback.click_gate
        with self.assertRaises(MatchFinished) as caught:self.driver.click(220,578)
        self.assertEqual(caught.exception.result,expected)
        self.assertNotIn(('left_down',),self.platform.events)

    def test_vote_badge_belongs_to_the_verified_target(self):
        from tds_auto.maps import Board
        with Image.open(ROOT/'tests/fixtures/vote_badges.png') as frame:
            self.assertEqual(self.session.vote_count(frame,Board(1,(787,245,1029,282),'Dead Ahead')),1)
            self.assertIsNone(self.session.vote_count(frame,Board(2,(1110,245,1350,282),'Other')))
        with Image.open(ROOT/'tests/fixtures/vote_board4_badges.png') as frame:
            self.assertEqual(self.session.vote_count(frame,Board(4,(901,253,1126,286),'Dead Ahead')),1)

    def test_native_oblique_badges_require_one_unobscured_target_digit(self):
        from tds_auto.maps import Board
        for suffix,title,header,position in (
                ('dead_ahead','Dead Ahead',(900,233,1192,276),(1107,414)),
                ('wretched','Wretched Front',(919,251,1166,302),(1097,402))):
            with self.subTest(title=title):
                frame=Image.new('RGB',(1920,991))
                with Image.open(ROOT/'tests/fixtures'/f'v052_badge_{suffix}.png') as crop:
                    frame.paste(crop,position)
                    target=Board(3,header,title)
                    self.assertEqual(self.session.vote_count(frame,target),1)
                    self.assertIsNone(self.session.vote_count(frame,Board(4,(1400,230,1692,276),'Other')))
                    obscured=frame.copy()
                    x,y=position
                    obscured.paste('black',(x+24,y+12,x+52,y+50))
                    self.assertIsNone(self.session.vote_count(obscured,target))

    def test_view_clear_badge_one_survives_bounded_registration_without_accepting_neighbor_zeros(self):
        from tds_auto.maps import visible_target,badge_is_one
        with Image.open(ROOT/'tests/fixtures/post_vote_badge_view_clear_d.png') as frame:
            target=visible_target(frame,after_vote=True)
            self.assertIsNotNone(target,'The sanitized view-clear frame has one complete Dead Ahead header.')
            self.assertEqual(self.session.vote_count(frame,target),1)
            self.assertTrue(badge_is_one(frame,(809,408,860,457)))
            self.assertFalse(badge_is_one(frame,(1115,404,1167,452)))
            self.assertFalse(badge_is_one(frame,(1422,408,1487,459)))

    def test_post_vote_decoration_does_not_hide_the_aligned_four_board_row(self):
        from tds_auto.maps import visible_target

        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v052_vote_wide_scan_decoration.png') as panels:
            frame.paste(panels,(0,180))
        target=visible_target(frame,after_vote=True)
        self.assertIsNotNone(target)
        self.assertEqual(target.index,1)
        self.assertEqual(self.session.vote_count(frame,target),1)
        header=frame.crop((1710,230,1920,300))
        frame.paste('black',(1710,200,1920,300))
        frame.paste(header,(1710,205))
        self.assertIsNone(visible_target(frame,after_vote=True))

    def test_replay_vote_one_is_read_at_the_cleared_camera_angle(self):
        from tds_auto.maps import visible_target,badge_is_one
        with Image.open(ROOT/'tests/fixtures/vote_badge_clear_replay.png') as frame:
            target=visible_target(frame)
            self.assertEqual(self.session.vote_count(frame,target),1)
            for box in ((1110,387,1157,432),(1387,390,1444,437),(1760,403,1850,462)):
                self.assertFalse(badge_is_one(frame,box))
            frame.paste('black',(834,391,880,435))
            self.assertIsNone(self.session.vote_count(frame,target))

    def test_already_selected_solo_does_not_require_player_list_overlay(self):
        self.state='map_vote'
        with Image.open(ROOT/'tests/fixtures/vote_spawn_row.png') as image:frame=image.copy()
        frame.info['state']='map_vote'
        self.session.capture=lambda:frame
        with patch.object(self.session,'boards',side_effect=StopRun('reached board reader')):
            with self.assertRaisesRegex(StopRun,'reached board reader'):
                self.session.choose_map()
        self.assertNotIn(('key_down','TAB'),self.platform.events)
        self.assertIn(('key_down','W'),self.platform.events)

    def test_continuous_grind_records_wins_and_stops_on_the_first_non_victory(self):
        outcomes=iter([
            {'status':'victory','coins':450,'full_strategy_verified':True},
            {'status':'victory','coins':450,'full_strategy_verified':True},
            {'status':'defeat','coins':250,'full_strategy_verified':False}])
        class Engine:
            def __init__(engine,*args,**kwargs):engine.profile=self.session.profile
            def play(self,**kwargs):return next(outcomes)
        # The live GUI is external to this loop test; its independent navigation
        # and match tests cover the adapters. Exercise the real session policy.
        self.session.preflight=lambda:None
        self.session.choose_map=lambda:None
        self.session.prepare_camera=lambda retained=False:None
        self.session.transition=lambda name:None
        with patch('tds_auto.session.Playback',Engine):
            try:result=self.session.run(continuous=True)
            except TypeError as exc:self.fail(f'Continuous session is unavailable: {exc}')
        self.assertEqual(result['status'],'defeat')
        self.assertEqual(result['wins'],2)
        self.assertEqual(result['matches_completed'],3)
        import json
        ledger=[json.loads(line) for line in (self.path/'matches.jsonl').read_text().splitlines()]
        self.assertEqual([row['result']['status'] for row in ledger],['victory','victory','defeat'])

    def test_compact_grind_evidence_keeps_latest_and_result_without_step_images(self):
        frame=Image.new('RGB',(1920,991),'navy')
        try:
            playback=Playback(self.session.profile_path,self.driver,self.path/'compact',full_evidence=False,latest_path=self.path/'latest.png')
        except TypeError as exc:self.fail(f'Compact evidence is unavailable: {exc}')
        with patch('tds_auto.run.capture',return_value=frame):
            playback.frame()
        playback.save_evidence(frame,'initial.png')
        playback.save_evidence(frame,'step_001.png')
        playback.save_evidence(frame,'final.png')
        self.assertTrue((self.path/'latest.png').is_file())
        self.assertFalse((self.path/'compact/initial.png').exists())
        self.assertFalse((self.path/'compact/step_001.png').exists())
        with Image.open(self.path/'compact/final.png') as result:
            self.assertLess(result.width*result.height,frame.width*frame.height//2)

    def test_approach_backs_off_a_close_occluded_header_then_uses_visible_vote(self):
        images=[]
        for path in ['vote_approach_close.png','vote_approach_ready.png']:
            with Image.open(ROOT/'tests/fixtures'/path) as frame:images.append(frame.copy())
        for frame in images:frame.info['state']='map_vote'
        frames=iter(images)
        self.session.capture=lambda:next(frames,images[-1])
        with patch('tds_auto.session.voting_floor',return_value=True,create=True):
            try:frame,target=self.session.approach_target()
            except AttributeError as exc:self.fail(f'Feedback approach is unavailable: {exc}')
        self.assertEqual(target.title,'Dead Ahead')
        self.assertIn(('key_down','S'),self.platform.events)
        self.assertNotIn(('key_down','W'),self.platform.events)
        self.assertNotIn(('key_down','E'),self.platform.events)

    def test_camera_change_during_pointer_motion_prevents_the_click(self):
        playback=object.__new__(Playback)
        playback.expected_speed=None
        playback.driver=self.driver
        playback.frame=self.session.frame
        playback.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state='in_match'))
        playback.camera=SimpleNamespace(check=lambda frame:False)
        self.driver.before_click=playback.click_gate
        with self.assertRaises(StopRun):self.driver.click(220,578)
        self.assertNotIn(('left_down',),self.platform.events)

    def test_transient_unknown_before_a_click_is_reobserved_without_a_retry(self):
        playback=object.__new__(Playback)
        playback.expected_speed=None
        playback.driver=self.driver
        playback.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state=frame.info['state']))
        playback.camera=SimpleNamespace(check=lambda frame:True)
        images=[]
        for state in ['unknown','in_match']:
            frame=Image.new('RGB',(1920,991));frame.info['state']=state;images.append(frame)
        sequence=iter(images)
        playback.frame=lambda:next(sequence,images[-1])
        self.driver.before_click=playback.click_gate
        with patch('tds_auto.run.time.monotonic',side_effect=self.platform.now):
            self.driver.click(220,578)
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_stopped_playback_is_an_attempt_and_not_a_completed_match(self):
        outcome={'status':'stopped','reason':'Unconfirmed action','full_strategy_verified':False}
        class Engine:
            def __init__(engine,*args,**kwargs):engine.profile=self.session.profile
            def play(engine,**kwargs):return outcome
        self.session.preflight=lambda:None
        self.session.choose_map=lambda:None
        self.session.prepare_camera=lambda retained=False:None
        with patch('tds_auto.session.Playback',Engine):result=self.session.run()
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(result['matches_completed'],0)
        self.assertEqual(result['attempts'],1)

    def test_a_win_with_unreadable_reward_is_recorded_without_starting_another_match(self):
        outcome={'status':'victory','coins':None,'full_strategy_verified':True}
        class Engine:
            def __init__(engine,*args,**kwargs):engine.profile=self.session.profile
            def play(engine,**kwargs):return outcome
        self.session.preflight=lambda:None
        self.session.choose_map=lambda:None
        self.session.prepare_camera=lambda retained=False:None
        self.session.transition=lambda name:self.fail('Another match was started without a verified reward')
        with patch('tds_auto.session.Playback',Engine):result=self.session.run(continuous=True)
        self.assertEqual(result['status'],'stopped')
        self.assertIn('coin reward',result['reason'])
        self.assertEqual((result['wins'],result['coins_total'],result['matches_completed']),(0,0,1))
        self.assertEqual(result['matches'][0]['status'],'victory')

    def test_low_disk_space_stops_before_lobby_input(self):
        self.session.preflight=lambda:self.fail('Input flow began on a full evidence disk')
        with patch('shutil.disk_usage',return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(StopRun,'GiB'):self.session.run(continuous=True)
        self.assertEqual(self.platform.events,[])

    def test_hardcore_prepare_only_routes_to_map_without_wave_execution(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        output=self.path/'hardcore_prepare'
        output.mkdir()
        session=Session(self.driver,output,read_frame=self.session.capture,now=self.platform.now,
                        strategy_id=PLAN_ID)
        session.preflight_hardcore=Mock()
        session.choose_map=Mock()
        session.prepare_hardcore_match=Mock(return_value={'status':'hardcore_map_loaded'})
        session.verify_hardcore_hotbar=Mock()
        with patch('tds_auto.session.shutil.disk_usage',return_value=SimpleNamespace(free=3*1024**3)), \
                patch('tds_auto.hardcore_match.HardcoreMatchV2') as engine:
            result=session.run(prepare_only=True)
        self.assertEqual(result,{'status':'hardcore_map_loaded','camera_calibrated':True,
                                 'terrain_plan_validated':True})
        engine.return_value.align_camera.assert_called_once_with()
        engine.return_value.run.assert_not_called()
        session.preflight_hardcore.assert_called_once_with()
        session.choose_map.assert_called_once_with('Wretched Front')
        session.prepare_hardcore_match.assert_called_once_with()
        session.verify_hardcore_hotbar.assert_called_once_with()
        self.assertEqual(self.platform.events,[])

    def test_retired_hardcore_prepare_only_strategy_cannot_construct_a_session(self):
        from tds_auto.hardcore_plan import PLAN_ID
        with self.assertRaisesRegex(ValueError, 'Unsupported built-in strategy'):
            Session(self.driver,self.path/'hardcore_locked',read_frame=self.session.capture,
                    now=self.platform.now,strategy_id=PLAN_ID)
        self.assertEqual(self.platform.events,[])

    def test_hardcore_restarts_same_match_without_lobby_or_wallet_checks(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        output=self.path/'hardcore_v2_restart'
        output.mkdir()
        session=Session(self.driver,output,read_frame=self.session.capture,now=self.platform.now,
                        strategy_id=PLAN_ID)
        session.preflight_hardcore=Mock()
        session.choose_map=Mock()
        session.prepare_hardcore_match=Mock()
        session.verify_hardcore_hotbar=Mock()
        session.transition=Mock(return_value='match_ready')
        session.status=Mock()
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as candidate:
            candidate.return_value.run.side_effect=[
                {'status':'result_verified','displayed_gems':137},
                {'status':'result_verified','displayed_gems':137},
            ]
            result=session.play_hardcore_v2(2)
        session.preflight_hardcore.assert_called_once_with()
        session.choose_map.assert_called_once_with('Wretched Front')
        session.verify_hardcore_hotbar.assert_called_once_with()
        self.assertEqual(session.prepare_hardcore_match.call_count,2)
        session.transition.assert_called_once_with('restart_match',uncredited_result=result['matches'][0])
        self.assertFalse(hasattr(session,'hardcore_wallet'))
        self.assertEqual([match['status'] for match in result['matches']],
                         ['result_verified','result_verified'])
        self.assertEqual((result['gem_cycles'],result['gems_total']),(2,274))
        self.assertEqual(result['matches_completed'],2)
        self.assertEqual(self.platform.events,[])

    def test_hardcore_rejects_mismatched_or_early_reward_without_restart(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        for index,outcome in enumerate((
                {'status':'early_result','displayed_gems':6},
                {'status':'result_verified','displayed_gems':6},
                {'status':'result_verified','displayed_gems':None})):
            with self.subTest(outcome=outcome):
                output=self.path/f'hardcore_bad_reward_{index}'
                output.mkdir()
                session=Session(self.driver,output,read_frame=self.session.capture,
                                now=self.platform.now,strategy_id=PLAN_ID)
                session.preflight_hardcore=Mock()
                session.choose_map=Mock()
                session.prepare_hardcore_match=Mock()
                session.verify_hardcore_hotbar=Mock()
                session.transition=Mock()
                session.status=Mock()
                with patch('tds_auto.hardcore_match.HardcoreMatchV2') as candidate:
                    candidate.return_value.run.return_value=dict(outcome)
                    result=session.play_hardcore_v2(3)
                self.assertEqual(result['gem_cycles'],0)
                session.transition.assert_not_called()

    def test_continuous_hardcore_restarts_verified_early_defeat_without_gem_credit(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        output=self.path/'hardcore_verified_early'
        output.mkdir()
        session=Session(self.driver,output,read_frame=self.session.capture,
                        now=self.platform.now,strategy_id=PLAN_ID)
        session.preflight_hardcore=Mock()
        session.choose_map=Mock()
        session.prepare_hardcore_match=Mock()
        session.verify_hardcore_hotbar=Mock()
        session.transition=Mock(return_value='match_ready')
        session.status=Mock()
        early={'status':'early_result','outcome':'defeat','result_wave':28,
               'target_wave_verified':False,'confirmed_actions':74,'displayed_gems':127}
        success={'status':'result_verified','outcome':'defeat','result_wave':30,
                 'confirmed_actions':75,'displayed_gems':137}
        early_after_all={**early,'result_wave':29,'confirmed_actions':75,
                         'displayed_gems':132}
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as candidate:
            candidate.return_value.run.side_effect=[early,success,early_after_all,success,
                                                    {'status':'stopped','reason':'test stop'}]
            result=session.play_hardcore_v2(1,continuous=True)
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(result['early_results'],2)
        self.assertEqual((result['gem_cycles'],result['gems_total'],result['matches_completed']),
                         (2,274,2))
        self.assertEqual(session.transition.call_count,4)
        self.assertEqual(session.prepare_hardcore_match.call_count,5)
        self.assertEqual([match['status'] for match in result['matches']],
                         ['early_result','result_verified','early_result','result_verified','stopped'])

    def test_continuous_hardcore_caps_consecutive_early_defeats(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        output=self.path/'hardcore_verified_early_limit'
        output.mkdir()
        session=Session(self.driver,output,read_frame=self.session.capture,
                        now=self.platform.now,strategy_id=PLAN_ID)
        session.preflight_hardcore=Mock()
        session.choose_map=Mock()
        session.prepare_hardcore_match=Mock()
        session.verify_hardcore_hotbar=Mock()
        session.transition=Mock(return_value='match_ready')
        session.status=Mock()
        early={'status':'early_result','outcome':'defeat','result_wave':28,
               'target_wave_verified':False,'confirmed_actions':74,'displayed_gems':127}
        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as candidate:
            candidate.return_value.run.side_effect=[dict(early) for _ in range(3)]
            result=session.play_hardcore_v2(1,continuous=True)
        self.assertEqual(result['status'],'early_result')
        self.assertEqual(result['stop_kind'],'uncredited_cycle')
        self.assertIn('wave 28',result['reason'])
        self.assertEqual(result['early_results'],3)
        self.assertEqual(result['gem_cycles'],0)
        self.assertEqual(session.transition.call_count,2)
        self.assertEqual(session.prepare_hardcore_match.call_count,3)

    def test_continuous_hardcore_never_restarts_an_unverified_early_result(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        for index, outcome in enumerate((
                {'status':'early_result','outcome':'defeat','result_wave':28,
                 'target_wave_verified':False,'confirmed_actions':74,'displayed_gems':None},
                {'status':'early_result','outcome':'unknown','result_wave':28,
                 'target_wave_verified':False,'confirmed_actions':74,'displayed_gems':127},
                {'status':'unverified_reward','outcome':'defeat','result_wave':30,
                 'target_wave_verified':True,'confirmed_actions':75,'displayed_gems':None})):
            with self.subTest(outcome=outcome):
                output=self.path/f'hardcore_early_unverified_{index}'
                output.mkdir()
                session=Session(self.driver,output,read_frame=self.session.capture,
                                now=self.platform.now,strategy_id=PLAN_ID)
                session.preflight_hardcore=Mock()
                session.choose_map=Mock()
                session.prepare_hardcore_match=Mock()
                session.verify_hardcore_hotbar=Mock()
                session.transition=Mock()
                session.status=Mock()
                with patch('tds_auto.hardcore_match.HardcoreMatchV2') as candidate:
                    candidate.return_value.run.return_value=outcome
                    result=session.play_hardcore_v2(1,continuous=True)
                self.assertEqual(result['status'],outcome['status'])
                self.assertEqual(result['stop_kind'],'uncredited_cycle')
                session.transition.assert_not_called()
                self.assertEqual(result['gem_cycles'],0)

    def test_hardcore_replay_budget_spans_relaunches_and_resets_only_on_credit(self):
        from unittest.mock import Mock
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        from tds_auto.recovery import supervise

        early={'status':'early_result','outcome':'defeat','result_wave':29,'match_seconds':417,
               'target_wave_verified':False,'confirmed_actions':74,'displayed_gems':133}
        credited={'status':'result_verified','outcome':'defeat','result_wave':30,
                  'target_wave_verified':True,'confirmed_actions':75,'displayed_gems':137}
        stopped={'status':'stopped','stop_kind':'user_stop','reason':'F2'}
        replays=[]
        attempts=[]
        restarts=[]

        def attempt(path,control,totals):
            attempts.append(path.name)
            session=Session(self.driver,path,read_frame=self.session.capture,
                            now=self.platform.now,strategy_id=PLAN_ID,control=control,totals=totals)
            session.preflight_hardcore=Mock()
            session.choose_map=Mock()
            session.prepare_hardcore_match=Mock()
            session.verify_hardcore_hotbar=Mock()
            session.transition=lambda name,**kwargs:replays.append((path.name,name,bool(kwargs)))
            session.status=Mock()
            return session.play_hardcore_v2(1,continuous=True)

        with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
            runner.return_value.run.side_effect=[dict(early) for _ in range(4)]+[
                dict(credited),dict(early),dict(stopped)]
            result=supervise(self.path,self.platform,None,strategy_id=PLAN_ID,attempt=attempt,
                             restart=lambda *args:restarts.append(1),
                             locate=lambda:self.platform.window)
        self.assertEqual(attempts,['attempt_001','attempt_002','attempt_003'])
        self.assertEqual(restarts,[1,1])
        self.assertEqual(replays,[('attempt_001','restart_match',True)]*2+
                         [('attempt_003','restart_match',True),('attempt_003','restart_match',True)])
        self.assertEqual((result['stop_kind'],result['gem_cycles'],result['gems_total']),
                         ('user_stop',1,137))
        self.assertEqual((result['early_results'],result['uncredited_cycles']),(5,5))

    def test_uncredited_hardcore_replay_requires_unchanged_receipt_and_restart_caption(self):
        from tds_auto.observer import Observer

        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v052_hardcore_hover_defeat.png') as panel:
            frame.paste(panel,(625,330))
        self.session.observer=Observer()
        self.session.frame=lambda:frame
        receipt={'outcome':'defeat','result_wave':10,'match_seconds':107,'displayed_gems':1}
        self.session.verify_result_replay('restart_match',receipt)
        with Image.open(ROOT/'tests/fixtures/v052_hardcore_restart_hover.png') as panel:
            frame.paste(panel,(625,330))
        self.session.verify_result_replay('restart_match',receipt)
        with self.assertRaisesRegex(StopRun,'receipt changed'):
            self.session.verify_result_replay('restart_match',{**receipt,'result_wave':11})
        frame.paste('black',(969,735,1240,802))
        with self.assertRaisesRegex(StopRun,'Replay control is unreadable'):
            self.session.verify_result_replay('restart_match',receipt)
        self.assertEqual(self.platform.events,[])

    def test_hardcore_return_lobby_checks_current_receipt_and_return_caption(self):
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        from tds_auto.observer import Observer

        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT / 'tests/fixtures/hardcore_result_wave15_roi.png') as panel:
            frame.paste(panel, (625, 330))
        self.session.strategy_id = PLAN_ID
        self.session.observer = Observer()
        self.session.frame = lambda: frame
        receipt = {'outcome': 'defeat', 'result_wave': 15, 'match_seconds': 160, 'displayed_gems': 12}
        self.session.verify_result_replay('return_lobby', receipt)
        with self.assertRaisesRegex(StopRun, 'receipt changed'):
            self.session.verify_result_replay('return_lobby', {**receipt, 'displayed_gems': 137})
        frame.paste('black', (701, 735, 968, 802))
        with self.assertRaises(StopRun):
            self.session.verify_result_replay('return_lobby', receipt)
        self.assertEqual(self.platform.events, [])

    def test_hardcore_prepare_reuses_one_hud_reader_for_all_polls(self):
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        self.state='match_ready'
        self.session.strategy_id=PLAN_ID
        self.session.hardcore_plan=SimpleNamespace(map_name='Wretched Front',mode='Hardcore',squad_size=1)
        with patch('tds_auto.session.HudReader') as hud_reader, \
                patch('tds_auto.session.wretched_match_ready', return_value=True):
            hud_reader.return_value.read.return_value=SimpleNamespace(tower_count=0)
            result=self.session.prepare_hardcore_match()
        self.assertEqual(result['tower_count'],0)
        self.assertEqual(hud_reader.return_value.read.call_count,2)
        self.assertEqual(hud_reader.call_count,1)

    def test_hardcore_solo_reads_player_count_only_in_the_voting_room(self):
        self.state='squad_hardcore'
        self.session.hardcore_plan=SimpleNamespace(mode='Hardcore',squad_size=1)

        def select(name):
            self.assertEqual(name,'solo_hardcore')
            self.assertEqual(self.state,'squad_hardcore')
            self.state='map_vote'

        def read_count(frame):
            self.assertEqual(frame.info['state'],'map_vote')
            return 1

        with patch.object(self.session,'transition',side_effect=select) as transition, \
             patch('tds_auto.session.vote_players',side_effect=read_count) as count:
            self.session.select_hardcore_solo()
        transition.assert_called_once_with('solo_hardcore')
        self.assertEqual(count.call_count,2)
        self.assertTrue((self.session.output/'hardcore_solo_confirmed.png').exists())

    def test_hardcore_auto_equip_unavailable_without_any_input(self):
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        output=self.path/'hardcore_search_gate'
        output.mkdir()
        session=Session(self.driver,output,now=self.platform.now,strategy_id=PLAN_ID,auto_equip=True)
        with self.assertRaisesRegex(StopRun,'Auto Equip unavailable'):
            session.preflight_hardcore()
        self.assertEqual(self.platform.events,[])

    def test_hardcore_v2_rejects_an_equipped_crook_without_regular_perk_proof(self):
        from tds_auto.hardcore_plan_v2 import PLAN_ID, load_hardcore_plan_v2

        self.session.strategy_id=PLAN_ID
        self.session.hardcore_plan=load_hardcore_plan_v2()
        selected=[]

        def search(name):
            selected.append(name)
            return name,'unequip'

        with patch.object(self.session,'lobby'), \
             patch.object(self.session,'transition',return_value='inventory_list'), \
             patch.object(self.session.navigator,'search_tower',side_effect=search), \
             patch.object(self.session.navigator,'verify_regular_crook_boss',
                          side_effect=StopRun('Perk is unreadable.',kind='setup')) as perk, \
             patch('tds_auto.session.read_selected_tower',side_effect=lambda _,ocr=None: (selected[-1],'unequip')), \
             patch.object(self.session,'enter_survival_menu') as play:
            with self.assertRaisesRegex(StopRun,'Perk is unreadable'):
                self.session.preflight_hardcore()
        perk.assert_called_once_with()
        play.assert_not_called()
        self.assertEqual(self.platform.events,[])

    def test_hardcore_wrong_hotbar_name_stops_before_ready_or_placement(self):
        from tds_auto.hardcore_plan_v2 import load_hardcore_plan_v2
        from tds_auto.resources import Hud

        self.state='match_ready'
        self.session.hardcore_plan=load_hardcore_plan_v2()
        with patch('tds_auto.session.HudReader') as reader, \
             patch('tds_auto.session.vote_players',return_value=1), \
             patch('tds_auto.session.read_hardcore_hotbar_name',side_effect=[None,'farm','farm']):
            reader.return_value.read.return_value=Hud(tower_count=0)
            with self.assertRaisesRegex(StopRun,'Slot 1 contains farm'):
                self.session.verify_hardcore_hotbar()
        self.assertEqual(sum(event[0]=='move' for event in self.platform.events),1)
        self.assertFalse(any(event[0] in {'left_down','key_down'} for event in self.platform.events))

    def test_rejected_second_start_preserves_active_control_pointer(self):
        from tds_auto.session import main
        pointer=self.path/'captures/last_session.txt'
        pointer.parent.mkdir()
        pointer.write_text('active-session',encoding='utf-8')
        output=self.path/'rejected'
        with patch('tds_auto.session.ROOT',self.path), \
             patch('tds_auto.session.WindowsOS',side_effect=StopRun('F8 already owned')), \
             patch('tds_auto.session.locate_roblox') as locate:
            self.assertEqual(main(['start','--confirm-start','--output',str(output)]),2)
        locate.assert_not_called()
        self.assertFalse(output.exists())
        self.assertEqual(pointer.read_text(encoding='utf-8'),'active-session')

    def test_startup_failure_releases_native_stop_registration(self):
        from tds_auto.session import main
        platform=SimpleNamespace(stop_requested=lambda:False,current=lambda:self.platform.window,
                                 close=lambda:None)
        with patch('tds_auto.session.WindowsOS',return_value=platform), \
             patch.object(platform,'close') as close, \
             patch('tds_auto.session.locate_roblox',side_effect=StopRun('No client')):
            self.assertEqual(main(['start','--confirm-start','--output',str(self.path/'failed')]),2)
        close.assert_called_once()

    def test_ready_loading_can_observe_a_blank_but_other_waits_reject_it(self):
        from tds_auto.phase1 import BlankCapture
        self.state='match_ready'
        original=self.session.capture
        blank=[True]
        def capture():
            if blank and blank.pop():raise BlankCapture('Loading')
            return original()
        self.session.capture=capture
        self.session.wait_state('match_ready',allowed={'loading'})
        blank.append(True)
        with self.assertRaises(BlankCapture):self.session.wait_state('match_ready')
        self.assertEqual(self.platform.events,[])

    def test_vote_view_search_rotates_without_walking_until_row_is_verified(self):
        self.state='map_vote'
        frames=[]
        for name in ['vote_spawn_water','vote_spawn_row','vote_spawn_row']:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as image:frame=image.copy()
            frame.info['state']='map_vote';frames.append(frame)
        sequence=iter(frames)
        self.session.capture=lambda:next(sequence,frames[-1])
        self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),1)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))
        self.assertNotIn(('left_down',),self.platform.events)

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_crossing_waits_for_clearance_and_stationary_snow_landing(self,_depth):
        frames={}
        for stage in ('rail_clear','rail_blocked','landing','landing_occluded'):
            with Image.open(ROOT/f'tests/fixtures/holiday_{stage}_dec5_roi.png') as source:
                frames[stage]=source.copy()
            frames[stage].info['state']='map_vote'
        sequence=iter([frames['rail_blocked']]+[frames['rail_clear']]*2+[frames['landing_occluded']]+[frames['landing']]*2)
        self.session.capture=lambda:next(sequence)
        self.session.cross_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],
                         [('key_down','W'),('key_down','SPACE')])
        self.assertNotIn(('left_down',),self.platform.events)
        self.assertEqual(self.session.phase,'holiday_landing_verified')

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_crossing_releases_forward_input_on_stop_during_jump(self,_depth):
        self.state='map_vote'
        original=self.driver.wait
        def wait(seconds):
            if seconds==.45:
                raise StopRun('Stop requested',kind='user_stop')
            return original(seconds)
        self.driver.wait=wait
        with patch('tds_auto.session.holiday_rail_entry',return_value=True), \
             patch('tds_auto.session.holiday_landing_clear',side_effect=[False,True,True]):
            with self.assertRaisesRegex(StopRun,'Stop requested'):
                self.session.cross_holiday_rail()
        self.assertEqual(self.platform.events[-1],('key_up','W'))
        self.assertNotIn(('key_down','SPACE'),self.platform.events)

    def test_holiday_crossing_never_launches_on_short_physical_depth(self):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_rail_entry',return_value=True),              patch('tds_auto.session.holiday_landing_clear',side_effect=[False]+[True]*100),              patch('tds_auto.session.holiday_rail_depth',return_value=False,create=True):
            with self.assertRaisesRegex(StopRun,'blocked-to-clear'):
                self.session.cross_holiday_rail()
        self.assertEqual(self.platform.events,[])

    def test_holiday_staging_advances_once_for_known_short_depth(self):
        self.state='map_vote';self.session._holiday_entry_lateral=True
        with patch('tds_auto.session.holiday_platform',return_value=True),              patch('tds_auto.session.holiday_rail_entry',return_value=True),              patch('tds_auto.session.holiday_rail_depth',side_effect=[False,True],create=True):
            self.session.stage_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W')])

    def test_holiday_staging_unknown_depth_never_sends_movement(self):
        self.state='map_vote';self.session._holiday_entry_lateral=True
        with patch('tds_auto.session.holiday_platform',return_value=True),              patch('tds_auto.session.holiday_rail_entry',return_value=True),              patch('tds_auto.session.holiday_rail_depth',return_value=None,create=True):
            with self.assertRaisesRegex(StopRun,'Physical platform depth'):
                self.session.stage_holiday_rail()
        self.assertEqual(self.platform.events,[])

    def test_holiday_staging_can_wait_through_one_occluded_row_without_walking(self):
        self.state='map_vote';self.session._holiday_entry_lateral=True
        frames=[]
        for name in ('mixed_depth','mixed_depth_occluded','mixed_depth'):
            with Image.open(ROOT/f'tests/fixtures/holiday_rail_{name}_dec6_2036_roi.png') as source:
                frame=source.copy();frame.info['state']='map_vote';frames.append(frame)
        # The first two frames are native failure evidence. The final frame
        # is a controlled reacquisition of the same original pose.
        with patch.object(self.session,'capture',side_effect=frames) as capture, patch('tds_auto.session.holiday_rail_depth',side_effect=[None,True]):
            self.session.stage_holiday_rail()
        self.assertEqual(capture.call_count,3)
        self.assertEqual(self.platform.events,[])

    def test_holiday_staging_lost_row_does_not_allow_a_blind_forward_step(self):
        self.state='map_vote';self.session._holiday_entry_lateral=True
        with patch('tds_auto.session.holiday_platform',return_value=True), patch('tds_auto.session.holiday_rail_entry',side_effect=[True,False,False,False]), patch('tds_auto.session.holiday_rail_depth',return_value=None):
            with self.assertRaisesRegex(StopRun,'Physical platform depth'):
                self.session.stage_holiday_rail()
        self.assertEqual(self.platform.events,[])

    def test_holiday_camera_accepts_observed_real_992_spawn_only_after_two_reads(self):
        self.state='map_vote';self.session.holiday_voting=True
        centers=iter((992,992,1010,1010))
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(centers)
            diagnostics['panels']=tuple((int(x+offset-45),292,int(x+offset+45),315)
                                        for offset in (-180,-60,60,180))
            return x,303.125
        with patch('tds_auto.session.spawn_board_row',side_effect=row),              patch('tds_auto.session.holiday_platform',return_value=True),              patch.object(self.session.driver,'orbit') as orbit:
            self.session.face_boards()
        orbit.assert_not_called()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_rail_approach_rejects_missing_platform_before_input(self):
        self.state='map_vote'
        with self.assertRaisesRegex(StopRun,'wooden margins'):
            self.session.stage_holiday_rail()
        self.assertEqual(self.platform.events,[])

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_staging_stops_at_the_observed_pose_before_the_step_bound(self,_depth):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_platform',return_value=True),patch('tds_auto.session.holiday_rail_entry',side_effect=[False,False,True]):
            self.session.stage_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A'),('key_down','W')])

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_staging_already_at_entry_sends_no_movement(self,_depth):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_platform',return_value=True),patch('tds_auto.session.holiday_rail_entry',return_value=True):
            self.session.stage_holiday_rail()
        self.assertEqual(self.platform.events,[])

    def test_holiday_rail_corrects_stationary_camera_once_and_requires_two_fresh_entries(self):
        self.state='map_vote'
        panels=tuple((int(x-45),291,int(x+45),315) for x in (821,949,1073,1206))
        shifted=tuple((a+4,b,c+4,d) for a,b,c,d in panels)
        cases=(
            ('immediate', [True,True], [panels,panels], True),
            ('occluded then clear', [False,True,True], [panels,panels], True),
            ('persistent occlusion', [False]*4, [], False),
            ('nonconsecutive', [True,False,True,False], [panels,panels], False),
            ('changed row', [True,True], [panels,shifted], False),
        )
        for name,entries,rows,settled in cases:
            with self.subTest(name=name):
                self.platform.events.clear()
                with patch('tds_auto.session.holiday_platform',return_value=True),                      patch('tds_auto.session.holiday_rail_entry',side_effect=[False,*entries]),                      patch('tds_auto.session.holiday_rail_recenter',return_value=6),                      patch('tds_auto.session.holiday_rail_depth',return_value=True),                      patch('tds_auto.session._holiday_header_boxes',side_effect=rows),                      patch.object(self.session.driver,'orbit') as orbit:
                    if settled:
                        self.session.stage_holiday_rail()
                    else:
                        with self.assertRaisesRegex(StopRun,'stationary holiday rail'):
                            self.session.stage_holiday_rail()
                orbit.assert_called_once_with(6,0)
                self.assertEqual(self.platform.events,[])

    def test_holiday_staging_exhaustion_never_sends_a_fifth_forward_step(self):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_platform',return_value=True),patch('tds_auto.session.holiday_rail_entry',return_value=False):
            with self.assertRaisesRegex(StopRun,'within the wooden platform'):
                self.session.stage_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')]+[('key_down','W')]*4)

    def test_holiday_partial_row_only_authorizes_a_small_camera_search(self):
        with Image.open(ROOT/'tests/fixtures/holiday_spawn_dec5_roi.png') as source:
            frame=source.copy()
        frame.paste('black',(0,240,855,315))
        frame.paste('black',(835,680,875,735))
        frame.paste('black',(1045,680,1085,735))
        frame.info['state']='map_vote';self.session.capture=lambda:frame
        with self.assertRaisesRegex(StopRun,'board row'):
            self.session.face_boards()
        self.assertFalse(self.session.holiday_voting)
        deltas=[e[1] for e in self.platform.events if e[0]=='relative']
        self.assertLessEqual(self.platform.events.count(('right_down',)),24)
        self.assertTrue(deltas)
        self.assertLessEqual(max(abs(delta) for delta in deltas),6)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_holiday_lane_observes_pause_before_any_input(self):
        with patch.object(self.session,'pause',side_effect=StopRun('paused')), \
             patch.object(self.session,'frame') as frame:
            with self.assertRaisesRegex(StopRun,'paused'):
                self.session.advance_holiday_lane()
        frame.assert_not_called()
        self.assertEqual(self.platform.events,[])

    def test_projected_holiday_row_cannot_authorize_spawn_sidestep(self):
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        changed=frame.copy();changed.info['state']='unknown'
        self.session.holiday_voting=True
        rows=iter((994,988,988))
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(rows)
            offsets=(-180,-60,60,180) if x==994 else (-180,-60,60)
            diagnostics['panels']=tuple((x+offset-45,292,x+offset+45,315)
                                        for offset in offsets)
            diagnostics['partial_row']=x!=994
            return (x,303.5) if x==994 else None
        with patch.object(self.session,'capture',side_effect=(frame,frame,frame,changed)), \
             patch('tds_auto.session.spawn_board_row',side_effect=row), \
             patch('tds_auto.session.holiday_platform',return_value=True):
            with self.assertRaisesRegex(StopRun,'Map-vote state changed'):
                self.session.face_boards()
        self.assertNotIn(('key_down','A'),self.platform.events)
        self.assertFalse(self.session._holiday_entry_lateral)

    def test_holiday_camera_no_panels_uses_bounded_directional_search(self):
        self.state='map_vote';self.session.holiday_voting=True
        with patch('tds_auto.session.spawn_board_row',return_value=None), patch.object(self.session.driver,'orbit') as orbit:
            with self.assertRaisesRegex(StopRun,'Distant board row'):
                self.session.face_boards()
        deltas=[call.args[0] for call in orbit.call_args_list]
        self.assertEqual(len(deltas),24)
        self.assertEqual(deltas[:3],[20,20,20])
        self.assertEqual(deltas[3:],[120]*21)
        self.assertEqual(self.platform.events,[])

    def test_holiday_camera_reacquired_after_wide_search_still_requires_two_real_rows(self):
        self.state='map_vote';self.session.holiday_voting=True
        samples=iter([None]*5+[986,986,1010,1010])
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(samples)
            if x is None:
                diagnostics['panels']=()
                return None
            diagnostics['panels']=tuple((x+offset-45,292,x+offset+45,315) for offset in (-180,-60,60,180))
            return x,303.5
        with patch('tds_auto.session.spawn_board_row',side_effect=row), patch('tds_auto.session.holiday_platform',return_value=True), patch.object(self.session.driver,'orbit') as orbit:
            self.session.face_boards()
        self.assertEqual([call.args[0] for call in orbit.call_args_list],[20,20,20,120,120])
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_reserves_an_alignment_budget_after_the_sidestep(self):
        import json
        self.state='map_vote';self.session.holiday_voting=True
        centers=iter((1400,1340,1280,1220,1160,1100,1040,1010,995,989,989,
                      904,950,980,996,1001,1001))
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(centers)
            diagnostics['panels']=tuple((int(x+offset-45),292,int(x+offset+45),315)
                                        for offset in (-180,-60,60,180))
            return x,303.5
        with patch('tds_auto.session.spawn_board_row',side_effect=row), \
             patch('tds_auto.session.holiday_platform',return_value=True):
            self.session.face_boards()
        self.assertEqual(self.platform.events.count(('key_down','A')),1)
        status=json.loads((self.path/'status.json').read_text())
        self.assertEqual(status['phase'],'voting_camera_verified')
        self.assertEqual(status['alignment_turns'],13)

    def test_holiday_final_camera_requires_stationary_four_rows_inside_entry_window(self):
        with Image.open(ROOT/'tests/fixtures/holiday_spawn_dec5_roi.png') as source:
            before=source.copy()
        frames=[before,before]
        for shift in (24,39,39):
            frame=before.copy();frame.paste('black',(0,240,1920,315))
            frame.paste(before.crop((0,240,1920-shift,315)),(shift,240));frames.append(frame)
        for frame in frames:frame.info['state']='map_vote'
        with patch.object(self.session,'capture',side_effect=frames) as capture:
            self.session.face_boards()
        self.assertEqual(capture.call_count,5)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_near_spawn_edge_avoids_the_observed_post_nudge(self):
        self.state='map_vote';self.session.holiday_voting=True
        centers=iter((979.625,982.0,984.0,984.0,1010.0,1010.0))
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(centers)
            diagnostics['panels']=tuple((int(x+offset-45),292,int(x+offset+45),315)
                                        for offset in (-180,-60,60,180))
            return x,303.875
        with patch('tds_auto.session.spawn_board_row',side_effect=row),              patch('tds_auto.session.holiday_platform',return_value=True),              patch.object(self.session.driver,'orbit') as orbit:
            self.session.face_boards()
        self.assertEqual([args[0][0] for args in orbit.call_args_list],[-2,-1])
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_near_merged_middle_panels_uses_a_micro_sweep(self):
        self.state='map_vote';self.session.holiday_voting=True
        real=((766,292,850,315),(886,293,968,315),(978,292,1081,315),(1117,292,1204,315))
        merged=((767,292,851,315),(887,292,1082,315),(1118,292,1205,315))
        poses=iter(((981.25,real),(None,merged),(985,real),(985,real),(1010,real),(1010,real)))
        def row(frame,*,holiday=False,diagnostics=None):
            x,panels=next(poses)
            diagnostics['panels']=panels
            diagnostics['partial_row']=False
            return (x,303.625) if x is not None else None
        with patch('tds_auto.session.spawn_board_row',side_effect=row),              patch('tds_auto.session.holiday_platform',return_value=True),              patch.object(self.session.driver,'orbit') as orbit:
            self.session.face_boards()
        self.assertEqual([args[0][0] for args in orbit.call_args_list],[-1,-4])
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_rechecks_measured_right_pair_merge_without_a_sweep(self):
        self.state='map_vote';self.session.holiday_voting=True
        real=((764,292,848,315),(884,292,969,315),(997,292,1080,315),(1090,291,1202,315))
        merged=((763,291,849,315),(886,292,968,315),(999,291,1204,315))
        for good in (True,False):
            with self.subTest(anchors=good):
                self.platform.events.clear()
                observed=merged if good else ((753,291,839,315),*merged[1:])
                poses=iter(((979.25,real),(None,observed),(985,real),(985,real),(1010,real),(1010,real)))
                def row(frame,*,holiday=False,diagnostics=None):
                    x,panels=next(poses)
                    diagnostics.update(panels=panels,partial_row=False)
                    return (x,303.375) if x is not None else None
                with patch('tds_auto.session.spawn_board_row',side_effect=row),                      patch('tds_auto.session.holiday_platform',return_value=True),                      patch.object(self.session.driver,'orbit') as orbit:
                    self.session.face_boards()
                self.assertEqual([call.args[0] for call in orbit.call_args_list],[-2,-4 if good else -20])
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_near_edge_corrects_toward_safe_window_not_center(self):
        self.state='map_vote';self.session.holiday_voting=True
        centers=iter((988.625,988.625,1029.625,1026.0,1024.0,1024.0))
        def row(frame,*,holiday=False,diagnostics=None):
            x=next(centers)
            diagnostics['panels']=tuple((int(x+offset-45),292,int(x+offset+45),315)
                                        for offset in (-180,-60,60,180))
            return x,303.375
        with patch('tds_auto.session.spawn_board_row',side_effect=row),              patch('tds_auto.session.holiday_platform',return_value=True),              patch.object(self.session.driver,'orbit') as orbit:
            self.session.face_boards()
        self.assertEqual([args[0][0] for args in orbit.call_args_list],[3,1])
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_camera_budget_allows_one_anchored_final_edge_probe(self):
        self.state='map_vote'; self.session.holiday_voting=True
        prior=((764,292,849,315),(886,293,969,315),(1001,293,1084,315),(1095,292,1208,315))
        last=((765,292,850,315),(887,292,970,315),(1001,293,1085,315),(1095,292,1209,315))
        for case in ('clear', 'shifted', 'still_outside'):
            with self.subTest(case=case):
                observed=last if case!='shifted' else ((758,292,843,315),*last[1:])
                samples=[(1030,prior)]*11+[(982,prior),(982.75,observed)]
                if case=='clear':
                    samples.extend([(983.5,last)]*2+[(1010,last)]*2)
                elif case=='still_outside':
                    samples.append((982.875,last))
                poses=iter(samples)
                def row(frame,*,holiday=False,diagnostics=None):
                    x,panels=next(poses)
                    diagnostics['panels']=panels
                    return x,303.75
                self.platform.events.clear()
                with patch('tds_auto.session.spawn_board_row',side_effect=row),                      patch('tds_auto.session.holiday_platform',return_value=True),                      patch.object(self.session.driver,'orbit') as orbit:
                    if case=='clear':
                        self.session.face_boards()
                    else:
                        with self.assertRaisesRegex(StopRun,'Distant board row was not verified'):
                            self.session.face_boards()
                self.assertEqual(orbit.call_count,12 if case=='shifted' else 13)
                self.assertEqual(orbit.call_args.args,(-1,0))
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],
                                 [('key_down','A')] if case=='clear' else [])

    def test_post_sidestep_hidden_middle_panel_never_triggers_a_coarse_sweep(self):
        from unittest.mock import Mock
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        changed=frame.copy();changed.info['state']='unknown'
        self.session.capture=Mock(side_effect=(frame,frame,frame,changed))
        self.session.holiday_voting=True;calls=0
        def row(frame,*,holiday=False,diagnostics=None):
            nonlocal calls
            calls+=1
            diagnostics['panels']=((760,292,850,315),(880,292,970,315),(1000,292,1090,315),(1120,292,1210,315))
            if calls==3:
                diagnostics['panels']=(diagnostics['panels'][0],*diagnostics['panels'][2:])
                diagnostics['partial_row']=False
                return None
            return 986,303.5
        with patch('tds_auto.session.spawn_board_row',side_effect=row), \
             patch('tds_auto.session.holiday_platform',return_value=True):
            with self.assertRaisesRegex(StopRun,'Map-vote state changed'):
                self.session.face_boards()
        self.assertEqual(sum(e[1] for e in self.platform.events if e[0]=='relative'),-20)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_pre_sidestep_camera_does_not_skip_the_nearby_window(self):
        self.state='map_vote';self.session.holiday_voting=True
        real=((724,291,819,315),(860,285,939,315),(986,291,1078,315),(1119,290,1216,315))
        observed=((733,291,827,315),(994,292,1086,315),(1124,291,1225,315))
        centered=((745,291,839,315),(879,285,960,315),(998,292,1089,315),(1132,291,1233,315))
        for anchors_match in (True,False):
            with self.subTest(anchors_match=anchors_match):
                bad=(observed[0],(1016,292,1108,315),observed[2])
                samples=iter(((967.625,real),(None,observed if anchors_match else bad),
                              (984.0,centered),(984.0,centered),(1010.0,centered),(1010.0,centered)))
                def row(frame,*,holiday=False,diagnostics=None):
                    x,panels=next(samples);diagnostics['panels']=panels
                    return (x,302.0) if x is not None else None
                self.platform.events.clear()
                with patch('tds_auto.session.spawn_board_row',side_effect=row),                      patch('tds_auto.session.holiday_platform',return_value=True),                      patch.object(self.session.driver,'orbit') as move:
                    self.session.face_boards()
                self.assertEqual([a.args for a in move.call_args_list],[(-9,-1),(-6 if anchors_match else -20,0)])
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_post_sidestep_interrupted_micro_turn_keeps_probe_small(self):
        self.state='map_vote';self.session.holiday_voting=True
        spawn=((739,292,833,315),(873,292,965,315),(999,292,1092,315),(1134,291,1239,315))
        real=((744,292,842,315),(880,285,1003,315),(1022,293,1100,315),(1142,292,1241,315))
        occluded=((742,292,837,315),(878,285,1005,315),(1023,292,1097,315),(1139,292,1238,315))
        for continue_visible in (True,False):
            with self.subTest(continue_visible=continue_visible):
                probes=[(984.25,spawn),(984.25,spawn),(996.75,real),(None,occluded)]
                if continue_visible:
                    probes.extend([(1002.0,real)]*2)
                else:
                    probes.extend([(None,occluded),(1002.0,real),(1002.0,real)])
                def row(frame,*,holiday=False,diagnostics=None):
                    x,panels=probes.pop(0)
                    diagnostics['panels']=panels
                    return (x,302.75) if x is not None else None
                self.platform.events.clear()
                with patch('tds_auto.session.spawn_board_row',side_effect=row),                      patch('tds_auto.session.holiday_platform',return_value=True),                      patch.object(self.session.driver,'orbit') as orbit:
                    self.session.face_boards()
                self.assertEqual([call.args for call in orbit.call_args_list],
                                 [(-2,0),(-3,0)]+([] if continue_visible else [(-20,0)]))
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])
                self.assertFalse(probes)

    def test_post_occlusion_keeps_the_measured_camera_correction_direction(self):
        with Image.open(ROOT/'tests/fixtures/holiday_spawn_dec5_roi.png') as source:
            frame=source.copy()
        shifted=frame.copy();shifted.paste('black',(0,240,1920,315))
        shifted.paste(frame.crop((400,240,1920,315)),(0,240))
        missing=shifted.copy();missing.paste('black',(0,240,1920,315))
        changed=missing.copy()
        shifted.info['state']=missing.info['state']='map_vote';changed.info['state']='unknown'
        sequence=iter((shifted,missing,changed));self.session.capture=lambda:next(sequence,changed)
        with self.assertRaisesRegex(StopRun,'Map-vote state changed'):
            self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),2)
        self.assertEqual(sum(e[1] for e in self.platform.events if e[0]=='relative'),-80)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_vote_badge_view_clear_rechecks_floor_before_ready(self):
        from tds_auto.maps import Board
        self.state='map_vote';self.session.allowed={'map_vote'}
        frame=Image.new('RGB',(1920,991));frame.info['state']='map_vote'
        target=Board(2,(780,237,1042,277),'Dead Ahead')
        with patch.object(self.session,'approach_target',return_value=(frame,target)), \
             patch('tds_auto.session.visible_target',return_value=target), \
             patch.object(self.session,'vote_count',side_effect=[None,1]), \
             patch('tds_auto.session.voting_floor',side_effect=[True,False]):
            with self.assertRaisesRegex(StopRun,'after clearing the badge'):
                self.session.vote_target(target)
        self.assertEqual(self.platform.events.count(('key_down','D')),1)
        self.assertNotIn(('left_down',),self.platform.events)

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_full_row_sidestep_is_not_repeated_during_rail_staging(self,_depth):
        with Image.open(ROOT/'tests/fixtures/holiday_spawn_dec5_roi.png') as source:
            before=source.copy()
        after=before.copy();after.paste('black',(0,240,1920,315));after.paste(before.crop((0,240,1896,315)),(24,240))
        for frame in (before,after):frame.info['state']='map_vote'
        sequence=iter((before,before,after,after));self.session.capture=lambda:next(sequence,after)
        self.session.face_boards()
        self.assertTrue(self.session._holiday_entry_lateral)
        with patch('tds_auto.session.holiday_rail_entry',return_value=True):
            self.session.stage_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_staging_after_sidestep_has_only_four_forward_steps(self):
        self.state='map_vote';self.session._holiday_entry_lateral=True
        with patch('tds_auto.session.holiday_platform',return_value=True),patch('tds_auto.session.holiday_rail_entry',return_value=False):
            with self.assertRaisesRegex(StopRun,'within the wooden platform'):
                self.session.stage_holiday_rail()
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W')]*4)

    def test_camera_projection_requires_a_unique_match_to_a_previously_seen_four_panel_row(self):
        from tds_auto.session import _camera_row_projection
        previous=((740,303),(860,303),(980,303),(1100,303))
        boxes=((715,293,795,313),(835,293,915,313),(955,293,1035,313))
        projected=_camera_row_projection(previous,boxes,(-20,0))
        self.assertEqual(projected,((755,303),(875,303),(995,303),(1115,303)))
        self.assertIsNone(_camera_row_projection(None,boxes,(-20,0)))
        self.assertIsNone(_camera_row_projection(previous,boxes,(100,0)))
        missing_middle=(boxes[0],boxes[2],(1075,293,1155,313))
        self.assertIsNone(_camera_row_projection(previous,missing_middle,(-20,0)))
        self.assertEqual(self.platform.events,[])

    def test_holiday_crossing_requires_observed_blockage_before_clearance(self):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_rail_entry',return_value=True),patch('tds_auto.session.holiday_landing_clear',return_value=True):
            with self.assertRaisesRegex(StopRun,'blocked-to-clear'):
                self.session.cross_holiday_rail()
        self.assertEqual(self.platform.events,[])

    def test_holiday_rail_timeout_records_entry_loss_without_reading_clearance(self):
        self.state='map_vote'
        with patch('tds_auto.session.holiday_rail_entry',return_value=False), \
             patch('tds_auto.session.holiday_landing_clear') as clear:
            with self.assertRaisesRegex(StopRun,'blocked-to-clear'):
                self.session.cross_holiday_rail()
        trace=json.loads((self.path/'holiday_rail_wait.json').read_text())['trace']
        self.assertEqual(len(trace),80)
        self.assertTrue(all(not row['entry'] and not row['blocked_seen'] for row in trace))
        clear.assert_not_called()
        self.assertEqual(self.platform.events,[])

    def test_holiday_rail_timeout_distinguishes_missing_blockage_from_clear_consensus(self):
        self.state='map_vote'
        for clear_value in (True,False):
            with self.subTest(clear=clear_value), \
                 patch('tds_auto.session.holiday_rail_entry',return_value=True), \
                 patch('tds_auto.session.holiday_landing_clear',return_value=clear_value):
                with self.assertRaisesRegex(StopRun,'blocked-to-clear'):
                    self.session.cross_holiday_rail()
                trace=json.loads((self.path/'holiday_rail_wait.json').read_text())['trace']
                self.assertEqual(len(trace),80)
                self.assertTrue(all(row['entry'] and row['clear']==clear_value for row in trace))
                self.assertEqual(trace[-1]['blocked_seen'],not clear_value)
                self.assertEqual(trace[-1]['stable'],0)
        self.assertEqual(self.platform.events,[])

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_landing_waits_for_two_stationary_views_after_transient_motion(self,_depth):
        with Image.open(ROOT/'tests/fixtures/holiday_landing_dec5_roi.png') as source:
            first=source.copy()
        moved=first.copy();moved.paste('black',(0,240,1920,315));moved.paste(first.crop((0,240,1914,309)),(6,245))
        for frame in (first,moved):frame.info['state']='map_vote'
        sequence=iter([first]*3+[first,moved,moved]);self.session.capture=lambda:next(sequence,moved)
        with patch('tds_auto.session.holiday_rail_entry',return_value=True), \
             patch('tds_auto.session.holiday_landing_clear',side_effect=[False,True,True]):
            self.session.cross_holiday_rail()
        self.assertEqual(self.session.phase,'holiday_landing_verified')
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W'),('key_down','SPACE')])

    @patch('tds_auto.session.holiday_rail_depth',return_value=True)
    def test_holiday_landing_timeout_preserves_rejected_frame_and_checks(self,_depth):
        self.state='map_vote'
        with Image.open(ROOT/'tests/fixtures/holiday_landing_dec5_roi.png') as source:
            first=source.copy()
        with Image.open(ROOT/'tests/fixtures/holiday_landing_occluded_dec5_roi.png') as source:
            rejected=source.copy()
        for frame in (first,rejected):
            frame.info['state']='map_vote'
        sequence=iter([first]*3+[rejected])
        self.session.capture=lambda:next(sequence,rejected)
        with patch('tds_auto.session.holiday_rail_entry',return_value=True), \
             patch('tds_auto.session.holiday_landing_clear',side_effect=[False,True,True]), \
             patch('tds_auto.session.voting_floor',return_value=False), \
             patch('tds_auto.session._holiday_header_boxes',return_value=()) as boxes:
            with self.assertRaisesRegex(StopRun,'landing did not stabilize'):
                self.session.cross_holiday_rail()
        evidence=json.loads((self.path/'holiday_landing_failure.json').read_text())
        self.assertEqual(evidence['samples'],boxes.call_count)
        self.assertEqual(evidence['floor_rejected'],evidence['samples'])
        self.assertEqual(evidence['panels_rejected'],evidence['samples'])
        self.assertEqual(evidence['motion_rejected'],0)
        self.assertEqual(evidence['last'],{'floor':False,'panels':0,'motion':False})
        with Image.open(self.path/'holiday_landing_rejected.png') as saved:
            self.assertEqual(saved.convert('RGB').tobytes(),rejected.convert('RGB').tobytes())
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],
                         [('key_down','W'),('key_down','SPACE')])

    def test_holiday_vip_waits_at_first_real_keycap_without_more_side_steps(self):
        self.state='map_vote'
        self.session.holiday_voting=True
        frames=[vip_evidence(False,.93183),vip_evidence(False,.95857),
                vip_evidence(True,.95925),vip_evidence(True,.95930)]
        with patch('tds_auto.session._vip_prompt_evidence',side_effect=frames),              patch('tds_auto.session.voting_floor',return_value=True):
            self.assertEqual(self.session.approach_vip(),0)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_holiday_vip_settles_after_fifth_step_before_checking_support(self):
        self.state='map_vote'
        self.session.holiday_voting=True
        steps=[]
        real_key=self.driver.key
        def key(name,duration):
            real_key(name,duration)
            if name=='D':
                steps.append(self.session.now())
        def floor(*args,**kwargs):
            return len(steps)!=5 or self.session.now()-steps[-1]>=.75
        def prompt(*args,**kwargs):
            return vip_evidence(len(steps)==6,.959 if len(steps)==6 else .58)
        with patch.object(self.driver,'key',side_effect=key),              patch('tds_auto.session._vip_prompt_evidence',side_effect=prompt),              patch('tds_auto.session.voting_floor',side_effect=floor):
            self.assertAlmostEqual(self.session.approach_vip(),.9)
        self.assertEqual(len(steps),6)

    def test_holiday_vip_pre_turn_requalifies_native_settled_floor_not_pose_changes(self):
        self.session.holiday_voting=True
        partial=((488,275,644,309),(707,277,846,309),(897,272,1031,309),(1094,275,1230,309))
        settled_a=((488,275,644,309),(707,276,846,309),(897,272,1033,309),(1094,276,1240,309))
        settled_b=((488,275,644,309),(707,277,846,309),(897,272,1031,309),(1094,275,1240,309))
        for case in ('settled','different_pose','one_snow_sample'):
            with self.subTest(case=case):
                self.platform.clock=0
                self.platform.events.clear()
                samples=[(k*.6,True,partial) for k in range(5)]
                samples.extend([(3.702,False,partial),(4.234,False,()),(4.708,True,settled_a)])
                second=((495,275,651,309),*settled_b[1:]) if case=='different_pose' else settled_b
                samples.extend([(5.264,case!='one_snow_sample',second),(5.813,False,())])
                pending=iter(samples)
                def frame():
                    at,supported,panels=next(pending,(6,False,()))
                    self.platform.clock=max(self.platform.clock,at)
                    im=Image.new('RGB',(1920,991))
                    im.info.update(state='map_vote',supported=supported,panels=panels)
                    return im
                with patch.object(self.session,'frame',side_effect=frame),                      patch('tds_auto.session.voting_floor',side_effect=lambda im,**kw:im.info['supported']),                      patch('tds_auto.session._holiday_header_boxes',side_effect=lambda im:im.info['panels']),                      patch.object(self.driver,'orbit') as turn,                      patch('tds_auto.session._vip_prompt_evidence',side_effect=lambda im,**kw:vip_evidence(bool(turn.call_count))):
                    if case=='settled':
                        self.assertAlmostEqual(self.session.approach_vip(),.75)
                        turn.assert_called_once_with(120,0)
                    else:
                        with self.assertRaisesRegex(StopRun,'Both snow margins'):
                            self.session.approach_vip()
                        turn.assert_not_called()
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','D')]*5)

    def test_holiday_vip_post_turn_reacquires_two_complete_stationary_rows(self):
        self.session.holiday_voting=True
        before=((487,275,643,309),(706,277,844,309),(895,277,1028,309),(1091,275,1236,309))
        partial=((135,240,399,262),(504,240,692,263))
        moving=((328,280,517,310),(590,275,744,309),(797,272,934,309),(996,271,1133,309))
        settled=((328,271,518,310),(590,275,744,309),(798,272,934,309),(995,271,1133,309))
        for case in ('settled','different_pose','lost_floor','missing_panel','no_before'):
            with self.subTest(case=case):
                self.platform.clock=0
                self.platform.events.clear()
                prior=before if case!='no_before' else before[:3]
                samples=[(i*.65,True,prior) for i in range(5)]
                samples.extend([(3.8,True,prior),(4.9,False,partial),
                                (5.3,True,moving),(5.75,True,settled)])
                last=((338,271,528,310),*settled[1:]) if case=='different_pose' else settled
                if case=='missing_panel':
                    last=last[:3]
                samples.extend([(6.2,case!='lost_floor',last),(6.8,False,()),(7.4,False,())])
                pending=iter(samples)
                def frame():
                    at,supported,panels=next(pending,(8,False,()))
                    self.platform.clock=max(self.platform.clock,at)
                    im=Image.new('RGB',(1920,991))
                    im.info.update(state='map_vote',supported=supported,panels=panels)
                    return im
                with patch.object(self.session,'frame',side_effect=frame), \
                     patch('tds_auto.session.voting_floor',side_effect=lambda im,**kw:im.info['supported']), \
                     patch('tds_auto.session._holiday_header_boxes',side_effect=lambda im:im.info['panels']), \
                     patch.object(self.driver,'orbit') as turn, \
                     patch('tds_auto.session._vip_prompt_evidence',side_effect=lambda im,**kw:vip_evidence(
                         self.platform.events.count(('key_down','D'))>=6)):
                    if case=='settled':
                        self.assertAlmostEqual(self.session.approach_vip(),.90)
                        self.assertEqual(self.session._holiday_vip_turn_after,settled)
                    else:
                        with self.assertRaisesRegex(StopRun,'Both snow margins'):
                            self.session.approach_vip()
                    turn.assert_called_once_with(120,0)
                self.assertEqual(self.platform.events.count(('key_down','D')),6 if case=='settled' else 5)
                self.assertNotIn(('key_down','E'),self.platform.events)

    def test_holiday_vip_oblique_rim_allows_two_slow_stationary_snow_reads(self):
        self.session.holiday_voting=True
        panels=((288,278,490,311),(565,274,731,311),(788,275,937,315),(1004,273,1159,311))
        for usable in (True,False):
            with self.subTest(usable=usable):
                self.platform.clock=0
                self.platform.events.clear()
                times=[0,.646,1.313,2.054,2.793,4.123,5.0,5.391,5.988,6.698,7.26]
                frames=iter(enumerate(times))
                def frame():
                    i,at=next(frames,(20,8))
                    self.platform.clock=max(self.platform.clock,at)
                    im=Image.new('RGB',(1920,991))
                    im.info.update(state='map_vote',i=i)
                    return im
                def support(im,**kw):
                    i=im.info['i']
                    return i<7 or i==8 or (usable and i==9)
                with patch.object(self.session,'frame',side_effect=frame),                      patch('tds_auto.session.voting_floor',side_effect=support),                      patch('tds_auto.session._holiday_header_boxes',return_value=panels),                      patch('tds_auto.session._vip_prompt_evidence',side_effect=lambda im,**kw:vip_evidence(
                       self.platform.events.count(('key_down','D'))==7)):
                    if usable:
                        self.assertAlmostEqual(self.session.approach_vip(),1.05)
                    else:
                        with self.assertRaisesRegex(StopRun,'Both snow margins'):
                            self.session.approach_vip()
                self.assertEqual(self.platform.events.count(('key_down','D')),7 if usable else 6)

    def test_holiday_vip_selector_is_not_opened_without_a_return_plan(self):
        from tds_auto.maps import Board
        self.session.boards=lambda:tuple(Board(i,(0,0,100,20),'Other') for i in range(1,5))
        self.session.approach_vip=lambda:0
        with patch.object(self.session,'override_dead_ahead') as override:
            with self.assertRaisesRegex(StopRun,'return plan'):
                self.session.choose_holiday_board('Dead Ahead')
        override.assert_not_called()
        self.assertEqual(self.platform.events,[])

    def test_holiday_vip_return_waits_for_one_exact_title_not_just_four_boxes(self):
        from tds_auto.maps import Board
        self.state='map_vote'; self.session.holiday_voting=True
        self.session._holiday_vip_steps=5
        def row(titles):
            return tuple(Board(i,(i*100,273,i*100+90,310),name) for i,name in enumerate(titles,1))
        ordinary=row(('Wrecked Battlefield','Nether','Crossroads','U-Turn'))
        blurry=row(('Wrecked Battlefield','Nether','Deao Anead','U-Turn'))
        verified=row(('Wrecked Battlefield','Nether','Dead Ahead','U-Turn'))
        duplicate=row(('Dead Ahead','Nether','Dead Ahead','U-Turn'))
        for settle in (True,False):
            with self.subTest(settle=settle):
                first=iter((ordinary,blurry,duplicate))
                def reads(*args,**kwargs):
                    return next(first,verified if settle else duplicate)
                with patch('tds_auto.session.read_boards',side_effect=reads),                      patch.object(self.session,'approach_vip',return_value=.75),                      patch.object(self.session,'override_dead_ahead') as override,                      patch.object(self.session,'exit_holiday_vip'),                      patch.object(self.session,'vote_target') as vote:
                    if settle:
                        self.session.choose_holiday_board('Dead Ahead')
                        vote.assert_called_once_with(verified[2])
                    else:
                        with self.assertRaisesRegex(StopRun,'VIP return did not establish'):
                            self.session.choose_holiday_board('Dead Ahead')
                        vote.assert_not_called()
                    override.assert_called_once_with()
                self.assertEqual(self.platform.events,[])

    def test_vip_card_actual_pregate_rejects_changed_card_and_restores_guard(self):
        self.state='map_vote'
        self.session.wait_state=lambda target,*args:setattr(self,'state',target)
        previous=self.driver.before_click
        with patch('tds_auto.session.vip_target_matches',side_effect=[True,True,False]), \
             patch.object(self.driver,'key',wraps=self.driver.key) as key:
            with self.assertRaisesRegex(StopRun,'Exact VIP card changed'):
                self.session.override_dead_ahead()
        self.assertIs(self.driver.before_click,previous)
        self.assertEqual(self.platform.events.count(('left_down',)),1,'Only the search field click is allowed.')
        self.assertEqual(sum(call.args==('E',.8) for call in key.call_args_list),1)

    def test_holiday_positioning_uses_geometry_until_exact_vote_and_fresh_name(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        boxes=((680,270,840,310),(930,270,1090,310),(1180,270,1340,310),(1430,270,1590,310))
        ready=((850,270,1050,310),(1140,270,1340,310),(1430,270,1630,310),(1720,270,1920,310))
        current=Board(1,ready[0],'Dead Ahead')
        with patch('tds_auto.session._holiday_header_boxes',side_effect=[boxes,ready]),patch('tds_auto.session.voting_floor',return_value=True), \
             patch('tds_auto.session.vote_prompt',side_effect=[False,True]),patch('tds_auto.session.visible_target',return_value=current) as title:
            _,verified=self.session.approach_holiday_target(current)
        self.assertEqual((verified.index,verified.title),(1,'Dead Ahead'))
        self.assertEqual(title.call_count,1)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W')])
        self.assertNotIn(('key_down','E'),self.platform.events)

    def test_holiday_near_target_avoids_unnecessary_lateral_step_into_pad_rim(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        # Reproduce the last safe approach geometry: target x=885, corridor established.
        boxes=((785,270,985,310),(1055,270,1255,310),(1325,270,1525,310),(1595,270,1795,310))
        target=Board(1,boxes[0],'Dead Ahead')
        with patch('tds_auto.session._holiday_header_boxes',return_value=boxes), \
             patch('tds_auto.session.voting_floor',side_effect=[True,True,False,False,False,False]), \
             patch('tds_auto.session.vote_prompt',return_value=False):
            with self.assertRaises(StopRun):
                self.session.approach_holiday_target(target)
        # The next forward sample may still fail; never relax floor proof.
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','W'),('key_down','W')])

    def test_holiday_board_one_dead_ahead_avoids_measured_rim_sidestep(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        # The last safe native sample placed board 1 at x=866.5.
        # Recreate an already reached corridor (median panel gap >=270).
        for name,center,key in [('Dead Ahead',866.5,'W'),('Dead Ahead',853.5,'A'),
                                ('Wretched Front',866.5,'A'),('Dead Ahead',1053.5,'D')]:
            with self.subTest(name=name,center=center):
                n=len(self.platform.events)
                boxes=tuple((center+270*i-100,270,center+270*i+100,310) for i in range(4))
                target=Board(1,boxes[0],name)
                with patch('tds_auto.session._holiday_header_boxes',return_value=boxes),                      patch('tds_auto.session.voting_floor',side_effect=lambda *args,**kw: kw.get('for_strafe',False) or len(self.platform.events)==n),                      patch('tds_auto.session.vote_prompt',return_value=False):
                    with self.assertRaisesRegex(StopRun,'Both verified snow margins'):
                        self.session.approach_holiday_target(target)
                self.assertEqual([e for e in self.platform.events[n:] if e[0]=='key_down'],[('key_down',key)])

    def test_holiday_board_approach_rechecks_transient_footing_without_moving(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        before=((753,270,954,310),(1023,270,1224,310),(1293,270,1494,310),(1564,270,1764,310))
        stopped=((792,270,992,310),(1048,270,1249,310),(1295,270,1495,310),(1603,270,1803,310))
        target=Board(1,stopped[0],'Dead Ahead')
        for case in ('clear','blocked','shifted'):
            with self.subTest(case=case):
                self.platform.events.clear()
                observed=0
                def headers(_):
                    nonlocal observed
                    observed+=1
                    if case=='shifted' and observed>=3:
                        return tuple((l+8,t,r+8,b) for l,t,r,b in stopped)
                    return before if observed==1 else stopped
                def floor(_,**kw):
                    return observed==1 or (case=='clear' and observed>=3)
                with patch('tds_auto.session._holiday_header_boxes',side_effect=headers),                      patch('tds_auto.session.voting_floor',side_effect=floor),                      patch('tds_auto.session.vote_prompt',side_effect=lambda *args: observed>=4),                      patch('tds_auto.session.visible_target',return_value=target):
                    if case=='clear':
                        self.assertEqual(self.session.approach_holiday_target(target)[1],target)
                        self.assertGreaterEqual(observed,4)
                    else:
                        with self.assertRaisesRegex(StopRun,'Both verified snow margins'):
                            self.session.approach_holiday_target(target)
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_clipped_initial_view_cannot_skip_the_four_board_corridor_proof(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        with patch('tds_auto.session._holiday_header_boxes',return_value=((800,270,1000,310),)*3), \
             patch('tds_auto.session.visible_target') as title:
            with self.assertRaisesRegex(StopRun,'Four physical'):
                self.session.approach_holiday_target(Board(1,(800,270,1000,310),'Dead Ahead'))
        title.assert_not_called()
        self.assertEqual(self.platform.events,[])

    def test_holiday_positioning_never_votes_from_geometry_without_a_fresh_title(self):
        from tds_auto.maps import Board
        self.state='map_vote'
        boxes=((850,270,1050,310),(1140,270,1340,310),(1430,270,1630,310),(1720,270,1920,310))
        with patch('tds_auto.session._holiday_header_boxes',return_value=boxes),patch('tds_auto.session.voting_floor',return_value=True), \
             patch('tds_auto.session.vote_prompt',return_value=True),patch('tds_auto.session.visible_target',return_value=None):
            with self.assertRaises(StopRun):
                self.session.approach_holiday_target(Board(1,boxes[0],'Dead Ahead'))
        self.assertEqual(self.platform.events,[])

    def test_holiday_inverse_exit_requires_same_session_walk_and_a_fresh_machine_prompt(self):
        self.state='map_vote'
        with self.assertRaisesRegex(StopRun,'same-session'):
            self.session.exit_holiday_vip(.3)
        self.session._holiday_vip_steps=2
        with patch('tds_auto.session._holiday_header_boxes',return_value=((0,0,100,20),)*4), \
             patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(False,.92)):
            with self.assertRaisesRegex(StopRun,'machine-return'):
                self.session.exit_holiday_vip(.3)
        self.assertEqual(self.platform.events,[])

    def test_holiday_vip_return_recognizes_two_native_left_edge_panels_only_at_machine(self):
        from tds_auto.maps import _holiday_header_boxes
        for attempt in ('006','008'):
            with self.subTest(attempt=attempt), Image.open(
                    ROOT/'tests'/ 'fixtures'/f'holiday_vip_left_edge_dec6_{attempt}_roi.png') as frame:
                self.assertEqual(len(_holiday_header_boxes(frame)),3)
                boxes=_holiday_header_boxes(frame,vip_return=True)
                self.assertEqual(len(boxes),4)
                self.assertEqual(boxes[0][0],0)
                absent=frame.copy()
                absent.paste('black',(0,240,280,315))
                self.assertEqual(len(_holiday_header_boxes(absent,vip_return=True)),3)

    def test_holiday_inverse_exit_stops_after_first_step_if_surface_is_unknown(self):
        self.state='map_vote';self.session._holiday_vip_steps=3
        with patch('tds_auto.session._holiday_header_boxes',return_value=((0,0,100,20),)*4), \
             patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(True,.96)), \
             patch('tds_auto.session.voting_floor',return_value=False):
            with self.assertRaisesRegex(StopRun,'each return step'):
                self.session.exit_holiday_vip(.45)
        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])

    def test_holiday_return_restores_camera_only_at_recorded_oblique_waypoint(self):
        from tds_auto.maps import _holiday_header_boxes,voting_floor
        def native(tag):
            with Image.open(ROOT/f'tests/fixtures/holiday_vip_waypoint_{tag}_dec6_roi.png') as source:
                frame=source.copy();frame.info['state']='map_vote';return frame
        front,oblique,blocked=(native(tag) for tag in ('frontal','oblique','return_blocked'))
        self.assertEqual(_holiday_header_boxes(oblique),_holiday_header_boxes(blocked))
        self.assertTrue(voting_floor(oblique,holiday=True,vip=True,for_strafe=True,vip_return=True))
        self.assertFalse(voting_floor(blocked,holiday=True,vip=True,for_strafe=True,vip_return=True))
        self.session._holiday_vip_steps=11;self.session._holiday_vip_view=True
        self.session._holiday_vip_turn_before=_holiday_header_boxes(front)
        self.session._holiday_vip_turn_after=_holiday_header_boxes(oblique)
        # First six inverse steps lead to the actual recorded blocked pose.
        # Saved frontal frames simulate the new stationary camera restoration;
        # they are not evidence of a newly executed native return.
        for case in ('settled','wrong_waypoint','bad_frontal_floor'):
            with self.subTest(case=case):
                self.platform.events.clear()
                missing=blocked.copy();missing.paste('black',(0,240,600,315))
                bad=front.copy();bad.paste('black',(835,680,875,735))
                frames=[oblique]*7+[missing if case=='wrong_waypoint' else blocked]+[bad if case=='bad_frontal_floor' else front]*8
                with patch.object(self.session,'capture',side_effect=frames), patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(True,.96)), patch.object(self.session.driver,'orbit') as orbit:
                    if case=='settled':
                        self.session.exit_holiday_vip(1.65)
                        orbit.assert_called_once_with(-120,0)
                        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')]*11)
                    else:
                        with self.assertRaises(StopRun):self.session.exit_holiday_vip(1.65)
                        self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')]*6)
                        if case=='wrong_waypoint':orbit.assert_not_called()
                        else:orbit.assert_called_once_with(-120,0)

    def test_holiday_inverse_exit_identifies_the_failed_gate_without_more_input(self):
        from unittest.mock import Mock
        self.session._holiday_vip_steps=1
        panel=(0,0,100,20)
        for last_state,count,expected,floor_reads in (
                ('unknown',4,'changed screen',0),
                ('map_vote',3,'3/4 physical panels',0),
                ('map_vote',4,'not both snow contacts',1)):
            with self.subTest(expected=expected):
                frames=[Image.new('RGB',(1920,991)) for _ in range(3)]
                for frame,state in zip(frames,('map_vote','map_vote',last_state)):
                    frame.info['state']=state
                self.session.capture=Mock(side_effect=frames)
                self.platform.events.clear()
                with patch('tds_auto.session._holiday_header_boxes',side_effect=[(panel,)*4,(panel,)*4,(panel,)*count]),                      patch('tds_auto.session._vip_prompt_evidence',return_value=vip_evidence(True,.96)),                      patch('tds_auto.session.voting_floor',return_value=False) as floor:
                    with self.assertRaisesRegex(StopRun,expected):
                        self.session.exit_holiday_vip(.15)
                self.assertEqual(floor.call_count,floor_reads)
                self.assertEqual([e for e in self.platform.events if e[0]=='key_down'],[('key_down','A')])
                self.assertNotIn(('left_down',),self.platform.events)

    def test_missing_board_row_stops_without_any_walk_or_vote(self):
        self.state='map_vote'
        with self.assertRaisesRegex(StopRun,'board row'):self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),24)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))
        self.assertNotIn(('left_down',),self.platform.events)

    def test_connected_header_uses_alignment_not_unbounded_camera_search(self):
        frames=[]
        for name in ['vote_spawn_connected_header','vote_spawn_row','vote_spawn_row']:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as image:frame=image.copy()
            frame.info['state']='map_vote';frames.append(frame)
        sequence=iter(frames);self.session.capture=lambda:next(sequence,frames[-1])
        self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),1)
        movement=sum(event[1] for event in self.platform.events if event[0]=='relative')
        self.assertLess(movement,0,'Visible off-centre banners require an aligning orbit, not a blind coarse search.')
        self.assertFalse(any(event[0]=='key_down' for event in self.platform.events))

    def test_late_board_row_detection_reserves_time_for_alignment_and_two_confirmations(self):
        frames=[]
        for name in ['vote_spawn_water']*22+['vote_spawn_offset','vote_spawn_row','vote_spawn_row']:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as image:frame=image.copy()
            frame.info['state']='map_vote';frames.append(frame)
        sequence=iter(frames);self.session.capture=lambda:next(sequence,frames[-1])
        self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),23)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_vote_row_is_centred_before_walking_so_the_last_board_stays_visible(self):
        frames=[]
        for name in ['vote_spawn_edge','vote_spawn_row','vote_spawn_row']:
            with Image.open(ROOT/'tests/fixtures'/f'{name}.png') as image:frame=image.copy()
            frame.info['state']='map_vote';frames.append(frame)
        sequence=iter(frames);self.session.capture=lambda:next(sequence,frames[-1])
        self.session.face_boards()
        self.assertEqual(self.platform.events.count(('right_down',)),1)
        self.assertFalse(any(e[0]=='key_down' for e in self.platform.events))

    def test_camera_confidence_can_recover_before_one_click_without_repeating_it(self):
        playback=object.__new__(Playback);playback.driver=self.driver;playback.frame=self.session.frame
        playback.expected_speed=None
        playback.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state='in_match'))
        readings=iter([None,True]);playback.camera=SimpleNamespace(check=lambda frame:next(readings,True))
        self.driver.before_click=playback.click_gate
        with patch('tds_auto.run.time.monotonic',side_effect=self.platform.now):self.driver.click(220,578)
        self.assertEqual(self.platform.events.count(('left_down',)),1)

    def test_play_again_vote_room_reselects_map_and_uses_fresh_camera_setup(self):
        calls=[]
        class Engine:
            def __init__(engine,*args,**kwargs):engine.profile=self.session.profile
            def play(engine,**kwargs):return {'status':'victory','coins':450,'full_strategy_verified':True}
        self.session.preflight=lambda:calls.append('preflight')
        self.session.choose_map=lambda:calls.append('choose_map')
        self.session.prepare_camera=lambda retained=False:calls.append(('camera',retained))
        def transition(name):
            calls.append(name)
            return 'map_vote'
        self.session.transition=transition
        with patch('tds_auto.session.Playback',Engine):result=self.session.run(matches=2)
        self.assertTrue(result['all_requested_matches_won'])
        self.assertEqual(calls,['preflight','choose_map',('camera',False),'play_again','choose_map',('camera',False)])

    def test_diagnostic_storage_failure_preserves_win_but_stops_before_replay(self):
        calls=[]
        class Engine:
            def __init__(engine,*args,**kwargs):engine.profile=self.session.profile
            def play(engine,**kwargs):return {'status':'victory','coins':450,'full_strategy_verified':True,'diagnostic_error':'PNG locked'}
        self.session.preflight=lambda:None
        self.session.choose_map=lambda:None
        self.session.prepare_camera=lambda retained=False:None
        self.session.transition=lambda name:calls.append(name) or 'map_vote'
        with patch('tds_auto.session.Playback',Engine):result=self.session.run(matches=2)
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(result['stop_kind'],'storage')
        self.assertEqual((result['wins'],result['coins_total']),(1,450))
        self.assertEqual(result['matches'][0]['status'],'victory')
        self.assertEqual(calls,[])

    def test_partial_result_banner_waits_for_controls_without_gameplay_input(self):
        from tds_auto.observer import Observer
        from tds_auto.results import ResultReader
        playback=object.__new__(Playback)
        playback.driver=self.driver;playback.output=self.path;playback.full_evidence=True
        playback.observer=Observer();playback.results=ResultReader(playback.observer)
        with Image.open(ROOT/'tests/fixtures/victory_normal_small.png') as source:pending=source.copy()
        pending.paste('black',(1008,752,1188,790))
        with Image.open(ROOT/'tests/fixtures/result_victory.png') as source:complete=source.copy()
        playback.frame=lambda:complete
        with self.assertRaises(MatchFinished) as caught:playback.finish_if_result(pending)
        self.assertEqual(caught.exception.result.status,'victory')
        self.assertEqual(caught.exception.result.coins,450)
        self.assertEqual(self.platform.events,[])

    def test_persistent_partial_result_banner_times_out_without_gameplay_input(self):
        from tds_auto.observer import Observer
        from tds_auto.results import ResultReader
        playback=object.__new__(Playback)
        playback.driver=self.driver;playback.output=self.path;playback.full_evidence=True
        playback.observer=Observer();playback.results=ResultReader(playback.observer)
        with Image.open(ROOT/'tests/fixtures/victory_normal_small.png') as source:pending=source.copy()
        pending.paste('black',(1008,752,1188,790));playback.frame=lambda:pending
        with patch('tds_auto.run.time.monotonic',side_effect=self.platform.now):
            with self.assertRaisesRegex(StopRun,'Result banner'):playback.finish_if_result(pending)
        self.assertEqual(self.platform.events,[])

    def test_native_reward_pane_raster_variant_preserves_all_four_edges(self):
        from tds_auto.run import reward_scroll_point
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v054_golden_reward_pane.png') as panel:
            frame.paste(panel,(642,515))
        self.assertEqual(reward_scroll_point(frame,('victory',0)),(850,600))
        for box in ((650,519,1007,523),(650,705,1007,711),
                    (650,540,656,690),(1002,540,1008,690)):
            with self.subTest(box=box):
                altered=frame.copy()
                altered.paste('black',box)
                self.assertIsNone(reward_scroll_point(altered,('victory',0)))
        self.assertIsNone(reward_scroll_point(frame,('defeat',0)))

    def test_native_shifted_reward_pane_requires_all_four_edges(self):
        from tds_auto.run import reward_scroll_point
        frame=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v054_golden_shifted_reward_pane.png') as panel:
            frame.paste(panel,(642,509))
        self.assertEqual(reward_scroll_point(frame,('victory',-6)),(850,594))
        for box in ((646,512,1008,517),(646,700,1008,705),
                    (648,534,655,685),(1002,534,1008,685)):
            with self.subTest(box=box):
                altered=frame.copy()
                altered.paste('black',box)
                self.assertIsNone(reward_scroll_point(altered,('victory',-6)))
        self.assertIsNone(reward_scroll_point(frame,('defeat',-6)))

    def test_golden_clipped_reward_scroll_needs_same_pane_and_agreeing_readbacks(self):
        from dataclasses import replace
        from tds_auto.observer import Observer
        from tds_auto.results import ResultReader

        clipped=Image.new('RGB',(1920,991))
        with Image.open(ROOT/'tests/fixtures/v052_golden_clipped_coin.png') as panel:
            clipped.paste(panel,(625,330))
        no_pane=clipped.copy()
        no_pane.paste('black',(649,520,1006,710))
        no_control=clipped.copy()
        no_control.paste('black',(969,733,1240,802))
        shifted=Image.new('RGB',clipped.size)
        shifted.paste(clipped,(0,6))
        revealed=shifted.copy()
        with Image.open(ROOT/'tests/fixtures/v052_golden_overlay.png') as panel:
            revealed.paste(panel.crop((25,190,385,380)),(650,526))
        self.assertEqual(ResultReader().read(revealed),GameResult('victory','Dead Ahead','Easy',20,454,450))
        changed_amount=revealed.copy()
        changed_metadata=shifted.copy()

        for name,start,hover,reads,wheel,coins,moved in (
            ('revealed',shifted,shifted,(revealed,revealed),3,450,True),
            ('readable',revealed,revealed,(),0,450,False),
            ('missing pane',no_pane,no_pane,(),0,None,False),
            ('pane disappeared',clipped,no_pane,(),0,None,True),
            ('control disappeared',clipped,no_control,(),0,None,True),
            ('metadata changed',shifted,changed_metadata,(),0,None,True),
            ('scroll had no effect',shifted,shifted,(shifted,shifted),3,None,True),
            ('conflicting amount',shifted,shifted,(revealed,changed_amount),3,None,True),
        ):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                platform=FakeOS()
                playback=Playback.__new__(Playback)
                playback.driver=GuardedInput(platform.window,platform)
                playback.observer=Observer()
                playback.results=ResultReader(playback.observer)
                playback.output=Path(tmp)
                playback.full_evidence=False
                frames=iter((start,hover,*reads))
                playback.frame=lambda:next(frames)
                real_read=playback.results.read

                def read(frame):
                    if frame is changed_amount:
                        return replace(real_read(frame),coins=451)
                    if frame is changed_metadata:
                        return replace(real_read(frame),duration_seconds=455)
                    return real_read(frame)

                playback.results.read=read
                with patch('tds_auto.run.time.monotonic',side_effect=platform.now):
                    with self.assertRaises(MatchFinished) as caught:
                        playback.finish_if_result(start)
                self.assertEqual(caught.exception.result.coins,coins)
                self.assertEqual(platform.events.count(('wheel',-120)),wheel)
                if moved:
                    offset=0 if start is clipped else 6
                    self.assertEqual(platform.events[:1],[('move',850,platform.window.y+600+offset)])
                else:
                    self.assertEqual(platform.events,[])
                self.assertNotIn(('left_down',),platform.events)
                self.assertTrue((playback.output/'final.png').is_file())
                if wheel:
                    self.assertTrue((playback.output/'reward_before_scroll.png').is_file())

    def test_obscured_vote_is_reobserved_from_one_clearer_position_without_revoting(self):
        from tds_auto.maps import Board
        target=Board(1,(750,250,990,282),'Dead Ahead')
        self.state='map_vote';self.session.allowed={'map_vote'}
        for final_count in (1,0):
            with self.subTest(final_count=final_count):
                self.platform.events.clear()
                frame=self.session.frame()
                with patch.object(self.session,'approach_target',return_value=(frame,target)), \
                     patch('tds_auto.session.visible_target',return_value=target), \
                     patch.object(self.session,'vote_count',side_effect=[None,final_count]), \
                     patch('tds_auto.session.voting_floor',return_value=True), \
                     patch.object(self.session,'wait_state'):
                    if final_count==1:self.session.vote_target(target)
                    else:
                        with self.assertRaisesRegex(StopRun,'one solo vote'):self.session.vote_target(target)
                self.assertEqual(self.platform.events.count(('key_down','E')),1)
                self.assertEqual(self.platform.events.count(('key_down','D')),1)
                self.assertEqual(self.platform.events.count(('left_down',)),int(final_count==1))

    def test_file_stop_during_startup_countdown_sends_no_game_input(self):
        from tds_auto.session import main
        output=self.path/'cancelled_start'
        def stop_requested():
            (output/'stop').touch()
            return False
        platform=SimpleNamespace(stop_requested=stop_requested,close=lambda:None)
        with patch('tds_auto.session.WindowsOS',return_value=platform), \
             patch('tds_auto.session.locate_roblox') as locate:
            self.assertEqual(main(['start','--confirm-start','--startup-delay','1','--output',str(output)]),2)
        locate.assert_not_called()

    def test_ready_can_take_thirty_seconds_to_start_without_another_click(self):
        from tds_auto.recording import LatestFrame
        from tds_auto.resources import Hud
        from tds_auto.match import Snapshot
        from tds_auto.run import Progress
        from tds_auto.strategy import Step
        playback=object.__new__(Playback)
        playback.speed_activation=None
        playback.speed_status=None
        playback.expected_speed=None
        playback.driver=self.driver;playback.window=self.driver.expected
        playback.profile={'slot':1,'dpi':120,'strategy_sha256':'test'}
        playback.strategy=SimpleNamespace(steps=())
        playback.output=self.path;playback.full_evidence=False
        playback.recording=LatestFrame(self.path/'latest.png')
        playback.camera=SimpleNamespace(bind=lambda f:True,check=lambda f:True,map_point=lambda p:p)
        playback.finish_if_result=lambda frame:playback.observer.observe(frame).state
        playback.frame=lambda:Image.new('RGB',(1920,991))
        playback.save_evidence=lambda *args:None
        playback.notify=lambda *args:None;playback.pause=lambda *args:None
        playback.observer=SimpleNamespace(observe=lambda f:SimpleNamespace(state='in_match' if self.platform.clock>=30 else 'match_ready'))
        playback.hud=SimpleNamespace(read=lambda f:Hud(1000,0,'Scout',0,150,1 if self.platform.clock>=30 else None))
        playback.read=lambda:Snapshot('match_ready',Hud(1000,0,'Scout',0,150,None),True)
        self.driver.before_click=None
        def sequence(strategy,runner,progress,mapper,operations,before,checkpoint):
            before(Step('UpgradeTower',(1,)),Progress(2,0,{}))
        with patch('tds_auto.run.run_sequence',side_effect=sequence), \
             patch('tds_auto.run.time.monotonic',side_effect=self.platform.now):
            result=playback.play(start_waves=True)
        self.assertEqual(result['status'],'operation_limit_reached')
        self.assertGreaterEqual(self.platform.clock,30)
        self.assertEqual(self.platform.events.count(('left_down',)),1)

if __name__=='__main__':unittest.main()
