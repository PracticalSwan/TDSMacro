"""Focused pure-mock checks for the preset runtime integration."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
from tds_auto.control import StopRun
from tds_auto.phase1 import Window
from tds_auto.run_config import LegConfig,RunConfig,resolve_worker_profile
from tds_auto import session as session_draft,recovery as recovery_draft


class FakePanel:
    calls = ()

    def __init__(self, session, journal):
        self.session, self.journal = session, journal

    def open(self):
        type(self).calls += ('open',)

    def apply(self, name):
        type(self).calls += ('apply', name)

    def close(self):
        type(self).calls += ('close',)


class FakeProver:
    calls = ()
    result = ('scout', '', '', '', '')
    error = None

    def __init__(self, session, navigator, journal, *, scope):
        self.session, self.navigator, self.journal, self.scope = session, navigator, journal, scope
        self.result = type(self).result

    def prove(self, plan):
        type(self).calls += (plan,)
        if self.error is not None:
            raise self.error
        return self.result


class PresetRuntimeWiringTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        FakeProver.error = None

    def _fake_session(self):
        session = session_draft.Session.__new__(session_draft.Session)
        session.auto_equip = False
        session.now = lambda: 0
        session.preset_name = None
        session.output = self.root
        session.strategy_profile = SimpleNamespace(key='golden_scout_ten')
        session.optional_tower_profile = None
        session.navigator = object()
        statuses = []
        session.status = lambda phase, **detail: statuses.append((phase, detail))
        return session, statuses

    def test_golden_preflight_applies_and_proves_without_manual_identity_reads(self):
        session, statuses = self._fake_session()
        session.preset_name = 'golden scout'
        calls = []

        def transition(name):
            calls.append(name)
            return 'inventory_list'

        session.transition = transition
        session.lobby = lambda: calls.append('lobby')
        session.enter_survival_menu = lambda: calls.append('survival')
        session.prepare_camera = lambda: calls.append('camera')
        session.frame = lambda **kwargs: object()
        session.observer = SimpleNamespace(observe=lambda frame: SimpleNamespace(state='map_vote'))
        session.driver = SimpleNamespace(wait=lambda seconds: None)
        session.status = lambda phase, **detail: None
        def prove():
            self.assertEqual(session.allowed,set(session_draft.INVENTORY_LIST_STATES))
            calls.append('preset_proof')
        session._apply_preset_and_prove = prove
        session._rotation_preflight = False

        with patch.object(session_draft,'read_hotbar',return_value=SimpleNamespace(valid=True,price=250)):
            session.preflight()

        self.assertEqual(calls, ['lobby', 'open_inventory', 'preset_proof',
                                 'close_inventory', 'lobby', 'survival',
                                 'easy', 'solo'])

    def test_hardcore_preflight_proof_branch_skips_redundant_named_searches(self):
        session, statuses = self._fake_session()
        session.preset_name = 'hardcore gems'
        session.hardcore_plan = SimpleNamespace(required_loadout=((1, 'Boomerang'), (2, 'Crook Boss'), (3, 'Farm')))
        calls = []

        def transition(name):
            calls.append(name)
            return 'inventory_list'

        session.transition = transition
        session.observer = SimpleNamespace(observe=lambda frame: SimpleNamespace(state='lobby'))
        session.frame = lambda **kwargs: object()
        session.lobby = lambda: calls.append('lobby')
        session.enter_survival_menu = lambda: calls.append('survival')
        session.select_hardcore_solo = lambda: calls.append('solo')
        session._apply_preset_and_prove = lambda: calls.append('preset_proof')

        session.preflight_hardcore()

        self.assertEqual(calls, ['lobby', 'open_inventory', 'preset_proof',
                                 'close_inventory', 'lobby', 'survival', 'hardcore', 'solo'])

    def test_configured_preset_is_applied_once_then_freshly_proved(self):
        session, statuses = self._fake_session()
        session.preset_name = 'golden scout'
        FakePanel.calls = ()
        FakeProver.calls = ()
        FakeProver.result = ('scout', '', '', '', '')
        plan_calls = []

        def fake_plan_factory(strategy, optional=None):
            plan_calls.append((strategy, optional))
            return SimpleNamespace(required=((1, 'scout'),))

        with patch.object(session_draft, 'PresetPanel', FakePanel), \
             patch.object(session_draft.LoadoutProofPlan, 'for_strategy',
                          staticmethod(fake_plan_factory)), \
             patch.object(session_draft, 'CausalLoadoutProver', FakeProver):
            session._apply_preset_and_prove()

        self.assertEqual(FakePanel.calls, ('open', 'apply', 'golden scout', 'close'))
        self.assertEqual(len(FakeProver.calls), 1)
        self.assertEqual(plan_calls, [('golden_scout_ten', None)])
        self.assertEqual(statuses[-1][0], 'preset_loadout_proved')

    def test_uncertain_proof_failure_is_setup_and_protected_kinds_are_preserved(self):
        for error_kind, expected_kind in (
                ('failure', 'setup'), ('focus_lost', 'setup'),
                ('focus_interrupted', 'setup'), ('storage', 'storage'),
                ('user_stop', 'user_stop')):
            with self.subTest(error_kind=error_kind):
                session, _ = self._fake_session()
                session.preset_name = 'golden scout'
                with patch.object(session_draft, 'PresetPanel', FakePanel), \
                     patch.object(session_draft.LoadoutProofPlan, 'for_strategy',
                          staticmethod(lambda strategy, optional=None:
                                       SimpleNamespace(required=((1, 'scout'),)))), \
                     patch.object(session_draft, 'CausalLoadoutProver', FakeProver):
                    FakeProver.error = StopRun('stop', kind=error_kind)
                    with self.assertRaises(StopRun) as caught:
                        session._apply_preset_and_prove()
                self.assertEqual(caught.exception.kind, expected_kind)
        FakeProver.error = None

    def test_preset_handoff_reuses_verified_lobby_without_pause_or_extra_transition(self):
        session, statuses = self._fake_session()
        leg = SimpleNamespace(preset_name='golden scout')
        session.rotation = SimpleNamespace(
            current_profile=lambda: SimpleNamespace(key='hardcore_gems_three'),
            config=SimpleNamespace(legs=[leg]), progress=SimpleNamespace(leg_index=0))
        session.strategy_profile = SimpleNamespace(mode='Hardcore')
        session._rotation_preflight = True
        session._at_match_boundary = False
        observations = []

        def observe(frame):
            observations.append(frame)
            return SimpleNamespace(state='lobby')

        session.observer = SimpleNamespace(observe=observe)
        session.frame = lambda **kwargs: object()
        waits = []
        session.driver = SimpleNamespace(wait=lambda seconds: waits.append(seconds))
        session.transition = lambda *args, **kwargs: self.fail('preset handoff must not add a transition')

        profile = session.wait_for_preset_loadout({'post_result_state': 'lobby'})

        self.assertEqual(profile.key, 'hardcore_gems_three')
        self.assertFalse(session._rotation_preflight)
        self.assertTrue(session._at_match_boundary)
        self.assertEqual(len(observations), 2)
        self.assertEqual(waits, [.2])
        self.assertEqual(statuses[-1][0], 'preset_handoff_lobby_verified')

    def test_preset_handoff_requires_a_configured_leg(self):
        session, _ = self._fake_session()
        session.rotation = SimpleNamespace(
            config=SimpleNamespace(legs=[SimpleNamespace(preset_name=None)]),
            progress=SimpleNamespace(leg_index=0))
        with self.assertRaises(StopRun) as caught:
            session.wait_for_preset_loadout({'post_result_state': 'lobby'})
        self.assertEqual(caught.exception.kind, 'setup')

    def test_raw_ocr_error_after_apply_cannot_trigger_supervisor_reapply(self):
        session,_=self._fake_session();session.preset_name='golden scout'
        FakeProver.error=RuntimeError('OCR execution failed after Apply')
        window=Window(hwnd=1,pid=1,x=0,y=0,width=1920,height=991,dpi=120,foreground=True)
        platform=SimpleNamespace(now=lambda:0,stop_requested=lambda:False)
        attempts=[]
        def attempt(path,control,totals):
            attempts.append(path)
            session._apply_preset_and_prove()
        with patch.object(session_draft,'PresetPanel',FakePanel), \
             patch.object(session_draft,'CausalLoadoutProver',FakeProver), \
             patch.object(recovery_draft,'restart_client') as restart:
            result=recovery_draft.supervise(self.root,platform,'unused',attempt=attempt,
                                           locate=lambda:window,initial_expected=window)
        self.assertEqual(result['stop_kind'],'setup')
        self.assertEqual(result['recoveries'],0)
        self.assertEqual(len(attempts),1)
        restart.assert_not_called()

    def test_same_strategy_with_a_different_preset_requires_a_fresh_handoff(self):
        session,_=self._fake_session()
        profile=SimpleNamespace(loadout=('Golden Scout','','','',''))
        session.strategy_profile=profile;session.preset_name='first preset'
        leg=SimpleNamespace(optional_tower_key=None,optional_tower_revision=None,preset_name='second preset')
        rotation=SimpleNamespace(current_profile=lambda:profile,config=SimpleNamespace(legs=[leg]),
                                 progress=SimpleNamespace(leg_index=0))
        self.assertTrue(session.rotation_loadout_changed(rotation))
        leg.preset_name='first preset'
        self.assertFalse(session.rotation_loadout_changed(rotation))

    def test_preset_without_an_exact_configured_profile_stops_before_ocr_or_input(self):
        with self.assertRaises(StopRun) as caught:
            session_draft.Session(SimpleNamespace(),self.root,preset_name='golden scout')
        self.assertEqual(caught.exception.kind,'setup')

    def test_supervise_binds_recovery_to_the_active_leg_preset(self):
        window = Window(hwnd=1, pid=1, x=0, y=0, width=1920, height=991,
                        dpi=120, foreground=True)
        profile = SimpleNamespace(key='golden_scout_ten', engine_id='golden_scout',
                                  profile_path='profiles/golden.json')
        leg = SimpleNamespace(preset_name='golden scout', optional_tower_key=None,
                              optional_tower_revision=None, objective='victory',
                              successful_runs=1)
        rotation = SimpleNamespace(
            root=self.root, config=SimpleNamespace(legs=[leg]),
            progress=SimpleNamespace(loop_index=0, leg_index=0, successful_runs=0),
            current_profile=lambda: profile, progress_data=lambda: {'strategy_key': 'golden_scout_ten'})
        captured = {}

        class FakeDriver:
            def __init__(self, expected, platform):
                self.expected = expected

            def check(self):
                pass

        class FakeSession:
            def __init__(self, driver, path, profile_path, **kwargs):
                captured.update(kwargs)
                captured['profile_path'] = profile_path

            def run(self, **kwargs):
                return {'status': 'completed', 'rotation': rotation.progress_data()}

        class FakePlatform:
            def now(self):
                return 0

            def stop_requested(self):
                return False

        original_session = recovery_draft.Session
        original_input = recovery_draft.GuardedInput
        recovery_draft.Session = FakeSession
        recovery_draft.GuardedInput = FakeDriver
        try:
            result = recovery_draft.supervise(
                self.root, FakePlatform(), 'unused', initial_expected=window,
                locate=lambda: window, strategy_profile=profile, rotation=rotation,
                preset_name='golden scout')
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(captured['preset_name'], 'golden scout')
            self.assertFalse(captured['auto_equip'])
        finally:
            recovery_draft.Session = original_session
            recovery_draft.GuardedInput = original_input

    def test_current_worker_gate_still_rejects_preset_runtime(self):
        leg = LegConfig(strategy_key='golden_scout_ten', strategy_revision=1,
                        preset_name='golden scout')
        config = RunConfig(version=1, mode='rotation', legs=(leg,))
        with self.assertRaisesRegex(ValueError, 'Preset switching requires'):
            resolve_worker_profile(config)


if __name__ == '__main__':
    unittest.main()
