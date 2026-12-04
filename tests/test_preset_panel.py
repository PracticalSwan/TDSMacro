import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from tds_auto.control import StopRun
from tds_auto.resources import LocalOCR
from tds_auto import preset_panel as panel


class World:
    def __init__(self):
        self.query='golden scout'
        self.name='golden scout'
        self.action='apply'
        self.clock=0
        self.before_click=lambda:None
        self.events=[]
        self.stopped=False
        self.unresolved=False
        self.changed=False
        self.fail_clear=False
        self.post_delay=0
        self.after_click=False
        self.search_jitter=False
        self.reads=0
        self.change_button=False
        self.button_shift=0
        self.pending_queries=[]
        self.caret_at_apply=False

    def check(self):
        if self.stopped:raise StopRun('Stop.',kind='user_stop')

    def read(self):
        self.check()
        self.reads+=1
        action=self.action
        if self.after_click:
            if self.post_delay:self.post_delay-=1
            elif not self.unresolved:action='equipped'
        point=(1145,394) if action=='equipped' else (1154+self.button_shift,394)
        row=panel.PresetRow(self.name,action,point,(1160,450))
        query=self.pending_queries.pop(0) if self.pending_queries else self.query
        return panel.PanelRead(query,(1062+(6 if self.search_jitter and self.reads%2 else 0),317),row)

    def wait(self,seconds):self.check();self.clock+=seconds
    def move(self,*point):self.check();self.events.append(('move',point))
    def key(self,key,seconds):
        self.check();self.events.append(('key',key))
        if key=='BACKSPACE' and not self.fail_clear:self.query=''
    def select_all(self):self.check();self.events.append(('select_all',))
    def text(self,text):self.check();self.events.append(('text',text));self.query=text
    def click(self,*point):
        self.check()
        if self.changed and point[1]==394:self.name='different preset'
        if self.change_button and point[1]==394:self.button_shift=6
        if self.caret_at_apply and point[1]==394:
            self.pending_queries=[self.query+'l',self.query,self.query]
        if self.before_click:self.before_click()
        self.check();self.events.append(('click',point))
        if point[1]==394:self.after_click=True


class PresetPanelTests(unittest.TestCase):
    def make(self,**changes):
        world=World()
        for key,value in changes.items():setattr(world,key,value)
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        session=SimpleNamespace(driver=world,now=lambda:world.clock)
        target=panel.PresetPanel(session,Path(temp.name)/'presets.jsonl')
        target._read=world.read
        return world,target

    def test_native_filtered_name_query_and_controls_share_one_row(self):
        root=Path(__file__).resolve().parent
        with Image.open(root/'fixtures/preset_filtered_golden_native_roi.png') as frame:
            observed=panel.read_panel(frame,LocalOCR())
            self.assertEqual(observed.query,'golden scout')
            self.assertEqual(observed.row,panel.PresetRow('golden scout','apply',(1154,394),(1160,450)))
            caret=frame.copy()
            with Image.open(root/'fixtures/preset_search_caret_native_roi.png') as query:
                caret.paste(query,panel.SEARCH[:2])
            self.assertEqual(panel.read_panel(caret,LocalOCR()).query,'golden scout')
            with Image.open(root/'fixtures/preset_search_hardcore_caret_native_roi.png') as query:
                caret.paste(query,panel.SEARCH[:2])
            # A shorter caret fails the existing mask; never repair its text.
            self.assertEqual(panel.read_panel(caret,LocalOCR()).query,'hardcore gemsl')
            empty=frame.copy()
            with Image.open(root/'fixtures/preset_search_empty_native_roi.png') as query:
                empty.paste(query,panel.SEARCH[:2])
            self.assertEqual(panel.read_panel(empty,LocalOCR()).query,'')
            # A second named/action/Edit row makes selection non-unique.
            duplicate=frame.copy()
            for box in ((690,345,1040,480),(1120,345,1230,480)):
                duplicate.paste(frame.crop(box),(box[0],box[1]+140))
            self.assertIsNone(panel.read_panel(duplicate,LocalOCR()).row)
            missing=frame.copy();missing.paste('black',panel.NAMES)
            self.assertIsNone(panel.read_panel(missing,LocalOCR()).row)
            missing.paste('black',panel.HEADING)
            with self.assertRaises(StopRun):panel.read_panel(missing,LocalOCR())

    def test_one_apply_waits_for_two_equipped_reads_at_the_new_caption_center(self):
        world,target=self.make(post_delay=2)
        previous=world.before_click
        self.assertEqual(target.apply('golden scout'),'applied')
        self.assertEqual([event for event in world.events if event[0]=='click'],[('click',(1154,394))])
        self.assertIs(world.before_click,previous)
        self.assertGreaterEqual(world.clock,.6)

    def test_open_waits_for_two_positive_heading_frames_without_reclicking(self):
        world,target=self.make()
        target.session.frame=lambda **kwargs:object()
        target.session.ocr=object()
        target.session.observer=SimpleNamespace(observe=lambda frame:SimpleNamespace(state='inventory_list'))
        with patch.object(panel,'exact_caption_point',return_value=(960,190)), \
             patch.object(panel,'_heading_visible',side_effect=[False,True,True]):
            target.open()
        self.assertEqual([event for event in world.events if event[0]=='click'],[('click',(960,190))])

    def test_already_equipped_still_requires_fresh_named_reads_without_apply(self):
        world,target=self.make(action='equipped')
        self.assertEqual(target.apply('golden scout'),'already_equipped')
        self.assertEqual(world.events,[])

    def test_query_change_uses_end_before_select_all_and_visible_clear_before_typing(self):
        world,target=self.make(query='hardcore gems')
        target.apply('golden scout')
        self.assertLess(world.events.index(('key','END')),world.events.index(('select_all',)))
        self.assertLess(world.events.index(('key','BACKSPACE')),world.events.index(('text','golden scout')))

    def test_placeholder_brackets_may_move_text_center_inside_the_same_verified_field(self):
        world,target=self.make(query='hardcore gems',search_jitter=True)
        self.assertEqual(target.apply('golden scout'),'applied')
        self.assertEqual(sum(event[0]=='text' for event in world.events),1)

    def test_blinking_query_at_actual_apply_waits_for_literal_reads_without_reclicking(self):
        world,target=self.make(caret_at_apply=True)
        self.assertEqual(target.apply('golden scout'),'applied')
        self.assertEqual([event for event in world.events if event[0]=='click'],[('click',(1154,394))])

    def test_initial_query_transition_is_passive_until_two_matching_reads(self):
        world,target=self.make(pending_queries=['golden scout','golden scoutl','golden scout','golden scout'])
        self.assertEqual(target.apply('golden scout'),'applied')
        self.assertFalse(any(event[0]=='text' for event in world.events))

    def test_failed_clear_sends_no_text_or_apply(self):
        world,target=self.make(query='hardcore gems',fail_clear=True)
        with self.assertRaises(StopRun):target.apply('golden scout')
        self.assertFalse(any(event[0]=='text' or event==('click',(1154,394)) for event in world.events))

    def test_changed_name_at_actual_click_sends_no_apply_and_restores_gate(self):
        for changes in ({'changed':True},{'change_button':True}):
            world,target=self.make(**changes)
            previous=world.before_click
            with self.subTest(changes=changes),self.assertRaises(StopRun):target.apply('golden scout')
            self.assertEqual(world.events,[])
            self.assertIs(world.before_click,previous)

    def test_unresolved_apply_is_never_repeated(self):
        world,target=self.make(unresolved=True)
        with self.assertRaises(StopRun):target.apply('golden scout')
        self.assertEqual([event for event in world.events if event[0]=='click'],[('click',(1154,394))])
        self.assertLessEqual(world.clock,5.400001)
        before=list(world.events)
        with self.assertRaises(StopRun):target.apply('golden scout')
        self.assertEqual(world.events,before)
        self.assertIn('preset_selection_stopped',target.journal.read_text(encoding='utf-8'))

    def test_native_close_requires_the_complete_positioned_control(self):
        with Image.open(panel.ROOT/'assets/ui_2191/loadouts_close_hover.png') as crop:
            frame=Image.new('RGB',(1920,991));frame.paste(crop,panel.CLOSE[:2])
            self.assertTrue(panel._close_visible(frame))
            shifted=Image.new('RGB',(1920,991));shifted.paste(crop,(panel.CLOSE[0]+4,panel.CLOSE[1]))
            self.assertFalse(panel._close_visible(shifted))
            self.assertFalse(panel._close_visible(Image.new('RGB',(1920,991))))

    def test_changed_close_at_actual_click_blocks_input(self):
        world,target=self.make()
        target.session.frame=lambda **kwargs:object()
        target.session.ocr=object()
        with patch.object(panel,'_heading_visible',return_value=True), \
             patch.object(panel,'_close_visible',side_effect=[True,True,False]):
            with self.assertRaises(StopRun):target.close()
        self.assertFalse(any(event[0]=='click' for event in world.events))

    def test_wrong_exact_name_and_unsupported_input_stop_before_mutation(self):
        for changes,name in (({'name':'golden: scout'},'golden scout'),({},'golden 10'),({},'search')):
            world,target=self.make(**changes)
            with self.subTest(name=name),self.assertRaises(StopRun):target.apply(name)
            self.assertEqual(world.events,[])

    def test_cancellation_and_storage_failure_prevent_apply(self):
        world,target=self.make(stopped=True)
        with self.assertRaises(StopRun) as caught:target.apply('golden scout')
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertEqual(world.events,[])
        world,target=self.make()
        with patch.object(panel,'append_jsonl',side_effect=OSError('full')):
            with self.assertRaises(StopRun) as caught:target.apply('golden scout')
        self.assertEqual(caught.exception.kind,'storage')
        self.assertEqual(world.events,[])


if __name__=='__main__':unittest.main()
