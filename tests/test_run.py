import sys
import unittest
import tempfile
from unittest.mock import patch
from PIL import Image
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tds_auto import run as run_module
from tds_auto.run import Playback,load_golden_profile
from tds_auto.registry import GOLDEN_SCOUT_PROFILE
from tds_auto.results import GameResult
from tds_auto.strategy import Step
from tds_auto.resources import Hud
from tds_auto.control import StopRun
try:
    from tds_auto.run import Progress,run_sequence
except ImportError:
    Progress=None


class GameBoundary:
    def __init__(self,fail=False):
        self.commands=[]
        self.fail=fail
    def place(self,point,slot,count,*,tower_id):
        self.commands.append(('place',point,slot,count,tower_id))
        return Hud(500,count+1,'Scout',0,150,1)
    def upgrade(self,point,level,count,*,tower_id):
        if self.fail:
            raise StopRun('unconfirmed')
        self.commands.append(('upgrade',point,level,count,tower_id))
        return Hud(350,count,'Scout',level+1,600,1)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Progress,'ordered single-match coordinator is not implemented')
        self.strategy=SimpleNamespace(steps=(Step('SpawnTower',(855,330,2,1)),Step('UpgradeTower',(1,)),Step('SpawnTower',(1020,330,2,2))))

    def test_operations_keep_order_and_use_adjusted_points(self):
        game=GameBoundary(); progress=Progress()
        run_sequence(self.strategy,game,progress,lambda p:(p[0]+5,p[1]-4),3)
        self.assertEqual(game.commands,[('place',(860,326),2,0,1),('upgrade',(860,326),0,1,1),('place',(1025,326),2,1,2)])
        self.assertEqual((progress.next_step,progress.count,progress.levels),(3,2,{1:1,2:0}))

    def test_unconfirmed_action_does_not_advance_saved_progress(self):
        game=GameBoundary(fail=True); progress=Progress()
        with self.assertRaises(StopRun):
            run_sequence(self.strategy,game,progress,lambda p:p,3)
        self.assertEqual((progress.next_step,progress.count,progress.levels),(1,1,{1:0}))

    def test_operation_limit_does_not_silently_loop(self):
        game=GameBoundary(); progress=Progress()
        run_sequence(self.strategy,game,progress,lambda p:p,1)
        self.assertEqual(progress.next_step,1)
        self.assertEqual(len(game.commands),1)

    def test_confirmed_maxed_noop_advances_step_but_not_level(self):
        game=GameBoundary()
        game.upgrade=lambda p,l,c,**kwargs: Hud(1000,c,'Scout',4,None,16,False,True)
        progress=Progress(1,1,{1:4})
        run_sequence(self.strategy,game,progress,lambda p:p,1)
        self.assertEqual((progress.next_step,progress.levels),(2,{1:4}))

    def test_unconfirmed_noop_does_not_advance(self):
        game=GameBoundary()
        game.upgrade=lambda p,l,c,**kwargs: Hud(1000,c,'Scout',l,600,16)
        progress=Progress(1,1,{1:1})
        with self.assertRaises(StopRun):run_sequence(self.strategy,game,progress,lambda p:p,1)
        self.assertEqual(progress.next_step,1)

    def test_resume_progress_must_match_the_exact_source_prefix(self):
        from tds_auto.run import validate_progress
        validate_progress(self.strategy,Progress(2,1,{1:1}))
        for progress in (Progress(2,1,{1:4}),Progress(1,1,{2:0}),Progress(0,1,{1:0}),Progress(99,0,{})):
            with self.assertRaises(StopRun):
                validate_progress(self.strategy,progress)

    def speed_playback(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)
        playback=Playback.__new__(Playback)
        playback.expected_speed=None
        playback.speed_status=None
        playback.driver=SimpleNamespace(before_click=None,check=lambda:None,
                                        wait=lambda seconds:None,move=lambda x,y:None)
        playback.window=SimpleNamespace(dpi=120,pid=12345)
        playback.profile={'slot':1,'dpi':120,'strategy_sha256':'test'}
        _,playback.strategy=load_golden_profile(ROOT/GOLDEN_SCOUT_PROFILE)
        playback.output=self.path
        playback.full_evidence=False
        playback.recording=SimpleNamespace(flush=lambda:None)
        playback.frame=lambda:Image.new('RGB',(1920,991))
        playback.save_evidence=lambda image,name:None
        view={'state':'in_match'}
        playback.observer=SimpleNamespace(
            observe=lambda f:SimpleNamespace(state=view['state']))
        playback.hud=SimpleNamespace(read=lambda f:Hud(500,0,None,None,None,1))
        playback.camera=SimpleNamespace(bind=lambda f:True,map_point=lambda p:p,
                                        check=lambda f:True)
        playback.pause=lambda read:None
        playback.notify=lambda data:None
        def read():
            return playback.finish_if_result(playback.frame())
        playback.read=read
        playback.results=SimpleNamespace(read=lambda f:GameResult(
            'victory','Dead Ahead','Easy',20,464,450))
        return playback,view

    def test_ticket_activation_is_deferred_until_the_complete_strategy_final_wait(self):
        playback,view=self.speed_playback()
        playback.speed_activation=None
        speed_reads=[];callback_states=[]
        def read_speed(frame):
            speed_reads.append(frame)
            return 1 if len(speed_reads)==1 else 2
        def activate(current):
            self.assertEqual(current.completed_actions,50)
            callback_states.append((len(speed_reads),view['state']))
            view['state']='victory'
            return 2
        playback.speed_activation=activate
        playback.speed_status=lambda actual=None: {'requested':True,'actual_speed':actual or 2,
                                                   'confirmed_uses':0,'state':'pending_balance'}
        progress=Progress()

        def sequence(strategy,runner,active,map_point,operations,before,checkpoint):
            before(strategy.steps[0],progress)
            core=Progress(32,8,{tower:3 for tower in range(1,9)})
            before(strategy.steps[0],core)
            self.assertEqual(callback_states,[],'No ticket is spent before final wait.')
            active.next_step=len(strategy.steps)
            active.count=10
            active.levels={tower:4 for tower in range(1,11)}
            checkpoint(active)

        with patch.object(run_module,'run_sequence',side_effect=sequence), \
             patch.object(run_module,'read_normal_speed',return_value=True), \
             patch.object(run_module,'read_golden_speed',side_effect=read_speed):
            result=playback.play(start_waves=True,wait_result=True)

        self.assertEqual(callback_states,[(1,'in_match')])
        self.assertEqual((playback.expected_speed,result['speed_scale']),(2,2))
        self.assertEqual(result['status'],'victory',result)
        self.assertTrue(result['full_strategy_verified'])
        self.assertEqual(result['progress']['next_step'],50)
        import json
        self.assertEqual(result['time_scale']['state'],'pending_balance')
        self.assertEqual(json.loads((self.path/'result.json').read_text(encoding='utf-8'))['time_scale'],
                         result['time_scale'])

    def test_confirmed_result_before_final_wait_never_activates_a_ticket(self):
        playback,view=self.speed_playback()
        playback.speed_activation=lambda current:self.fail('Result receipt precluded activation.')
        progress=Progress()

        def sequence(strategy,runner,active,map_point,operations,before,checkpoint):
            view['state']='victory'
            active.next_step=len(strategy.steps)
            active.count=10
            active.levels={tower:4 for tower in range(1,11)}

        with patch.object(run_module,'run_sequence',side_effect=sequence), \
             patch.object(run_module,'read_normal_speed',return_value=True), \
             patch.object(run_module,'read_golden_speed',return_value=1):
            result=playback.play(wait_result=True)

        self.assertEqual((playback.expected_speed,result['speed_scale']),(1,1))
        self.assertEqual(result['status'],'victory',result)
        self.assertTrue(result['full_strategy_verified'])
