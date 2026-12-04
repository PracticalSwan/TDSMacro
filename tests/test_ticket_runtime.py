"""Real ticket journals around a fake native UI; no desktop or hotkeys."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tds_auto.control import StopRun
from tds_auto.ticket_runtime import GoldenTickets,SPEED_POINT
from tds_auto.time_scale import TicketPrompt


class TicketWorld:
    def __init__(self,balance=5):
        self.balance=balance
        self.speed=1
        self.unlocked=False
        self.dialog=False
        self.confirmations=0
        self.clicks=[]
        self.before_click=None
        self.before_confirm=None
        self.fail_context=None

    def wait(self,_):pass

    def click(self,*point):
        if point==(100,100) and self.before_confirm:self.before_confirm()
        if self.before_click:self.before_click()
        self.clicks.append(point)
        if point==SPEED_POINT:
            if not self.unlocked:self.dialog=True
            else:self.speed={1:1.5,1.5:2}[self.speed]
        elif point==(100,200):self.dialog=False
        elif point==(100,100):
            self.confirmations+=1
            self.balance-=1
            self.dialog=False
            self.unlocked=True
        else:raise AssertionError(point)

    def context(self,playback,speed,unlocked,*,settle_only=False):
        if self.fail_context:self.fail_context(speed,unlocked)
        if self.dialog or self.speed!=speed or self.unlocked is not unlocked:
            raise StopRun('changed native context',kind='setup')
        return self

    def prompt(self,frame,ocr):
        return TicketPrompt(self.balance,(100,100),(100,200)) if self.dialog else None

    def replay(self):
        self.speed,self.unlocked,self.dialog=1,False,False


class TicketRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)
        self.world=TicketWorld()
        self.runtime=GoldenTickets(state_dir=self.path/'settings')
        for target,value in (
                ('tds_auto.ticket_runtime.GoldenTickets._context',self.world.context),
                ('tds_auto.ticket_runtime.read_ticket_prompt',self.world.prompt),
                ('tds_auto.ticket_runtime.read_golden_speed',lambda frame:self.world.speed)):
            active=patch(target,side_effect=value);active.start();self.addCleanup(active.stop)

    def playback(self,name,actions=50):
        output=self.path/name;output.mkdir()
        return SimpleNamespace(driver=self.world,output=output,completed_actions=actions,
            frame=lambda:self.world,hud=SimpleNamespace(ocr=object()),save_evidence=lambda *args:None)

    def test_two_matches_settle_each_exact_debit_and_terminal_prompt_never_spends(self):
        previous=lambda:None;self.world.before_click=previous
        self.assertEqual(self.runtime.activate(self.playback('first'),'first'),2)
        self.assertEqual((self.world.confirmations,self.runtime.confirmed_uses),(1,0))
        self.assertTrue(self.runtime.fence.is_file())
        self.world.replay()
        self.assertEqual(self.runtime.activate(self.playback('second'),'second'),2)
        self.assertEqual((self.world.confirmations,self.runtime.confirmed_uses),(2,1))
        self.world.replay()
        self.assertEqual(self.runtime.activate(self.playback('terminal',0),'terminal',settle_only=True),1)
        self.assertEqual((self.world.confirmations,self.runtime.confirmed_uses),(2,2))
        self.assertFalse(self.runtime.fence.exists())
        self.assertIs(self.world.before_click,previous)
        for name in ('first','second'):
            rows=[json.loads(line) for line in (self.path/name/f'ticket_{name}.jsonl').read_text().splitlines()]
            self.assertEqual([row['event'] for row in rows],['before_input','speed_verified','balance_settled'])

    def test_new_engine_restores_pending_debit_and_settles_without_another_ticket(self):
        self.runtime.activate(self.playback('first'),'first')
        restored=GoldenTickets(state_dir=self.path/'settings')
        self.assertEqual(restored.pending.match_id,'first')
        self.assertIsNone(restored.actual_speed,'A prior speed proof is not a fresh-client speed.')
        self.world.replay()
        restored.activate(self.playback('settle',0),'settle',settle_only=True)
        self.assertEqual((self.world.confirmations,restored.confirmed_uses,restored.actual_speed),(1,1,1))
        self.assertFalse(restored.fence.exists())

    def test_crash_between_settled_journal_and_fence_clear_restores_confirmed_use(self):
        self.runtime.activate(self.playback('first'),'first');self.world.replay()
        with patch.object(self.runtime,'_clear_fence',side_effect=OSError('locked marker')):
            with self.assertRaises(StopRun):
                self.runtime.activate(self.playback('settle',0),'settle',settle_only=True)
        restored=GoldenTickets(state_dir=self.path/'settings')
        self.assertEqual(restored.confirmed_uses,1)
        self.assertIsNone(restored.pending)
        self.assertFalse(restored.fence.exists())
        self.assertEqual(self.world.confirmations,1)

    def test_interrupted_consumption_is_not_retried_in_this_or_a_new_engine(self):
        def interrupt(speed,unlocked):
            if unlocked:raise StopRun('F8',kind='user_stop')
        self.world.fail_context=interrupt
        with self.assertRaises(StopRun) as caught:
            self.runtime.activate(self.playback('first'),'first')
        self.assertEqual(caught.exception.kind,'user_stop')
        self.assertEqual(self.world.confirmations,1)
        with self.assertRaises(StopRun):GoldenTickets(state_dir=self.path/'settings')
        clicks=len(self.world.clicks)
        with self.assertRaises(StopRun):self.runtime.activate(self.playback('other'),'other')
        self.assertEqual(len(self.world.clicks),clicks)

    def test_changed_prompt_or_fence_at_confirm_prevents_the_actual_consumption(self):
        self.world.before_confirm=lambda:setattr(self.world,'balance',6)
        with self.assertRaises(StopRun):self.runtime.activate(self.playback('first'),'first')
        self.assertEqual(self.world.confirmations,0)
        self.assertNotIn((100,100),self.world.clicks)

    def test_changed_fence_at_confirm_prevents_input_and_survives_restart(self):
        self.world.before_confirm=lambda:self.runtime.fence.write_text('changed',encoding='utf-8')
        with self.assertRaises(StopRun) as caught:
            self.runtime.activate(self.playback('first'),'first')
        self.assertEqual(caught.exception.kind,'storage')
        self.assertEqual(self.world.confirmations,0)
        with self.assertRaises(StopRun):GoldenTickets(state_dir=self.path/'settings')

    def test_zero_tickets_cancel_to_verified_one_x_without_a_reservation(self):
        self.world.balance=0
        self.assertEqual(self.runtime.activate(self.playback('first'),'first'),1)
        self.assertEqual((self.runtime.state,self.world.confirmations),('unavailable',0))
        self.assertFalse(self.runtime.fence.exists())
        self.assertFalse(list(self.path.rglob('ticket_*.jsonl')))
        clicks=len(self.world.clicks)
        with self.assertRaises(StopRun):self.runtime.activate(self.playback('duplicate'),'first')
        self.assertEqual(len(self.world.clicks),clicks)

    def test_missing_final_action_or_failed_durable_reservation_never_confirms(self):
        with self.assertRaises(StopRun):self.runtime.activate(self.playback('partial',49),'partial')
        self.assertEqual(self.world.clicks,[])
        with patch('tds_auto.time_scale.os.fsync',side_effect=OSError('disk error')):
            with self.assertRaises(StopRun):self.runtime.activate(self.playback('first'),'first')
        self.assertEqual(self.world.confirmations,0)


if __name__=='__main__':unittest.main()
