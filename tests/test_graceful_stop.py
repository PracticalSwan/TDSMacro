"""A graceful stop retains the receipt and prevents another game input."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto.control import StopRun
from tds_auto.hardcore_plan_v2 import PLAN_ID
from tds_auto.phase1 import Window
from tds_auto.recovery import supervise
from tds_auto.session import Session, SessionControl
from test_control import FakeOS


class GracefulStopTests(unittest.TestCase):
    def make_session(self, root):
        session = Session.__new__(Session)
        session.output = root
        session.control = SessionControl(root)
        session.driver = SimpleNamespace(before_click=None)
        session.profile_path = root / 'profile.json'
        session.profile = {'strategy_sha256': 'expected'}
        session.strategy = SimpleNamespace(steps=(1,))
        session.totals = {'attempts': 0, 'matches_completed': 0, 'wins': 0, 'coins_total': 0}
        session.started = 0
        session.now = lambda: 1
        session.pause = Mock()
        session.status = Mock()
        session.transition = Mock(return_value='match_ready')
        session.prepare_camera = Mock()
        return session

    def test_graceful_marker_does_not_act_as_immediate_f2(self):
        with tempfile.TemporaryDirectory() as temp:
            control = SessionControl(temp)
            (Path(temp) / 'finish_after_match').write_text('requested', encoding='utf-8')
            requested = getattr(control, 'finish_after_match_requested', lambda: False)
            self.assertTrue(requested())
            self.assertFalse(control.stopped())
            session = Session.__new__(Session)
            session.control = control
            session._at_match_boundary = False
            self.assertFalse(session.input_stop_requested())
            session._at_match_boundary = True
            self.assertTrue(session.input_stop_requested())
            session._at_match_boundary = False
            (Path(temp) / 'stop').write_text('F2', encoding='utf-8')
            self.assertTrue(session.input_stop_requested())

    def test_golden_persists_the_result_and_stops_before_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = self.make_session(root)
            (root / 'finish_after_match').write_text('requested', encoding='utf-8')
            results = iter([{'status': 'victory', 'coins': 450, 'full_strategy_verified': True},
                            {'status': 'stopped', 'stop_kind': 'user_stop'}])

            class Engine:
                def __init__(self, *args, **kwargs):
                    self.profile = {'strategy_sha256': 'expected'}
                def play(self, **kwargs):
                    return next(results)

            with patch('tds_auto.session.Playback', Engine):
                summary = session.play_matches(continuous=True)
            self.assertEqual((summary['status'], summary.get('stop_kind')), ('stopped', 'user_stop'))
            self.assertEqual((summary['attempts'], summary['wins'], summary['coins_total']), (1, 1, 450))
            self.assertTrue((root / 'matches.jsonl').is_file())
            session.transition.assert_not_called()

    def test_graceful_request_does_not_hide_a_result_storage_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = self.make_session(root)
            (root / 'finish_after_match').write_text('requested', encoding='utf-8')

            class Engine:
                def __init__(self, *args, **kwargs):
                    self.profile = {'strategy_sha256': 'expected'}
                def play(self, **kwargs):
                    return {'status': 'victory', 'coins': 450, 'full_strategy_verified': True,
                            'diagnostic_error': 'disk unavailable', 'diagnostic_error_kind': 'storage'}

            with patch('tds_auto.session.Playback', Engine):
                summary = session.play_matches(continuous=True)
            self.assertEqual(summary['stop_kind'], 'storage')
            self.assertEqual(summary['wins'], 1)
            session.transition.assert_not_called()

    def test_hardcore_preserves_credited_result_and_stops_before_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = self.make_session(root)
            session.strategy_id = PLAN_ID
            session.hardcore_plan = SimpleNamespace(finish_wave=30, map_name='Wretched Front')
            session.preflight_hardcore = Mock()
            session.choose_map = Mock()
            session.prepare_hardcore_match = Mock(return_value={})
            session.verify_hardcore_hotbar = Mock()
            (root / 'finish_after_match').write_text('requested', encoding='utf-8')
            results = iter([{'status': 'result_verified', 'displayed_gems': 137},
                            {'status': 'stopped', 'reason': 'test sentinel'}])
            with patch('tds_auto.hardcore_match.HardcoreMatchV2') as runner:
                runner.return_value.run.side_effect = lambda: next(results)
                summary = session.play_hardcore_v2(1, continuous=True)
            self.assertEqual((summary['status'], summary.get('stop_kind')), ('stopped', 'user_stop'))
            self.assertEqual((summary['attempts'], summary['gem_cycles'], summary['gems_total']), (1, 1, 137))
            self.assertTrue((root / 'hardcore_cycle_001' / 'result.json').is_file())
            session.transition.assert_not_called()

    def test_graceful_request_between_result_and_click_blocks_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = self.make_session(root)
            session.transition = Session.transition.__get__(session)
            old_gate = Mock()
            session.driver.before_click = old_gate

            def step(*args, **kwargs):
                (root / 'finish_after_match').write_text('requested', encoding='utf-8')
                session.driver.before_click()
                return 'match_ready'

            session.navigator = SimpleNamespace(step=step)
            with self.assertRaises(StopRun) as caught:
                session.transition('play_again')
            self.assertEqual(caught.exception.kind, 'user_stop')
            old_gate.assert_not_called()

    def test_interrupted_attempt_does_not_recover_into_another_match(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            expected = Window(100, 200, 0, 29, 1920, 991, 120, True)
            platform = SimpleNamespace(now=lambda: 0, stop_requested=lambda: False)

            def attempt(path, control, totals):
                (root / 'finish_after_match').write_text('requested', encoding='utf-8')
                return {'status': 'stopped', 'stop_kind': 'failure', 'reason': 'interrupted'}

            restart = Mock(side_effect=StopRun('unexpected restart', kind='setup'))
            result = supervise(root, platform, None, attempt=attempt, restart=restart,
                               locate=lambda: expected, initial_expected=expected)
            self.assertEqual(result.get('stop_kind'), 'user_stop')
            restart.assert_not_called()

    def test_graceful_request_during_recovery_blocks_the_close_click(self):
        from tds_auto import recovery
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            control = SessionControl(root)
            platform = FakeOS()

            def capture(_window):
                (root / 'finish_after_match').write_text('requested', encoding='utf-8')
                return object()

            with (patch.object(recovery, 'client_exists', return_value=True),
                  patch.object(recovery, 'capture', side_effect=capture),
                  patch.object(recovery, 'close_prompt', return_value=True)):
                with self.assertRaises(StopRun) as caught:
                    recovery.confirm_close(platform.window, control, platform)
            self.assertEqual(caught.exception.kind, 'user_stop')
            self.assertNotIn(('left_down',), platform.events)


if __name__ == '__main__':
    unittest.main()
