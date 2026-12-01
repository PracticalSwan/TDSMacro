"""A ticket is spent at most once and only after fresh matching evidence."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import time_scale


class TimeScaleTests(unittest.TestCase):
    def test_native_two_x_remains_readable_after_the_pointer_leaves_the_control(self):
        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT/'tests/fixtures/golden_speed_two_unhovered_roi.png') as label:
            frame.paste(label, (543, 949))
        self.assertEqual(time_scale.read_golden_speed(frame), 2)

    def test_playback_rejects_a_changed_or_unreadable_activated_speed(self):
        from tds_auto.control import StopRun
        from tds_auto.run import Playback

        playback = Playback.__new__(Playback)
        playback.expected_speed = 2
        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT/'assets/ui_2191/golden_speed_two.png') as label:
            frame.paste(label, (543, 949))
        playback.check_speed(frame)
        for name in ('one_half', None):
            changed = Image.new('RGB', (1920, 991))
            if name:
                with Image.open(ROOT/'assets/ui_2191'/f'golden_speed_{name}.png') as label:
                    changed.paste(label, (543, 949))
            with self.subTest(speed=name), self.assertRaises(StopRun):
                playback.check_speed(changed)

    def test_native_golden_speed_labels_distinguish_one_half_and_two(self):
        for speed,name in ((1.5,'one_half'),(2,'two')):
            with self.subTest(speed=speed):
                frame=Image.new('RGB',(1920,991))
                with Image.open(ROOT/'assets/ui_2191'/f'golden_speed_{name}.png') as label:
                    frame.paste(label,(543,949))
                self.assertEqual(time_scale.read_golden_speed(frame),speed)
                self.assertFalse(time_scale.golden_speed_unlocked(frame))
                frame.putpixel((543,931),(36,130,55))
                self.assertTrue(time_scale.golden_speed_unlocked(frame))
                frame.paste('black',(558,950,590,981))
                self.assertIsNone(time_scale.read_golden_speed(frame))

    def test_native_ticket_confirmation_requires_exact_cost_balance_and_both_controls(self):
        from PIL import ImageDraw
        from tds_auto.resources import LocalOCR

        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT/'tests/fixtures/golden_timescale_confirmation_roi.png') as crop:
            frame.paste(crop, (768, 340))
        ocr = LocalOCR()
        prompt = time_scale.read_ticket_prompt(frame, ocr)
        self.assertEqual(prompt, time_scale.TicketPrompt(160, (956, 613), (956, 678)))
        for box in ((793,434,1119,490), (788,488,1126,576), (844,584,1055,643), (849,646,1056,705)):
            with self.subTest(missing=box):
                obscured = frame.copy()
                ImageDraw.Draw(obscured).rectangle(box, fill='black')
                self.assertIsNone(time_scale.read_ticket_prompt(obscured, ocr))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def api(self):
        gate = getattr(time_scale, 'TicketGate', None)
        observation = getattr(time_scale, 'SpeedObservation', None)
        self.assertTrue(callable(gate) and callable(observation), 'a ticket safety gate is required')
        self.assertTrue(callable(getattr(gate, 'reserve_input', None))
                        and callable(getattr(gate, 'authorize_input', None)),
                        'ticket input requires a durable reservation and a fresh check')
        return gate, observation

    def samples(self, **changes):
        _, observation = self.api()
        values = {'match_id': 'match1', 'speed': '1x', 'balance': 5, 'available': True,
                  'control_verified': True, 'cost': 1}
        values.update(changes)
        return observation(sample_id=1, **values), observation(sample_id=2, **values)

    def test_native_golden_normal_speed_requires_the_whole_label_at_expected_position(self):
        frame = Image.new('RGB', (1920, 991))
        with Image.open(ROOT / 'tests/fixtures/golden_ready_speed_roi.png') as crop:
            frame.paste(crop, time_scale.GOLDEN_SPEED_BOX[:2])
        self.assertTrue(time_scale.read_normal_speed(frame, time_scale.GOLDEN_SPEED_BOX))
        self.assertFalse(time_scale.read_normal_speed(frame, time_scale.HARDCORE_SPEED_BOX))
        frame.paste('black', (574, 956, 586, 977))
        self.assertFalse(time_scale.read_normal_speed(frame, time_scale.GOLDEN_SPEED_BOX))

    def test_one_authorized_ticket_requires_confirmed_speed_and_balance(self):
        gate, observation = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        transaction.reserve_input()
        with self.assertRaises(ValueError):
            transaction.reserve_input()
        fresh = observation(match_id='match1', sample_id=3, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        self.assertTrue(transaction.authorize_input(fresh))
        with self.assertRaises(ValueError):
            transaction.authorize_input(fresh)
        after = dict(match_id='match1', speed='2x', balance=4, available=True,
                     control_verified=True, cost=1)
        self.assertEqual(transaction.confirm(observation(sample_id=4, **after),
                                             observation(sample_id=5, **after)), 'confirmed')
        with self.assertRaises(ValueError):
            transaction.reserve_input()

    def test_insufficient_or_unavailable_tickets_fall_back_to_verified_one_x(self):
        gate, _ = self.api()
        for changes in ({'balance': 0}, {'available': False, 'balance': None}):
            with self.subTest(changes=changes):
                transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
                self.assertEqual(transaction.assess(*self.samples(**changes)), 'one_x')
                with self.assertRaises(ValueError):
                    transaction.reserve_input()

    def test_unknown_or_disagreeing_observations_never_authorize_spending(self):
        gate, observation = self.api()
        for changes in ({'balance': None}, {'balance': True}, {'available': None},
                        {'control_verified': False}, {'cost': None}, {'cost': True},
                        {'cost': 2}, {'speed': '2x'}):
            with self.subTest(changes=changes):
                transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
                self.assertEqual(transaction.assess(*self.samples(**changes)), 'stopped')
                with self.assertRaises(ValueError):
                    transaction.reserve_input()
        first, _ = self.samples()
        altered = observation(match_id='match1', sample_id=2, speed='1x', balance=4,
                              available=True, control_verified=True, cost=1)
        self.assertEqual(gate('golden_scout_ten', 'match1', requested=True,
                              evidence_dir=self.directory).assess(first, altered), 'stopped')

    def test_ambiguous_postcondition_is_terminal_and_never_retries(self):
        gate, observation = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        transaction.reserve_input()
        fresh = observation(match_id='match1', sample_id=3, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        self.assertTrue(transaction.authorize_input(fresh))
        after = dict(match_id='match1', speed='1x', balance=4, available=True,
                     control_verified=True, cost=1)
        self.assertEqual(transaction.confirm(observation(sample_id=4, **after),
                                             observation(sample_id=5, **after)), 'stopped')
        with self.assertRaises(ValueError):
            transaction.reserve_input()

    def test_hardcore_never_arms_tickets_and_one_x_is_checked(self):
        gate, _ = self.api()
        with self.assertRaises(ValueError):
            gate('hardcore_gems_three', 'match1', requested=True, evidence_dir=self.directory)
        normal = gate('hardcore_gems_three', 'match1', requested=False, evidence_dir=self.directory)
        self.assertEqual(normal.assess(*self.samples()), 'one_x')
        with self.assertRaises(ValueError):
            normal.reserve_input()
        unknown_speed = gate('golden_scout_ten', 'match1', requested=False, evidence_dir=self.directory)
        self.assertEqual(unknown_speed.assess(*self.samples(speed=None)), 'stopped')

    def test_samples_must_be_fresh_and_belong_to_the_same_match(self):
        gate, observation = self.api()
        first, _ = self.samples()
        stale = observation(match_id='match1', sample_id=1, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        other = observation(match_id='match2', sample_id=2, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        self.assertEqual(gate('golden_scout_ten', 'match1', requested=True,
                              evidence_dir=self.directory).assess(first, stale), 'stopped')
        self.assertEqual(gate('golden_scout_ten', 'match1', requested=True,
                              evidence_dir=self.directory).assess(first, other), 'stopped')

    def test_changed_preclick_evidence_stops_without_authorizing_input(self):
        gate, observation = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        transaction.reserve_input()
        changed = observation(match_id='match1', sample_id=3, speed='1x', balance=4,
                              available=True, control_verified=True, cost=1)
        self.assertFalse(transaction.authorize_input(changed))
        self.assertEqual(transaction.state, 'stopped')
        with self.assertRaises(ValueError):
            transaction.reserve_input()

    def test_interrupted_reservation_cannot_be_retried_by_a_new_gate(self):
        gate, _ = self.api()
        first = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(first.assess(*self.samples()), 'ready')
        first.reserve_input()
        restarted = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(restarted.assess(*self.samples()), 'stopped')
        disabled = gate('golden_scout_ten', 'match1', requested=False, evidence_dir=self.directory)
        self.assertEqual(disabled.assess(*self.samples()), 'stopped')

    def test_missing_reservation_at_preclick_never_authorizes_input(self):
        gate, observation = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        transaction.reserve_input()
        (self.directory / 'ticket_match1.jsonl').unlink()
        fresh = observation(match_id='match1', sample_id=3, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        self.assertFalse(transaction.authorize_input(fresh))
        self.assertEqual(transaction.state, 'stopped')

    def test_failed_durable_reservation_never_authorizes_or_retries_input(self):
        gate, _ = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        with patch('tds_auto.time_scale.os.fsync', side_effect=OSError('disk error')):
            with self.assertRaises(ValueError):
                transaction.reserve_input()
        self.assertEqual(transaction.state, 'stopped')
        restarted = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(restarted.assess(*self.samples()), 'stopped')

    def test_postcondition_must_use_frames_newer_than_preclick(self):
        gate, observation = self.api()
        transaction = gate('golden_scout_ten', 'match1', requested=True, evidence_dir=self.directory)
        self.assertEqual(transaction.assess(*self.samples()), 'ready')
        transaction.reserve_input()
        fresh = observation(match_id='match1', sample_id=3, speed='1x', balance=5,
                            available=True, control_verified=True, cost=1)
        self.assertTrue(transaction.authorize_input(fresh))
        after = dict(match_id='match1', speed='2x', balance=4, available=True,
                     control_verified=True, cost=1)
        self.assertEqual(transaction.confirm(observation(sample_id=3, **after),
                                             observation(sample_id=4, **after)), 'stopped')


if __name__ == '__main__':
    unittest.main()
