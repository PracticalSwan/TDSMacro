"""Explicitly started, bounded Golden Scout and Hardcore sessions.

F8/Escape or a stop marker stops inside input holds. Pause is honored only
between atomic actions; Roblox keeps simulating while the macro is paused.
"""
from __future__ import annotations
import argparse
import os
import json
import re
import time
import shutil
from dataclasses import asdict
from pathlib import Path
from PIL import ImageStat
from .calibration import CameraGate,load_golden_profile,golden_ten_enabled
from .control import GuardedInput,StopRun,WindowsOS
from .hotbar import read_hotbar
from .loadout import (HARDCORE_HOTBAR_POINTS,INVENTORY_EQUIP_BUTTON,INVENTORY_LIST_STATES,
                      read_hardcore_hotbar_name,read_selected_tower,read_slot_occupancy,
                      read_textually_empty_hotbar,inventory_equip_point,same_inventory_button,
                      verify_hardcore_loadout,verify_inventory)
from .maps import Board,read_boards,find_target,read_headers,visible_target,vip_target_matches,vote_prompt,map_vote_screen,badge_is_one,spawn_board_row,voting_floor,_vip_prompt_evidence,vote_players,holiday_platform,holiday_rail_entry,holiday_landing_clear,holiday_rail_depth,holiday_rail_recenter,_holiday_header_boxes
from .navigation import Navigator,MENU_ROUTE,HARDCORE_MENU_ROUTE
from .hardcore_plan_v2 import PLAN_ID as PLAN_V2_ID,XP_PLAN_ID as PLAN_V2_XP_ID,is_hardcore_v2,load_hardcore_plan_v2
from .hardcore_vision import wretched_match_ready,wretched_price
from .loadout_proof import AUTHORIZED_SCOPE,CausalLoadoutProver,LoadoutProofPlan
from .observer import Observer,ink
from .preset_panel import PresetPanel
from .phase1 import capture,locate_roblox,BlankCapture,Window
from .resources import LocalOCR,HudReader,parse_cash
from .run import Playback,ROOT
from .recording import append_jsonl,write_json
from .registry import (GOLDEN_SCOUT_PROFILE, RETIRED_GOLDEN_SCOUT_KEY,
                       RETIRED_GOLDEN_SCOUT_MESSAGE, RETIRED_GOLDEN_SCOUT_PROFILE,
                       resolve_optional_tower)
from .results import ResultReader,read_hardcore_result

from .timing import READ_SECONDS, TELEPORT_SECONDS


def _camera_row_projection(previous,boxes,movement):
    """Camera-only continuation of an already seen four-panel row behind a post."""
    if (previous is None or len(previous)!=4 or len(boxes)!=3
            or abs(movement[0])>60 or abs(movement[1])>45):
        return None
    current=[((x1+x2)/2,(y1+y2)/2) for x1,y1,x2,y2 in boxes]
    matches=[]
    for offset in (0,1):
        dx=[point[0]-old[0] for point,old in zip(current,previous[offset:offset+3])]
        dy=[point[1]-old[1] for point,old in zip(current,previous[offset:offset+3])]
        sx=sorted(dx)[1];sy=sorted(dy)[1]
        if (max(dx)-min(dx)<=8 and max(dy)-min(dy)<=6
                and abs(sx+movement[0]*.75)<=max(6,abs(movement[0])*.5)
                and abs(sy+movement[1]*.75)<=max(6,abs(movement[1])*.5)):
            matches.append(tuple((x+sx,y+sy) for x,y in previous))
    return matches[0] if len(matches)==1 else None


class SessionControl:
    def __init__(self,path,context=None):
        self.path=Path(path)
        self.context=context if context is not None else {}
        self.direct_replays=0
    def stopped(self):
        return (self.path/'stop').exists()
    def finish_after_match_requested(self):
        return (self.path/'finish_after_match').exists()
    def paused(self):
        return (self.path/'pause').exists()
    def write(self,data):
        # Atomic replace so status readers never consume partially written JSON.
        temporary=self.path/'status.tmp'
        try:
            temporary.write_text(json.dumps({**data,**self.context},indent=2),encoding='utf-8')
            for attempt in range(5):
                try:
                    temporary.replace(self.path/'status.json')
                    return
                except PermissionError as exc:
                    # Windows readers can briefly deny delete sharing. Retry only
                    # the atomic file replacement, never a confirmed game action.
                    if getattr(exc,'winerror',None) not in {5,32} or attempt==4:
                        raise
                    time.sleep(.025)
        except OSError as exc:
            raise StopRun(f'Cannot write status file ({type(exc).__name__}).',kind='storage') from exc


def _parse_expected_window(source):
    if source is None:
        return None
    try:
        value=json.loads(source)
    except (TypeError,ValueError) as exc:
        raise ValueError('GUI supplied an invalid Roblox preflight anchor.') from exc
    fields={'hwnd','pid','x','y','width','height','dpi','foreground'}
    if not isinstance(value,dict) or set(value)!=fields:
        raise ValueError('GUI supplied an incomplete Roblox preflight anchor.')
    for name in fields-{'foreground'}:
        if type(value[name]) is not int:
            raise ValueError('GUI supplied an invalid Roblox preflight anchor.')
    if (value['hwnd']<=0 or value['pid']<=0 or value['width']!=1920
        or value['height']!=991 or value['dpi']!=120 or value['foreground'] is not True):
        raise ValueError('GUI supplied an unsupported Roblox preflight anchor.')
    return Window(**value)


class Session:
    LOGIN_CAPTION_BOX=(910,773,1010,806)
    # Right padding avoids both the caption and the avatar profile tooltip.
    LOGIN_CLAIM_POINT=(1045,787)

    def __init__(self,driver,output,profile_path=None,read_frame=None,now=time.monotonic,control=None,totals=None,
                 strategy_id='golden_scout',auto_equip=False,strategy_profile=None,rotation=None,
                 optional_tower_profile=None,objective=None,preset_name=None,use_time_scale_tickets=None):
        self.auto_equip=bool(auto_equip)
        self.driver=driver
        self.output=Path(output)
        self.control=control if control is not None else SessionControl(output)
        self._at_match_boundary=False
        self.driver.external_stop=self.input_stop_requested
        self.strategy_id=strategy_id
        self.strategy_profile=strategy_profile
        self.optional_tower_profile=optional_tower_profile
        self.objective=objective
        self.rotation=rotation
        leg_preset=None
        if rotation is not None:
            leg_preset=getattr(rotation.config.legs[rotation.progress.leg_index],'preset_name',None)
            if preset_name is not None and preset_name!=leg_preset:
                raise StopRun('The supplied preset does not match the immutable rotation leg.',kind='strategy')
            preset_name=leg_preset
        if preset_name is not None and self.auto_equip:
            raise StopRun('Auto Equip cannot authorize configured preset switching.',kind='setup')
        if preset_name is not None and strategy_profile is None:
            raise StopRun('A preset requires an exact configured strategy profile.',kind='setup')
        self.preset_name=preset_name
        if rotation is not None:
            leg_tickets=rotation.config.legs[rotation.progress.leg_index].use_time_scale_tickets
            if use_time_scale_tickets is not None and use_time_scale_tickets!=leg_tickets:
                raise StopRun('The ticket request does not match the immutable rotation leg.',kind='strategy')
            use_time_scale_tickets=leg_tickets
        if use_time_scale_tickets is None:
            use_time_scale_tickets=False
        self.configure_tickets(use_time_scale_tickets)
        self._rotation_preflight=False
        self.check_strategy_profile(profile_path)
        if strategy_id=='golden_scout':
            self.profile_path=Path(profile_path or ROOT/GOLDEN_SCOUT_PROFILE)
            self.profile,self.strategy=load_golden_profile(self.profile_path)
            self.hardcore_plan=None
        elif is_hardcore_v2(strategy_id):
            self.profile_path=Path(profile_path) if strategy_profile is not None else None
            self.profile=self.strategy=None
            self.hardcore_plan=load_hardcore_plan_v2()
        else:
            raise ValueError('Unsupported built-in strategy.')
        self.observer=Observer()
        self.ocr=LocalOCR()
        self.now=now
        self.capture=read_frame or (lambda:capture(driver.expected))
        self.navigator=Navigator(self.observer,driver,self.frame,sleep=driver.wait,ocr=self.ocr)
        self.started=self.now()
        self.phase='starting'
        self.allowed=set()
        self.driver.before_click=self.click_gate
        self.board_index=None
        self.holiday_voting=False
        self.totals=totals if totals is not None else {"attempts":0,"matches_completed":0,"wins":0,"coins_total":0}

    def configure_tickets(self,requested):
        if type(requested) is not bool or (requested and self.strategy_id!='golden_scout'):
            raise StopRun('Time Scale tickets require an explicit Golden-only request.',kind='setup')
        self.use_time_scale_tickets=requested
        if requested and not hasattr(self.control,'golden_tickets'):
            from .ticket_runtime import GoldenTickets
            self.control.golden_tickets=GoldenTickets()
        runtime=getattr(self.control,'golden_tickets',None)
        if requested:
            runtime.actual_speed=None
            self.control.context['time_scale']=runtime.summary()
        elif runtime is not None and runtime.pending is not None:
            self.control.context['time_scale']={**runtime.summary(),'requested':False,'actual_speed':None}
        else:
            self.control.context.pop('time_scale',None)

    def check_strategy_profile(self, profile_path):
        profile=getattr(self,'strategy_profile',None)
        if profile is None:
            return
        from .registry import resolve_strategy
        try:
            pinned=resolve_strategy(profile.key,profile.revision,ROOT)
            if (pinned!=profile or self.strategy_id!=pinned.engine_id or
                    profile_path is None or Path(profile_path).resolve()!=(ROOT/pinned.profile_path).resolve()):
                raise ValueError('The worker strategy does not match the selected profile.')
            tower=self.optional_tower_profile
            if profile.key=='hardcore_gems_xp':
                if tower is None or resolve_optional_tower(tower.key,tower.revision)!=tower:
                    raise ValueError('Select an exact qualified slot-4 tower profile.')
            elif tower is not None:
                raise ValueError('The selected strategy does not accept an optional tower.')
        except (ValueError,OSError) as exc:
            raise StopRun(str(exc),kind='strategy') from exc

    def record_rotation_receipt(self, rotation, result, evidence, match_number):
        profile=self.strategy_profile
        progress=rotation.progress
        leg=rotation.config.legs[progress.leg_index]
        if (not self._rotation_preflight or profile is None or profile.key!=leg.strategy_key
                or profile.revision!=leg.strategy_revision):
            raise StopRun('The rotation leg does not match the prepared strategy.',kind='strategy')
        proof={'strategy_key':profile.key,'strategy_revision':profile.revision,
               'map_name':profile.map_name,'mode':profile.mode,
               'solo_verified':True,'loadout_verified':True,'perk_verified':True,'profile_verified':True}
        if profile.key=='hardcore_gems_xp':
            tower=self.optional_tower_profile
            proof.update(optional_tower_key=tower.key,optional_tower_revision=tower.revision)
        try:
            reference=evidence.relative_to(rotation.directory).as_posix()
            entry=rotation.record(match_id=f'match_{match_number}',loop_index=progress.loop_index,
                                  leg_index=progress.leg_index,evidence=reference,result=result,preflight=proof)
        except (OSError,ValueError) as exc:
            raise StopRun(f'Rotation receipt could not be committed: {exc}',kind='storage') from exc
        if entry.duplicate:
            raise StopRun('The rotation match already has a receipt.',kind='storage')
        return entry.credited,progress

    def rotation_loadout_changed(self,rotation):
        leg=rotation.config.legs[rotation.progress.leg_index]
        tower=getattr(self,'optional_tower_profile',None)
        current=(tower.key,tower.revision) if tower is not None else (None,None)
        return (rotation.current_profile().loadout!=self.strategy_profile.loadout
                or (leg.optional_tower_key,leg.optional_tower_revision)!=current
                or getattr(leg,'preset_name',None)!=getattr(self,'preset_name',None))

    def _apply_preset_and_prove(self):
        try:
            panel=PresetPanel(self,self.output/'preset_transactions.jsonl')
            panel.open()
            panel.apply(self.preset_name)
            panel.close()
            optional=getattr(self,'optional_tower_profile',None)
            optional_key=optional.key if optional is not None else None
            plan=LoadoutProofPlan.for_strategy(self.strategy_profile.key,optional_key)
            prover=CausalLoadoutProver(self,self.navigator,self.output/'loadout_proof.jsonl',
                                       scope=AUTHORIZED_SCOPE)
            observed=prover.prove(plan)
            required=dict(plan.required)
            expected=tuple(required.get(slot,'') for slot in range(1,6))
            if observed!=expected:
                raise StopRun(f'The loadout proof did not match the configured profile: expected {expected}, observed {observed}.',kind='failure')
            self.status('preset_loadout_proved',preset_name=self.preset_name,loadout=observed)
        except StopRun as exc:
            if exc.kind in {'user_stop','window_changed','storage','strategy'}:
                raise
            raise StopRun(f'Configured preset setup failed: {exc}',kind='setup') from exc
        except RuntimeError as exc:
            # A raw OCR failure after Apply is also an uncertain transaction,
            # never an invitation for the supervisor to apply it again.
            raise StopRun(f'Configured preset setup failed: {exc}',kind='setup') from exc

    def select_next_golden_leg(self,rotation,result):
        self._rotation_preflight=False
        profile=rotation.current_profile()
        if self.rotation_loadout_changed(rotation):
            raise StopRun('The next loadout requires verified preset switching or manual correction.',kind='setup')
        try:
            self.transition('return_victory',uncredited_result=result)
        except StopRun as exc:
            if exc.kind in {'uncredited_cycle','failure'}:
                raise StopRun(str(exc),kind='setup') from exc
            raise
        self.strategy_profile=profile
        self.configure_tickets(rotation.config.legs[rotation.progress.leg_index].use_time_scale_tickets)
        self.profile_path=ROOT/profile.profile_path
        self.check_strategy_profile(self.profile_path)
        self.profile,self.strategy=load_golden_profile(self.profile_path)
        self.board_index=None
        self.preflight()
        self.choose_map()
        self.prepare_camera()
        self._rotation_preflight=True

    def wait_for_loadout(self, result, *, manual):
        """Reach a verified lobby; manual handoffs also await explicit resume."""
        profile = self.rotation.current_profile()
        if manual and not self.rotation.config.manual_loadout_changes:
            raise StopRun('The next loadout requires positive lobby verification.', kind='setup')
        route = 'return_victory' if self.strategy_profile.mode == 'Easy' else 'return_lobby'
        self._rotation_preflight = False
        self._at_match_boundary = True
        try:
            if result.get('post_result_state')!='lobby':
                self.transition(route, uncredited_result=result)
            self.wait_state('lobby', timeout=10, allowed=('loading',))
        except StopRun as exc:
            if exc.kind in {'user_stop', 'window_changed', 'storage', 'strategy'}:
                raise
            raise StopRun(f'Rotation could not verify the lobby: {exc}', kind='setup') from exc

        if not manual:
            leg = self.rotation.config.legs[self.rotation.progress.leg_index]
            self.status('preset_handoff_lobby_verified', next_strategy_key=profile.key,
                        preset_name=getattr(leg,'preset_name',None))
            return profile

        if manual:
            pause = self.control.path / 'pause'
            platform = self.driver.platform
            while True:
                pause.touch(exist_ok=True)
                self.status('waiting_for_loadout', next_strategy_key=profile.key,
                            required_loadout=list(profile.loadout))
                while self.control.paused():
                    if self.input_stop_requested() or platform.stop_requested():
                        raise StopRun('Stopped while waiting for a manual loadout change.', kind='user_stop')
                    platform.sleep(.1)
                try:
                    first = self.observer.observe(self.frame()).state
                    self.driver.wait(.25)
                    second = self.observer.observe(self.frame()).state
                except StopRun as exc:
                    if exc.kind != 'focus_lost':
                        raise
                    continue
                if first == second == 'lobby':
                    return profile
    def wait_for_manual_loadout(self, result):
        return self.wait_for_loadout(result,manual=True)

    def wait_for_preset_loadout(self, result):
        leg=self.rotation.config.legs[self.rotation.progress.leg_index]
        if getattr(leg,'preset_name',None) is None:
            raise StopRun('Preset handoff requires an exact configured preset.',kind='setup')
        return self.wait_for_loadout(result,manual=False)

    def input_stop_requested(self):
        # F2 remains immediate; the separate graceful request becomes an input
        # stop only once the current match has ended or been interrupted.
        return (self.control.stopped() or
                (self._at_match_boundary and self.control.finish_after_match_requested()))

    def frame(self,*,record_latest=True):
        self.driver.check()
        frame=self.capture()
        if record_latest:
            self.save_frame(frame,'latest.png')
        return frame

    def save_frame(self,frame,name):
        try:
            if name.endswith('.jpg'):
                # Successful action proofs are high-quality, compact evidence;
                # uncertain states and final results remain lossless PNG.
                frame.convert('RGB').save(self.output/name,quality=90,subsampling=0)
            else:
                frame.save(self.output/name,compress_level=1)
        except OSError as exc:
            raise StopRun(f'Cannot save session evidence ({name}): {exc}',kind='storage') from exc

    def _login_caption(self,frame):
        """Read the shared Claim/Close control; absent text stays uncertain."""
        button=frame.crop(self.LOGIN_CAPTION_BOX).convert('RGB')
        text=self.ocr.read(button).strip().casefold()
        if text=='claim':
            red,green,blue=ImageStat.Stat(button).mean
            if not (green>150 and green>red*1.1 and green>blue*1.1):
                return None
        return text if text in {'claim','close'} else None

    def _login_click_gate(self,caption):
        frame=self.frame()
        if self.observer.observe(frame).state!='login_rewards' or self._login_caption(frame)!=caption:
            raise StopRun(caption.capitalize()+' label changed before the guarded click.')

    def status(self,phase,**detail):
        self.phase=phase
        data={'phase':phase,'strategy_id':self.strategy_id,'runner_pid':os.getpid(),
              'elapsed_seconds':round(self.now()-self.started,1),**self.totals,**detail}
        profile=getattr(self,'strategy_profile',None)
        if profile is not None:
            data.update(strategy_key=profile.key,strategy_revision=profile.revision)
        preset_name=getattr(self,'preset_name',None)
        if preset_name is not None:
            data['preset_name']=preset_name
        if getattr(self,'objective',None) is not None:
            data['objective']=self.objective
        rotation=getattr(self,'rotation',None)
        if rotation is not None:
            data['rotation']=rotation.progress_data()
        self.control.write(data)
        print(json.dumps(data),flush=True)

    def click_gate(self):
        deadline=self.now()+READ_SECONDS
        frame=self.frame()
        state=self.observer.observe(frame).state
        if state=='unknown' and 'map_vote' in self.allowed and map_vote_screen(frame):
            return
        while state=='unknown' and self.now()<deadline:
            self.driver.wait(.15)
            frame=self.frame()
            state=self.observer.observe(frame).state
            if state=='unknown' and 'map_vote' in self.allowed and map_vote_screen(frame):
                return
        if state not in self.allowed:
            raise StopRun(f'Click precondition changed: {state}; expected {sorted(self.allowed)}.')

    def pause(self,read=None):
        if not self.control.paused():
            return
        previous=self.phase
        self.status('paused',resume_phase=previous,note='Game time continues; no keys/buttons held.')
        deadline=self.now()+300
        while self.control.paused():
            self.driver.check()
            if self.now()>=deadline:
                raise StopRun('Pause exceeded five minutes; stopped without further input.',kind='user_stop')
            if read:
                read()  # Result/focus/view validation remains active while paused.
            self.driver.wait(.2)
        self.status(previous,resumed=True)

    def wait_state(self,target,timeout=45,allowed=()):
        deadline=self.now()+timeout
        stable=0
        while self.now()<deadline:
            try:
                state=self.observer.observe(self.frame()).state
            except BlankCapture:
                if 'loading' not in allowed:
                    raise
                stable=0
                self.driver.wait(.2)
                continue
            stable=stable+1 if state==target else 0
            if stable>=2:
                return
            if state not in {target,'unknown',*allowed}:
                raise StopRun(f'Unexpected state waiting for {target}: {state}.')
            self.driver.wait(.2)
        raise StopRun(f'Timed out waiting for {target}; no input retry.')

    def transition(self,name,*,uncredited_result=None):
        from .navigation import TRANSITIONS
        self.pause()
        if name=='scout_details':
            self.allowed={'inventory_list','inventory_list_2192','inventory_search_2192','inventory_scout'}
            self.status(name,tower_search='scout')
            return self.navigator.search_tower('scout')
        self.allowed={TRANSITIONS[name][0]}
        if name=='close_inventory':
            self.allowed.update({'inventory_list','inventory_list_2192','inventory_search_2192'})
        if name in {'easy','hardcore'}:
            self.allowed.add('survival_menu_2200')
            self.allowed.add('survival_menu_current')
        if name=='solo':
            self.allowed.add('squad_easy_2203')
        self.status(name)
        previous=self.driver.before_click
        result_transitions={'return_lobby','return_victory','play_again','restart_match'}
        if name in result_transitions:
            def result_gate():
                if self.control.finish_after_match_requested():
                    raise StopRun('Stop after match requested; no replay sent.',kind='user_stop')
                self.check_strategy_profile(getattr(self,'profile_path',None))
                if uncredited_result is not None:
                    self.verify_result_replay(name,uncredited_result)
                elif previous is not None:
                    previous()
            self.driver.before_click=result_gate
        elif uncredited_result is not None:
            self.driver.before_click=lambda:self.verify_result_replay(name,uncredited_result)
        try:
            return self.navigator.step(name,timeout=TELEPORT_SECONDS if name in {'solo',*result_transitions} else 45)
        finally:
            self.driver.before_click=previous

    def verify_result_replay(self,name,result):
        deadline=self.now()+READ_SECONDS
        while True:
            frame=self.frame()
            location=self.observer.result_location(frame)
            if name == 'restart_match' or (name == 'return_lobby' and is_hardcore_v2(self.strategy_id)):
                receipt=read_hardcore_result(frame,self.observer,self.ocr)
                fields=('outcome','result_wave','match_seconds','displayed_gems')
                matches=receipt is not None and (
                    receipt.status,receipt.wave,receipt.duration_seconds,receipt.displayed_gems
                )==tuple(result.get(field) for field in fields)
            else:
                receipt=ResultReader(self.observer).read(frame)
                matches=receipt is not None and all(result.get(key)==value for key,value in asdict(receipt).items())
            # The native map caption fades while scrolling. Wait without input
            # only when the receipt is unreadable. A readable mismatch is final.
            if receipt is not None or self.now()>=deadline:
                break
            self.driver.wait(.15)
        if not matches or location is None:
            raise StopRun('Current result receipt changed; no replay click sent.',kind='uncredited_cycle')
        # Check the caption around the actual fixed click point. The general
        # Defeat observer also sees Return To Lobby and cannot verify Restart.
        if name=='restart_match':
            box=(960,735,1240,802)  # Hover enlarges the label towards the left.
        elif name=='play_again':
            box=(969,735,1240,802)
        else:
            box=(701,735,968,802)
        caption=frame.crop(box)
        readings={' '.join(self.ocr.read(sample).casefold().split())
                  for sample in (caption,ink(caption))}
        if name=='restart_match':
            verified=any(re.fullmatch(r'restart match \(0/1\)',text) for text in readings)
        else:
            verified=('play again' if name=='play_again' else 'return to lobby') in readings
        if not verified:
            raise StopRun('Replay control is unreadable or changed; no click sent.',kind='uncredited_cycle')

    def uncredited(self,result,reason,*,continuous):
        self.totals['uncredited_cycles']=self.totals.get('uncredited_cycles',0)+1
        result.update(uncredited_reason=reason,reason=reason)
        if continuous and result.get('stop_kind') in {None,'result_obscured'}:
            result['stop_kind']='uncredited_cycle'

    def allow_direct_replay(self,result):
        if self.control.direct_replays>=2:
            return False
        self.control.direct_replays+=1
        self.status('uncredited_replay',reason=result['uncredited_reason'],
                    direct_replay=self.control.direct_replays)
        return True

    def lobby(self):
        self.status('lobby_popup_check')
        # A login overlay can arrive after the first lobby frame.
        deadline=self.now()+8
        stable_since=None
        dismissed=False
        claim_seen=0
        close_seen=0
        claimed=False
        while self.now()<deadline:
            frame=self.frame()
            state=self.observer.observe(frame).state
            if state=='login_rewards':
                stable_since=None
                caption=self._login_caption(frame)
                if caption=='claim' and not claimed:
                    close_seen=0
                    claim_seen+=1
                    if claim_seen>=2:
                        self.allowed={'login_rewards'}
                        self.status('login_reward_claim_confirmed')
                        guarded_before_click=self.driver.before_click
                        def claim_before_click():
                            self._login_click_gate('claim')
                        self.driver.before_click=claim_before_click
                        try:
                            self.driver.click(*self.LOGIN_CLAIM_POINT)
                        finally:
                            self.driver.before_click=guarded_before_click
                        self.allowed=set()
                        claimed=True
                        # Claim may need the rest of the popup animation, so the
                        # original lobby bound can reset exactly once after it.
                        deadline=self.now()+8
                        stable_since=None
                elif caption=='close' and not dismissed:
                    claim_seen=0
                    close_seen+=1
                    if close_seen>=2:
                        guarded_before_click=self.driver.before_click
                        self.driver.before_click=lambda:self._login_click_gate('close')
                        try:self.transition('dismiss_login')
                        finally:self.driver.before_click=guarded_before_click
                        dismissed=True
                    stable_since=None
                else:
                    # Claim is still animating, or the control is unreadable.
                    # Absence of Claim never becomes a Close inference.
                    stable_since=None
                    claim_seen=close_seen=0
            elif state=='lobby':
                claim_seen=close_seen=0
                if stable_since is None:
                    stable_since=self.now()
                if self.now()-stable_since>=2:
                    return
            elif state not in {'unknown','loading'}:
                raise StopRun(f'Expected lobby/login rewards; saw {state}.')
            else:
                stable_since=None
                claim_seen=close_seen=0
            self.driver.wait(.2)
        raise StopRun('Lobby did not settle: the login reward action did not settle or its caption was unreadable.')

    def wait_for_afk_disconnect(self,seconds):
        """Passively watch a stable TDS lobby for Roblox's exact AFK disconnect dialog."""
        if type(seconds) is not int or not 1200<=seconds<=1800:
            raise StopRun('AFK lobby monitoring is bounded to 1200..1800 seconds.',kind='setup')
        stable_lobby=0
        lobby_deadline=self.now()+60
        while self.now()<lobby_deadline:
            if self.control.paused():
                raise StopRun('Pause requested during the no-input AFK lobby check.',kind='user_stop')
            frame=self.frame(record_latest=False)
            state=self.observer.observe(frame).state
            if state=='lobby':
                stable_lobby+=1
                if stable_lobby>=2:
                    if self.control.paused():
                        raise StopRun('Pause requested during the no-input AFK lobby check.',kind='user_stop')
                    break
            elif state in {'unknown','loading'}:
                stable_lobby=0
            else:
                raise StopRun(f'AFK lobby check requires a stable TDS lobby; saw {state}.',kind='setup')
            self.driver.wait(.2)
        else:
            raise StopRun('AFK lobby check could not confirm two stable TDS lobby reads.',kind='setup')

        started=self.now()
        deadline=started+seconds
        next_heartbeat=started+30
        stable_disconnect=0
        uncertain_since=None
        unverified_disconnect_since=None
        self.status('idle_lobby_monitor_started',idle_requested_seconds=seconds,
                    capture_interval_seconds=1,no_game_input=True,stable_lobby_reads=stable_lobby)
        while self.now()<deadline or stable_disconnect>0 or unverified_disconnect_since is not None:
            if self.control.paused():
                raise StopRun('Pause requested during the no-input AFK lobby check.',kind='user_stop')
            remaining=max(0.0,deadline-self.now())
            self.driver.wait(min(1.0,remaining) if remaining>0 else .2)
            if self.control.paused():
                raise StopRun('Pause requested during the no-input AFK lobby check.',kind='user_stop')
            frame=self.frame(record_latest=False)
            state=self.observer.observe(frame).state
            elapsed=round(self.now()-started,1)
            if state=='disconnect':
                from .recovery import disconnect_prompt
                if not disconnect_prompt(frame):
                    stable_disconnect=0
                    if unverified_disconnect_since is None:
                        unverified_disconnect_since=self.now()
                    elif self.now()-unverified_disconnect_since>8:
                        self.save_frame(frame,'idle_disconnect_unverified.png')
                        self.status('idle_disconnect_unverified',idle_elapsed_seconds=elapsed,no_game_input=True)
                        raise StopRun('Disconnect screen did not show the exact Disconnected, Leave and Reconnect labels; no recovery input sent.',kind='setup')
                else:
                    stable_disconnect+=1
                    uncertain_since=None
                    unverified_disconnect_since=None
                    if stable_disconnect>=2:
                        self.save_frame(frame,'idle_disconnect_confirmed.png')
                        self.control.context['idle_lobby_disconnect_confirmed']=True
                        self.status('idle_disconnect_confirmed',idle_elapsed_seconds=elapsed,
                                    stable_disconnect_reads=stable_disconnect,no_game_input=True)
                        raise StopRun('Stable natural Roblox disconnect observed during no-input TDS lobby idle.',kind='failure')
            elif state=='lobby':
                stable_disconnect=0
                uncertain_since=None
                unverified_disconnect_since=None
            elif state in {'unknown','loading'}:
                stable_disconnect=0
                unverified_disconnect_since=None
                if uncertain_since is None:
                    uncertain_since=self.now()
                elif self.now()-uncertain_since>15:
                    self.save_frame(frame,'idle_lobby_state_unverified.png')
                    self.status('idle_lobby_state_unverified',state=state,idle_elapsed_seconds=elapsed,no_game_input=True)
                    raise StopRun('TDS lobby state remained unreadable for 15 seconds during AFK monitoring.',kind='setup')
            else:
                self.save_frame(frame,'idle_lobby_interrupted.png')
                self.status('idle_lobby_interrupted',state=state,idle_elapsed_seconds=elapsed,no_game_input=True)
                raise StopRun(f'TDS left the lobby during the no-input AFK check (state={state}); recovery was not started.',kind='setup')
            if self.now()>=next_heartbeat:
                self.status('idle_lobby_monitoring',idle_elapsed_seconds=elapsed,
                            idle_remaining_seconds=max(0,round(deadline-self.now())),no_game_input=True)
                next_heartbeat=self.now()+30
        self.control.context['idle_lobby_monitor_completed']=True
        self.status('idle_lobby_monitor_complete',idle_observed_seconds=round(self.now()-started,1),
                    disconnect_observed=False,no_game_input=True)

    def enter_survival_menu(self):
        """Use the verified direct Survival view or the older two-step menu."""
        opened=self.transition('open_play')
        if opened=='play_menu':
            return self.transition('survival')
        if opened in {'survival_menu','survival_menu_2200','survival_menu_current'}:
            return opened
        raise StopRun(f'Play did not reach a verified Survival menu: {opened}.',kind='setup')

    def preflight(self):
        if self.auto_equip:
            raise StopRun('Auto Equip unavailable: the current UI does not expose five explicit EMPTY labels. Equip manually.', kind='setup')
        self.lobby()
        inventory=self.transition('open_inventory')
        if getattr(self,'preset_name',None) is not None:
            self.allowed=set(INVENTORY_LIST_STATES)
            self._apply_preset_and_prove()
        else:
            if inventory in INVENTORY_LIST_STATES:
                self.transition('scout_details')
            deadline=self.now()+5
            stable=0
            while self.now()<deadline:
                frame=self.frame()
                stable=stable+1 if verify_inventory(frame) is None else 0
                if stable>=2:
                    self.save_frame(frame,'loadout_identity.png')
                    break
                self.driver.wait(.2)
            else:
                raise StopRun('Equipped Scout/Golden label/slot-1 perk not confirmed; skin portraits are not checked.',kind='setup')
        self.transition('close_inventory')
        self.lobby()
        self.enter_survival_menu()
        for name in MENU_ROUTE[2:]:
            self.transition(name)
        # The vote room can verify while the hotbar is still animating.
        # Reobserve without action and require two exact, matching quotes.
        previous_price = None
        deadline = self.now() + READ_SECONDS
        while self.now() < deadline:
            frame = self.frame()
            if self.observer.observe(frame).state != 'map_vote':
                raise StopRun('Map vote changed while verifying the Scout hotbar.', kind='setup')
            bar = read_hotbar(frame, slot=1)
            price = bar.price if bar.valid else None
            if price is not None and price == previous_price:
                self.status('loadout_verified', placement_price=price)
                return
            previous_price = price
            self.driver.wait(.2)
        raise StopRun('Require Scout in slot 1 and no tower prices in slots 2..5.',kind='setup')

    def preflight_hardcore(self):
        """Verify exact searched equipped names; the in-match hotbar decides slots.

        Inventory tile graphics, borders and edge energy never authorize a
        loadout or Equip input. Unknown or unequipped names stop without edits.
        """
        if self.auto_equip:
            raise StopRun('Auto Equip unavailable: equip the required towers manually.',kind='setup')
        state=self.observer.observe(self.frame()).state
        if state in INVENTORY_LIST_STATES:
            self.transition('close_inventory')
        self.lobby()
        inventory=self.transition('open_inventory')
        if inventory not in INVENTORY_LIST_STATES:
            raise StopRun(f'Hardcore inventory did not open: {inventory}.',kind='setup')
        self.allowed=set(INVENTORY_LIST_STATES)
        if getattr(self,'preset_name',None) is not None:
            self._apply_preset_and_prove()
        else:
            observed=[]
            optional=getattr(self,'optional_tower_profile',None)
            required=tuple(self.hardcore_plan.required_loadout)
            if optional is not None:
                required+=((4,optional.name),)
            for slot,tower in required:
                target=tower.casefold()
                self.status('hardcore_tower_search',tower=tower,slot=slot)
                detail=self.navigator.search_tower(target)
                if detail!=(target,'unequip'):
                    raise StopRun(f'{tower} must be manually equipped and positively searched.',kind='setup')
                # search_tower already requires two stable exact name/action reads.
                # Only a separate perk fact needs new observations here.
                if slot==4 and optional.perk=='Golden':
                    for attempt in range(2):
                        if verify_inventory(self.frame()) is not None:
                            raise StopRun('The configured slot-4 Scout requires a verified Golden perk.',kind='setup')
                        if attempt==0:self.driver.wait(.15)
                if target=='crook boss' and is_hardcore_v2(self.strategy_id):
                    perk_evidence=self.navigator.verify_regular_crook_boss()
                    self.status('hardcore_regular_crook_verified', evidence=perk_evidence)
                observed.append(target)
            self.save_frame(self.frame(),'hardcore_loadout_identity.png')
            self.status('hardcore_inventory_verified',equipped_names=observed,
                        equip_actions=0,slot_order='pending_in_match_text_verification',
                        occupancy_graphics_authoritative=False)
        self.transition('close_inventory')
        self.lobby()
        self.enter_survival_menu()
        self.transition('hardcore')
        self.select_hardcore_solo()

    def verified_optional_placement(self,result):
        """Use the same complete receipt predicate as the rotation journal."""
        from .run_config import LegConfig
        from .rotation_journal import verified_success
        from .registry import resolve_strategy
        tower=getattr(self,'optional_tower_profile',None)
        if tower is None or not tower.qualified or not getattr(self,'_rotation_preflight',False):
            return False
        try:
            profile=getattr(self,'strategy_profile',None) or resolve_strategy('hardcore_gems_xp',1,ROOT)
            leg=LegConfig(profile.key,profile.revision,optional_tower_key=tower.key,
                          optional_tower_revision=tower.revision,objective='gems_and_placement')
            proof={'strategy_key':profile.key,'strategy_revision':profile.revision,
                   'map_name':profile.map_name,'mode':profile.mode,
                   'solo_verified':True,'loadout_verified':True,'perk_verified':True,'profile_verified':True,
                   'optional_tower_key':tower.key,'optional_tower_revision':tower.revision}
            return verified_success(leg,result,proof,root=ROOT)
        except ValueError:
            return False

    def verify_hardcore_hotbar(self):
        """Verify slot order from exact hover text; never trust inventory artwork."""
        from .loadout import OPTIONAL_EXP_TOWERS
        expected=self.hardcore_plan.required_loadout
        found=['','','','','']
        hud_reader=HudReader(hardcore=True)

        def ready_frame():
            frame=self.frame(record_latest=False)
            hud=hud_reader.read(frame)
            if (hud.tower_count not in {0,None} or hud.wave is not None
                    or vote_players(frame) not in {1,None}):
                self.save_frame(frame,'hardcore_hotbar_state_changed.png')
                raise StopRun('Solo Ready or zero-tower count changed during hotbar verification.',kind='setup')
            return frame if (hud.tower_count==0 and vote_players(frame)==1
                             and wretched_match_ready(frame,self.observer,self.ocr)) else None

        for slot,tower in expected:
            self.pause()
            self.driver.move(*HARDCORE_HOTBAR_POINTS[slot])
            deadline=self.now()+3
            previous=None
            while self.now()<deadline:
                self.pause()
                frame=ready_frame()
                name=read_hardcore_hotbar_name(frame,slot,self.ocr) if frame is not None else None
                if name is not None and name==previous:
                    if name!=tower.casefold():
                        raise StopRun(f'Slot {slot} contains {name}; expected {tower}.',kind='setup')
                    found[slot-1]=name
                    self.save_frame(frame,f'hardcore_hotbar_slot_{slot}.png')
                    break
                previous=name
                self.driver.wait(.15)
            else:
                self.save_frame(self.frame(),f'hardcore_hotbar_slot_{slot}_unverified.png')
                raise StopRun(f'Solo Ready/zero count or native name tooltip at slot {slot} did not verify twice.',kind='setup')

        optional=None
        selected_profile=getattr(self,'optional_tower_profile',None)
        xp_mode=self.strategy_id==PLAN_V2_XP_ID
        # Neither an image-edge occupancy classifier nor a blank inventory
        # tile can claim a fourth tower. Detect only exact in-match name text.
        # An unrecognized priced slot stops rather than guessing tower identity.
        for slot in (4,5):
            self.pause()
            self.driver.move(*HARDCORE_HOTBAR_POINTS[slot])
            deadline=self.now()+3
            prior=None
            empty_reads=0
            while self.now()<deadline:
                self.pause()
                frame=ready_frame()
                if frame is None:
                    prior=None
                    empty_reads=0
                    self.driver.wait(.15)
                    continue
                if selected_profile is not None:
                    name=read_hardcore_hotbar_name(frame,slot,self.ocr,optional=True,
                                                  expected=selected_profile.name.casefold())
                else:
                    name=read_hardcore_hotbar_name(frame,slot,self.ocr,optional=True)
                price=wretched_price(frame,slot,self.ocr)
                if slot==5 and name is not None:
                    raise StopRun('Slot 5 has a tower tooltip; leave slot 5 empty.',kind='setup')
                if slot==4 and name is not None and not xp_mode:
                    raise StopRun('Slot 4 contains a tower; select the separate Hardcore + XP strategy.',kind='setup')
                reading=(name,price) if selected_profile is not None else name
                if slot==4 and name is not None and reading==prior and price is not None:
                    if selected_profile is None:
                        optional=OPTIONAL_EXP_TOWERS[name]
                    elif (name,price)==(selected_profile.name.casefold(),selected_profile.reference_price):
                        optional=selected_profile.name
                    else:
                        raise StopRun('Slot 4 tower or live quote differs from the configured profile.',kind='setup')
                    found[3]=name
                    self.save_frame(frame,'hardcore_hotbar_slot_4.png')
                    break
                if name is None and price is None:
                    empty_reads+=1
                    if empty_reads>=3:
                        break
                else:
                    empty_reads=0
                prior=reading
                self.driver.wait(.15)
            else:
                self.save_frame(self.frame(),f'hardcore_hotbar_slot_{slot}_unverified.png')
                raise StopRun(f'Slot {slot} has unknown name or nonempty price text; check loadout manually.',kind='setup')
        if xp_mode and optional is None:
            raise StopRun('XP strategy requires the exact slot-4 tower name and a $200–$10,000 quote.',kind='setup')
        self.hardcore_optional_tower=optional
        self.hardcore_optional_slot_occupied=bool(optional)
        if verify_hardcore_loadout(tuple(found),optional_tower=optional.casefold() if optional else None,
                                   require_optional=xp_mode):
            raise StopRun('Required Hardcore hotbar slot names did not verify.',kind='setup')
        self.driver.move(1500,500)
        self.status('hardcore_loadout_verified',confirmed_loadout=found,
                    optional_xp_tower=optional,optional_branch=bool(optional),
                    occupancy_evidence='text_tooltips_and_price_absence_only')

    def confirm_hardcore_inventory(self):
        """Require two matching unobstructed inventory reads, without input."""
        expected={(True,True,True,False,False)}
        if self.strategy_id==PLAN_V2_XP_ID:
            expected.add((True,True,True,True,False))
        deadline=self.now()+8
        previous=None
        frame=None
        while self.now()<deadline:
            self.pause()
            frame=self.frame(record_latest=False)
            current=read_slot_occupancy(frame)
            if current in expected and read_selected_tower(frame)==('farm','unequip'):
                if current==previous:
                    return current,frame
                previous=current
            else:
                previous=None
            self.driver.wait(.25)
        if frame is not None:
            self.save_frame(frame,'hardcore_loadout_obscured.png')
        raise StopRun('Hardcore required loadout or empty slot 5 did not verify exactly.',kind='setup')

    def play_hardcore_v2(self,matches,*,prepare_only=False,continuous=False):
        """Play one verified Wretched Front match, then restart in place."""
        from .hardcore_match import HardcoreMatchV2

        root=self.output
        completed=[]
        rotation=getattr(self,'rotation',None)
        self.totals.setdefault('early_results',0)
        self.totals.setdefault('observed_early_results',0)
        self.totals.setdefault('gems_total',0)
        self.totals.setdefault('gem_cycles',0)
        if self.strategy_id==PLAN_V2_XP_ID:
            self.totals.setdefault('xp_placement_cycles',0)
            self.totals.setdefault('xp_unplaced_cycles',0)
        try:
            index=1
            while continuous or index<=matches:
                self.output=root/f'hardcore_cycle_{index:03d}'
                self.output.mkdir()
                if shutil.disk_usage(self.output).free<2*1024**3:
                    raise StopRun('Less than 2 GiB free on the evidence disk.',kind='storage')
                self.check_strategy_profile(getattr(self,'profile_path',None))
                if index==1:
                    self.preflight_hardcore()
                    self.choose_map(self.hardcore_plan.map_name)
                    prepared=self.prepare_hardcore_match()
                    self.verify_hardcore_hotbar()
                    self._rotation_preflight=True
                else:
                    # Restart Match retains the map/loadout; only verify the
                    # fresh zero-tower Ready screen. The new runner separately
                    # checks and binds the current camera before placements.
                    self.prepare_hardcore_match()
                runner=HardcoreMatchV2(self)
                if prepare_only:
                    runner.align_camera()
                    prepared.update(camera_calibrated=True,terrain_plan_validated=True)
                    return prepared
                if getattr(self,'_at_match_boundary',False) and self.control.finish_after_match_requested():
                    raise StopRun('Stop after match requested; no new match started.',kind='user_stop')
                self._at_match_boundary=False
                self.totals['attempts']+=1
                result=runner.run()
                tower=getattr(self,'optional_tower_profile',None)
                if tower is not None:
                    result.update(optional_tower_key=tower.key,optional_tower_revision=tower.revision)
                self._at_match_boundary=True
                # A direct restart needs a complete, twice-read supported
                # receipt and a fresh independent control check.
                verified_defeat=(
                    result['status'] in {'early_result','late_result','unverified_reward','reward_mismatch'}
                    and result.get('outcome')=='defeat'
                    and type(result.get('result_wave')) is int
                    and 1<=result['result_wave']<=45
                    and type(result.get('confirmed_actions')) is int
                    and 0<=result['confirmed_actions']<=(76 if self.strategy_id==PLAN_V2_XP_ID else 75)
                    and type(result.get('displayed_gems')) is int
                    and result['displayed_gems']>=0
                    and result.get('stop_kind') is None)
                if result['status']=='early_result':
                    self.totals['observed_early_results']+=1
                    if verified_defeat:
                        self.totals['early_results']+=1
                credited=(result['status']=='result_verified' and type(result.get('displayed_gems')) is int
                          and result['displayed_gems']==137)
                if credited:
                    result['reward_verification']='result_screen_only'
                elif result['status']=='result_verified':
                    result['status']='reward_mismatch'
                if result['status'] in {'early_result','late_result','unverified_reward','reward_mismatch'}:
                    wave=result.get('result_wave')
                    if type(wave) is int and wave!=self.hardcore_plan.finish_wave:
                        reason=f'Hardcore result wave {wave} did not meet the wave-30 target.'
                    elif wave is None or result.get('displayed_gems') is None:
                        reason='Hardcore outcome observed without a fully readable result receipt.'
                    elif result['displayed_gems']!=137:
                        reason='Hardcore result did not show the required 137 Gems.'
                    else:
                        reason='Hardcore result lacked required outcome, wave, or defense evidence.'
                    self.uncredited(result,reason,continuous=continuous)
                evidence=self.output/'result.json'
                write_json(evidence,result)
                if credited:
                    # Keep displayed currency independent of the optional placement objective.
                    self.totals['gems_total']+=137
                    self.totals['gem_cycles']+=1
                    self.totals['matches_completed']+=1
                placement_credited=(credited and self.strategy_id==PLAN_V2_XP_ID
                                    and self.verified_optional_placement(result))
                if credited and self.strategy_id==PLAN_V2_XP_ID:
                    self.totals['xp_placement_cycles']+=int(placement_credited)
                    self.totals['xp_unplaced_cycles']+=int(not placement_credited)
                previous_leg=None
                objective=(rotation.config.legs[rotation.progress.leg_index].objective
                           if rotation is not None else getattr(self,'objective',None) or 'gems')
                objective_credited=(credited and (objective!='gems_and_placement' or placement_credited))
                if objective_credited:
                    self.control.direct_replays=0
                elif credited:
                    self.uncredited(result,'The Gem receipt is verified, but the required optional placement is unverified.',
                                    continuous=continuous)
                    write_json(evidence,result)
                    verified_defeat=True
                if rotation is not None:
                    journal_credit,previous_leg=self.record_rotation_receipt(
                        rotation,result,evidence.resolve(),self.totals['attempts'])
                    if journal_credit!=objective_credited:
                        raise StopRun('Hardcore result disagrees with the rotation credit requirements.', kind='strategy')
                completed.append(result)
                if continuous and len(completed)>10:
                    completed.pop(0)
                if self.control.finish_after_match_requested():
                    reason='Stopped after the current match; no restart sent.'
                    self.status('stopped',reason=reason,stop_kind='user_stop',result=result)
                    return {'status':'stopped','stop_kind':'user_stop','reason':reason,
                            'matches':completed,**self.totals}
                if rotation is not None:
                    if rotation.progress.completed:
                        return {'status':'rotation_complete','matches':completed,**self.totals}
                    if (previous_leg.leg_index!=rotation.progress.leg_index
                            or previous_leg.loop_index!=rotation.progress.loop_index):
                        if self.rotation_loadout_changed(rotation):
                            return {'status':'rotation_switch','matches':completed,**self.totals}
                        self.objective=rotation.config.legs[rotation.progress.leg_index].objective
                        objective=self.objective
                self.status(result['status'],result=result)
                replay=(continuous and verified_defeat and self.allow_direct_replay(result))
                if not objective_credited and not replay:
                    break
                if not continuous and index>=matches:
                    break
                self.transition('restart_match',uncredited_result=result)
                index+=1
            summary={'status':completed[-1]['status'],'matches':completed,**self.totals}
            if objective=='gems_and_placement' and not objective_credited:
                summary['status']='stopped'
            for field in ('stop_kind','reason'):
                if field in completed[-1]:
                    summary[field]=completed[-1][field]
            return summary
        finally:
            self.output=root

    def select_hardcore_solo(self):
        """Select Solo on its Hardcore menu, then verify the voting-room count."""
        self.wait_state('squad_hardcore',3)
        self.save_frame(self.frame(),'hardcore_solo_menu.png')
        self.transition(HARDCORE_MENU_ROUTE[3])
        deadline=self.now()+3
        stable=0
        while self.now()<deadline:
            frame=self.frame()
            if self.observer.observe(frame).state=='map_vote' and vote_players(frame)==self.hardcore_plan.squad_size:
                stable+=1
                if stable>=2:
                    self.save_frame(frame,'hardcore_solo_confirmed.png')
                    break
            else:
                stable=0
            self.driver.wait(.2)
        else:
            raise StopRun('Hardcore Solo voting-room count was not confirmed twice; no movement or vote sent.',kind='setup')
        self.status('hardcore_solo_confirmed',mode=self.hardcore_plan.mode,
                    squad_size=self.hardcore_plan.squad_size)

    def _equip_hardcore_tower(self,tower,slot,expected_occupancy):
        """One authorized Equip click after exact-name and slot checks."""
        point=inventory_equip_point(self.frame(),self.ocr)
        if point is None:
            raise StopRun('Equip button text location is unreadable; no click sent.',kind='setup')

        def gate():
            frame=self.frame()
            if (self.observer.observe(frame).state not in INVENTORY_LIST_STATES
                    or read_selected_tower(frame)!=(tower,'equip')
                    or read_slot_occupancy(frame)!=expected_occupancy
                    or not same_inventory_button(inventory_equip_point(frame,self.ocr),point)):
                raise StopRun(f'{tower.title()} Equip precondition changed; no click sent.',kind='setup')

        previous=self.driver.before_click
        self.driver.before_click=gate
        try:
            self.driver.click(*point)
        finally:
            self.driver.before_click=previous

        expected=list(expected_occupancy)
        expected[slot-1]=True
        expected=tuple(expected)
        deadline=self.now()+4
        stable=0
        while self.now()<deadline:
            frame=self.frame()
            if (read_selected_tower(frame)==(tower,'unequip')
                    and read_slot_occupancy(frame)==expected):
                stable+=1
                if stable>=2:
                    return
            else:
                stable=0
            self.driver.wait(.15)
        raise StopRun(f'{tower.title()} equip result did not verify; no repeated click sent.',kind='setup')

    def prepare_hardcore_match(self):
        """Stop at a fresh Wretched Front match with no tower-placement input."""
        deadline=self.now()+4
        stable=0
        hud_reader=HudReader(hardcore=True)
        while self.now()<deadline:
            frame=self.frame()
            hud=hud_reader.read(frame)
            if wretched_match_ready(frame,self.observer,self.ocr) and hud.tower_count==0:
                stable+=1
                if stable>=2:
                    self.save_frame(frame,'hardcore_match_ready.png')
                    self.status('hardcore_match_ready',map=self.hardcore_plan.map_name,
                                mode=self.hardcore_plan.mode,squad_size=self.hardcore_plan.squad_size,
                                tower_count=hud.tower_count,camera_calibrated=False,
                                terrain_plan_validated=False,no_tower_placements=True)
                    return {'status':'hardcore_map_loaded','matches':[],
                            'map':self.hardcore_plan.map_name,'mode':self.hardcore_plan.mode,
                            'squad_size':self.hardcore_plan.squad_size,'tower_count':0,
                            'camera_calibrated':False,'terrain_plan_validated':False,
                            'no_tower_placements':True}
            else:
                stable=0
            self.driver.wait(.2)
        raise StopRun('Hardcore Wretched Front match-ready state and zero towers did not stabilize.',kind='setup')

    def boards(self,timeout=4,*,vip_return=False):
        deadline=self.now()+timeout
        while self.now()<deadline:
            frame=self.frame()
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map vote screen changed while reading boards.')
            boards=read_boards(frame,**self.voting_options())
            # After VIP, four boxes alone are not the success condition.
            # Hold still within the existing read budget until the title settles.
            if len(boards)==4 and (not vip_return or find_target(boards,'Dead Ahead') is not None):
                return boards
            self.driver.wait(.2)
        if vip_return:
            raise StopRun('VIP return did not establish Dead Ahead among all four physical boards.')
        raise StopRun('All four board headers were not readable; no board index guessed.')

    def voting_options(self):
        return {'holiday':True} if getattr(self,'holiday_voting',False) else {}

    def face_boards(self):
        self.status('voting_camera')
        stable=0
        coarse=alignment=0
        phase_alignment=0
        trace=[]
        entry_row=None
        camera_points=None
        camera_move=(0,0)
        search_direction=0
        missing_rows=0
        empty_rows=0
        entry_micro_probe_used=False
        last_pre_entry_row=None
        sidestep_before=sidestep_after=None
        self._holiday_entry_lateral=False
        for index in range(42):  # Search/alignment, lateral confirmation, two final reads.
            self.pause()
            frame=self.frame()
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed during the board-row camera search.')
            if index==0:
                self.save_frame(frame,'voting_spawn.png')
            if self._holiday_entry_lateral and sidestep_after is None:
                sidestep_after=frame
            diagnostics={}
            row=spawn_board_row(frame,holiday=True,diagnostics=diagnostics) if getattr(self,'holiday_voting',False) else spawn_board_row(frame)
            if row is None and not getattr(self,'holiday_voting',False):
                row=spawn_board_row(frame,holiday=True,diagnostics=diagnostics)
                if row is not None:
                    self.holiday_voting=True
                    stable=0
            holiday=getattr(self,'holiday_voting',False)
            projected=False
            panels=diagnostics.get('panels',())
            if holiday:
                if row is not None and len(panels)==4:
                    camera_points=tuple(((x1+x2)/2,(y1+y2)/2) for x1,y1,x2,y2 in panels)
                elif diagnostics.get('partial_row'):
                    points=_camera_row_projection(camera_points,panels,camera_move)
                    if points is not None:
                        camera_points=points
                        row=tuple(sum(point[i] for point in points)/4 for i in (0,1))
                        projected=True
                if row is None:
                    camera_points=None
            preceding_move,camera_move=camera_move,(0,0)
            trace.append({'row':row,'holiday':holiday,'projected_camera_only':projected,'panels':panels})
            missing_rows=missing_rows+1 if row is None else 0
            empty_rows=empty_rows+1 if row is None and not panels else 0
            if row is None:
                entry_row=None
            center=1010 if self._holiday_entry_lateral else 986
            bounds=(1000,1025) if self._holiday_entry_lateral else (983,992)
            if holiday and not self._holiday_entry_lateral and row is not None and not projected and len(panels)==4:
                last_pre_entry_row=(row,panels)
            centered=(bounds[0]<=row[0]<=bounds[1] and 301<=row[1]<=307) if row and holiday else bool(row and 975<=row[0]<=1005 and 285<=row[1]<=330)
            if centered and holiday and not projected and not self._holiday_entry_lateral:
                if not holiday_platform(frame):
                    raise StopRun('Both wooden margins are required before the measured holiday sidestep.')
                if entry_row is None or any(abs(a-b)>3 for a,b in zip(row,entry_row)):
                    entry_row=row
                    camera_move=(0,0)
                    self.driver.wait(.2)
                    continue
                sidestep_before=frame
                self.driver.key('A',.15)
                self._holiday_entry_lateral=True
                entry_micro_probe_used=False
                stable=0
                phase_alignment=0
                entry_row=None
                camera_points=None
                camera_move=(0,0)
                search_direction=0
                self.driver.wait(.2)
                continue
            if centered and not projected:
                # Reuse the staging pose's frontal window rather than chase
                # a fractional centroid behind a post. Require two stationary
                # real rows; the full entry/terrain gate still precedes W.
                stable=(1 if holiday and (entry_row is None or any(abs(a-b)>3 for a,b in zip(row,entry_row)))
                        else stable+1)
                entry_row=row
                if stable>=2:
                    self.save_frame(frame,'voting_aligned.png')
                    self.status('voting_camera_verified',coarse_turns=coarse,alignment_turns=alignment,row_center=row)
                    return
                self.driver.wait(.2)
                continue
            stable=0
            entry_row=None  # Movement or projected geometry invalidates stationary proof.
            if phase_alignment>12:
                break  # The final edge probe may only requalify a centered row.
            if row:
                if phase_alignment==12:
                    prior=trace[-2]
                    previous,previous_panels=prior['row'],prior['panels']
                    # An anchored approach ended a fraction short of the
                    # pre-sidestep window. Allow one more 1px camera turn.
                    if not (holiday and not self._holiday_entry_lateral and not projected
                            and preceding_move==(-1,0) and 0<bounds[0]-row[0]<=.5
                            and 301<=row[1]<=307 and previous and not prior['projected_camera_only']
                            and len(panels)==len(previous_panels)==4
                            and 0<row[0]-previous[0]<=2
                            and all(abs(a-b)<=3 for p,q in zip(panels,previous_panels) for a,b in zip(p,q))
                            and holiday_platform(frame)):
                        break
                alignment+=1
                phase_alignment+=1
                # Live 40px drag moved the row 36.75px; correct half the error.
                limit=60 if holiday else 120
                dx=max(-limit,min(limit,round((row[0]-(center if holiday else 990))*.5)))
                dy=max(-45,min(45,round((row[1]-(304 if holiday else 307))*.5)))
                if holiday and not projected and 301<=row[1]<=307:
                    # A real row just outside the current pose window needs a
                    # small approach to its nearest valid edge, not a sweep
                    # toward center behind the holiday post.
                    edge=min(bounds[1]-1,max(bounds[0]+1,row[0]))
                    if 0<abs(row[0]-edge)<=12:
                        delta=row[0]-edge
                        dx=(1 if delta>0 else -1)*max(1,min(4,round(abs(delta)*.5)))
                        dy=0
                if projected and dx==0 and dy==0:
                    dx=4*(search_direction or 1)
                self.driver.orbit(dx,dy)
                camera_move=(dx,dy)
                if dx:
                    search_direction=1 if dx>0 else -1
            else:
                if coarse>=24:
                    break
                coarse+=1
                # A post can hide one of the new panels. A small camera-only
                # search exposes it; three panels never authorize any walking.
                # Continue the measured correction when a fixed post briefly
                # hides a panel. Always searching right caused a camera loop.
                if holiday:
                    direction=search_direction or (-1 if self._holiday_entry_lateral else 1)
                    if empty_rows>=4:
                        # No real board anchors remain. The local reversing
                        # probe otherwise oscillates over the same tiny arc
                        # even when the camera faces away from the boards.
                        # Reuse the established coarse orbit in one direction;
                        # the original 24-search/42-read limits still apply.
                        dx=120*direction
                    else:
                        if missing_rows%8>=4:
                            direction=-direction
                        dx=20*direction
                    if (not self._holiday_entry_lateral and last_pre_entry_row is not None
                            and len(panels)==3 and missing_rows<=3 and direction<0):
                        previous,previous_panels=last_pre_entry_row
                        merged=max(b[2]-b[0] for b in panels)>1.65*max(b[2]-b[0] for b in previous_panels)
                        # A central post can merge two titles right at the
                        # near edge. Keep the camera search from overshooting.
                        if merged and 0<bounds[0]-previous[0]<=3 and 301<=previous[1]<=307:
                            dx=-4
                    if (not self._holiday_entry_lateral and not entry_micro_probe_used
                            and missing_rows==1 and len(trace)>1 and len(panels)==3
                            and preceding_move==(-2,0)):
                        prior=trace[-2]
                        measured,real=prior['row'],prior['panels']
                        # Two unchanged left panels anchor the measured view;
                        # the other two are joined by the Christmas post.
                        if (measured and not prior['projected_camera_only'] and len(real)==4
                                and 3.5<=bounds[0]-measured[0]<=4.25 and 301<=measured[1]<=307
                                and all(abs(panels[i][k]-real[i][k])<=3
                                        for i in (0,1) for k in range(4))
                                and abs(panels[2][0]-real[2][0])<=3
                                and abs(panels[2][2]-real[3][2])<=3
                                and panels[2][2]-panels[2][0]>1.65*max(b[2]-b[0] for b in real)):
                            dx=-4
                            entry_micro_probe_used=True
                    if (not self._holiday_entry_lateral and not entry_micro_probe_used and missing_rows==1
                            and len(trace)>1 and len(panels)==3 and -10<=preceding_move[0]<=-7
                            and abs(preceding_move[1])<=1):
                        prior=trace[-2]
                        previous,previous_panels=prior['row'],prior['panels']
                        # Left-middle board disappeared behind the post.
                        # Probe between the last real row and the coarse sweep.
                        if (previous and not prior['projected_camera_only'] and len(previous_panels)==4
                                and 12<=bounds[0]-previous[0]<=17 and 301<=previous[1]<=307
                                and all(0<=box[k]-previous_panels[j][k]<=13 if k in (0,2)
                                        else abs(box[k]-previous_panels[j][k])<=2
                                        for box,j in zip(panels,(0,2,3)) for k in range(4))):
                            dx=-6
                            entry_micro_probe_used=True
                    if (self._holiday_entry_lateral and not entry_micro_probe_used
                            and missing_rows==1 and len(trace)>1 and len(panels) in (3,4)
                            and -4<=preceding_move[0]<=-1 and preceding_move[1]==0):
                        prior=trace[-2]
                        previous,previous_panels=prior['row'],prior['panels']
                        # With both outside panels still in place, try one
                        # small continuation instead of jumping past the gap.
                        if (previous and not prior['projected_camera_only'] and len(previous_panels)==4
                                and 0<bounds[0]-previous[0]<=4 and 301<=previous[1]<=307
                                and all(abs(panels[i][k]-previous_panels[i][k])<=8
                                        for i in (0,-1) for k in range(4))):
                            dx=-3
                            entry_micro_probe_used=True
                else:
                    dx=20 if diagnostics.get('partial_row') else 120
                self.driver.orbit(dx,0)
                camera_move=(dx,0)
            self.driver.wait(.2)
        if sidestep_before is not None:
            self.save_frame(sidestep_before,'voting_sidestep_before_failure.png')
        if sidestep_after is not None:
            self.save_frame(sidestep_after,'voting_sidestep_after_failure.png')
        write_json(self.output/'holiday_camera_failure.json',{'trace':trace})
        self.status('voting_camera_unconfirmed',coarse_turns=coarse,alignment_turns=alignment,camera_trace=trace)
        raise StopRun('Distant board row was not verified; no walking or vote sent.')

    def stage_holiday_rail(self):
        """Reach the measured panel pose while staying on the wooden platform."""
        self.status('holiday_rail_entry')
        moves=('W',)*4 if getattr(self,'_holiday_entry_lateral',False) else ('A','W','W','W','W')
        for index in range(len(moves)+1):
            self.pause()
            frame=self.frame()
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed at the holiday railway.')
            if not holiday_platform(frame):
                raise StopRun('Both wooden margins are required before the measured holiday rail entry.')
            self.save_frame(frame,f'holiday_entry_{index}.png')
            if holiday_rail_entry(frame):
                depth=holiday_rail_depth(frame,staging=True)
                if depth is None:
                    # A passing train can obscure the physical edge. Never walk
                    # further on missing or contradictory edge evidence.
                    for _ in range(3):
                        self.driver.wait(.25)
                        self.pause()
                        frame=self.frame()
                        if self.observer.observe(frame).state!='map_vote' or not holiday_platform(frame):
                            raise StopRun('Rail entry changed during physical platform depth verification.')
                        # A moving obstruction can temporarily hide a caption.
                        # Stay still within the existing budget; only a fresh
                        # complete entry and measured depth can authorize exit.
                        if not holiday_rail_entry(frame):
                            continue
                        depth=holiday_rail_depth(frame,staging=True)
                        if depth is not None:
                            break
                    if depth is None:
                        raise StopRun('Physical platform depth could not be verified.')
                if depth:
                    return
            else:
                recenter=holiday_rail_recenter(frame)
                if recenter is not None:
                    self.driver.orbit(recenter,0)
                    self.driver.wait(.35)
                    previous=None
                    stable=0
                    for _ in range(4):
                        self.pause()
                        fresh=self.frame()
                        if self.observer.observe(fresh).state!='map_vote' or not holiday_platform(fresh):
                            raise StopRun('The stationary holiday rail correction could not be verified; no further walking.')
                        depth=holiday_rail_depth(fresh)
                        if depth is False:
                            raise StopRun('The stationary holiday rail correction found shallow depth; no further walking.')
                        row=_holiday_header_boxes(fresh) if depth is True and holiday_rail_entry(fresh) else ()
                        if len(row)==4:
                            if previous and any(abs(a-b)>3 for u,v in zip(previous,row) for a,b in zip(u,v)):
                                raise StopRun('The stationary holiday rail row changed after the correction; no crossing sent.')
                            previous=row
                            stable+=1
                            if stable==2:
                                self.status('holiday_rail_recenter_verified',camera_dx=recenter)
                                return
                        else:
                            # A missing caption can settle while stationary.
                            # Both fresh, complete entries are still required.
                            stable=0
                        self.driver.wait(.25)
                    raise StopRun('The stationary holiday rail correction could not be verified; no further walking.')
            if index==len(moves):
                raise StopRun('Measured holiday rail-entry pose was not reached within the wooden platform.')
            self.driver.key(moves[index],.15)
            self.driver.wait(.2)

    def cross_holiday_rail(self):
        """One atomic crossing from a fresh verified entry, never a rail stop."""
        def verified_frame():
            self.pause()
            frame=self.frame()
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed at the holiday railway.')
            return frame
        deadline=self.now()+20
        stable=0
        blocked_seen=False
        trace=[]
        started=self.now()
        while self.now()<deadline:
            frame=verified_frame()
            entry=holiday_rail_entry(frame)
            clear=holiday_landing_clear(frame) if entry else False
            blocked_seen=blocked_seen or (entry and not clear)
            depth=holiday_rail_depth(frame) if clear else None
            stable=stable+1 if entry and clear and depth is True and blocked_seen else 0
            # Record only the existing guarded observations, without another
            # capture/OCR read or changing clearance and recovery decisions.
            if len(trace)<80:
                trace.append({'seconds':round(self.now()-started,3),'entry':entry,
                              'clear':clear,'depth':depth,'blocked_seen':blocked_seen,'stable':stable})
            if stable>=2:
                break
            self.driver.wait(.25)
        else:
            write_json(self.output/'holiday_rail_wait.json',{'trace':trace})
            self.status('holiday_rail_wait_unconfirmed',rail_trace=trace)
            raise StopRun('Static entry and a blocked-to-clear rail sequence did not stabilize; no crossing sent.')
        write_json(self.output/'holiday_rail_wait.json',{'trace':trace})
        self.save_frame(frame,'holiday_clear_before_crossing.png')
        self.status('holiday_train_crossing',rail_trace=trace)
        self.driver.check()
        try:
            self.driver.platform.emit('key_down','W')
            self.driver.wait(.45)
            self.driver.key('SPACE',.1)
            self.driver.wait(.95)
        finally:
            self.driver.platform.emit('key_up','W')
        self.driver.wait(.35)
        previous=None
        motion_seen=False
        evidence={'samples':0,'floor_rejected':0,'panels_rejected':0,
                  'motion_rejected':0,'last':None}
        deadline=self.now()+5
        while self.now()<deadline:
            frame=verified_frame()
            panels=_holiday_header_boxes(frame)
            floor=bool(voting_floor(frame,holiday=True))
            # Reuse the existing observations; do not capture or recognize again.
            evidence['samples']+=1
            evidence['floor_rejected']+=int(not floor)
            evidence['panels_rejected']+=int(len(panels)!=4)
            evidence['last']={'floor':floor,'panels':len(panels),'motion':False}
            if not floor or len(panels)!=4:
                # A passing carriage can briefly occlude the stationary landing.
                # Wait without movement; complete floor/panel proof is mandatory.
                previous=None
                self.driver.wait(.2)
                continue
            if previous is not None and any(abs(a-b)>3 for p,q in zip(previous,panels) for a,b in zip(p,q)):
                # Jump/camera settling can move the first complete view. Input
                # stays stopped until two later complete views agree, or timeout.
                motion_seen=True
                evidence['motion_rejected']+=1
                evidence['last']['motion']=True
                previous=panels
                self.driver.wait(1)
                continue
            self.save_frame(frame,'holiday_landing_1.png' if previous else 'holiday_landing_0.png')
            if previous is not None:
                self.status('holiday_landing_verified',settled_after_motion=motion_seen)
                return
            previous=panels
            self.driver.wait(1)
        # Prior successful landing PNGs may still exist after a replay.
        # Preserve the actual final unconfirmed observation separately.
        if evidence['last'] is not None:
            self.save_frame(frame,'holiday_landing_rejected.png')
        write_json(self.output/'holiday_landing_failure.json',evidence)
        raise StopRun('Both snow margins and stationary four-panel landing did not stabilize after the rail crossing.')

    def approach_vip(self):
        steps=stable=observations=0
        stationary_until=None
        rim_pose=rim_previous=()
        rim_reads=0
        rim_requalified=False
        reacquire_turn=False
        prompt_settle_reads=0
        self._holiday_vip_view=False
        self._holiday_vip_steps=0
        self._holiday_vip_turn_before=()
        self._holiday_vip_turn_after=()
        evidence={'confirmed':False,'keycap_score':None,'literal_caption':False}
        for index in range(16):
            self.pause()
            frame=self.frame()
            self.save_frame(frame,f'vip_step_{index:02}.png')
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed while approaching VIP.')
            post_turn_row=None
            if (self._holiday_vip_view and steps==5 and self._holiday_vip_turn_before
                    and not self._holiday_vip_turn_after):
                post_turn_row=_holiday_header_boxes(frame)
                if len(post_turn_row)==4 and not reacquire_turn:
                    self._holiday_vip_turn_after=post_turn_row
            evidence=_vip_prompt_evidence(frame,**self.voting_options())
            observations+=1
            if evidence['confirmed']:
                stable+=1
                if stable>=2:
                    return steps*.15
            else:
                stable=0
                if getattr(self,'holiday_voting',False):
                    supported=voting_floor(frame,for_strafe=True,holiday=True,vip=True)
                    before_turn=steps==5 and not self._holiday_vip_view
                    if stationary_until is None and not supported:
                        # A transient partial view immediately after the recorded
                        # fifth-step turn has no stable post-turn row yet.
                        reacquire_turn=(post_turn_row is not None and len(post_turn_row)!=4
                                        and len(self._holiday_vip_turn_before)==4
                                        and not rim_requalified)
                        # After the fifth sidestep or at the checked pad rim,
                        # require the same stationary row and two floor reads.
                        rim_pose=(_holiday_header_boxes(frame)
                                  if (before_turn or steps>=6 and self._holiday_vip_view)
                                  and not rim_requalified else ())
                        # The measured oblique rim needed 1.31s for two valid
                        # samples with the same four panels. No extra move.
                        stationary_until=self.now()+(1.8 if before_turn else 1.6 if len(rim_pose)==4 or reacquire_turn else 1)
                        rim_reads=0
                        rim_previous=()
                    if stationary_until is not None:
                        if self.now()>=stationary_until:
                            raise StopRun('Both snow margins are required before approaching the holiday VIP machine.')
                        row=(post_turn_row if supported and reacquire_turn else
                             _holiday_header_boxes(frame) if supported and len(rim_pose)==4 else ())
                        same_pose=len(row)==4 and (reacquire_turn or all(abs(x-y)<=2 for a,b in zip(row,rim_pose) for x,y in zip(a,b)))
                        if before_turn and len(row)==4 and not same_pose:
                            # The right edge of panel four can partly disappear
                            # in the first checked frame while all other edges
                            # remain fixed. Re-check only this measured extension.
                            extension=row[3][2]-rim_pose[3][2]
                            same_pose=(3<=extension<=10 and all(abs(x-y)<=2
                                for i,(a,b) in enumerate(zip(row,rim_pose)) for j,(x,y) in enumerate(zip(a,b))
                                if (i,j)!=(3,2)))
                        stationary=(rim_previous and all(abs(x-y)<=2
                                    for a,b in zip(row,rim_previous) for x,y in zip(a,b)))
                        rim_reads=(rim_reads+1 if stationary else 1) if same_pose else 0
                        rim_previous=row if same_pose else ()
                        if rim_reads<2:
                            self.driver.wait(.2)
                            continue
                        # One requalification, never an extra move budget.
                        stationary_until=None
                        rim_requalified=True
                        if reacquire_turn:
                            self._holiday_vip_turn_after=row
                            reacquire_turn=False
                    if (evidence['keycap_score'] is not None and evidence['keycap_score']>=.93
                            and prompt_settle_reads<3):
                        # A real keycap can appear before its literal caption.
                        # Give it three existing-budget reads without moving.
                        prompt_settle_reads+=1
                        self.driver.wait(.2)
                        continue
                    if steps==5 and not self._holiday_vip_view:
                        # Face the machine before its thin pad border enters
                        # the foot margins. Never correct a lost-floor latch.
                        row=_holiday_header_boxes(frame)
                        if len(row)==4:
                            self._holiday_vip_turn_before=row
                        self.driver.orbit(120,0)
                        self._holiday_vip_view=True
                        self.driver.wait(.2)
                        continue
                if steps>=12:
                    break
                self.driver.key('D',.15)
                steps+=1
                self._holiday_vip_steps=steps
                if steps==5 and getattr(self,'holiday_voting',False):
                    # Two native runs lost support only in the first frames
                    # after this step; settle before checking the same margins.
                    self.driver.wait(.8)
                    continue
            self.driver.wait(.2)
        if getattr(self,'holiday_voting',False) and observations==16 and stable==1:
            # The exact caption can first settle on the final approach read.
            # Take one more stationary sample, with no movement or E budget.
            self.pause()
            frame=self.frame()
            self.save_frame(frame,'vip_step_16.png')
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed while approaching VIP.')
            evidence=_vip_prompt_evidence(frame,**self.voting_options())
            observations+=1
            if evidence['confirmed']:
                return steps*.15
            stable=0
        if stationary_until is not None:
            raise StopRun('Both snow margins are required before approaching the holiday VIP machine.')
        self.status('vip_prompt_unconfirmed',physical_board=self.board_index,target_recognized=None,
                    badge_read=False,badge_count=None,keycap_score=evidence['keycap_score'],
                    literal_caption=evidence['literal_caption'],observation_count=observations,
                    steps=steps,stable_reads=stable)
        score='unknown' if evidence['keycap_score'] is None else f"{evidence['keycap_score']:.5f}"
        caption='yes' if evidence['literal_caption'] else 'no'
        raise StopRun(f'VIP proximity prompt was not confirmed (stage=vip_prompt, physical_board={self.board_index}, '
                      f'keycap_score={score}, literal_caption={caption}, observations={observations}, '
                      f'D_steps={steps}, stable_reads={stable}); no E or further walking sent.')

    def override_dead_ahead(self):
        self.driver.key('E',.8)
        self.wait_state('vip_maps',10,{'map_vote'})
        self.allowed={'vip_maps'}
        self.driver.click(946,231)
        self.driver.select_all()
        self.driver.text('dead ahead')
        self.driver.move(694,418)
        self.driver.wait(.4)
        deadline=self.now()+3
        stable=0
        while self.now()<deadline:
            stable=stable+1 if vip_target_matches(self.frame()) else 0
            if stable>=2:
                break
            self.driver.wait(.15)
        else:
            raise StopRun('VIP search and matching card text were not confirmed.')
        previous=self.driver.before_click
        def card_gate():
            frame=self.frame()
            if self.observer.observe(frame).state!='vip_maps' or not vip_target_matches(frame):
                raise StopRun('Exact VIP card changed before the click; no selection sent.')
        self.driver.before_click=card_gate
        try:
            self.driver.click(694,418)
        finally:
            self.driver.before_click=previous
        self.wait_state('map_vote',10,{'vip_maps'})
        self.allowed={'map_vote'}

    def exit_holiday_vip(self,sideways):
        steps=getattr(self,'_holiday_vip_steps',0)
        if not 1<=steps<=12 or abs(sideways-steps*.15)>.000001:
            raise StopRun('The same-session verified VIP approach is required before its guarded return.')
        for _ in range(2):
            frame=self.frame()
            if (self.observer.observe(frame).state!='map_vote' or len(_holiday_header_boxes(frame,vip_return=True))!=4
                    or not _vip_prompt_evidence(frame,holiday=True)['confirmed']):
                raise StopRun('Exact machine-return prompt and four-panel context changed; no inverse step sent.')
            self.driver.wait(.2)
        def same_row(frame,reference):
            row=_holiday_header_boxes(frame)
            return len(reference)==len(row)==4 and all(abs(x-y)<=3 for a,b in zip(row,reference) for x,y in zip(a,b))
        view=getattr(self,'_holiday_vip_view',False)
        restored=False
        for index in range(steps):
            self.pause()
            if index:
                frame=self.frame()
                if self.observer.observe(frame).state!='map_vote':
                    raise StopRun('Map-vote state changed during the VIP return.')
                if not voting_floor(frame,for_strafe=True,holiday=True,vip=True,vip_return=True):
                    before=getattr(self,'_holiday_vip_turn_before',())
                    after=getattr(self,'_holiday_vip_turn_after',())
                    # Reverse the earlier camera turn at its same-session
                    # waypoint only if the normal return footing is obscured.
                    if not (view and not restored and index==steps-5
                            and len(before)==4 and same_row(frame,after)):
                        raise StopRun('Verified snow or striped VIP border is required before each return step.')
                    self.driver.orbit(-120,0)
                    self.driver.wait(.2)
                    for _ in range(2):
                        self.pause()
                        fresh=self.frame()
                        if (self.observer.observe(fresh).state!='map_vote' or not same_row(fresh,before)
                                or not voting_floor(fresh,for_strafe=True,holiday=True,vip=True,vip_return=True)):
                            raise StopRun('VIP return waypoint camera restoration was not verified; no further walking.')
                        self.driver.wait(.2)
                    restored=True
                    self.status('holiday_vip_return_view_restored',return_step=index)
            # Only the first inverse can leave the positively named machine
            # contact. All remaining steps require fresh bilateral floor proof.
            self.driver.key('A',.15)
            self.driver.wait(.2)
        if view and not restored:
            self.driver.orbit(-120,0)
            self.driver.wait(.2)
        for _ in range(2):
            frame=self.frame()
            state=self.observer.observe(frame).state
            if state!='map_vote':
                raise StopRun(f'VIP exit changed screen ({state}); no further walking or vote sent.')
            count=len(_holiday_header_boxes(frame))
            if count!=4:
                raise StopRun(f'VIP exit recognized {count}/4 physical panels; no further walking or vote sent.')
            if not voting_floor(frame,for_strafe=True,holiday=True):
                raise StopRun('VIP exit recognized four physical panels but not both snow contacts; no further walking or vote sent.')
            self.driver.wait(.2)
        self.status('holiday_vip_exit_verified',return_steps=steps)

    def choose_map(self,target_name='Dead Ahead'):
        if target_name not in {'Dead Ahead','Wretched Front'}:
            raise StopRun('Only the calibrated Dead Ahead and Wretched Front vote targets are supported.')
        self.allowed={'map_vote'}
        frame=self.frame()
        if self.observer.observe(frame).state!='map_vote':
            raise StopRun('Map-vote entry is not confirmed.')
        self.face_boards()
        if getattr(self,'holiday_voting',False):
            self.stage_holiday_rail()
            self.cross_holiday_rail()
            self.advance_holiday_lane()
            self.choose_holiday_board(target_name)
            return
        self.status('read_four_boards')
        # Stop before the near-board perspective clips the outer header.
        # Live recovery of that view verified all four after a 0.5 s backstep.
        self.driver.key('W',2.8)
        self.driver.wait(.3)
        boards=self.boards()
        target=find_target(boards,target_name)
        if target is None and target_name=='Wretched Front':
            self.status('wretched_target_unconfirmed',boards_read=len(boards))
            raise StopRun('Wretched Front target was not uniquely confirmed across all four boards; no VIP fallback or vote sent.')
        if target is None:
            self.status('vip_map_selection')
            # Return to the spawn reference before the independently observed VIP route.
            self.driver.key('S',2.8)
            self.driver.key('W',1.9)
            self.save_frame(self.frame(),'vip_before_sidewalk.png')
            sideways=self.approach_vip()
            self.save_frame(self.frame(),'vip_machine_approach.png')
            self.override_dead_ahead()
            if sideways:
                self.driver.key('A',sideways)
            self.driver.key('W',.9)
            self.driver.wait(.3)
            self.save_frame(self.frame(),'vip_return.png')
            boards=self.boards()
            target=find_target(boards,'Dead Ahead')
            if target is None:
                raise StopRun('VIP choice did not leave Dead Ahead on any readable board.')
        self.vote_target(target)

    def advance_holiday_lane(self):
        """The measured three short snow steps, clear of the railway camera."""
        for index in range(4):
            self.pause()
            frame=self.frame()
            boxes=_holiday_header_boxes(frame)
            if (self.observer.observe(frame).state!='map_vote' or len(boxes)!=4
                    or not voting_floor(frame,holiday=True)):
                raise StopRun('Four panels and both snow margins are required before the forward snow lane.')
            if index==3:
                return
            self.driver.key('W',.10)
            self.driver.wait(.2)

    def choose_holiday_board(self,target_name):
        """Select/vote after the positively verified outside landing/lane."""
        boards=self.boards()
        target=find_target(boards,target_name)
        if target is None:
            if target_name!='Dead Ahead':
                raise StopRun('Wretched Front was not uniquely confirmed; no alternate route or VIP guess sent.')
            self.status('vip_map_selection')
            sideways=self.approach_vip()
            steps=getattr(self,'_holiday_vip_steps',0)
            if not 1<=steps<=12 or abs(sideways-steps*.15)>.000001:
                raise StopRun('A same-session guarded VIP return plan is required before opening the selector.')
            self.override_dead_ahead()
            self.exit_holiday_vip(sideways)
            target=find_target(self.boards(vip_return=True),'Dead Ahead')
        self.vote_target(target)

    def vote_target(self,target):
        if target.title not in {'Dead Ahead','Wretched Front'}:
            raise StopRun('Only the calibrated Dead Ahead or Wretched Front vote targets are supported.')
        self.board_index=target.index
        self.save_frame(self.frame(),f'boards_target{target.index}.png')
        self.status('walk_to_target',physical_board=target.index,title=target.title)
        frame,current=(self.approach_holiday_target(target) if getattr(self,'holiday_voting',False)
                       else self.approach_target(target.title))
        self.save_frame(frame,'before_vote.png')
        self.driver.key('E',.8)
        self.driver.key('S',.15)  # Turn clear of the avatar occlusion without leaving the verified floor.
        self.driver.wait(.3)
        frame=self.frame()
        self.save_frame(frame,'after_vote.png')
        deadline=self.now()+2
        reread=False
        observations=0
        title_diagnostics={}
        while True:
            title_diagnostics={}
            if self.observer.observe(frame).state!='map_vote':
                if reread:self.save_frame(frame,'latest.png')
                self.status('post_vote_state_changed',physical_board=self.board_index,target_recognized=None,
                            badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                            title_header_count=0,title_tokens=[])
                raise StopRun(f'Map-vote state changed after voting (stage=post_vote_title, physical_board={self.board_index}, '
                              f'title=unverified, badge=not_read, observations={observations}); Ready was not clicked.')
            current=visible_target(frame,target.title,after_vote=True,diagnostics=title_diagnostics,**self.voting_options())
            observations+=1
            if current is not None:
                break
            if self.now()>=deadline:
                break
            self.pause()
            self.driver.wait(.2)
            frame=self.frame(record_latest=False)
            reread=True
        if reread:self.save_frame(frame,'latest.png')
        if current is None:
            self.status('post_vote_title_unconfirmed',physical_board=self.board_index,target_recognized=False,
                        badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                        title_header_count=title_diagnostics.get('header_count',0),
                        title_tokens=title_diagnostics.get('title_tokens',[]))
            tokens=','.join(title_diagnostics.get('title_tokens',[])) or 'none'
            raise StopRun(f'Target identity was lost after voting (stage=post_vote_title, physical_board={self.board_index}, '
                          f'title=unreadable, title_tokens={tokens}, headers={title_diagnostics.get("header_count",0)}, '
                          f'badge=not_read, observations={observations}); Ready was not clicked.')
        # The target's red vote badge sits beneath the header. Read the badge
        # nearest this verified title; thumbnails/reward numbers are excluded.
        count=self.vote_count(frame,current)
        view_clear_steps=0
        forward_correction_steps=0
        if count is None:
            # The fixed avatar/head can hide a world-space badge after backing
            # away. Recover a marginal floor only by moving forward; lateral
            # view clearing still requires the original two-sided margin.
            if self.observer.observe(frame).state!='map_vote':
                self.status('post_vote_state_changed',physical_board=self.board_index,target_recognized=True,
                            badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                            title_header_count=title_diagnostics.get('header_count',0),
                            title_tokens=title_diagnostics.get('title_tokens',[]))
                raise StopRun(f'Map-vote state changed before checking the vote badge (stage=post_vote_badge, '
                              f'physical_board={self.board_index}, title=confirmed, badge=not_read); Ready was not clicked.')
            can_strafe=voting_floor(frame,for_strafe=True,map_name=target.title,**self.voting_options())
            if not can_strafe and voting_floor(frame,require_both=False,map_name=target.title,**self.voting_options()):
                self.status('vote_badge_forward_correction',physical_board=self.board_index,target_recognized=True,
                            badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                            forward_correction_steps=1,title_header_count=title_diagnostics.get('header_count',0),
                            title_tokens=title_diagnostics.get('title_tokens',[]))
                self.driver.key('W',.10)
                forward_correction_steps=1
                self.driver.wait(.2)
                frame=self.frame(record_latest=False)
                if self.observer.observe(frame).state!='map_vote':
                    self.status('post_vote_state_changed',physical_board=self.board_index,target_recognized=None,
                                badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                                forward_correction_steps=forward_correction_steps,
                                title_header_count=0,title_tokens=[])
                    raise StopRun('Map-vote state changed during the guarded forward floor correction; '
                                  'no view adjustment or Ready click.')
                self.save_frame(frame,'after_vote_forward_correction.png')
                title_diagnostics={}
                current=visible_target(frame,target.title,after_vote=True,diagnostics=title_diagnostics,**self.voting_options())
                observations+=1
                if current is None:
                    self.status('post_vote_title_unconfirmed',physical_board=self.board_index,target_recognized=False,
                                badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                                forward_correction_steps=forward_correction_steps,
                                title_header_count=title_diagnostics.get('header_count',0),
                                title_tokens=title_diagnostics.get('title_tokens',[]))
                    tokens=','.join(title_diagnostics.get('title_tokens',[])) or 'none'
                    raise StopRun(f'Target identity was lost after the guarded forward correction '
                                  f'(stage=post_vote_title, physical_board={self.board_index}, '
                                  f'title_tokens={tokens}); Ready was not clicked.')
                count=self.vote_count(frame,current)
                if count is None:
                    can_strafe=voting_floor(frame,for_strafe=True,map_name=target.title,**self.voting_options())
            if count is None and not can_strafe:
                self.status('post_vote_view_clear_blocked',physical_board=self.board_index,target_recognized=True,
                            badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                            forward_correction_steps=forward_correction_steps,
                            title_header_count=title_diagnostics.get('header_count',0),
                            title_tokens=title_diagnostics.get('title_tokens',[]))
                raise StopRun(f'Vote badge is unreadable and the voting-floor margin was not confirmed after '
                              f'{forward_correction_steps} forward correction steps '
                              f'(stage=post_vote_badge, physical_board={self.board_index}, '
                              f'title_tokens={",".join(title_diagnostics.get("title_tokens",[])) or "none"}, badge=unknown); '
                              'no view adjustment or Ready click.')
            if count is None:
                self.status('vote_badge_view_adjustment',physical_board=self.board_index,target_recognized=True,
                            badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=0,
                            forward_correction_steps=forward_correction_steps,view_clear_planned_steps=1,
                            title_header_count=title_diagnostics.get('header_count',0),
                            title_tokens=title_diagnostics.get('title_tokens',[]))
                self.driver.key('D',.35)  # Open floor; left can climb the board-1 bench.
                view_clear_steps=1
                self.driver.wait(.2)
                frame=self.frame()
                if self.observer.observe(frame).state!='map_vote':
                    self.status('post_vote_state_changed',physical_board=self.board_index,target_recognized=None,
                                badge_read=False,badge_count=None,title_observations=observations,view_clear_steps=1,
                                forward_correction_steps=forward_correction_steps,
                                title_header_count=title_diagnostics.get('header_count',0),
                                title_tokens=title_diagnostics.get('title_tokens',[]))
                    raise StopRun(f'Map-vote state changed while clearing the vote badge (stage=post_vote_badge, '
                                  f'physical_board={self.board_index}, badge=not_read, view_clear_steps=1); '
                                  'Ready was not clicked.')
                self.save_frame(frame,'after_vote_clear.png')
                if not voting_floor(frame,for_strafe=True,map_name=target.title,**self.voting_options()):
                    raise StopRun('Both voting-floor margins must verify after clearing the badge; Ready was not clicked.')
                title_diagnostics={}
                current=visible_target(frame,target.title,after_vote=True,diagnostics=title_diagnostics,**self.voting_options())
                observations+=1
                count=self.vote_count(frame,current) if current is not None else None
        if count!=1:
            badge='unknown' if count is None else str(count)
            self.status('post_vote_badge_unconfirmed',physical_board=self.board_index,target_recognized=current is not None,
                        badge_read=count is not None,badge_count=count,title_observations=observations,view_clear_steps=view_clear_steps,
                        forward_correction_steps=forward_correction_steps,
                        title_header_count=title_diagnostics.get('header_count',0),
                        title_tokens=title_diagnostics.get('title_tokens',[]))
            raise StopRun(f'The verified target does not show one solo vote (stage=post_vote_badge, '
                          f'physical_board={self.board_index}, title={"confirmed" if current is not None else "unreadable"}, '
                          f'title_tokens={",".join(title_diagnostics.get("title_tokens",[])) or "none"}, '
                          f'badge={badge}, observations={observations}, view_clear_steps={view_clear_steps}, '
                          f'forward_correction_steps={forward_correction_steps}); '
                          'Ready was not clicked.')
        self.status('target_voted',physical_board=self.board_index,view_clear_steps=view_clear_steps,
                    forward_correction_steps=forward_correction_steps)
        self.driver.click(960,778)
        self.wait_state('match_ready',TELEPORT_SECONDS,{'map_vote','loading','in_match'})

    def approach_holiday_target(self,target):
        """Position by the named four-board binding; reverify text before Vote."""
        if target.index not in (1,2,3,4) or target.title not in {'Dead Ahead','Wretched Front'}:
            raise StopRun('A canonical physical four-board target is required before holiday positioning.')
        unreadable_since=None
        corridor_reached=False
        floor_seen=False
        floor_rechecked=False
        for index in range(22):
            self.pause()
            frame=self.frame()
            self.save_frame(frame,f'approach_{index:02}.png')
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed while positioning at the holiday board.')
            boxes=_holiday_header_boxes(frame)
            current=None
            if len(boxes)==4:
                positioned=Board(target.index,boxes[target.index-1],target.title)
                centers=[(box[0]+box[2])/2 for box in boxes]
                spacing=sorted(right-left for left,right in zip(centers,centers[1:]))[1]
                corridor_reached=corridor_reached or spacing>=270
            elif boxes and corridor_reached:
                # An outer panel leaves the near view. The actual complete
                # canonical name must replace geometry before any more walking.
                current=visible_target(frame,target.title,holiday=True)
                if current is None:
                    raise StopRun('Clipped holiday row lacks the complete canonical target; no index guessed.')
                positioned=Board(target.index,current.box,current.title)
            else:
                raise StopRun('Four physical holiday panels are required before the snow corridor; no index guessed.')
            if not voting_floor(frame,holiday=True):
                # Recheck the measured near-board pose without moving. A brief
                # obstruction can cover one foot; it is never counted as floor.
                center=(positioned.box[0]+positioned.box[2])/2
                if (not floor_seen or floor_rechecked or not corridor_reached or len(boxes)!=4
                        or target.index!=1 or target.title!='Dead Ahead' or not 885<=center<=900):
                    raise StopRun('Both verified snow margins are required; no walking into holiday props.')
                floor_rechecked=True
                stable=0
                for sample in range(3):
                    self.driver.wait(.25)
                    self.pause()
                    frame=self.frame()
                    self.save_frame(frame,f'approach_{index:02}_floor_{sample+1}.png')
                    row=_holiday_header_boxes(frame)
                    if (self.observer.observe(frame).state!='map_vote' or len(row)!=4
                            or any(abs(a-b)>3 for old,new in zip(boxes,row) for a,b in zip(old,new))):
                        break
                    stable=stable+1 if voting_floor(frame,holiday=True) else 0
                    if stable>=2:
                        positioned=Board(target.index,row[target.index-1],target.title)
                        break
                if stable<2:
                    raise StopRun('Both verified snow margins are required; no walking into holiday props.')
            floor_seen=True
            error=(positioned.box[0]+positioned.box[2])/2-960
            prompt=vote_prompt(frame,positioned)
            if prompt:
                near_left=(target.index==1 and target.title=='Dead Ahead' and len(boxes)==4)
                current=current or visible_target(frame,target.title,holiday=True,near_left_vote=near_left)
                if current is not None:
                    if len(boxes)==4 and current.index!=target.index:
                        raise StopRun('Canonical holiday target changed physical boards; no E sent.')
                    if abs(error)<=140:
                        return frame,Board(target.index,current.box,current.title)
                else:
                    if unreadable_since is None:
                        unreadable_since=self.now()
                    if self.now()-unreadable_since>=READ_SECONDS:
                        raise StopRun('Complete canonical holiday title did not verify at Vote; no E sent.')
                    self.driver.wait(.2)
                    continue
            unreadable_since=None
            if not corridor_reached:
                # Reach the snow corridor in front of the machine's circular
                # pad before lateral alignment toward either outer board.
                self.driver.key('W',.10)
            elif abs(error)>80 and not (target.index==1 and target.title=='Dead Ahead' and -100<=error<-80):
                # Near the left Dead Ahead board, another left sidestep
                # can enter the pad rim while the prompt is still absent.
                if not voting_floor(frame,for_strafe=True,holiday=True):
                    raise StopRun('Both snow margins are required for holiday board alignment.')
                self.driver.key('A' if error<0 else 'D',min(.20,max(.06,abs(error)/950)))
            else:
                self.driver.key('W',.10)
            self.driver.wait(.2)
        raise StopRun('Holiday board positioning and exact Vote/title did not converge within bounded steps.')

    def approach_target(self,name='Dead Ahead'):
        # Keep the physical board index from the original four-header view.
        # Movement is bounded and each step is followed by fresh visual feedback.
        support_seen=False
        unreadable_since=None
        for index in range(22):
            self.pause()
            frame=self.frame()
            self.save_frame(frame,f'approach_{index:02}.png')
            if self.observer.observe(frame).state!='map_vote':
                raise StopRun('Map-vote state changed while approaching the target.')
            current=visible_target(frame,name,**self.voting_options())
            prompt=vote_prompt(frame,current)
            if current is None:
                if not prompt:
                    if unreadable_since is None:
                        unreadable_since=self.now()
                    if self.now()-unreadable_since>=READ_SECONDS:
                        raise StopRun('Lost the target title without a known Vote prompt; no further walking.')
                    self.driver.wait(.2)
                    continue
                self.driver.key('S',.12)  # A close header can be hidden by the fixed HUD.
            else:
                # Preserve the board index learned from the complete four-board
                # view; the near Wretched Front camera clips board 1.
                if self.board_index is not None:
                    current=Board(self.board_index,current.box,current.title)
                unreadable_since=None
                center=(current.box[0]+current.box[2])/2
                error=center-960
                on_floor=voting_floor(frame,map_name=name,**self.voting_options())
                if not on_floor:
                    if getattr(self,'holiday_voting',False):
                        raise StopRun('Both verified snow margins are required; no walking into holiday props.')
                    any_support=voting_floor(frame,require_both=False,map_name=name,**self.voting_options())
                    if support_seen and not any_support:
                        raise StopRun('Lost the verified voting floor; no further walking toward decorations.')
                    support_seen=support_seen or any_support
                    self.driver.key('W',.10)
                    self.driver.wait(.2)
                    continue
                support_seen=True
                if prompt and (abs(error)<=140 or name=='Wretched Front'):
                    return frame,current
                width=current.box[2]-current.box[0]
                if width>400:
                    # A distant-in-x outer board can become wide before both
                    # feet reach the walkway. Backing off then oscillates over
                    # its edge. Use the existing guarded lateral step first
                    # only for a fully off-center Dead Ahead header.
                    if (name=='Dead Ahead' and not prompt
                            and (current.box[2]<820 or current.box[0]>1100)
                            and voting_floor(frame,for_strafe=True,map_name=name,**self.voting_options())):
                        self.driver.key('A' if error<0 else 'D',min(.20,max(.06,abs(error)/950)))
                    else:
                        self.driver.key('S',.12)
                elif abs(error)>90:
                    if not voting_floor(frame,for_strafe=True,map_name=name,**self.voting_options()):
                        self.driver.key('W',.10)
                    else:
                        self.driver.key('A' if error<0 else 'D',min(.20,max(.06,abs(error)/950)))
                else:
                    self.driver.key('W',.10)
            self.driver.wait(.2)
        raise StopRun('Target title and Vote proximity did not converge within bounded walking steps.')

    def vote_count(self,frame,target):
        import cv2
        import numpy as np
        center=(target.box[0]+target.box[2])/2
        expected_badge=center+(target.box[2]-target.box[0])*.35
        # Only 25..120px badges within 100px of this target can qualify.
        # The 190px margin retains the entire contour for every eligible badge.
        x1=max(0,int(expected_badge)-190)
        x2=min(frame.width,int(expected_badge)+191)
        if x2<=x1 or frame.height<650:
            return None
        pixels=np.asarray(frame.crop((x1,320,x2,650)).convert('RGB'),dtype=np.uint16)
        red,green,blue=(pixels[:,:,i] for i in range(3))
        # red*5 > green*6 is the exact integer version of red>green*1.2.
        mask=np.uint8((red>180)&(green>65)&(green<200)&(blue>65)&(blue<200)&(red*5>green*6))*255
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        candidates=[]
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            # A clipped world/decoration contour must never become a fake badge.
            if x==0 or x+w==x2-x1:
                continue
            x+=x1;y+=320
            if 25<=w<=120 and 25<=h<=120 and .65<w/h<1.5 and abs(x+w/2-expected_badge)<100:
                value=parse_cash(self.ocr.read(frame.crop((x,y,x+w,y+h))))
                if value is None and badge_is_one(frame,(x,y,x+w,y+h)):
                    value=1
                candidates.append(value)
        # One target badge must be uniquely associated. An unreadable nearby
        # contour cannot be silently discarded in favor of a readable digit.
        return candidates[0] if len(candidates)==1 else None

    def align_fresh_camera(self,gate):
        reader=HudReader()
        south_observed=False
        nudged=False
        for attempt in range(7):
            frame=self.frame()
            if self.observer.observe(frame).state!='match_ready' or reader.read(frame).tower_count!=0:
                raise StopRun('Require a fresh match with zero towers before camera alignment.')
            if gate.bind(frame):
                return
            if attempt==6:
                break
            if golden_ten_enabled(self.profile,self.strategy):
                south_needed=not nudged and gate.fresh_south_nudge(frame)
                if south_needed:
                    if south_observed:
                        # The pinned route already uses S to move terrain up.
                        # One short correction, followed by the original bind.
                        self.save_frame(frame,'camera_before_south_nudge.png')
                        self.status('camera_alignment',step=attempt+1,terrain_nudge='S')
                        self.driver.key('S',.04)
                        nudged=True
                    south_observed=True
                    self.driver.wait(.4)
                    continue
                south_observed=False
                if nudged:
                    self.driver.wait(.4)
                    continue
            step=gate.zoom_step(frame)
            if step is None:
                self.driver.wait(.4)
                continue  # Read-only settling while Ready and zero are still verified.
            self.status('camera_alignment',step=attempt+1,wheel_delta=step)
            self.driver.move(1450,450)  # World area, outside the HUD and hotbar.
            self.driver.zoom_fine(step)
            self.driver.wait(.4)
        raise StopRun('Fresh overhead pose did not match the map calibration.')

    def prepare_camera(self,retained=False):
        self.status('camera_check',retained=retained)
        self.allowed={'match_ready'}
        frame=self.frame()
        if self.observer.observe(frame).state!='match_ready' or HudReader().read(frame).tower_count!=0:
            raise StopRun('Require a fresh match with zero towers before camera setup.')
        gate=CameraGate(self.profile_path)
        if retained:
            if not gate.bind(frame):
                raise StopRun('Restart did not retain a calibrated map/camera view.')
        else:
            setup=self.profile['setup']
            self.driver.key(setup['movement'],setup['movement_ms']/1000)
            self.driver.zoom(setup['zoom_in'])
            self.driver.zoom(-setup['zoom_out'])
            for _ in range(setup['pitch_repetitions']):
                self.driver.orbit(0,setup['pitch_down'])
            self.driver.wait(.4)
            post_moves=setup.get('post_alignment_moves',())
            if post_moves:
                if (self.strategy_id!='golden_scout'
                        or self.profile.get('calibration_method',{}).get('version_observed')!='TDS v2.20.2'
                        or post_moves!=[['S',750],['D',100]]):
                    raise StopRun('Unsupported Golden camera movements; no further input.',kind='setup')
                for key,milliseconds in post_moves:
                    frame=self.frame()
                    if (self.observer.observe(frame).state!='match_ready'
                            or HudReader().read(frame).tower_count!=0):
                        raise StopRun('Camera setup lost zero-tower Ready state.',kind='setup')
                    if gate.bind(frame):
                        break
                    self.driver.key(key,milliseconds/1000)
                    self.driver.wait(.3)
            self.align_fresh_camera(gate)
        bar=read_hotbar(self.frame(),slot=1)
        if not bar.valid:
            raise StopRun('Tower hotbar not confirmed after camera setup.')
        self.save_frame(self.frame(),'prepared.png')
        self.status('prepared',physical_board=self.board_index,placement_price=bar.price)

    def run(self,matches=1,repeat_route='play-again',prepare_only=False,continuous=False,idle_lobby_seconds=0):
        if not 1<=matches<=10 or repeat_route not in {'play-again','lobby'} or (continuous and prepare_only):
            raise StopRun('Require 1..10 bounded matches or explicit continuous play, with a supported repeat route.')
        if type(idle_lobby_seconds) is not int or (idle_lobby_seconds and
                (not 1200<=idle_lobby_seconds<=1800 or not continuous or prepare_only)):
            raise StopRun('AFK lobby monitoring requires 1200..1800 seconds of continuous play.',kind='setup')
        if shutil.disk_usage(self.output).free<2*1024**3:
            raise StopRun('Less than 2 GiB free on the evidence disk; no game input sent.',kind='storage')
        if idle_lobby_seconds:
            # Resolve a verified login-reward overlay before beginning the
            # no-input interval. Once monitoring starts, every unexpected UI
            # state is a stop rather than an opportunity to click.
            self.lobby()
            self.wait_for_afk_disconnect(idle_lobby_seconds)
        rotation=getattr(self,'rotation',None)
        if rotation is not None and (not continuous or self.strategy_profile!=rotation.current_profile()
                                     or rotation.needs_manual_resume or rotation.progress.completed):
            raise StopRun('Rotation requires a fresh, explicitly started worker.',kind='setup')
        session=self
        while True:
            outcome=session.run_profile(matches,repeat_route,prepare_only,continuous)
            if outcome['status']!='rotation_switch':
                return outcome
            leg=rotation.config.legs[rotation.progress.leg_index]
            if getattr(leg,'preset_name',None) is None:
                profile=session.wait_for_manual_loadout(outcome['matches'][-1])
            else:
                profile=session.wait_for_preset_loadout(outcome['matches'][-1])
            progress=rotation.progress
            path=self.output/f'rotation_loop_{progress.loop_index+1:03d}_leg_{progress.leg_index+1:03d}'
            path.mkdir()
            leg=rotation.config.legs[progress.leg_index]
            optional=(resolve_optional_tower(leg.optional_tower_key,leg.optional_tower_revision)
                      if leg.optional_tower_key is not None else None)
            session=Session(self.driver,path,rotation.root/profile.profile_path,
                            now=self.now,read_frame=self.capture,control=self.control,totals=self.totals,
                            strategy_id=profile.engine_id,strategy_profile=profile,rotation=rotation,
                            optional_tower_profile=optional,objective=leg.objective,
                            preset_name=leg.preset_name)
            self.active_session=session

    def run_profile(self,matches,repeat_route,prepare_only,continuous):
        if is_hardcore_v2(self.strategy_id):
            return self.play_hardcore_v2(matches,prepare_only=prepare_only,continuous=continuous)
        self.preflight()
        self.choose_map()
        self.prepare_camera()
        if getattr(self,'rotation',None) is not None:
            self._rotation_preflight=True
        if prepare_only:
            return {'status':'prepared','matches':[],'all_requested_matches_won':False}
        return self.play_matches(matches,repeat_route,continuous)

    def play_matches(self,matches=1,repeat_route='play-again',continuous=False):
        """Run/repeat from a verified prepared match; run() owns lobby preflight."""
        if not 1<=matches<=10 or repeat_route not in {'play-again','lobby'}:
            raise StopRun('Unsupported repeat route or match count.')
        if shutil.disk_usage(self.output).free<2*1024**3:
            raise StopRun('Less than 2 GiB free on the evidence disk; no game input sent.',kind='storage')
        results=[]
        index=0
        rotation=getattr(self,'rotation',None)
        if rotation is not None and (not continuous or self.strategy_profile is None
                                     or not self._rotation_preflight or rotation.needs_manual_resume
                                     or rotation.progress.completed):
            raise StopRun('Rotation requires a fresh, explicitly started worker.',kind='setup')
        while True:
            if getattr(self,'_at_match_boundary',False) and self.control.finish_after_match_requested():
                raise StopRun('Stop after match requested; no new match started.',kind='user_stop')
            self._at_match_boundary=False
            self.pause()
            self.check_strategy_profile(self.profile_path)
            self.totals['attempts']+=1
            match_number=self.totals['attempts']
            full_evidence=not continuous or index<2
            ticket_settings={}
            if getattr(self,'use_time_scale_tickets',False):
                runtime=self.control.golden_tickets
                runtime.actual_speed=None
                def ticket_status(actual=None):
                    if actual is not None:runtime.actual_speed=actual
                    summary=runtime.summary()
                    self.control.context['time_scale']=summary
                    return summary
                def activate(playback):
                    try:
                        return runtime.activate(playback,f'match_{match_number}')
                    finally:
                        ticket_status()
                ticket_settings['speed_activation']=activate
                ticket_settings['speed_status']=ticket_status
                ticket_status()
            self.status('playing',match=match_number,continuous=continuous)
            playback=Playback(self.profile_path,self.driver,self.output/f'match_{index+1:04}',
                notify=lambda data:self.status('playing',match=match_number,progress=data,
                                               speed_scale=data.get('speed_scale')),pause=self.pause,
                full_evidence=full_evidence,latest_path=None if full_evidence else self.output/'latest.png',
                **ticket_settings)
            if playback.profile['strategy_sha256']!=self.profile['strategy_sha256']:
                raise StopRun('Strategy changed during this session; no new-match playback sent.')
            result=playback.play(operations=len(self.strategy.steps),start_waves=True,wait_result=True)
            self._at_match_boundary=True
            index+=1
            state=result['status']
            observed=state in {'victory','defeat'}
            coins=result.get('coins')
            reward_readable=type(coins) is int and coins>=0
            credited=state=='victory' and result.get('full_strategy_verified') is True and reward_readable
            previous_leg=None
            if rotation is not None:
                credited,previous_leg=self.record_rotation_receipt(
                    rotation,result,(playback.output/'result.json').resolve(),match_number)
            self.totals['matches_completed']+=int(observed)
            if credited:
                self.control.direct_replays=0
                self.totals['wins']+=1
                self.totals['coins_total']+=coins
            elif observed or result.get('stop_kind')=='result_obscured':
                if state=='victory':
                    reason=('Victory observed but coin reward is unreadable.' if not reward_readable
                            else 'Victory did not satisfy the full Golden strategy receipt.')
                else:
                    reason=result.get('reason','Golden strategy ended in Defeat.')
                self.uncredited(result,reason,continuous=continuous)
            row={'match':match_number,'elapsed_seconds':round(self.now()-self.started,1),'result':result}
            append_jsonl(self.output/'matches.jsonl',row)
            results.append(result)
            results=results[-20:]
            summary={'status':result['status'],**self.totals,'matches':results,
                'continuous':continuous,'all_requested_matches_won':not continuous and index==matches and self.totals['wins']==matches}
            if 'time_scale' in result:summary['time_scale']=result['time_scale']
            if state=='victory' and not credited:
                summary['status']='stopped'
            for field in ('stop_kind','reason'):
                if field in result:
                    summary[field]=result[field]
            if result.get('diagnostic_error'):
                stop_kind=result.get('diagnostic_error_kind','storage')
                summary.update(status='stopped',stop_kind=stop_kind,reason='Final result confirmed; evidence recording failed: '+result['diagnostic_error'])
                write_json(self.output/'result.json',summary)
                self.status('stopped',reason=summary['reason'],stop_kind=stop_kind,last_result=result)
                return summary
            if observed and self.control.finish_after_match_requested():
                reason='Stopped after the current match; no replay sent.'
                summary.update(status='stopped',stop_kind='user_stop',reason=reason)
                write_json(self.output/'result.json',summary)
                self.status('stopped',reason=reason,stop_kind='user_stop',last_result=result)
                return summary
            if rotation is not None:
                summary['rotation']=rotation.progress_data()
                if rotation.progress.completed:
                    summary['status']='rotation_complete'
                    write_json(self.output/'result.json',summary)
                    self.status('rotation_complete',match=match_number,last_result=result)
                    return summary
            write_json(self.output/'result.json',summary)
            self.status('match_complete' if result['status'] in {'victory','defeat'} else 'stopped',match=match_number,last_result=result,continuous=continuous)
            if not continuous and (not credited or index>=matches):
                return summary
            replay=(continuous and result.get('stop_kind')=='uncredited_cycle' and observed and reward_readable
                    and result.get('map_name')=='Dead Ahead' and result.get('difficulty')=='Easy'
                    and type(result.get('wave')) is int and type(result.get('duration_seconds')) is int
                    and self.allow_direct_replay(result))
            if not credited and not replay:
                return summary
            if shutil.disk_usage(self.output).free<2*1024**3:
                raise StopRun('Less than 2 GiB free on the evidence disk; stopped before another match.',kind='storage')
            if rotation is not None and previous_leg is not None and (
                    previous_leg.leg_index!=rotation.progress.leg_index
                    or previous_leg.loop_index!=rotation.progress.loop_index):
                if self.rotation_loadout_changed(rotation):
                    return {**summary,'status':'rotation_switch'}
                self.select_next_golden_leg(rotation,result)
                continue
            if state=='defeat' or repeat_route=='lobby':
                route='return_lobby' if state=='defeat' else 'return_victory'
                if replay or rotation is not None:
                    self.transition(route,uncredited_result=result)
                else:
                    self.transition(route)
                self.preflight()
                self.choose_map()
                self.prepare_camera()
            else:
                destination=(self.transition('play_again',uncredited_result=result) if replay or rotation is not None
                             else self.transition('play_again'))
                if destination=='map_vote':
                    self.choose_map()
                    self.prepare_camera()
                else:
                    self.prepare_camera(retained=True)


def _write_session_pointer(output):
    pointer=ROOT/'captures/last_session.txt'
    pointer.parent.mkdir(parents=True,exist_ok=True)
    pointer.write_text(str(output.resolve()),encoding='utf-8')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['start','status','pause','resume','stop'])
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--confirm-start',action='store_true')
    parser.add_argument('--profile',type=Path)
    strategies=('golden_scout',PLAN_V2_ID,PLAN_V2_XP_ID)
    parser.add_argument('--strategy',metavar='{'+','.join(strategies)+'}')
    parser.add_argument('--run-config-sha256',help=argparse.SUPPRESS)
    parser.add_argument('--expected-window',help=argparse.SUPPRESS)
    parser.add_argument('--matches',type=int,default=1)
    parser.add_argument('--continuous',action='store_true',help='Explicit Solo grind until stopped, a guard fails or disk space is low')
    parser.add_argument('--auto-recover',action='store_true',help='Fresh TDS session after game failures or verified focus recovery (30-second wait, one idle-desktop activation); continuous mode only')
    parser.add_argument('--auto-equip',action='store_true',help='Opt-in; requires five text-proven empty inventory slots')
    parser.add_argument('--repeat-route',choices=['play-again','lobby'],default='play-again')
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--startup-delay',type=int,default=0,choices=range(0,11),help='Seconds before the guarded worker checks Roblox; no focus activation')
    parser.add_argument('--idle-lobby-seconds',type=int,default=0,help='One-time, no-input AFK lobby observation (1200..1800 seconds); requires --continuous --auto-recover')
    args=parser.parse_args(argv)
    if (args.strategy==RETIRED_GOLDEN_SCOUT_KEY or
            (args.profile is not None and args.profile.name.casefold()==RETIRED_GOLDEN_SCOUT_PROFILE)):
        parser.error(RETIRED_GOLDEN_SCOUT_MESSAGE)
    if args.strategy is not None and args.strategy not in strategies:
        parser.error('Choose a supported --strategy from '+', '.join(strategies)+'.')
    try:
        expected_window=_parse_expected_window(args.expected_window)
    except ValueError as exc:
        parser.error(str(exc))
    if args.action!='start':
        if args.run_config_sha256 is not None:
            parser.error('Run configuration applies only to start.')
        if not args.output.is_dir():
            parser.error('Session output folder does not exist.')
        if args.action=='status':
            status=args.output/'status.json'
            if not status.exists():
                status=args.output/'result.json'
            if not status.exists():
                parser.error('This session has not written status or a result yet.')
            print(status.read_text(encoding='utf-8'))
        elif args.action=='resume':
            (args.output/'pause').unlink(missing_ok=True)
        else:
            (args.output/args.action).write_text('requested',encoding='utf-8')
        return 0
    strategy_profile=None
    optional_tower_profile=None
    config=None
    configured_objective=None
    configured_preset=None
    configured_tickets=False
    if args.run_config_sha256 is not None:
        if (args.profile is not None or args.strategy is not None or args.auto_recover or args.auto_equip
                or args.idle_lobby_seconds or args.repeat_route!='play-again' or not args.continuous):
            parser.error('A configured worker requires continuous mode and takes its settings only from the snapshot.')
        from .run_config import load_worker_config,worker_config_path
        try:
            config,strategy_profile=load_worker_config(worker_config_path(args.output),args.run_config_sha256,root=ROOT)
            leg=config.legs[0]
            configured_objective=leg.objective
            configured_preset=leg.preset_name if config.mode=='single' else None
            configured_tickets=leg.use_time_scale_tickets if config.mode=='single' else False
            if leg.optional_tower_key is not None:
                optional_tower_profile=resolve_optional_tower(leg.optional_tower_key,leg.optional_tower_revision)
        except ValueError as exc:
            parser.error(str(exc))
        args.strategy=strategy_profile.engine_id
        args.profile=ROOT/strategy_profile.profile_path
        args.auto_recover=config.auto_recover
    if config is None and args.strategy==PLAN_V2_XP_ID:
        parser.error('Hardcore XP requires an explicit qualified slot-4 profile from the GUI or a run configuration.')
    if args.strategy is None:
        args.strategy='golden_scout'
    if args.profile is None:
        args.profile=ROOT/GOLDEN_SCOUT_PROFILE
    if not args.confirm_start or not 1<=args.matches<=10 or (args.continuous and (args.matches!=1 or args.prepare_only)):
        parser.error('Start requires --confirm-start and either 1..10 matches or --continuous; F8/Escape stops.')
    if args.auto_recover and not args.continuous:
        parser.error('--auto-recover requires an explicitly started continuous run.')
    if args.idle_lobby_seconds and (not 1200<=args.idle_lobby_seconds<=1800 or not args.auto_recover or not args.continuous):
        parser.error('--idle-lobby-seconds requires 1200..1800 seconds with --continuous --auto-recover.')
    if is_hardcore_v2(args.strategy) and args.idle_lobby_seconds:
        parser.error('The one-time idle lobby trial is only supported for Golden Scout.')
    session=None
    platform=None
    output_created=False
    try:
        if args.output.exists():
            raise StopRun('Use a new output folder; existing evidence is never overwritten.')
        platform=WindowsOS(stop_hotkey=True)
        args.output.mkdir(parents=True)
        output_created=True
        rotation=None
        if config is not None and config.mode=='rotation':
            from .rotation_journal import RotationJournal
            rotation=RotationJournal(args.output/'rotation.jsonl',f'rotation_{os.getpid()}',config,root=ROOT)
        deadline=time.monotonic()+args.startup_delay
        while time.monotonic()<deadline:
            if platform.stop_requested() or (args.output/'stop').exists():
                raise StopRun('Emergency stop during startup countdown.',kind='user_stop')
            time.sleep(.025)
        if args.auto_recover:
            _write_session_pointer(args.output)
            from .recovery import supervise
            preset_settings={'preset_name':configured_preset} if configured_preset is not None else {}
            if configured_tickets:preset_settings['use_time_scale_tickets']=True
            result=supervise(args.output,platform,args.profile,idle_lobby_seconds=args.idle_lobby_seconds,
                             initial_expected=expected_window,strategy_id=args.strategy,auto_equip=args.auto_equip,
                             strategy_profile=strategy_profile,rotation=rotation,
                             optional_tower_profile=optional_tower_profile,objective=configured_objective,
                             **preset_settings)
            if (config is not None and config.mode=='single' and configured_objective=='gems_and_placement'
                    and not (type(result.get('xp_placement_cycles')) is int and result['xp_placement_cycles']>0)):
                return 2
            return 0 if result['status'] in {'victory','prepared','result_verified','rotation_complete'} else 2
        driver=GuardedInput(expected_window or locate_roblox(),platform)
        driver.check()
        if (driver.expected.width,driver.expected.height,driver.expected.dpi)!=(1920,991,120):
            raise StopRun(f'Roblox client is {driver.expected.width}x{driver.expected.height} at {driver.expected.dpi} DPI; this profile requires 1920x991 at 120 DPI (125% scaling), windowed mode.')
        preset_settings={'preset_name':configured_preset} if configured_preset is not None else {}
        if configured_tickets:preset_settings['use_time_scale_tickets']=True
        session=Session(driver,args.output,args.profile,strategy_id=args.strategy,auto_equip=args.auto_equip,
                        strategy_profile=strategy_profile,rotation=rotation,
                        optional_tower_profile=optional_tower_profile,objective=configured_objective,
                        **preset_settings)
        _write_session_pointer(args.output)
        result=session.run(args.matches,args.repeat_route,args.prepare_only,args.continuous,args.idle_lobby_seconds)
        getattr(session,'active_session',session).status(result['status'],result=result)
        (args.output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        if (config is not None and config.mode=='single' and configured_objective=='gems_and_placement'
                and not (type(result.get('xp_placement_cycles')) is int and result['xp_placement_cycles']>0)):
            return 2
        return 0 if result['status'] in {'victory','prepared','hardcore_map_loaded','result_verified','rotation_complete'} else 2
    except (RuntimeError,ValueError,OSError,KeyError,TypeError) as exc:
        result={'status':'stopped','reason':str(exc),'final_macro_verified':False}
        if session:
            result.update(session.totals)
            getattr(session,'active_session',session).status('stopped',reason=str(exc))
        if output_created:
            (args.output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(result),flush=True)
        return 2
    finally:
        if platform:
            platform.close()


if __name__=='__main__':
    raise SystemExit(main())
