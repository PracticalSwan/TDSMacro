"""Small Windows strategy selector; game input remains in the guarded worker."""
from __future__ import annotations

import argparse
import ctypes
from dataclasses import asdict, dataclass
import json
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from ctypes import wintypes
from .hardcore_plan_v2 import XP_PLAN_ID as PLAN_V2_XP_ID, is_hardcore_v2
from .calibration import GOLDEN_V031_ACCEPTED_SHA
from .registry import OPTIONAL_TOWERS, STRATEGY_PROFILES
from .run_config import (LegConfig, RunConfig, load_run_preferences, resolve_worker_profile,
                         save_run_preferences, worker_config_path)
from .updates import CURRENT_VERSION, UpdateError, UpdateService
from . import time_scale

ROOT = Path(__file__).resolve().parents[2]
PROFILES_BY_LABEL = {profile.label: profile for profile in STRATEGY_PROFILES.values()}
XP_STRATEGY_LABEL = STRATEGY_PROFILES['hardcore_gems_xp'].label
DEFAULT_STRATEGY_LABEL = STRATEGY_PROFILES['golden_scout_ten'].label
SLOT4_BY_LABEL = {f'{tower.perk} {tower.name}' if tower.perk else tower.name: tower
                  for tower in OPTIONAL_TOWERS.values() if tower.qualified}
ROTATION_LABELS = tuple(profile.label for profile in STRATEGY_PROFILES.values()
                        if profile.engine_id != PLAN_V2_XP_ID)
STRATEGIES = {
    profile.label: (Path(profile.profile_path).name if profile.mode == 'Easy' else profile.engine_id)
    for profile in STRATEGY_PROFILES.values()
}


@dataclass(frozen=True)
class RunControlStates:
    """A snapshot of Tk states that depend only on worker progress."""

    start: str
    stop: str
    stop_after_match: str
    strategy: str
    recovery: str


def run_control_states(running, *, stopping=False, finish_requested=False):
    """Keep run setup immutable while a worker owns gameplay input."""
    return RunControlStates(
        start='disabled' if running else 'normal',
        stop='normal' if running else 'disabled',
        stop_after_match=(
            'normal' if running and not stopping and not finish_requested
            else 'disabled'
        ),
        strategy='disabled' if running else 'readonly',
        recovery='disabled' if running else 'normal',
    )


def slot4_objectives(tower):
    return ('Gems','Gems + placed tower') if tower is not None and tower.qualified else ('Gems',)


def ticket_status_text(data):
    ticket=data.get('time_scale')
    if not isinstance(ticket,dict):
        return 'Time Scale tickets: off'
    if ticket.get('requested') is not True:
        return ('Tickets: off · debit pending from prior match' if ticket.get('pending_match')
                else 'Time Scale tickets: off')
    speed=ticket.get('actual_speed')
    actual=f'{speed}×' if speed in (1,2) else 'unverified'
    count=ticket.get('confirmed_uses',0)
    state=ticket.get('state')
    pending=' · debit pending' if ticket.get('pending_match') else ''
    return f'Tickets: requested 2× · actual {actual} · {count} confirmed'+pending+(' · stopped' if state=='uncertain' else '')


def dashboard_summary(data, strategy_label):
    """Separate displayed result currencies from inferred rewards."""
    hardcore = is_hardcore_v2(data.get('strategy_id') or STRATEGIES.get(strategy_label))
    if hardcore:
        summary = (f"{data.get('gem_cycles', 0)} cycles  ·  "
                   f"{data.get('gems_total', 0):,} Gems displayed")
        if data.get('strategy_id') == PLAN_V2_XP_ID or strategy_label == XP_STRATEGY_LABEL:
            if data.get('tower_xp_total',0)>0 and data.get('xp_reward_cycles',0)>0:
                summary += (f"  ·  {data.get('tower_xp_total',0)} Tower XP verified"
                            f" across {data.get('xp_reward_cycles',0)} XP cycles")
            summary += (f"  ·  {data.get('xp_placement_cycles', 0)} "
                        'verified optional placements')
        return summary
    return (f"{data.get('wins', 0)} wins  ·  "
            f"{data.get('coins_total', 0):,} Coins displayed")


def dashboard_actions(data, profile):
    """Read both engines' existing status formats."""
    target = profile.actions if profile is not None else 0
    progress = data.get('progress')
    if isinstance(progress, dict):
        actions = progress.get('confirmed_step')
        if type(actions) is int:
            return actions, target
    actions = data.get('confirmed_actions')
    if data.get('strategy_id') == PLAN_V2_XP_ID:
        target += 1
    return actions, target



def preflight_roblox_start(cancelled=None, allow_recovery=False):
    """Verify the client, or let the guarded recovery worker launch it."""
    from .phase1 import RobloxWindowUnavailable, capture, focus_roblox

    try:
        window = focus_roblox(cancelled=cancelled)
    except RobloxWindowUnavailable:
        if not allow_recovery:
            raise
        if cancelled is not None and cancelled():
            raise RuntimeError('Roblox start preflight cancelled.')
        return None
    capture(window)
    if cancelled is not None and cancelled():
        raise RuntimeError('Roblox start preflight cancelled.')
    return window


class Hotkeys:
    """Own F1/F2 on a separate message queue, independent of Tk's event pump."""
    ids = {0x5441: 'start', 0x5442: 'stop'}

    def __init__(self):
        self.events = queue.Queue()
        self._generation_lock = threading.Lock()
        self._stop_generation = 0
        self.ready = threading.Event()
        self.error = None
        self.thread_id = None
        self.thread = threading.Thread(target=self.listen, daemon=True)
        self.thread.start()
        if not self.ready.wait(3) or self.error:
            self.close()
            raise RuntimeError(self.error or 'F1/F2 registration timed out.')

    def listen(self):
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user.GetMessageW.restype = ctypes.c_int
        self.thread_id = kernel.GetCurrentThreadId()
        registered = []
        try:
            for ident, key in ((0x5441, 0x70), (0x5442, 0x71)):
                if not user.RegisterHotKey(None, ident, 0x4000, key):
                    raise RuntimeError('F1/F2 are already in use. Close the other macro app first.')
                registered.append(ident)
            self.ready.set()
            message = wintypes.MSG()
            while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == 0x0312 and message.wParam in self.ids:
                    self._queue_event(self.ids[message.wParam])
        except Exception as exc:
            self.error = str(exc)
        finally:
            for ident in registered:
                user.UnregisterHotKey(None, ident)
            self.ready.set()

    def _queue_event(self, event):
        """Bind F1 to the stop generation at keypress time, before Tk drains it."""
        with self._generation_lock:
            if event == 'stop':
                self._stop_generation += 1
            generation = self._stop_generation
        self.events.put((event, generation))
        return generation

    def current_generation(self):
        with self._generation_lock:
            return self._stop_generation

    def cancelled_since(self, generation):
        with self._generation_lock:
            return self._stop_generation != generation

    def cancel_start_requests(self):
        with self._generation_lock:
            self._stop_generation += 1

    def close(self):
        if self.thread_id and self.thread.is_alive():
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)
            self.thread.join(1)


class Controller:
    def __init__(self, root=ROOT, launch=subprocess.Popen, preflight=None):
        self.root, self.launch = Path(root), launch
        self.preflight = preflight or preflight_roblox_start
        self.worker = None
        self.output = None
        self.stop_requested = False
        self.startup_message = 'Starting in 5 seconds — Roblox client verified.'

    @property
    def running(self):
        return self.worker is not None and self.worker.poll() is None

    def start(self, strategy, auto_recover=True, cancelled=None, auto_equip=False, *, preference_path=None,
              use_time_scale_tickets=False):
        if self.running:
            return False
        if strategy not in STRATEGIES:
            raise ValueError('Choose an available strategy.')
        if auto_equip:
            raise RuntimeError('Auto Equip is unavailable: TDS does not expose five verified EMPTY slot labels. Equip manually.')
        selected = PROFILES_BY_LABEL[strategy]
        if selected.engine_id == PLAN_V2_XP_ID:
            raise ValueError(
                'Slot 4 selection is not qualified for native use yet. '
                'Choose a strategy without an optional tower.')
        config = RunConfig('single', (LegConfig(selected.key, selected.revision,
                            objective='victory' if selected.mode == 'Easy' else 'gems',
                            use_time_scale_tickets=use_time_scale_tickets),),
                           auto_recover=auto_recover)
        return self.start_configuration(config,cancelled=cancelled,preference_path=preference_path)

    def start_configuration(self,config,*,cancelled=None,preference_path=None):
        if self.running:
            return False
        if cancelled is not None and cancelled():
            raise RuntimeError('Roblox start preflight cancelled.')
        resolve_worker_profile(config)
        auto_recover=config.auto_recover
        if preference_path is not None:
            save_run_preferences(preference_path,config)
        preflight_window = self.preflight(cancelled=cancelled, allow_recovery=auto_recover)
        if cancelled is not None and cancelled():
            raise RuntimeError('Roblox start preflight cancelled.')
        if preflight_window is None:
            if not auto_recover:
                raise RuntimeError('Roblox is not visible; enable guarded recovery to launch the official client.')
            self.startup_message = 'Starting recovery in 5 seconds — official Roblox launch is armed.'
        else:
            self.startup_message = 'Starting in 5 seconds — Roblox identity verified.'
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        self.output = self.root/'captures'/'runs'/f'app_{stamp}'
        self.output.parent.mkdir(parents=True, exist_ok=True)
        entry = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(self.root/'tds_launcher.py')]
        command = [*entry, '--engine', 'start', '--confirm-start', '--continuous',
                   '--startup-delay', '5', '--output', str(self.output),
                   '--run-config-sha256', config.config_hash]
        if preflight_window is not None:
            command.extend(['--expected-window', json.dumps(asdict(preflight_window), separators=(',', ':'))])
        with worker_config_path(self.output).open('x',encoding='utf-8') as snapshot:
            snapshot.write(config.to_json())
        # A windowed application has no inherited console streams.
        with (self.output.parent/f'{self.output.name}.log').open('xb') as log:
            if cancelled is not None and cancelled():
                raise RuntimeError('Roblox start preflight cancelled.')
            self.worker = self.launch(command, cwd=self.root, stdout=log, stderr=log,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
        self.stop_requested = False
        if cancelled is not None and cancelled():
            self.stop()
        return True

    def stop(self):
        if not self.running or self.output is None:
            return False
        self.output.mkdir(parents=True, exist_ok=True)
        (self.output/'stop').write_text('F2 / Stop requested', encoding='utf-8')
        self.stop_requested = True
        return True

    def stop_after_match(self):
        """Arm the worker's own result-boundary marker; never affect another run."""
        if not self.running or self.output is None:
            return False
        marker = self.output/'finish_after_match'
        if marker.exists():
            return False
        self.output.mkdir(parents=True, exist_ok=True)
        marker.write_text('Stop after the current verified match boundary.',
                          encoding='utf-8')
        return True

    def resume_rotation(self):
        if (not self.running or self.stop_requested or self.finish_after_match_requested
                or self.status().get('phase') != 'waiting_for_loadout'):
            return False
        pause = self.output/'pause'
        if not pause.exists():
            return False
        try:
            pause.unlink()
        except FileNotFoundError:
            return False
        return True

    @property
    def finish_after_match_requested(self):
        return bool(self.running and self.output is not None
                    and (self.output/'finish_after_match').exists())

    def status(self):
        if self.output is None:
            return {}

        def read_snapshot(name):
            try:
                snapshot = json.loads((self.output/name).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return {}
            return snapshot if isinstance(snapshot, dict) else {}

        data = read_snapshot('status.json')
        exit_code = self.worker.poll() if self.worker is not None else None
        if exit_code:
            result = read_snapshot('result.json')
            if result.get('reason'):
                return {**data, **result, 'phase': result.get('status', 'stopped')}
            if data.get('phase') not in {'stopped', 'defeat', 'early_result', 'late_result', 'unverified_reward'}:
                data['reason'] = f'Worker exited with exit code {exit_code}. See Diagnostics.'
        return data


def status_text(data, running, stopping=False, start_error=None, *,
                finish_after_match=False):
    if stopping and running:
        return 'Stopping… releasing controls safely.'
    if running and finish_after_match:
        return 'Finishing · will stop after this verified match boundary.'
    if not running and start_error:
        return 'Start stopped: '+start_error
    if not running:
        if stopping:
            return 'Stopped. Return to the TDS lobby before starting again.'
        result = data.get('result', {})
        matches = result.get('matches', data.get('matches', []))
        reason = data.get('reason') or result.get('reason') or (matches[-1].get('reason') if matches else None)
        if reason:
            return 'Stopped: '+reason
        if data.get('phase') == 'stopped':
            return 'Stopped. Open Diagnostics for session details.'
        if data.get('phase') == 'rotation_complete':
            return 'Rotation complete. All configured successful runs were credited.'
        if data.get('phase') == 'defeat':
            return 'Defeat — stopped. Return to the TDS lobby before starting again.'
        if data.get('phase') in {'early_result', 'late_result', 'unverified_reward'}:
            return 'Hardcore stopped — the result did not qualify as a credited cycle.'
        return 'Ready — open the TDS lobby, then press F1.'
    phase = data.get('phase', 'starting')
    if phase == 'waiting_for_loadout':
        slots = ' · '.join(f'{index} {tower or "Empty"}'
                           for index, tower in enumerate(data.get('required_loadout', ()), 1))
        return f'Waiting for manual loadout — {slots}. Return to the lobby and press F1.'
    if phase == 'uncredited_replay':
        return (f"Uncredited result · replay {data.get('direct_replay', 1)}/2 · "
                f"{data.get('reason', 'Trying the same strategy again.')}")
    if phase == 'hardcore_early_result_retry':
        return (f"Verified wave-{data.get('wave', '?')} early Defeat · "
                f"Restart Match {data.get('consecutive_early_defeats', 1)}/2 · "
                "no full-cycle Gems counted.")
    if phase=='recovering':
        if data.get('stage')=='awaiting_foreground':
            seconds = data.get('seconds')
            wait = f'waiting up to {seconds} seconds' if type(seconds) is int and seconds > 0 else 'waiting'
            return f'Input stopped · {wait} for Roblox to return naturally · F2 cancels.'
        stages={'cooldown':'restarting shortly','closing':'leaving the failed game',
                'settling_launcher':'waiting 60 seconds for the Roblox launcher',
                'launching':'opening Roblox','waiting_lobby':'waiting for the lobby'}
        recovery=f"Recovery {data.get('recovery_attempt',1)}/{data.get('max_recoveries',3)}"
        if data.get('stop_kind')=='uncredited_cycle':
            recovery='Uncredited result · '+recovery
        return f"{recovery} · {stages.get(data.get('stage'),'restarting TDS')} · F2 cancels."
    progress = data.get('progress', {})
    if phase == 'playing' and 'confirmed_step' in progress:
        match, wins, confirmed = data.get('match', 1), data.get('wins'), progress['confirmed_step']
        line = f"Match {match} · {progress.get('count', 0)} Scouts · {confirmed}/{progress.get('total_actions', 50)} actions"
        # The worker counts only credited receipts. Require a confirmed action
        # in a later match, not merely arrival at the replay or recovery screen.
        if (data.get('strategy_key') == 'golden_scout_ten' and 'rotation' not in data
                and type(match) is int and type(wins) is int and 0 < wins < match
                and type(confirmed) is int and 0 < confirmed <= 50):
            return line + ' · Continuity verified'
        return line
    if phase == 'hardcore_purchase_phase':
        return f"Hardcore phase {data.get('step', 1)}/14"
    if phase == 'hardcore_action':
        return f"Wave {data.get('wave', 0)} · {data.get('tower_id', '')} level {data.get('level', 0)} · {data.get('tower_count', 0)} towers"
    names = {'starting': 'Starting in 5 seconds — startup checks active.',
             'playing': 'Playing the Golden Scout strategy…', 'play_again': 'Play Again — waiting for the next match…',
             'vip_map_selection': 'Choosing Dead Ahead with VIP…', 'vote_badge_view_adjustment': 'Clearing the vote view…',
             'camera_check': 'Setting the overhead view…', 'prepared': 'Map and overhead view confirmed.',
             'lobby_popup_check': 'Checking the lobby…', 'loadout_identity': 'Checking Golden Scout…'}
    return names.get(phase, phase.replace('_', ' ').capitalize()+'…')


class App:
    """Windows dashboard for the guarded strategy worker."""

    BG = '#0e131b'
    PANEL = '#19222e'
    FIELD = '#263344'
    TEXT = '#f0f4f8'
    MUTED = '#aab8ca'
    MINT = '#c3ef93'
    ROSE = '#ffaca9'
    SUBTLE = '#121a24'
    VIEWS = (
        ('dashboard', 'Dashboard'),
        ('single', 'Single Strategy'),
        ('rotation', 'Rotation'),
        ('loadouts', 'Loadouts'),
        ('settings', 'Settings'),
        ('diagnostics', 'Diagnostics / Updates'),
    )

    def __init__(self):
        import tkinter as tk
        from tkinter import ttk

        self.hotkeys = Hotkeys()
        self.controller = Controller()
        self.root = tk.Tk()
        self.root.title(f'TDS Macro v{CURRENT_VERSION}')
        self.root.geometry('1120x740')
        self.root.minsize(980, 720)
        self.root.configure(bg=self.BG)
        self.closing = False
        self.update_handoff = False
        self.run_mode = tk.StringVar(value='single')
        self.ticket_report = tk.StringVar(value='Time Scale tickets: off')
        self.rotation_legs = []
        self.rotation_edit_controls = []
        self.updater = UpdateService(install_root=ROOT)
        self.run_preference_path = self.updater.state_dir/'run-preferences.json'
        self.start_error = None

        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('Dashboard.TCombobox', padding=(10, 9), foreground=self.TEXT,
                        fieldbackground=self.FIELD, background=self.FIELD,
                        arrowcolor=self.TEXT, bordercolor=self.FIELD,
                        lightcolor=self.FIELD, darkcolor=self.FIELD)
        style.map('Dashboard.TCombobox',
                  fieldbackground=[('disabled', self.SUBTLE), ('readonly', self.FIELD)],
                  foreground=[('disabled', self.MUTED), ('readonly', self.TEXT)],
                  bordercolor=[('focus', self.MINT)])
        style.configure('Dashboard.TNotebook', background=self.BG, borderwidth=0)
        style.configure('Dashboard.TNotebook.Tab', background=self.FIELD,
                        foreground=self.MUTED, padding=(12, 8), font=('Segoe UI', 10))
        style.map('Dashboard.TNotebook.Tab',
                  background=[('selected', self.PANEL), ('active', self.SUBTLE)],
                  foreground=[('selected', self.TEXT), ('active', self.TEXT)])
        style.configure('Dashboard.Treeview', background=self.PANEL,
                        fieldbackground=self.PANEL, foreground=self.TEXT,
                        borderwidth=0, rowheight=26)
        style.configure('Dashboard.Treeview.Heading', background=self.FIELD,
                        foreground=self.TEXT, padding=(10, 6))
        style.map('Dashboard.Treeview', background=[('selected', self.MINT)],
                  foreground=[('selected', self.BG)])
        self.root.option_add('*TCombobox*Listbox.background', self.FIELD)
        self.root.option_add('*TCombobox*Listbox.foreground', self.TEXT)
        self.root.option_add('*TCombobox*Listbox.selectBackground', self.MINT)
        self.root.option_add('*TCombobox*Listbox.selectForeground', self.BG)
        style.configure('Dashboard.Horizontal.TProgressbar', troughcolor=self.SUBTLE,
                        background=self.MINT, bordercolor=self.PANEL, borderwidth=0,
                        lightcolor=self.MINT, darkcolor=self.MINT, thickness=6)

        heading = tk.Frame(self.root, bg=self.BG)
        heading.pack(fill='x', padx=28, pady=(22, 16))
        title = tk.Frame(heading, bg=self.BG)
        title.pack(side='left')
        self._label(title, 'TDS Macro', size=20, bold=True).pack(anchor='w')
        self._label(title, f'Version {CURRENT_VERSION} · guarded gameplay assistant',
                    size=9, color=self.MUTED).pack(anchor='w', pady=(1, 0))
        self.state_label = self._label(heading, 'Ready', size=10, bold=True,
                                       color=self.MUTED, bg=self.FIELD, padx=13, pady=6)
        self.state_label.pack(side='right')

        self.notebook = ttk.Notebook(self.root, style='Dashboard.TNotebook')
        self.notebook.pack(fill='both', expand=True, padx=28)
        self.notebook.enable_traversal()
        self.views = {}
        for name, text in self.VIEWS:
            frame = tk.Frame(self.notebook, bg=self.BG, padx=24, pady=20)
            self.notebook.add(frame, text=text)
            self.views[name] = frame
        self._build_dashboard(self.views['dashboard'], ttk)
        self._build_setup(self.views['single'], ttk)
        self._build_rotation(self.views['rotation'], ttk)
        self._build_loadouts(self.views['loadouts'])
        self._build_settings(self.views['settings'])
        self._build_diagnostics_updates(self.views['diagnostics'], ttk)

        footer = tk.Frame(self.root, bg=self.BG)
        footer.pack(before=self.notebook, side='bottom', fill='x', padx=28, pady=(16, 18))
        self.start_button = self._button(footer, 'Start run  ·  F1', self.start,
                                         primary=True)
        self.start_button.pack(side='left')
        self.stop_button = self._button(footer, 'Stop safely  ·  F2', self.stop)
        self.stop_button.configure(state='disabled')
        self.stop_button.pack(side='left', padx=(8, 0))
        self.stop_after_button = self._button(
            footer, 'Stop after match', self.stop_after_match)
        self.stop_after_button.configure(state='disabled')
        self.stop_after_button.pack(side='left', padx=(8, 0))
        self._label(footer, 'F8 / Esc  Emergency stop · keep Roblox in the foreground',
                    size=9, color=self.MUTED).pack(side='right')
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self._restore_saved_run_preferences(
            lambda: load_run_preferences(self.run_preference_path))
        self._strategy_changed()
        self.root.after(100, self.tick)

    def _restore_saved_run_preferences(self, load_preferences):
        """Restore a compatible saved run or require an explicit fresh choice."""
        try:
            preferences = load_preferences()
            if preferences is not None:
                saved = resolve_worker_profile(preferences)
                self.run_mode.set(preferences.mode)
                if preferences.mode == 'rotation':
                    self.rotation_legs = list(preferences.legs)
                    self.repeat_rotation.set(preferences.repeat)
                    self.manual_rotation.set(preferences.manual_loadout_changes)
                    self._render_rotation()
                else:
                    self.strategy.set(saved.label)
                    leg = preferences.legs[0]
                    if hasattr(self,'use_tickets'):self.use_tickets.set(leg.use_time_scale_tickets)
                    if leg.optional_tower_key is not None:
                        self.slot4.set(next(label for label,tower in SLOT4_BY_LABEL.items()
                                            if tower.key==leg.optional_tower_key))
                        self.slot4_objective.set('Gems + placed tower' if leg.objective=='gems_and_placement' else 'Gems')
                self.auto_recover.set(preferences.auto_recover)
        except (OSError,ValueError) as exc:
            self.strategy.set('')
            self.start_error = f'Saved run settings require a fresh strategy selection: {exc}'

    def _label(self, parent, text='', *, size=10, bold=False, color=None, **options):
        import tkinter as tk

        bg = options.pop('bg', parent.cget('bg'))
        font = ('Segoe UI Semibold' if bold else 'Segoe UI', size)
        return tk.Label(parent, text=text, bg=bg, fg=color or self.TEXT, font=font, **options)

    def _button(self, parent, text, command, *, primary=False, quiet=False):
        import tkinter as tk

        background = parent.cget('bg')
        normal = self.MINT if primary else background if quiet else self.FIELD
        hover = '#dbf9b9' if primary else '#34465b'
        button = tk.Button(
            parent, text=text, command=command, font=('Segoe UI Semibold', 10),
            bg=normal, fg=self.BG if primary else self.TEXT, disabledforeground=self.MUTED,
            activebackground=hover, activeforeground=self.BG if primary else self.TEXT,
            padx=13, pady=8, relief='flat', bd=0, cursor='hand2', takefocus=True,
            highlightthickness=1, highlightbackground=background, highlightcolor=self.MINT)
        self._button_hover(button, normal, hover)
        return button

    def _content(self, panel, title, description=None):
        import tkinter as tk

        header = tk.Frame(panel, bg=self.BG)
        header.pack(fill='x')
        self._label(header, title, size=20, bold=True).pack(anchor='w')
        if description:
            self._label(header, description, size=10, color=self.MUTED,
                        wraplength=820, justify='left').pack(anchor='w', pady=(3, 14))
        return header

    def _build_dashboard(self, panel, ttk):
        import tkinter as tk

        self._content(
            panel, 'Live run',
            'One guarded worker owns Roblox input. Start and stop controls remain available at the bottom of every view.')
        identity = tk.Frame(panel, bg=self.PANEL, padx=18, pady=16)
        identity.pack(fill='x', pady=(0, 12))
        self._label(identity, 'Mode', size=9, color=self.MUTED).grid(row=0, column=0, sticky='w')
        self._label(identity, 'Strategy', size=9, color=self.MUTED).grid(row=0, column=1, sticky='w', padx=(28, 0))
        self._label(identity, 'Result', size=9, color=self.MUTED).grid(row=0, column=2, sticky='w', padx=(28, 0))
        self.live_mode = self._label(identity, 'Single strategy', size=12, bold=True)
        self.live_mode.grid(row=1, column=0, sticky='w', pady=(4, 0))
        self.live_strategy = self._label(identity, next(iter(STRATEGIES)), size=12,
                                         bold=True, wraplength=360, justify='left')
        self.live_strategy.grid(row=1, column=1, sticky='w', padx=(28, 0), pady=(4, 0))
        self.live_status = self._label(identity, 'Ready', size=12, bold=True,
                                       wraplength=220, justify='left')
        self.live_status.grid(row=1, column=2, sticky='w', padx=(28, 0), pady=(4, 0))
        identity.grid_columnconfigure(0, weight=1, uniform='identity')
        identity.grid_columnconfigure(1, weight=2, uniform='identity')
        identity.grid_columnconfigure(2, weight=1, uniform='identity')

        self.stats = tk.StringVar(value='0 wins  ·  0 Coins displayed')
        self._label(panel, textvariable=self.stats, size=16, bold=True).pack(anchor='w')
        self.rotation_status = tk.StringVar()
        self._label(panel, textvariable=self.rotation_status, color=self.MUTED,
                    justify='left', wraplength=780).pack(anchor='w')
        metrics = tk.Frame(panel, bg=self.BG)
        metrics.pack(fill='x', pady=(12, 0))
        self.wave_display = tk.StringVar(value='—')
        self.action_display = tk.StringVar(value='—')
        self.recoveries_display = tk.StringVar(value='0')
        self.speed_display = tk.StringVar(value='—')
        for column, (title, value) in enumerate((
            ('Wave', self.wave_display), ('Actions', self.action_display),
            ('Recoveries', self.recoveries_display), ('Speed', self.speed_display),
        )):
            metrics.grid_columnconfigure(column, weight=1, uniform='metrics')
            tile = tk.Frame(metrics, bg=self.PANEL, padx=13, pady=10)
            tile.grid(row=0, column=column, sticky='nsew',
                      padx=(0, 8) if column < 3 else 0)
            self._label(tile, title, size=9, color=self.MUTED).pack(anchor='w')
            self._label(tile, textvariable=value, size=17, bold=True).pack(anchor='w')

        self.progress_bar = ttk.Progressbar(panel, style='Dashboard.Horizontal.TProgressbar')
        self.progress_bar.pack(fill='x', pady=(18, 8))
        self.message = tk.StringVar(value='Ready — open the TDS lobby, then press F1.')
        self._label(panel, textvariable=self.message, justify='left', anchor='w',
                    color=self.MUTED, wraplength=820).pack(fill='x')
        self._label(panel, textvariable=self.ticket_report, size=9,
                    color=self.MUTED, wraplength=820).pack(fill='x',pady=(4,0))

    def _build_setup(self, panel, ttk):
        import tkinter as tk

        self._content(
            panel, 'Single strategy',
            'Choose a profile and equip its listed towers before starting.')
        card = tk.Frame(panel, bg=self.PANEL, padx=20, pady=18)
        card.pack(fill='both', expand=True)
        self._label(card, 'Strategy', size=10, color=self.MUTED).pack(anchor='w', pady=(0, 4))
        self.strategy = tk.StringVar(value=DEFAULT_STRATEGY_LABEL)
        self.selector = ttk.Combobox(card, textvariable=self.strategy,
                                     values=list(STRATEGIES), state='readonly',
                                     style='Dashboard.TCombobox',
                                     font=('Segoe UI', 10), takefocus=True)
        self.selector.pack(fill='x')
        self.selector.bind('<<ComboboxSelected>>', self._strategy_changed)
        self.slot4_row = tk.Frame(card, bg=self.PANEL)
        self._label(self.slot4_row, 'Slot 4 tower', color=self.MUTED).pack(side='left', padx=(0, 10))
        self.slot4 = tk.StringVar()
        self.slot4_selector = ttk.Combobox(self.slot4_row, textvariable=self.slot4,
                                            values=list(SLOT4_BY_LABEL), state='readonly',
                                            style='Dashboard.TCombobox')
        self.slot4_selector.pack(side='left', fill='x', expand=True)
        self.slot4_selector.bind('<<ComboboxSelected>>', self._strategy_changed)
        self.slot4_objective_row = tk.Frame(card, bg=self.PANEL)
        self._label(self.slot4_objective_row, 'Result objective', color=self.MUTED).pack(side='left', padx=(0, 10))
        self.slot4_objective = tk.StringVar(value='Gems')
        self.slot4_objective_selector = ttk.Combobox(
            self.slot4_objective_row, textvariable=self.slot4_objective,
            values=slot4_objectives(None), state='readonly', style='Dashboard.TCombobox')
        self.slot4_objective_selector.pack(side='left',fill='x',expand=True)
        self.loadout_summary = tk.StringVar()
        self.loadout_summary_label = self._label(card, textvariable=self.loadout_summary, bg=self.SUBTLE,
                                                justify='left', anchor='w', padx=12, pady=9, wraplength=760)
        self.loadout_summary_label.pack(fill='x', pady=(12, 8))
        self.strategy_warning = self._label(
            card, 'Equip towers manually. Every supported profile is verified before gameplay input.',
            color=self.MUTED, size=9, wraplength=760, justify='left')
        self.strategy_warning.pack(fill='x')
        self.single_mode_button = self._button(card, 'Use single strategy',
                                               lambda: self.run_mode.set('single'))
        self.single_mode_button.pack(anchor='w', pady=(12, 0))

    def _unavailable_card(self, panel, title, explanation, rows):
        import tkinter as tk

        card = tk.Frame(panel, bg=self.PANEL, padx=20, pady=18)
        card.pack(fill='both', expand=True)
        self._label(card, title, size=17, bold=True).pack(anchor='w')
        self._label(card, explanation, color=self.MUTED, size=10,
                    wraplength=760, justify='left').pack(anchor='w', pady=(5, 12))
        for label, reason in rows:
            row = tk.Frame(card, bg=self.SUBTLE, padx=12, pady=9)
            row.pack(fill='x', pady=(0, 7))
            self._label(row, label, size=11, bold=True).pack(anchor='w')
            self._label(row, reason, color=self.MUTED, size=9,
                        wraplength=740, justify='left').pack(anchor='w')

    def _build_rotation(self, panel, ttk):
        import tkinter as tk

        self._content(panel, 'Strategy rotation',
                      'Set a verified success quota for each leg. Changing strategies requires a manual loadout change in the lobby.')
        controls = tk.Frame(panel, bg=self.BG)
        controls.pack(side='bottom', fill='x', pady=(12, 0))
        self.rotation_tree = ttk.Treeview(panel, columns=('strategy', 'preset', 'tower', 'objective', 'quota'), show='headings',
                                          height=5, selectmode='browse', style='Dashboard.Treeview')
        self.rotation_tree.heading('strategy', text='Strategy in run order')
        self.rotation_tree.heading('preset', text='Exact preset')
        self.rotation_tree.heading('quota', text='Successes')
        self.rotation_tree.heading('tower', text='Slot 4')
        self.rotation_tree.heading('objective', text='Result objective')
        self.rotation_tree.column('strategy', minwidth=220)
        self.rotation_tree.column('preset', width=155, minwidth=125, stretch=True)
        self.rotation_tree.column('tower', width=120, minwidth=95, stretch=False)
        self.rotation_tree.column('objective', width=130, minwidth=110, stretch=False)
        self.rotation_tree.column('quota', width=90, minwidth=70, stretch=False, anchor='center')
        self.rotation_tree.pack(fill='both', expand=True)
        editor = tk.Frame(controls, bg=self.BG)
        editor.pack(fill='x', pady=(0, 6))
        self.rotation_strategy = tk.StringVar(value=DEFAULT_STRATEGY_LABEL)
        self.rotation_quota = tk.StringVar(value='1')
        strategy_box = ttk.Combobox(editor, textvariable=self.rotation_strategy, values=ROTATION_LABELS,
                                    state='readonly', style='Dashboard.TCombobox', width=37)
        strategy_box.pack(side='left', fill='x', expand=True)
        strategy_box.bind('<<ComboboxSelected>>', self._rotation_strategy_changed)
        self._label(editor, 'Successes', color=self.MUTED).pack(side='left', padx=(10, 4))
        quota = ttk.Spinbox(editor, from_=1, to=100, textvariable=self.rotation_quota, width=5)
        quota.pack(side='left')
        self.rotation_edit_controls.extend(((strategy_box, 'readonly'), (quota, 'normal')))
        self.rotation_preset_row = tk.Frame(controls, bg=self.BG)
        self._label(self.rotation_preset_row, 'Exact preset', color=self.MUTED).pack(side='left', padx=(0, 6))
        self.rotation_preset = tk.StringVar()
        preset = ttk.Entry(self.rotation_preset_row, textvariable=self.rotation_preset)
        preset.pack(side='left', fill='x', expand=True)
        self.rotation_edit_controls.append((preset, 'normal'))
        self.rotation_tickets=tk.BooleanVar(value=False)
        self.rotation_ticket_toggle=ttk.Checkbutton(self.rotation_preset_row,text='2× tickets',
                                                   variable=self.rotation_tickets)
        self.rotation_ticket_toggle.pack(side='left',padx=(12,0))
        self.rotation_edit_controls.append((self.rotation_ticket_toggle,'normal'))
        self.rotation_preset_row.pack(fill='x', pady=(0, 7))
        self.rotation_slot4_row = tk.Frame(controls, bg=self.BG)
        self.rotation_slot4 = tk.StringVar()
        self.rotation_objective = tk.StringVar(value='Gems')
        self._label(self.rotation_slot4_row, 'Slot 4', color=self.MUTED).pack(side='left', padx=(0, 6))
        self.rotation_slot4_selector = ttk.Combobox(
            self.rotation_slot4_row, textvariable=self.rotation_slot4, values=list(SLOT4_BY_LABEL),
            state='readonly', style='Dashboard.TCombobox', width=19)
        self.rotation_slot4_selector.pack(side='left', fill='x', expand=True)
        self.rotation_slot4_selector.bind('<<ComboboxSelected>>', self._rotation_strategy_changed)
        self._label(self.rotation_slot4_row, 'Objective', color=self.MUTED).pack(side='left', padx=(10, 6))
        self.rotation_objective_selector = ttk.Combobox(
            self.rotation_slot4_row, textvariable=self.rotation_objective, values=slot4_objectives(None),
            state='readonly', style='Dashboard.TCombobox', width=18)
        self.rotation_objective_selector.pack(side='left')
        self.rotation_edit_controls.extend(((self.rotation_slot4_selector, 'readonly'),
                                             (self.rotation_objective_selector, 'readonly')))
        commands = tk.Frame(controls, bg=self.BG)
        commands.pack(fill='x', pady=(0, 7))
        self.rotation_commands = commands
        for label, action in (('Add', 'add'), ('Update', 'update'), ('Remove', 'remove'),
                              ('Move up', 'up'), ('Move down', 'down')):
            button = self._button(commands, label, lambda action=action: self._edit_rotation(action))
            button.pack(side='left', padx=(0, 5))
            self.rotation_edit_controls.append((button, 'normal'))
        mode_row = tk.Frame(controls, bg=self.BG)
        mode_row.pack(fill='x')
        self.repeat_rotation = tk.BooleanVar(value=False)
        repeat = ttk.Checkbutton(mode_row, text='Repeat plan', variable=self.repeat_rotation)
        repeat.pack(side='left', padx=(0, 12))
        self.manual_rotation = tk.BooleanVar(value=False)
        manual = ttk.Checkbutton(mode_row, text='Pause for manual loadout changes',
                                 variable=self.manual_rotation)
        manual.pack(side='left', padx=(0, 12))
        use = self._button(mode_row, 'Use rotation', lambda: self.run_mode.set('rotation'))
        use.pack(side='left')
        self.rotation_edit_controls.extend(((repeat, 'normal'), (manual, 'normal'), (use, 'normal')))
        self.rotation_error = tk.StringVar()
        self._label(controls, textvariable=self.rotation_error, color=self.ROSE, wraplength=780,
                    justify='left').pack(anchor='w', pady=(5, 0))
        self.rotation_tree.bind('<<TreeviewSelect>>', self._read_rotation_row)

    def _rotation_strategy_changed(self, _event=None):
        self.refresh_ticket_controls(getattr(self.controller,'running',False))
        if self.rotation_strategy.get()==XP_STRATEGY_LABEL:
            self.rotation_slot4_row.pack(fill='x', pady=(0, 7), before=self.rotation_commands)
            choices=slot4_objectives(SLOT4_BY_LABEL.get(self.rotation_slot4.get()))
            self.rotation_objective_selector.configure(values=choices)
            if self.rotation_objective.get() not in choices:
                self.rotation_objective.set('')
        else:
            self.rotation_slot4_row.pack_forget()

    def _read_rotation_row(self,_event):
        selected=self.rotation_tree.selection()
        if selected:
            leg=self.rotation_legs[int(selected[0])]
            self.rotation_strategy.set(STRATEGY_PROFILES[leg.strategy_key].label)
            self.rotation_quota.set(str(leg.successful_runs))
            self.rotation_slot4.set(next((label for label,tower in SLOT4_BY_LABEL.items()
                                         if (tower.key,tower.revision)==(leg.optional_tower_key,leg.optional_tower_revision)),''))
            self.rotation_objective.set('Gems + placed tower' if leg.objective=='gems_and_placement' else 'Gems')
            self.rotation_preset.set(leg.preset_name or '')
            if hasattr(self,'rotation_tickets'):self.rotation_tickets.set(leg.use_time_scale_tickets)
            self._rotation_strategy_changed()

    def _render_rotation(self,index=None):
        self.rotation_tree.delete(*self.rotation_tree.get_children())
        for position,leg in enumerate(self.rotation_legs):
            profile=STRATEGY_PROFILES[leg.strategy_key]
            tower=OPTIONAL_TOWERS.get(leg.optional_tower_key)
            tower_label=(f'{tower.perk} {tower.name}' if tower.perk else tower.name) if tower else '—'
            objective={'victory':'Victory','gems':'Gems','gems_and_placement':'Gems + placed tower'}[leg.objective]
            if leg.use_time_scale_tickets:objective+=' · 2×'
            self.rotation_tree.insert('','end',iid=str(position),
                                      values=(f'{position+1}. {profile.label}',leg.preset_name or 'Manual handoff',
                                              tower_label,objective,leg.successful_runs))
        if index is not None and 0<=index<len(self.rotation_legs):
            self.rotation_tree.selection_set(str(index))
            self.rotation_tree.see(str(index))
        if hasattr(self,'loadout_bindings'):
            self._refresh_loadout_bindings()

    def _edit_rotation(self,action):
        if self.controller.running:
            return
        selected=self.rotation_tree.selection()
        index=int(selected[0]) if selected else None
        self.rotation_error.set('')
        if action=='add' or (action=='update' and index is not None):
            try:
                profile=PROFILES_BY_LABEL[self.rotation_strategy.get()]
                tower=SLOT4_BY_LABEL[self.rotation_slot4.get()] if profile.engine_id==PLAN_V2_XP_ID else None
                objective='victory' if profile.mode=='Easy' else 'gems'
                if tower is not None:
                    if self.rotation_objective.get() not in slot4_objectives(tower):
                        raise ValueError('Choose an admitted result objective for this tower.')
                    objective='gems_and_placement' if self.rotation_objective.get()=='Gems + placed tower' else 'gems'
                leg=LegConfig(profile.key,profile.revision,successful_runs=int(self.rotation_quota.get()),
                              optional_tower_key=tower.key if tower else None,
                              optional_tower_revision=tower.revision if tower else None,
                              objective=objective,
                              use_time_scale_tickets=self.rotation_tickets.get() if hasattr(self,'rotation_tickets') else False,
                              preset_name=self.rotation_preset.get().strip() or None)
            except (KeyError,ValueError):
                self.rotation_error.set('Choose a strategy, 1–100 successes and a qualified slot-4 tower/objective when required.')
                return
            if action=='add':
                if len(self.rotation_legs)>=100:
                    self.rotation_error.set('A rotation can contain up to 100 legs.')
                    return
                index=len(self.rotation_legs)
                self.rotation_legs.append(leg)
            else:
                self.rotation_legs[index]=leg
        elif index is None:
            self.rotation_error.set('Select a rotation leg first.')
            return
        elif action=='remove':
            self.rotation_legs.pop(index)
            index=min(index,len(self.rotation_legs)-1)
        else:
            adjacent=index+(-1 if action=='up' else 1)
            if not 0<=adjacent<len(self.rotation_legs):
                return
            self.rotation_legs[index],self.rotation_legs[adjacent]=self.rotation_legs[adjacent],self.rotation_legs[index]
            index=adjacent
        self._render_rotation(index)

    def _build_loadouts(self, panel):
        import tkinter as tk
        from tkinter.scrolledtext import ScrolledText

        card = tk.Frame(panel, bg=self.PANEL, padx=20, pady=18)
        card.pack(fill='both', expand=True)
        self._label(card, 'Configured rotation legs', size=17, bold=True).pack(anchor='w')
        self._label(
            card,
            'The exact preset is optional. A blank preset keeps the existing manual handoff and lobby verification.',
            color=self.MUTED, size=10, wraplength=760, justify='left').pack(anchor='w', pady=(5, 12))
        self.loadout_bindings = tk.StringVar(value='No rotation legs are configured.')
        self.loadout_bindings_text = ScrolledText(
            card, height=8, wrap='word', bg=self.SUBTLE, fg=self.TEXT,
            font=('Segoe UI', 10), relief='flat', bd=0,
            highlightthickness=0, padx=12, pady=10, state='disabled')
        self.loadout_bindings_text.pack(fill='both', expand=True)
        self._label(
            card,
            'In Roblox, save each loadout in the game loadout editor with its five slots in order. '
            'Then in Rotation, enter the same exact preset name.',
            color=self.MUTED, size=9, wraplength=760, justify='left').pack(anchor='w', pady=(12, 8))
        self._label(
            card,
            'Preset selection requires exact lobby verification and remains gated pending native qualification.',
            color=self.ROSE, size=9, wraplength=760, justify='left').pack(anchor='w')
        open_editor = self._button(card, 'Open Rotation editor',
                                   lambda: self.notebook.select(self.views['rotation']))
        open_editor.pack(anchor='w', pady=(12, 0))

    def _loadout_binding_line(self, position, leg):
        profile=STRATEGY_PROFILES[leg.strategy_key]
        tower=OPTIONAL_TOWERS.get(leg.optional_tower_key)
        tower_label=(f'{tower.perk} {tower.name}' if tower.perk else tower.name) if tower else None
        slots=list(profile.loadout)
        if profile.key=='hardcore_gems_xp' and tower_label:
            slots[3]=tower_label
        slot_text='  ·  '.join(f'{slot_number} {slot or "Empty"}'
                               for slot_number,slot in enumerate(slots,1))
        preset=leg.preset_name or 'Manual handoff (blank)'
        return f'{position}. {profile.label}\nPreset: {preset}\nSlots: {slot_text}'

    def _refresh_loadout_bindings(self):
        if not hasattr(self,'loadout_bindings'):
            return
        if not self.rotation_legs:
            text='No rotation legs are configured.'
        else:
            text='\n\n'.join(
                self._loadout_binding_line(position,leg)
                for position,leg in enumerate(self.rotation_legs,1))
        self.loadout_bindings.set(text)
        if hasattr(self,'loadout_bindings_text'):
            readout=self.loadout_bindings_text
            readout.configure(state='normal')
            readout.delete('1.0','end')
            readout.insert('1.0',text)
            readout.configure(state='disabled')

    def _build_settings(self, panel):
        import tkinter as tk

        self._content(
            panel, 'Settings',
            'Run-affecting options lock while a worker owns gameplay input.')
        card = tk.Frame(panel, bg=self.PANEL, padx=20, pady=18)
        card.pack(fill='both', expand=True)
        self.auto_recover = tk.BooleanVar(value=True)
        self.recover_toggle = tk.Checkbutton(
            card, text='Recover game failures (up to 3 guarded relaunches)',
            variable=self.auto_recover,
            bg=self.PANEL, fg=self.TEXT, selectcolor=self.FIELD,
            activebackground=self.PANEL, activeforeground=self.TEXT,
            highlightthickness=1, highlightbackground=self.PANEL,
            highlightcolor=self.MINT, cursor='hand2',
            font=('Segoe UI', 10), takefocus=True)
        self.recover_toggle.pack(anchor='w')
        self._label(card, 'Automatic updates wait until gameplay is stopped and never replace an active installation.',
                    color=self.MUTED, size=10, wraplength=760,
                    justify='left').pack(anchor='w', pady=(12, 0))
        tickets = tk.Frame(card, bg=self.SUBTLE, padx=12, pady=9)
        self.ticket_row=tickets
        tickets.pack(fill='x', pady=(16, 0))
        self.use_tickets=tk.BooleanVar(value=False)
        self.ticket_toggle=tk.Checkbutton(tickets,text='Use Time Scale Tickets (2×) for Golden Scout',
            variable=self.use_tickets,bg=self.SUBTLE,fg=self.TEXT,selectcolor=self.FIELD,
            activebackground=self.SUBTLE,activeforeground=self.TEXT,font=('Segoe UI',10),takefocus=True)
        self.ticket_toggle.pack(anchor='w')
        self._label(tickets, ('Uses one owned ticket after all 50 actions. No ticket or Robux purchases. '
                    'Uncertain debits block further use. '+
                    ('' if time_scale.GOLDEN_TICKETS_QUALIFIED else 'Awaiting native 2× acceptance.')),
                    color=self.MUTED, size=9, wraplength=740,
                    justify='left').pack(anchor='w', pady=(2, 0))
        compatibility = tk.Frame(card, bg=self.SUBTLE, padx=12, pady=9)
        self.compatibility_row=compatibility
        compatibility.pack(fill='x', pady=(8, 0))
        self._label(compatibility, 'Supported baseline', size=11, bold=True).pack(anchor='w')
        self._label(compatibility, 'Windows 11 · official Roblox GDK · 1920×991 at 120 DPI · English UI · UI Scale Large · 1× unless a verified ticket feature is explicitly enabled.',
                    color=self.MUTED, size=9, wraplength=740,
                    justify='left').pack(anchor='w', pady=(2, 0))

    def refresh_ticket_controls(self,running):
        key=(running,getattr(self,'strategy',None).get() if hasattr(self,'strategy') else None,
             getattr(self,'rotation_strategy',None).get() if hasattr(self,'rotation_strategy') else None,
             time_scale.GOLDEN_TICKETS_QUALIFIED)
        if getattr(self,'_ticket_control_key',None)==key:return
        self._ticket_control_key=key
        for variable,control,strategy in (
                ('use_tickets','ticket_toggle','strategy'),
                ('rotation_tickets','rotation_ticket_toggle','rotation_strategy')):
            if not hasattr(self,control):continue
            profile=PROFILES_BY_LABEL.get(getattr(self,strategy).get())
            golden=profile is not None and profile.key=='golden_scout_ten'
            if not golden:getattr(self,variable).set(False)
            getattr(self,control).configure(state='normal' if golden and not running and time_scale.GOLDEN_TICKETS_QUALIFIED else 'disabled')
            if variable=='use_tickets':
                if golden:self.ticket_row.pack(fill='x',pady=(16,0),before=self.compatibility_row)
                else:self.ticket_row.pack_forget()

    def _build_diagnostics_updates(self, panel, ttk):
        import tkinter as tk

        panel.grid_columnconfigure(0, weight=1, uniform='utility')
        panel.grid_columnconfigure(1, weight=1, uniform='utility')
        panel.grid_rowconfigure(0, weight=1)
        diagnostics = tk.Frame(panel, bg=self.BG)
        diagnostics.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        updates = tk.Frame(panel, bg=self.BG)
        updates.grid(row=0, column=1, sticky='nsew', padx=(12, 0))

        self._label(diagnostics, 'Session diagnostics', size=18,
                    bold=True).pack(anchor='w')
        self.diagnostics_message = tk.StringVar(value='Sanitized session details')
        self._label(diagnostics, textvariable=self.diagnostics_message,
                    color=self.MUTED).pack(anchor='w', pady=(2, 10))
        commands = tk.Frame(diagnostics, bg=self.BG)
        commands.pack(side='bottom', fill='x', pady=(10, 0))
        self._button(commands, 'Copy', self.copy_diagnostics, primary=True).pack(side='left')
        self._button(commands, 'Export .txt', self.export_diagnostics).pack(side='left', padx=8)
        content = tk.Frame(diagnostics, bg=self.PANEL)
        content.pack(fill='both', expand=True)
        self.diag_text = tk.Text(content, wrap='word', bg=self.PANEL, fg=self.TEXT,
                                relief='flat', bd=0, padx=12, pady=10, font=('Consolas', 10),
                                selectbackground=self.FIELD, takefocus=True,
                                highlightthickness=0, state='disabled')
        scroll = ttk.Scrollbar(content, command=self.diag_text.yview)
        self.diag_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.diag_text.pack(side='left', fill='both', expand=True)
        self._last_diagnostics = ''


        self._label(updates, 'Application updates', size=18,
                    bold=True).pack(anchor='w')
        self._label(updates, f'Installed version  ·  {CURRENT_VERSION}',
                    color=self.MUTED).pack(anchor='w', pady=(4, 16))
        self.auto_updates = tk.BooleanVar(value=self.updater.enabled)
        self.update_toggle = tk.Checkbutton(
            updates, text='Automatic updates', variable=self.auto_updates,
            command=self.toggle_updates,
            bg=self.BG, fg=self.TEXT, selectcolor=self.FIELD,
            activeforeground=self.TEXT, activebackground=self.BG,
            highlightthickness=1, highlightbackground=self.BG,
            highlightcolor=self.MINT,
            font=('Segoe UI Semibold', 11), cursor='hand2', takefocus=True)
        self.update_toggle.pack(anchor='w')
        self._label(updates, 'Downloads and installation wait until gameplay is stopped.',
                    color=self.MUTED, wraplength=360,
                    justify='left').pack(anchor='w', pady=(4, 13))
        self.update_message = tk.StringVar(value=self.updater.status)
        self._label(updates, textvariable=self.update_message, color=self.MINT,
                    anchor='w', justify='left', wraplength=360).pack(fill='x')
        actions = tk.Frame(updates, bg=self.BG)
        actions.pack(side='bottom', fill='x')
        self.check_update_button = self._button(actions, 'Check now', self.check_updates)
        self.check_update_button.pack(side='left', padx=(0, 8))
        self.install_update_button = self._button(
            actions, 'Download update', self.install_update, primary=True)
        self.install_update_button.configure(state='disabled', bg=self.FIELD)
        self.install_update_button.pack(side='left')

    def toggle_updates(self):
        try:
            self.updater.set_enabled(self.auto_updates.get())
            self.update_message.set(self.updater.status)
        except OSError as exc:
            self.auto_updates.set(self.updater.enabled)
            self.update_message.set('Cannot save update preference: '+str(exc))

    def check_updates(self):
        # An explicit user request may retry a version that failed previously.
        self.updater.clear_failed()
        if self.updater.check_now():
            self.update_message.set(self.updater.status)

    def install_update(self):
        # The update helper only starts when this GUI owns no live worker.
        if self.controller.running:
            self.update_message.set('Stop the current match safely before installing.')
            return
        if getattr(self,'closing',False) or getattr(self,'update_handoff',False):
            return
        if self.updater.busy:
            self.update_message.set('Update verification is still running.')
            return
        if not self.updater.staged:
            if self.updater.release is not None:
                self.updater.prepare_now()
                self.update_message.set(self.updater.status)
            else:
                self.update_message.set('Check for a new release first.')
            return
        try:
            self.hotkeys.cancel_start_requests()
            self.updater.launch_installer()
        except (OSError,RuntimeError,ValueError) as exc:
            self.update_message.set('Update handover failed: '+str(exc))
            return
        self.update_handoff=True
        self.closing=True
        self.hotkeys.close()
        self.root.destroy()

    def maintain_updates(self, running):
        self.updater.poll()
        if (not self.closing and self.updater.enabled and not self.updater.busy
                and not self.updater.staged and not self.updater.error):
            if time.monotonic()>=self.updater.next_check:
                self.updater.check_now()
            elif self.updater.release is not None and not running:
                self.updater.prepare_now()
        if (not self.closing and not running and self.updater.enabled
                and self.updater.staged and not self.updater.busy):
            self.install_update()
            return
        self.update_message.set(self.updater.status)
        self.check_update_button.configure(
            state='disabled' if self.updater.busy else 'normal')
        can_install=bool(self.updater.release and not running and not self.updater.busy)
        self.install_update_button.configure(
            text=('Install verified update' if self.updater.staged else 'Download update'),
            state='normal' if can_install else 'disabled',
            bg=self.MINT if can_install else self.FIELD,
            fg=self.BG if can_install else self.MUTED)

    def _strategy_changed(self, _event=None):
        self.refresh_ticket_controls(getattr(self.controller,'running',False))
        if _event is not None:
            self.start_error = None
        selection = STRATEGIES.get(self.strategy.get())
        hardcore = is_hardcore_v2(selection)
        optional = selection == PLAN_V2_XP_ID
        tower = SLOT4_BY_LABEL.get(self.slot4.get()) if optional and SLOT4_BY_LABEL else None
        if hasattr(self, 'slot4_row'):
            if optional and SLOT4_BY_LABEL:
                self.slot4_row.pack(fill='x', pady=(8, 0), before=self.loadout_summary_label)
            else:
                self.slot4_row.pack_forget()
        if hasattr(self,'slot4_objective_row'):
            if optional and tower is not None:
                choices=slot4_objectives(tower)
                self.slot4_objective_selector.configure(values=choices)
                if self.slot4_objective.get() not in choices:
                    self.slot4_objective.set('')
                self.slot4_objective_row.pack(fill='x',pady=(8,0),before=self.loadout_summary_label)
            else:
                self.slot4_objective_row.pack_forget()
        if selection is None:
            self.loadout_summary.set('Choose a strategy to see its required loadout.')
        elif hardcore:
            slots = 'Slots 4–5 must be empty for the 3-tower run.'
            if tower:
                slots = f'4 {self.slot4.get()} (base quote ${tower.reference_price:,}) · 5 Empty'
            elif optional:
                slots = ('Choose a qualified slot-4 tower. Slot 5 must be empty.' if SLOT4_BY_LABEL
                         else '4 slot-4 tower selection requires native qualification.')
            self.loadout_summary.set(
                'WRETCHED FRONT  /  HARDCORE SOLO\n'
                '1 Boomerang   ·   2 Crook Boss   ·   3 Farm\n'
                + slots)
        else:
            self.loadout_summary.set(
                'DEAD AHEAD  /  EASY SOLO\n'
                'Golden Scout in slot 1; other slots empty.\n'
                'The loadout is verified before gameplay.')
        if hardcore:
            self.strategy_warning.configure(
                text=('Optional placement requires surplus after the next verified core purchase.' if tower
                      else 'Slot 4 profiles require native tower qualification.' if optional and not SLOT4_BY_LABEL
                      else 'Equip manually. The worker must verify regular Crook Boss before entering Hardcore.'),
                fg=self.ROSE)
        else:
            self.strategy_warning.configure(
                text='Equip towers manually. Every supported profile is verified before gameplay input.',
                fg=self.MUTED)
        if not self.controller.status():
            self.live_strategy.configure(text=self.strategy.get())
    @staticmethod
    def _button_hover(button, normal, hovered):
        """Pointer and keyboard feedback without a separate UI dependency."""
        def paint(color):
            if str(button.cget('state')) == 'normal':
                button.configure(bg=color)
        button.bind('<Enter>', lambda _event: paint(hovered))
        button.bind('<Leave>', lambda _event: paint(normal))
        button.bind('<FocusIn>', lambda _event: paint(hovered))
        button.bind('<FocusOut>', lambda _event: paint(normal))

    def diagnostics_report(self):
        from .diagnostics import collect_diagnostics
        return collect_diagnostics(self.controller.status(),self.controller.output)

    def refresh_diagnostics(self):
        if self.notebook.select() != str(self.views['diagnostics']):
            return
        report=self.diagnostics_report()
        if report!=self._last_diagnostics:
            self.diag_text.configure(state='normal')
            self.diag_text.delete('1.0','end')
            self.diag_text.insert('1.0',report)
            self.diag_text.configure(state='disabled')
            self._last_diagnostics=report

    def show_diagnostics(self):
        self.notebook.select(self.views['diagnostics'])
        self.refresh_diagnostics()

    def copy_diagnostics(self):
        report=self.diagnostics_report()
        self.root.clipboard_clear()
        self.root.clipboard_append(report)
        self.diagnostics_message.set('Copied sanitized diagnostics.')

    def export_diagnostics(self):
        from tkinter import filedialog
        path=filedialog.asksaveasfilename(parent=self.notebook,
                                          defaultextension='.txt',
                                          filetypes=[('Text diagnostics','*.txt')],
                                          initialfile='tds-diagnostics.txt')
        if path:
            try:
                Path(path).write_text(self.diagnostics_report(),encoding='utf-8')
            except OSError as exc:
                self.diagnostics_message.set('Export failed: '+type(exc).__name__)
            else:
                self.diagnostics_message.set('Exported sanitized diagnostics.')

    def start(self, generation=None):
        if self.closing or self.update_handoff:
            return
        self.start_error = None
        if generation is None:
            generation = self.hotkeys.current_generation()
        cancelled = lambda: self.hotkeys.cancelled_since(generation)
        try:
            if self.controller.running:
                if not cancelled():
                    self.controller.resume_rotation()
                return
            if self.run_mode.get()=='rotation':
                config=RunConfig('rotation',tuple(self.rotation_legs),repeat=self.repeat_rotation.get(),
                                 auto_recover=self.auto_recover.get(),
                                 manual_loadout_changes=self.manual_rotation.get())
                started=self.controller.start_configuration(config,cancelled=cancelled,
                                                            preference_path=self.run_preference_path)
            elif self.strategy.get()==XP_STRATEGY_LABEL and SLOT4_BY_LABEL:
                tower=SLOT4_BY_LABEL.get(self.slot4.get())
                if tower is None:
                    raise ValueError('Choose a qualified slot-4 tower.')
                profile=PROFILES_BY_LABEL[XP_STRATEGY_LABEL]
                choice=self.slot4_objective.get()
                if choice not in slot4_objectives(tower):
                    raise ValueError('Choose a supported result objective for the selected tower.')
                objective={'Gems':'gems','Gems + placed tower':'gems_and_placement'}[choice]
                leg=LegConfig(profile.key,profile.revision,optional_tower_key=tower.key,
                              optional_tower_revision=tower.revision,objective=objective)
                config=RunConfig('single',(leg,),auto_recover=self.auto_recover.get())
                started=self.controller.start_configuration(config,cancelled=cancelled,
                                                            preference_path=self.run_preference_path)
            else:
                ticket_settings=({'use_time_scale_tickets':True} if hasattr(self,'use_tickets') and self.use_tickets.get() else {})
                started=self.controller.start(self.strategy.get(),auto_recover=self.auto_recover.get(),
                                              cancelled=cancelled,preference_path=self.run_preference_path,**ticket_settings)
            if started:
                self.message.set(self.controller.startup_message)
        except (OSError, ValueError, RuntimeError) as exc:
            self.start_error = str(exc)
            self.message.set('Start stopped: '+self.start_error)

    def stop(self, *, cancel_pending=True):
        if cancel_pending:
            self.hotkeys.cancel_start_requests()
        try:
            self.controller.stop()
        except OSError as exc:
            self.message.set(f'Could not request stop: {exc}. Press F8 in Roblox.')

    def stop_after_match(self):
        try:
            self.controller.stop_after_match()
        except OSError as exc:
            self.message.set(f'Could not request result-boundary stop: {exc}. Press F2 for immediate safe stop.')

    def close(self):
        self.closing = True
        self.stop()

    def tick(self):
        while True:
            try:
                action, generation = self.hotkeys.events.get_nowait()
            except queue.Empty:
                break
            self.start(generation) if action == 'start' else self.stop(cancel_pending=False)
        running = self.controller.running
        self.maintain_updates(running)
        if self.update_handoff:
            return
        data = self.controller.status()
        rotation = data.get('rotation')
        rotation_fields = ('loop', 'leg', 'legs', 'successful_runs', 'quota')
        rotation_mode = isinstance(rotation, dict) and all(
            type(rotation.get(field)) is int for field in rotation_fields)
        waiting_loadout = (running and data.get('phase') == 'waiting_for_loadout'
                           and not self.controller.stop_requested)
        selected_rotation=self.run_mode.get()=='rotation'
        self.live_mode.configure(text='Rotation' if rotation_mode or (not data and selected_rotation) else 'Single strategy')
        if rotation_mode:
            next_profile=STRATEGY_PROFILES.get(rotation.get('next_strategy_key'))
            detail=(f"Loop {rotation['loop']} · Leg {rotation['leg']}/{rotation['legs']} · "
                    f"{rotation['successful_runs']}/{rotation['quota']} successful runs")
            if next_profile is not None:
                detail+=' · Next: '+next_profile.label
            self.rotation_status.set(detail)
        else:
            self.rotation_status.set('')
        finish_requested = self.controller.finish_after_match_requested
        self.message.set(status_text(
            data, running, self.controller.stop_requested, self.start_error,
            finish_after_match=finish_requested))
        selected_label = self.strategy.get()
        profile = STRATEGY_PROFILES.get(data.get('strategy_key')) or PROFILES_BY_LABEL.get(selected_label)
        if data.get('strategy_key') in STRATEGY_PROFILES:
            self.live_strategy.configure(text=profile.label)
        elif not data:
            self.live_strategy.configure(text=selected_label)
        hardcore = (is_hardcore_v2(data.get('strategy_id'))
                    if data.get('strategy_id') else is_hardcore_v2(STRATEGIES.get(selected_label)))
        self.stats.set(dashboard_summary(data, selected_label))
        wave = data.get('wave')
        progress = data.get('progress')
        if type(wave) is not int and isinstance(progress,dict):
            wave = progress.get('wave')
        actions,target = dashboard_actions(data,profile)
        self.wave_display.set(f"{wave}/{45 if hardcore else 20}" if isinstance(wave, int) else '—')
        self.action_display.set(f"{actions}/{target}" if isinstance(actions, int) else '—')
        self.recoveries_display.set(str(data.get('recoveries', 0)))
        speed = data.get('speed_scale')
        self.speed_display.set(
            f"{speed}×" if speed in (1, 2) else 'Pending')
        if hasattr(self,'ticket_report'):self.ticket_report.set(ticket_status_text(data))
        self.progress_bar.configure(maximum=max(1,target),
                                    value=actions if isinstance(actions, int) else 0)
        if running:
            if self.controller.stop_requested:
                state, color = 'Stopping', self.ROSE
            elif finish_requested:
                state, color = 'Finishing', self.ROSE
            elif data.get('phase') == 'recovering':
                state, color = 'Recovering', self.ROSE
            elif waiting_loadout:
                state, color = 'Waiting for loadout', self.ROSE
            elif data.get('phase', 'starting') in {'starting', 'lobby_popup_check'}:
                state, color = 'Starting', self.MINT
            else:
                state, color = 'Running', self.MINT
        elif data.get('phase') == 'rotation_complete':
            state, color = 'Completed', self.MINT
        elif (self.controller.stop_requested or self.start_error or
              self.message.get().startswith('Stopped') or
              data.get('phase') in {'defeat', 'early_result', 'late_result', 'unverified_reward'}):
            state, color = 'Stopped', self.ROSE
        else:
            state, color = 'Ready', self.MUTED
        self.state_label.configure(text=state, fg=color)
        self.live_status.configure(text=state, fg=color)
        states = run_control_states(
            running, stopping=self.controller.stop_requested,
            finish_requested=finish_requested)
        if selected_rotation:
            can_start = bool(self.rotation_legs)
        elif selected_label == XP_STRATEGY_LABEL:
            tower=SLOT4_BY_LABEL.get(self.slot4.get())
            can_start = tower is not None and self.slot4_objective.get() in slot4_objectives(tower)
        else:
            can_start = selected_label in PROFILES_BY_LABEL
        if waiting_loadout and not finish_requested:
            self.start_button.configure(text='Continue in Roblox  ·  F1')
            self._set_button(self.start_button, 'disabled', primary=True)
        else:
            self.start_button.configure(text='Start rotation  ·  F1' if selected_rotation else 'Start run  ·  F1')
            self._set_button(self.start_button, states.start if can_start else 'disabled', primary=True)
        self._set_button(self.stop_button, states.stop)
        self._set_button(self.stop_after_button, states.stop_after_match)
        self.selector.configure(state=states.strategy)
        self.slot4_selector.configure(state=states.strategy)
        self.slot4_objective_selector.configure(state=states.strategy)
        self.recover_toggle.configure(state=states.recovery)
        self.single_mode_button.configure(state=states.recovery)
        for control,idle_state in self.rotation_edit_controls:
            control.configure(state='disabled' if running else idle_state)
        self.refresh_ticket_controls(running)
        self.refresh_diagnostics()
        if self.closing and not running:
            self.hotkeys.close()
            self.root.destroy()
            return
        self.root.after(100, self.tick)

    def _set_button(self, button, state, *, primary=False):
        if str(button.cget('state')) != state:
            button.configure(state=state,
                             bg=self.MINT if primary and state == 'normal' else self.FIELD)


def self_check(path):
    from .calibration import load_profile
    from .hardcore_plan_v2 import PLAN_SHA256, load_hardcore_plan_v2
    from .hardcore_vision import WretchedCamera, WretchedRoute
    from .observer import Observer
    from .registry import resolve_strategy
    from .resources import LocalOCR
    import tkinter as tk
    from PIL import Image
    for registered in STRATEGY_PROFILES.values():
        resolve_strategy(registered.key, registered.revision, ROOT)
    profile, strategy = load_profile(ROOT/STRATEGY_PROFILES['golden_scout_ten'].profile_path)
    if (len(strategy.steps)!=50 or profile['strategy_sha256'] != GOLDEN_V031_ACCEPTED_SHA
            or profile['setup'].get('post_alignment_moves')!=[['S',750],['D',100]]):
        raise ValueError('The calibrated ten-Scout profile is not the verified candidate.')
    hardcore = load_hardcore_plan_v2()
    WretchedCamera(hardcore)
    WretchedRoute(hardcore.profile_id)
    observer = Observer()
    ocr = LocalOCR()
    with Image.open(ROOT/'assets/ui_2191/victory_play_again_normal.png') as label:
        text = ocr.read(label)
    # Validate Tcl without creating a window or changing Roblox foreground.
    tcl_version = tk.Tcl().eval('info patchlevel')
    result = {'root': str(ROOT), 'frozen': bool(getattr(sys, 'frozen', False)), 'operations': len(strategy.steps), 'golden_actions': len(strategy.steps),
              'observer_states': len(observer.anchors), 'ocr_text': text, 'tcl': tcl_version, 'strategy_sha256': profile['strategy_sha256'],
              'hardcore_phases': len(hardcore.phases), 'hardcore_plan_sha256': PLAN_SHA256, 'version': CURRENT_VERSION}
    Path(path).write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0]=='--apply-update':
        if len(args)!=4:
            return 2
        from .updates import apply_from_helper,settings_dir
        try:
            apply_from_helper(Path(args[1]),int(args[2]),args[3])
            return 0
        except (OSError,RuntimeError,ValueError) as exc:
            error_path=settings_dir()/'last-update-error.txt'
            try:
                error_path.parent.mkdir(parents=True,exist_ok=True)
                error_path.write_text(str(exc),encoding='utf-8')
                (error_path.parent/'failed-update.json').write_text(
                    json.dumps({'version':args[3], 'error':type(exc).__name__}),
                    encoding='utf-8')
            except OSError:
                pass
            old=Path(args[1])/'TDSMacro.exe'
            if old.is_file():
                try:
                    subprocess.Popen([str(old)],cwd=old.parent,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                except OSError:
                    pass
            return 2
    if args and args[0] == '--engine':
        if (getattr(sys,'frozen',False) or sys.stdout is None) and '--output' in args:
            output = Path(args[args.index('--output')+1])
            output.parent.mkdir(parents=True, exist_ok=True)
            sys.stdout = sys.stderr = (output.parent/f'{output.name}.log').open('a', encoding='utf-8')
        # A native access violation bypasses Python exception handling.
        # Preserve the thread stacks in the existing private worker log.
        if sys.stderr is not None:
            import faulthandler
            try:
                faulthandler.enable(file=sys.stderr,all_threads=True)
            except (OSError,RuntimeError,ValueError):
                print('Native fault logging unavailable.',file=sys.stderr)
        from .session import main as engine
        return engine(args[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-check', type=Path)
    options = parser.parse_args(args)
    if options.self_check:
        return self_check(options.self_check)
    try:
        app = App()
        app.root.mainloop()
    except (RuntimeError, OSError) as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), 'TDS Strategy Macro', 0x10)
        return 2
    return 0
