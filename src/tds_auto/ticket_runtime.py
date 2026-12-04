"""Golden's one-shot native ticket adapter, using the shared ticket gate.

One instance belongs to a SessionControl and survives its guarded recoveries.
An unfinished debit blocks another spend until a fresh locked prompt proves N-1.
The worker never reuses an output directory after a process interruption.
"""
from functools import lru_cache
import json
import os
from pathlib import Path

from PIL import Image

from .control import StopRun
from .loadout import same_inventory_button
from .observer import ink, overlap
from .registry import ROOT
from .time_scale import (BalanceObservation, SpeedObservation, TicketGate,
                         golden_speed_unlocked, read_golden_speed, read_ticket_prompt)

LOCK_BOX = (533, 890, 559, 921)
SPEED_POINT = (574, 932)


@lru_cache(maxsize=1)
def _lock_marker():
    with Image.open(ROOT/'assets/ui_2191/golden_speed_lock.png') as image:
        return ink(image, colored=True)


class GoldenTickets:
    def __init__(self, *, state_dir=None):
        self.sample = 0
        self.pending = None
        self.attempted = set()
        self.confirmed_uses = 0
        self.actual_speed = None
        self.state = 'off'
        if state_dir is None:
            from .updates import settings_dir
            state_dir = settings_dir()
        self.fence = Path(state_dir)/'time-scale-pending.json'
        self._fence_raw = None
        try:
            with self.fence.open('rb') as stream:
                raw = stream.read(4097)
            record = json.loads(raw.decode('utf-8'))
            if (len(raw) > 4096 or set(record) != {'version','journal'}
                    or type(record['version']) is not int or record['version'] != 1):
                raise ValueError('Invalid pending ticket fence.')
            path = Path(record['journal'])
            if not path.is_absolute():
                raise ValueError('Invalid pending ticket evidence path.')
            self._fence_raw = raw
            gate = TicketGate.resume_balance(path)
            self.sample = gate._speed_sample
            if gate.state == 'confirmed':
                self._clear_fence()
                self.confirmed_uses += 1
                self.state = 'balance_settled'
            else:
                self.pending, self.state = gate, 'pending_balance'
        except FileNotFoundError:
            # A missing referenced journal is uncertain, unlike no fence.
            if self._fence_raw is not None:
                raise StopRun('Pending ticket evidence is unavailable; no further spend.', kind='setup')
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise StopRun(f'Cannot reconcile the prior ticket: {exc}', kind='setup') from exc

    def _reserve_fence(self, gate):
        self.fence.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps({'version': 1, 'journal': str(gate.path)}, sort_keys=True).encode('utf-8')
        with self.fence.open('xb') as stream:
            if stream.write(raw) != len(raw):
                raise OSError('Incomplete ticket fence.')
            stream.flush(); os.fsync(stream.fileno())
        self._fence_raw = raw

    def _check_fence(self):
        with self.fence.open('rb') as stream:
            actual = stream.read(4097)
        if actual != self._fence_raw:
            raise StopRun('The pending ticket fence changed; no further spend.', kind='storage')

    def _clear_fence(self):
        self._check_fence()
        self.fence.unlink()
        self._fence_raw = None

    def summary(self):
        return {'requested': True, 'actual_speed': self.actual_speed,
                'confirmed_uses': self.confirmed_uses, 'state': self.state,
                'pending_match': self.pending.match_id if self.pending else None}

    def _next(self):
        self.sample += 1
        return self.sample

    @staticmethod
    def _click(playback, point, guard):
        driver = playback.driver
        previous = driver.before_click
        driver.before_click = guard
        try:
            driver.click(*point)
        finally:
            driver.before_click = previous

    @staticmethod
    def _context(playback, speed, unlocked, *, settle_only=False):
        frame = playback.frame()
        state = playback.finish_if_result(frame)
        if (state not in ({'match_ready', 'in_match'} if settle_only else {'in_match'})
                or not playback.camera.check(frame)
                or read_golden_speed(frame) != speed
                or golden_speed_unlocked(frame, recognized_speed=speed) is not unlocked):
            raise StopRun('The Golden speed control or calibrated match changed.', kind='setup')
        if not unlocked and overlap(ink(frame.crop(LOCK_BOX), colored=True), _lock_marker()) < .97:
            raise StopRun('The complete Time Scale lock did not verify.', kind='setup')
        return frame

    def activate(self, playback, match_id, *, settle_only=False):
        """Spend after fifty actions, or settle a prior debit without a purchase."""
        if not settle_only and getattr(playback, 'completed_actions', None) != 50:
            raise StopRun('Tickets require all fifty confirmed Golden actions.', kind='setup')
        if settle_only and self.pending is None:
            raise StopRun('There is no pending ticket debit to settle.', kind='setup')
        if match_id in self.attempted:
            raise StopRun('This match already attempted its ticket transaction.', kind='setup')
        self.attempted.add(match_id)
        if self.pending is not None and self.pending.state != 'pending_balance':
            raise StopRun('A previous ticket input is uncertain; no further spend.', kind='setup')
        try:
            return self._activate(playback, match_id, settle_only=settle_only)
        except StopRun as exc:
            self.actual_speed = None
            self.state = 'uncertain' if self.pending is not None else 'stopped'
            if exc.kind in {'user_stop', 'window_changed', 'storage', 'strategy'}:
                raise
            # Never recover and retry an interrupted dialog or consumption.
            raise StopRun(f'Time Scale transaction stopped: {exc}', kind='setup') from exc
        except (RuntimeError, ValueError, OSError) as exc:
            self.actual_speed = None
            self.state = 'uncertain' if self.pending is not None else 'stopped'
            raise StopRun(f'Time Scale transaction stopped: {exc}',
                          kind='storage' if isinstance(exc, OSError) else 'setup') from exc

    def _activate(self, playback, match_id, *, settle_only):
        driver = playback.driver
        context = lambda speed=1, unlocked=False: self._context(
            playback, speed, unlocked, settle_only=settle_only)
        context(); driver.wait(.2); context()
        self._click(playback, SPEED_POINT, context)
        driver.wait(.25)
        expected = None

        def prompt():
            nonlocal expected
            frame = playback.frame()
            current = read_ticket_prompt(frame, playback.hud.ocr)
            if current is None or read_golden_speed(frame) != 1:
                raise StopRun('Exact one-ticket cost, balance, controls and 1x are required.', kind='setup')
            if expected is not None and (current.balance != expected.balance
                    or not same_inventory_button(current.confirm, expected.confirm)
                    or not same_inventory_button(current.cancel, expected.cancel)):
                raise StopRun('The ticket confirmation changed before input.', kind='setup')
            expected = current
            return SpeedObservation(match_id, self._next(), '1x', current.balance, True, True, 1)

        first = prompt(); driver.wait(.2); second = prompt()
        if first.balance != second.balance:
            raise StopRun('The ticket balance is unstable.', kind='setup')
        # The same fresh pair settles the previous use and assesses this match.
        if self.pending is not None:
            balance = lambda sample: BalanceObservation(match_id, sample.sample_id,
                sample.balance, 'locked_prompt', True)
            if self.pending.settle_balance(balance(first), balance(second)) != 'confirmed':
                raise StopRun('The prior ticket debit did not reconcile to N-1.', kind='setup')
            self._clear_fence()
            self.pending = None
            self.confirmed_uses += 1
            self.state = 'balance_settled'
        if settle_only:
            self._click(playback, expected.cancel, prompt)
            driver.wait(.25); context(); driver.wait(.15); context()
            self.actual_speed = 1
            return 1
        gate = TicketGate('golden_scout_ten', match_id, requested=True, evidence_dir=playback.output)
        assessed = gate.assess(first, second)
        if assessed == 'one_x':
            self._click(playback, expected.cancel, prompt)
            driver.wait(.25); context(); driver.wait(.15); context()
            self.actual_speed, self.state = 1, 'unavailable'
            return 1
        if assessed != 'ready':
            raise StopRun('The ticket request could not be assessed safely.', kind='setup')
        gate.reserve_input()
        self.pending = gate
        self._reserve_fence(gate)

        def authorize():
            self._check_fence()
            if not gate.authorize_input(prompt()):
                raise StopRun('The durable ticket reservation or prompt changed.', kind='setup')

        self._click(playback, expected.confirm, authorize)
        driver.wait(.35)
        for speed, following in ((1, 1.5), (1.5, 2)):
            context(speed, True); driver.wait(.15); context(speed, True)
            self._click(playback, SPEED_POINT, lambda speed=speed: context(speed, True))
            driver.wait(.25)
            context(following, True)
        observations = []
        for index in range(2):
            frame = context(2, True)
            playback.save_evidence(frame, f'ticket_speed_two_{index}.png')
            observations.append(SpeedObservation(match_id, self._next(), '2x', None, True, True, None))
            if index == 0:
                driver.wait(.15)
        if gate.confirm_speed(*observations) != 'pending_balance':
            raise StopRun('Two fresh 2x controls could not be recorded.', kind='setup')
        self.actual_speed, self.state = 2, 'pending_balance'
        return 2
