"""Controller/hotkey contracts; never start or send input to Roblox."""
import ctypes
from ctypes import wintypes
import json
import queue
from pathlib import Path
import sys
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tds_auto.app import (
    Controller,
    Hotkeys,
    STRATEGIES,
    dashboard_summary,
    preflight_roblox_start,
    run_control_states,
    status_text,
)
from tds_auto.phase1 import RobloxWindowUnavailable, Window
from unittest.mock import patch


class Worker:
    def __init__(self): self.code=None
    def poll(self): return self.code


class AppTests(unittest.TestCase):
    def test_ticket_request_is_bound_to_golden_snapshot_and_checks_qualification_before_focus(self):
        from tds_auto.registry import STRATEGY_PROFILES
        from tds_auto.run_config import load_worker_config,worker_config_path
        golden=STRATEGY_PROFILES['golden_scout_ten'].label
        hardcore=STRATEGY_PROFILES['hardcore_gems_three'].label
        with self.assertRaises(ValueError):self.controller.start(hardcore,use_time_scale_tickets=True)
        with self.assertRaisesRegex(ValueError,'natively qualified'):
            self.controller.start(golden,use_time_scale_tickets=True)
        self.assertEqual(self.events,[])
        with patch('tds_auto.time_scale.GOLDEN_TICKETS_QUALIFIED',True):
            self.assertTrue(self.controller.start(golden,use_time_scale_tickets=True))
            command=self.commands[0]
            digest=command[command.index('--run-config-sha256')+1]
            config,_=load_worker_config(worker_config_path(self.controller.output),digest)
        self.assertTrue(config.legs[0].use_time_scale_tickets)

    def test_ticket_readout_distinguishes_speed_from_confirmed_debits(self):
        from tds_auto.app import ticket_status_text
        text=ticket_status_text({'time_scale':{'requested':True,'actual_speed':2,
            'confirmed_uses':0,'state':'pending_balance','pending_match':'first'}})
        self.assertIn('actual 2×',text)
        self.assertIn('0 confirmed',text)
        self.assertIn('debit pending',text)
        self.assertIn('off · debit pending',ticket_status_text({'time_scale':{
            'requested':False,'pending_match':'previous'}}))
        self.assertIn('unverified',ticket_status_text({'time_scale':{
            'requested':True,'actual_speed':None,'confirmed_uses':1,'state':'uncertain'}}))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.commands=[]
        self.events=[]
        self.preflight_cancelled=None
        self.preflight_allow_recovery=None
        self.preflight_window=Window(101,202,0,29,1920,991,120,True)
        self.child=Worker()
        def launch(command,**kwargs):
            self.commands.append(command)
            self.events.append('launch')
            return self.child
        def preflight(cancelled=None,allow_recovery=False):
            self.events.append('preflight')
            self.preflight_cancelled=cancelled
            self.preflight_allow_recovery=allow_recovery
            if cancelled is not None and cancelled():
                raise RuntimeError('Roblox focus preflight cancelled.')
            return self.preflight_window
        self.controller=Controller(self.root,launch,preflight=preflight)

    def test_preset_binding_draft_remains_blocked_at_the_worker_gate(self):
        from tds_auto.registry import STRATEGY_PROFILES
        from tds_auto.run_config import LegConfig, RunConfig, resolve_worker_profile

        golden=STRATEGY_PROFILES['golden_scout_ten']
        hardcore=STRATEGY_PROFILES['hardcore_gems_three']
        preset='owner exact preset'
        valid=RunConfig('rotation',(
            LegConfig(golden.key,golden.revision,successful_runs=2),
                LegConfig(hardcore.key,hardcore.revision,preset_name=preset,objective='gems'),
        ),repeat=True,manual_loadout_changes=True)
        self.assertEqual(valid.legs[1].preset_name,preset)
        with self.assertRaisesRegex(ValueError,'Preset switching requires positive lobby verification'):
            resolve_worker_profile(valid)

        with self.assertRaises(ValueError):
            LegConfig(golden.key,golden.revision,preset_name='x'*65)

    def test_engine_enables_native_fault_logging_before_dispatch(self):
        from tds_auto.app import main
        calls=[]
        with patch('faulthandler.enable',side_effect=lambda **kw:calls.append(('fault_logging',kw))), \
             patch('tds_auto.session.main',side_effect=lambda args:calls.append(('engine',args)) or 0):
            self.assertEqual(main(['--engine','start','--output',str(self.root/'test-run')]),0)
        self.assertEqual([c[0] for c in calls],['fault_logging','engine'])
        self.assertIs(calls[0][1]['file'],sys.stderr)
        self.assertTrue(calls[0][1]['all_threads'])

    def test_frozen_engine_uses_its_private_log_even_with_non_null_broken_console_streams(self):
        from tds_auto.app import main

        class BrokenStream:
            def write(self,text):raise OSError(22,'Invalid argument')
            def flush(self):raise OSError(22,'Invalid argument')

        output=self.root/'direct-engine'
        opened=[]
        def engine(args):
            opened.append(sys.stdout)
            self.assertIs(sys.stdout,sys.stderr)
            print('engine dispatched',flush=True)
            return 0
        try:
            with patch.object(sys,'frozen',True,create=True), \
                    patch.object(sys,'stdout',BrokenStream()), \
                    patch.object(sys,'stderr',BrokenStream()), \
                    patch('faulthandler.enable'),patch('tds_auto.session.main',side_effect=engine):
                self.assertEqual(main(['--engine','start','--output',str(output)]),0)
        finally:
            for stream in opened:
                if not isinstance(stream,BrokenStream):stream.close()
        self.assertEqual((self.root/'direct-engine.log').read_text(encoding='utf-8'),'engine dispatched\n')

    def test_refresh_button_hover_and_keyboard_focus_without_tk(self):
        from tds_auto.app import App
        class Button:
            def __init__(self):
                self.state='normal'
                self.events={}
                self.color=None
            def bind(self,tag,callback):self.events[tag]=callback
            def cget(self,key):return self.state
            def configure(self,**kwargs):self.color=kwargs.get('bg')
        button=Button()
        App._button_hover(button,'base','hover')
        button.events['<Enter>'](None)
        self.assertEqual(button.color,'hover')
        button.events['<Leave>'](None)
        self.assertEqual(button.color,'base')
        button.events['<FocusIn>'](None)
        self.assertEqual(button.color,'hover')
        button.state='disabled'
        button.events['<Leave>'](None)
        self.assertEqual(button.color,'hover')

    def test_update_install_never_starts_when_game_worker_running(self):
        from tds_auto.app import App
        from unittest.mock import Mock
        panel=App.__new__(App)
        panel.controller=Mock(running=True)
        panel.updater=Mock(staged=Path('verified'),busy=False)
        panel.update_message=Mock()
        panel.install_update()
        panel.updater.launch_installer.assert_not_called()
        panel.update_message.set.assert_called()

    def test_update_install_handover_starts_only_when_idle(self):
        from tds_auto.app import App
        from unittest.mock import Mock
        panel=App.__new__(App)
        panel.controller=Mock(running=False)
        panel.updater=Mock(staged=Path('verified'),busy=False)
        panel.updater.launch_installer.return_value=object()
        panel.update_message=Mock()
        panel.hotkeys=Mock()
        panel.root=Mock()
        panel.closing=False
        panel.update_handoff=False
        panel.install_update()
        self.assertTrue(panel.update_handoff)
        panel.updater.launch_installer.assert_called_once()
        panel.root.destroy.assert_called_once()
        panel.controller.stop.assert_not_called()

    def test_auto_update_poll_does_not_download_or_handover_while_running(self):
        from tds_auto.app import App
        from unittest.mock import Mock
        panel=App.__new__(App)
        panel.closing=False
        panel.updater=Mock(enabled=True,busy=False,staged=None,error=None,
                           release=object(),next_check=10**15,status='Waiting')
        panel.update_message=Mock()
        panel.check_update_button=Mock()
        panel.install_update_button=Mock()
        panel.install_update=Mock()
        panel.maintain_updates(True)
        panel.updater.prepare_now.assert_not_called()
        panel.install_update.assert_not_called()
        panel.maintain_updates(False)
        panel.updater.prepare_now.assert_called_once()

    def test_run_control_states_lock_configuration_and_prepare_safe_actions(self):
        idle = run_control_states(False)
        self.assertEqual(idle.start, 'normal')
        self.assertEqual(idle.stop, 'disabled')
        self.assertEqual(idle.stop_after_match, 'disabled')
        self.assertEqual(idle.strategy, 'readonly')
        self.assertEqual(idle.recovery, 'normal')

        active = run_control_states(True)
        self.assertEqual(active.start, 'disabled')
        self.assertEqual(active.stop, 'normal')
        self.assertEqual(active.stop_after_match, 'normal')
        self.assertEqual(active.strategy, 'disabled')
        self.assertEqual(active.recovery, 'disabled')

        finishing = run_control_states(True, stopping=True, finish_requested=True)
        self.assertEqual(finishing.stop, 'normal')
        self.assertEqual(finishing.stop_after_match, 'disabled')

    def test_default_golden_run_reports_distinct_displayed_rewards(self):
        golden = dashboard_summary(
            {'wins': 3, 'coins_total': 2712}, next(iter(STRATEGIES)))
        self.assertIn('3 wins', golden)
        self.assertIn('2,712 Coins displayed', golden)
        self.assertNotIn('Gems', golden)

        hardcore = dashboard_summary(
            {'gem_cycles': 2, 'gems_total': 274, 'xp_placement_cycles': 2},
            'Hardcore Gems + Tower XP — Slot 4 / Solo')
        self.assertIn('2 cycles', hardcore)
        self.assertIn('274 Gems displayed', hardcore)
        self.assertIn('2 verified optional placements', hardcore)

    def test_hardcore_xp_option_is_blocked_until_slot4_is_qualified(self):
        label = 'Hardcore Gems + Tower XP — Slot 4 / Solo'
        with self.assertRaisesRegex(ValueError, 'Slot 4 selection is not qualified'):
            self.controller.start(label, auto_recover=False)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.events, [])
        self.assertIsNone(self.controller.output)

    def test_hardcore_single_strategy_start_button_matches_worker_availability(self):
        import tkinter as tk
        from dataclasses import replace
        from unittest.mock import Mock
        from tds_auto.app import App

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Tk display unavailable: {exc}')
        root.withdraw()
        self.addCleanup(root.destroy)
        hotkeys = Mock(events=queue.Queue())
        with patch('tkinter.Tk', return_value=root), \
                patch('tds_auto.app.Hotkeys', return_value=hotkeys), \
                patch('tds_auto.app.Controller', return_value=self.controller), \
                patch('tds_auto.app.load_run_preferences', return_value=None):
            panel = App()
        panel.maintain_updates = Mock()
        for label, expected in (
            ('Hardcore Gem Grind — 3 Towers / Solo', 'normal'),
            ('Hardcore Gems + Tower XP — Slot 4 / Solo', 'disabled'),
        ):
            with self.subTest(strategy=label):
                panel.strategy.set(label)
                panel.tick()
                self.assertEqual(str(panel.start_button.cget('state')), expected)
        from tds_auto.registry import OPTIONAL_TOWERS
        admitted = replace(OPTIONAL_TOWERS['golden_scout'], qualified=True)
        with patch('tds_auto.app.SLOT4_BY_LABEL', {'Golden Scout': admitted}):
            panel.slot4.set('Golden Scout')
            panel._strategy_changed()
            panel.tick()
            self.assertEqual(panel.slot4_row.winfo_manager(), 'pack')
            self.assertIn('Golden Scout (base quote $250)', panel.loadout_summary.get())
            self.assertEqual(str(panel.start_button.cget('state')), 'normal')
        self.assertEqual(self.events, [])

    def test_stop_after_match_writes_marker_only_for_current_running_worker(self):
        self.assertFalse(self.controller.stop_after_match())
        self.assertFalse((self.root/'finish_after_match').exists())

        self.controller.start(next(iter(STRATEGIES)), auto_recover=False)
        output = self.controller.output
        self.assertTrue(self.controller.stop_after_match())
        self.assertTrue((output/'finish_after_match').exists())
        self.assertEqual(
            (output/'finish_after_match').read_text(encoding='utf-8'),
            'Stop after the current verified match boundary.')
        self.assertFalse(self.controller.stop_requested)

        self.child.code = 0
        self.assertFalse(self.controller.stop_after_match())

    def test_rotation_resume_only_releases_a_waiting_live_worker(self):
        self.assertFalse(self.controller.resume_rotation())
        self.controller.start(next(iter(STRATEGIES)), auto_recover=False)
        output = self.controller.output
        output.mkdir()
        marker = output/'pause'
        marker.touch()
        self.assertFalse(self.controller.resume_rotation())
        self.assertTrue(marker.exists())
        (output/'status.json').write_text('{"phase":"waiting_for_loadout"}', encoding='utf-8')
        self.assertTrue(self.controller.resume_rotation())
        self.assertFalse(marker.exists())
        self.assertEqual(len(self.commands), 1)
        marker.touch()
        self.controller.stop()
        self.assertFalse(self.controller.resume_rotation())
        self.assertTrue(marker.exists())

    def test_finish_request_is_reported_before_immediate_stop_without_marker(self):
        self.controller.start(next(iter(STRATEGIES)), auto_recover=False)
        output = self.controller.output
        output.mkdir(parents=True, exist_ok=True)
        (output/'finish_after_match').write_text(
            'Stop after the current verified match boundary.', encoding='utf-8')
        self.assertIn('stop after this verified match boundary', status_text(
            {'phase': 'playing'}, True, finish_after_match=True))
        self.assertFalse(self.controller.stop_requested)

    def test_one_strategy_starts_one_explicit_continuous_guarded_worker(self):
        self.assertTrue(self.controller.start(next(iter(STRATEGIES))))
        self.assertFalse(self.controller.start(next(iter(STRATEGIES))))
        self.assertEqual(len(self.commands),1)
        command=self.commands[0]
        self.assertIn('--engine',command)
        self.assertIn('--confirm-start',command)
        self.assertIn('--continuous',command)
        from tds_auto.run_config import load_worker_config, worker_config_path
        expected_hash=command[command.index('--run-config-sha256')+1]
        config,profile=load_worker_config(worker_config_path(self.controller.output),expected_hash)
        self.assertTrue(config.auto_recover)
        self.assertEqual(profile.key,'golden_scout_ten')
        self.assertNotIn('--profile',command)
        self.assertNotIn('--auto-recover',command)
        self.assertEqual(command[command.index('--startup-delay')+1],'5')

    def test_rotation_starts_one_worker_with_the_exact_saved_plan(self):
        from tds_auto.registry import STRATEGY_PROFILES
        from tds_auto.run_config import LegConfig, RunConfig, load_run_preferences
        from tds_auto.run_config import load_worker_config, worker_config_path

        ten = STRATEGY_PROFILES['golden_scout_ten']
        config = RunConfig('rotation', (LegConfig(ten.key, ten.revision, successful_runs=2),
                                        LegConfig(ten.key, ten.revision)), repeat=True)
        preferences = self.root / 'run-preferences.json'
        self.assertTrue(self.controller.start_configuration(config, preference_path=preferences))
        self.assertFalse(self.controller.start_configuration(config, preference_path=preferences))
        self.assertEqual(self.events, ['preflight', 'launch'])
        command = self.commands[0]
        digest = command[command.index('--run-config-sha256') + 1]
        actual, profile = load_worker_config(worker_config_path(self.controller.output), digest)
        self.assertEqual((actual, profile), (config, ten))
        self.assertEqual(load_run_preferences(preferences), config)

    def test_retired_golden_nine_is_not_runnable_or_restored(self):
        from tds_auto.app import ROTATION_LABELS
        from tds_auto.registry import STRATEGY_PROFILES
        from tds_auto.run_config import LegConfig, RunConfig

        ten = STRATEGY_PROFILES['golden_scout_ten']
        self.assertNotIn('golden_scout_nine', STRATEGY_PROFILES)
        self.assertNotIn('golden_scout_nine', STRATEGIES.values())
        self.assertNotIn('Golden Scout — 9 Scouts (legacy fallback)', STRATEGIES)
        self.assertEqual(ROTATION_LABELS, (ten.label, STRATEGY_PROFILES['hardcore_gems_three'].label))
        preferences = self.root / 'run-preferences.json'
        with self.assertRaisesRegex(ValueError, 'Golden Scout 9 was retired'):
            self.controller.start_configuration(RunConfig('rotation', (
                LegConfig(ten.key, ten.revision),
                LegConfig('golden_scout_nine', 1),
            )), preference_path=preferences)
        self.assertEqual(self.events, [])
        self.assertFalse(preferences.exists())

    def test_saved_retired_preferences_require_an_explicit_selection(self):
        from tds_auto.app import App
        from tds_auto.registry import STRATEGY_PROFILES
        from tds_auto.run_config import LegConfig, RunConfig, load_run_preferences

        class SettingVar:
            def __init__(self, value):
                self.value = value

            def set(self, value):
                self.value = value

        panel = App.__new__(App)
        panel.run_mode = SettingVar('single')
        panel.rotation_legs = []
        panel.repeat_rotation = SettingVar(False)
        panel.manual_rotation = SettingVar(False)
        panel.auto_recover = SettingVar(False)
        panel.strategy = SettingVar(STRATEGY_PROFILES['golden_scout_ten'].label)
        rendered = []
        panel._render_rotation = lambda: rendered.append(True)
        ten = STRATEGY_PROFILES['golden_scout_ten']
        valid = RunConfig('rotation', (
            LegConfig(ten.key, ten.revision, successful_runs=2),
            LegConfig(ten.key, ten.revision),
        ), repeat=True, auto_recover=True)
        panel._restore_saved_run_preferences(lambda: valid)
        self.assertEqual(panel.run_mode.value, 'rotation')
        self.assertEqual(panel.rotation_legs, list(valid.legs))
        self.assertEqual(panel.repeat_rotation.value, True)
        self.assertEqual(panel.auto_recover.value, True)
        self.assertEqual(rendered, [True])

        panel.start_error = None
        preferences = self.root / 'run-preferences.json'
        preferences.write_text(json.dumps({
            'version': 1,
            'mode': 'rotation',
            'repeat': True,
            'auto_recover': True,
            'legs': [{'strategy_key': 'golden_scout_nine',
                      'strategy_revision': 1}],
        }), encoding='utf-8')
        panel._restore_saved_run_preferences(
            lambda: load_run_preferences(preferences))
        self.assertEqual(panel.strategy.value, '')
        self.assertIn('Golden Scout 9 was retired', panel.start_error)
        self.assertIn('fresh strategy selection', panel.start_error)

    def test_auto_equip_unavailable_stops_before_new_worker(self):
        label=next(iter(STRATEGIES))
        self.controller.start(label,auto_recover=False)
        self.assertNotIn('--auto-equip',self.commands[0])
        self.child.code=0
        with self.assertRaisesRegex(RuntimeError,'Auto Equip is unavailable'):
            self.controller.start(label,auto_recover=False,auto_equip=True)
        self.assertEqual(len(self.commands),1)

    def test_auto_recovery_can_be_disabled_for_a_supervised_trial(self):
        self.controller.start(next(iter(STRATEGIES)),auto_recover=False)
        from tds_auto.run_config import load_worker_config, worker_config_path
        command=self.commands[0]
        config,_=load_worker_config(worker_config_path(self.controller.output),
                                    command[command.index('--run-config-sha256')+1])
        self.assertFalse(config.auto_recover)

    def test_single_hardcore_loads_a_manually_equipped_worker_configuration(self):
        from tds_auto.hardcore_plan_v2 import PLAN_ID
        from tds_auto.run_config import load_worker_config, worker_config_path

        strategy=next(label for label,value in STRATEGIES.items() if value==PLAN_ID)
        self.assertTrue(self.controller.start(strategy))
        command = self.commands[0]
        config, profile = load_worker_config(worker_config_path(self.controller.output),
            command[command.index('--run-config-sha256')+1])
        self.assertEqual(self.events, ['preflight', 'launch'])
        self.assertEqual(profile.engine_id, PLAN_ID)
        self.assertIsNone(config.legs[0].preset_name)
        self.assertFalse(config.legs[0].use_time_scale_tickets)

    def test_native_focus_preflight_precedes_worker_launch(self):
        self.controller.start(next(iter(STRATEGIES)))
        self.assertEqual(self.events,['preflight','launch'])
        self.assertIsNone(self.preflight_cancelled)
        self.assertTrue(self.preflight_allow_recovery)

    def test_worker_receives_the_exact_preflight_window_anchor(self):
        expected=Window(101,202,0,29,1920,991,120,True)
        self.controller.preflight=lambda cancelled=None,allow_recovery=False: expected
        self.controller.start(next(iter(STRATEGIES)))
        command=self.commands[0]
        anchor=json.loads(command[command.index('--expected-window')+1])
        self.assertEqual(anchor,{'hwnd':101,'pid':202,'x':0,'y':29,'width':1920,
                                'height':991,'dpi':120,'foreground':True})

    def test_missing_window_uses_guarded_native_recovery_without_anchor(self):
        self.controller.preflight=lambda cancelled=None,allow_recovery=False: None
        self.controller.start(next(iter(STRATEGIES)),auto_recover=True)
        command=self.commands[0]
        self.assertIn('--run-config-sha256',command)
        self.assertNotIn('--expected-window',command)
        self.assertIn('official Roblox launch',self.controller.startup_message)

    def test_missing_window_without_recovery_never_launches_worker(self):
        self.controller.preflight=lambda cancelled=None,allow_recovery=False: None
        with self.assertRaisesRegex(RuntimeError,'enable guarded recovery'):
            self.controller.start(next(iter(STRATEGIES)),auto_recover=False)
        self.assertEqual(self.commands,[])
        self.assertIsNone(self.controller.output)

    def test_preflight_allows_only_missing_window_to_defer_to_recovery(self):
        with patch('tds_auto.phase1.focus_roblox',side_effect=RobloxWindowUnavailable('missing')):
            self.assertIsNone(preflight_roblox_start(allow_recovery=True))
        with patch('tds_auto.phase1.focus_roblox',side_effect=RuntimeError('foreground denied')):
            with self.assertRaisesRegex(RuntimeError,'foreground denied'):
                preflight_roblox_start(allow_recovery=True)

    def test_failed_focus_preflight_never_launches_or_creates_run_folder(self):
        def fail(cancelled=None,allow_recovery=False):
            raise RuntimeError('Roblox did not reach the foreground.')
        self.controller.preflight=fail
        with self.assertRaisesRegex(RuntimeError,'foreground'):
            self.controller.start(next(iter(STRATEGIES)))
        self.assertEqual(self.commands,[])
        self.assertIsNone(self.controller.output)

    def test_f2_cancellation_during_preflight_never_launches_worker(self):
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            checks=iter((False,True))
            self.controller.start(next(iter(STRATEGIES)),cancelled=lambda: next(checks))
        self.assertEqual(self.commands,[])
        self.assertEqual(self.events,['preflight'])
        self.assertIsNone(self.controller.output)

    def test_queued_f1_then_f2_keeps_the_start_request_cancelled(self):
        keys=Hotkeys.__new__(Hotkeys)
        keys.events=queue.Queue()
        keys._generation_lock=threading.Lock()
        keys._stop_generation=0
        keys._queue_event('start')
        keys._queue_event('stop')
        action,generation=keys.events.get_nowait()
        self.assertEqual(action,'start')
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            self.controller.start(next(iter(STRATEGIES)),
                                  cancelled=lambda: keys.cancelled_since(generation))
        self.assertEqual(self.commands,[])
        self.assertEqual(self.events,[])

    def test_f2_during_worker_launch_writes_the_stop_marker_immediately(self):
        cancelled=threading.Event()
        def launch(command,**kwargs):
            self.commands.append(command)
            cancelled.set()
            return self.child
        self.controller.launch=launch
        self.controller.start(next(iter(STRATEGIES)),cancelled=cancelled.is_set)
        self.assertTrue((self.controller.output/'stop').exists())
        self.assertTrue(self.controller.stop_requested)

    def test_f2_stop_marker_works_even_before_worker_creates_its_folder(self):
        self.controller.start(next(iter(STRATEGIES)))
        self.assertTrue(self.controller.stop())
        self.assertTrue((self.controller.output/'stop').exists())
        self.assertTrue(self.controller.stop_requested)

    def test_idle_stop_or_invalid_strategy_never_launches_input(self):
        self.assertFalse(self.controller.stop())
        with self.assertRaises(ValueError):self.controller.start('Unknown strategy')
        self.assertEqual(self.commands,[])
        self.assertEqual(self.events,[])

    def test_restart_after_worker_exit_uses_new_evidence_folder(self):
        self.controller.start(next(iter(STRATEGIES)));before=self.controller.output
        self.child.code=2
        self.assertTrue(self.controller.start(next(iter(STRATEGIES))))
        self.assertNotEqual(before,self.controller.output)

    def test_worker_exit_before_first_status_shows_recorded_startup_failure(self):
        self.controller.start(next(iter(STRATEGIES)))
        self.controller.output.mkdir()
        reason = 'Roblox client identity changed during startup.'
        (self.controller.output/'result.json').write_text(
            json.dumps({'status': 'stopped', 'reason': reason}), encoding='utf-8')
        self.child.code = 2

        self.assertEqual(status_text(self.controller.status(), self.controller.running),
                         'Stopped: '+reason)

    def test_unexpected_worker_exit_replaces_ready_with_exit_details(self):
        self.controller.start(next(iter(STRATEGIES)))
        self.controller.output.mkdir()
        (self.controller.output/'status.json').write_text(
            json.dumps({'phase': 'hardcore_action', 'wave': 25}), encoding='utf-8')
        self.child.code = 1

        data = self.controller.status()
        self.assertEqual(data['wave'], 25)
        self.assertIn('exit code 1', status_text(data, self.controller.running))

    def test_status_reports_nested_stop_and_live_progress_without_raw_log_dump(self):
        self.assertIn('7 Scouts',status_text({'phase':'playing','match':2,'progress':{'count':7,'confirmed_step':21}},True))
        data={'result':{'matches':[{'status':'stopped','reason':'Map was not confirmed.'}]}}
        self.assertEqual(status_text(data,False),'Stopped: Map was not confirmed.')
        self.assertEqual(status_text({'phase':'stopped','matches':[{'reason':'Focus changed.'}]},False),'Stopped: Focus changed.')
        self.assertIn('Stopped.',status_text(data,False,True))
        self.assertEqual(status_text({},False,start_error='Roblox foreground was not verified.'),
                         'Start stopped: Roblox foreground was not verified.')

    def test_golden_continuity_needs_credit_and_fresh_confirmed_match_progress(self):
        active = {'phase': 'playing', 'strategy_key': 'golden_scout_ten',
                  'wins': 1, 'match': 2, 'progress': {'confirmed_step': 1}}
        self.assertIn('Continuity verified', status_text(active, True))
        for changed in ({'wins': 0}, {'match': 1}, {'progress': {'confirmed_step': 0}},
                        {'phase': 'recovering'}, {'strategy_key': 'hardcore_gems'},
                        {'rotation': {'leg': 1}}, {'wins': True}):
            with self.subTest(changed=changed):
                self.assertNotIn('Continuity verified', status_text({**active, **changed}, True))
        self.assertNotIn('Continuity verified', status_text(active, False))
        self.assertNotIn('Continuity verified', status_text(active, True, stopping=True))

    def test_verified_early_defeat_gui_explains_bounded_direct_restart(self):
        text=status_text({'phase':'hardcore_early_result_retry','wave':28,
                          'consecutive_early_defeats':1},True)
        self.assertIn('wave-28',text)
        self.assertIn('1/2',text)
        self.assertIn('no full-cycle Gems counted',text)

    def test_passive_focus_wait_explains_natural_return_and_stop(self):
        text=status_text({'phase':'recovering','stage':'awaiting_foreground','recoveries':0,'seconds':30},True)
        self.assertIn('30 seconds',text)
        self.assertIn('naturally',text)
        self.assertIn('F2',text)
        self.assertNotIn('Recovery 1/',text)
        missing=status_text({'phase':'recovering','stage':'awaiting_foreground'},True)
        self.assertNotIn('seconds',missing)
        self.assertIn('naturally',missing)

    def test_native_f1_f2_queue_and_release_without_keyboard_input(self):
        keys=Hotkeys()
        try:
            user=ctypes.WinDLL('user32',use_last_error=True)
            user.PostThreadMessageW.argtypes=[wintypes.DWORD,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
            for ident,expected in ((0x5441,'start'),(0x5442,'stop')):
                self.assertTrue(user.PostThreadMessageW(keys.thread_id,0x0312,ident,0))
                action,generation=keys.events.get(timeout=1)
                self.assertEqual(action,expected)
                if expected=='stop':
                    self.assertEqual(generation,1)
                    self.assertTrue(keys.cancelled_since(0))
            with self.assertRaisesRegex(RuntimeError,'already in use'):Hotkeys()
        finally:keys.close()
        again=Hotkeys();again.close()
        self.assertFalse(again.thread.is_alive())
