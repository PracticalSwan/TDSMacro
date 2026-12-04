"""Read the native normal-speed marker and guard a one-match ticket transaction."""
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import re

import cv2
import numpy as np
from PIL import Image, ImageOps

from .loadout import exact_caption_point
from .observer import ink
from .registry import ROOT, STRATEGY_PROFILES

_MATCH_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z', re.ASCII)
_CONTEXT_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z', re.ASCII)
_BALANCE_SOURCES = frozenset({'locked_prompt', 'lobby_inventory'})
GOLDEN_SPEED_BOX = (559, 956, 586, 977)
HARDCORE_SPEED_BOX = (644, 956, 671, 977)
GOLDEN_TICKETS_QUALIFIED = False


@lru_cache(maxsize=1)
def _normal_speed_marker():
    with Image.open(ROOT / 'assets/ui_2191/hardcore_normal_speed.png') as image:
        return np.asarray(image.crop((26, 74, 53, 95)).convert('L'))


def read_normal_speed(frame, box):
    """Match the whole native x1 label at the supported strategy-specific position."""
    if frame.size != (1920, 991):
        return False
    # Native in-place Hardcore replay shifts this complete label four pixels
    # left. Keep the two observed bounds; Golden retains its original position.
    offsets=(0,-4) if box==HARDCORE_SPEED_BOX else (0,)
    x0,y0,x1,y1=box
    return any(cv2.matchTemplate(
                   np.asarray(frame.crop((x0+dx,y0,x1+dx,y1)).convert('L')),
                   reference,cv2.TM_CCOEFF_NORMED)[0,0]>=.97
               for dx in offsets for reference in _normal_speed_markers())


@lru_cache(maxsize=1)
def _normal_speed_markers():
    with Image.open(ROOT/'assets/ui_2191/hardcore_normal_speed_dec3.png') as image:
        current=np.asarray(image.convert('L'))
    return (_normal_speed_marker(),current)


@lru_cache(maxsize=1)
def _golden_speed_labels():
    labels = []
    for speed, name in ((1.5, 'one_half'), (2, 'two')):
        with Image.open(ROOT/'assets/ui_2191'/f'golden_speed_{name}.png') as image:
            labels.append((speed, np.asarray(ink(image))))
    return labels


def read_golden_speed(frame):
    """Recognize the complete native speed label, including the decimal at 1.5x."""
    if read_normal_speed(frame, GOLDEN_SPEED_BOX):
        return 1
    if frame.size != (1920, 991):
        return None
    actual = np.asarray(ink(frame.crop((543, 949, 606, 981))))
    matches = [speed for speed, label in _golden_speed_labels()
               if cv2.matchTemplate(actual, label, cv2.TM_CCOEFF_NORMED)[0,0] >= .97]
    return matches[0] if len(matches) == 1 else None


def golden_speed_unlocked(frame, *, recognized_speed=None):
    """Require the native green control fill alongside a recognized speed label."""
    if (read_golden_speed(frame) if recognized_speed is None else recognized_speed) is None:
        return False
    r, g, b = frame.convert('RGB').getpixel((543, 931))
    return g > 100 and g > r*1.5 and g > b*1.15


@dataclass(frozen=True)
class TicketPrompt:
    balance: int
    confirm: tuple[int, int]
    cancel: tuple[int, int]


def read_ticket_prompt(frame, ocr):
    """Read the native one-ticket confirmation, including its exact balance."""
    if frame.size != (1920, 991):
        return None
    if exact_caption_point(frame, (793, 434, 1119, 490), 'unlock time scale', ocr) is None:
        return None
    body = frame.crop((788, 488, 1126, 576)).convert('RGB')
    readings = [' '.join(ocr.read(sample).casefold().split())
                for sample in (body, ImageOps.invert(body))]
    if readings[0] != readings[1]:
        return None
    match = re.fullmatch(r'do you want to unlock the time scale for 1 timescale ticket\? '
                         r'you have ([0-9]{1,6}) tickets left\.', readings[0], re.ASCII)
    confirm = exact_caption_point(frame, (844, 584, 1055, 643), 'confirm', ocr)
    cancel = exact_caption_point(frame, (849, 646, 1056, 705), 'cancel', ocr)
    if match is None or confirm is None or cancel is None:
        return None
    return TicketPrompt(int(match.group(1)), confirm, cancel)


@dataclass(frozen=True)
class SpeedObservation:
    match_id: str
    sample_id: int
    speed: str | None
    balance: int | None
    available: bool | None
    control_verified: bool
    cost: int | None


@dataclass(frozen=True)
class BalanceObservation:
    context_id: str
    sample_id: int
    balance: int | None
    source: str | None
    control_verified: bool


class TicketGate:
    """Fail closed around one ticket use, including an uncertain interruption."""
    def __init__(self, strategy_key, match_id, *, requested, evidence_dir=None):
        profile = STRATEGY_PROFILES.get(strategy_key) if isinstance(strategy_key, str) else None
        if profile is None or not isinstance(match_id, str) or not _MATCH_ID.fullmatch(match_id):
            raise ValueError('Unknown strategy or match identity.')
        if type(requested) is not bool or (requested and profile.mode != 'Easy'):
            raise ValueError('Tickets require an explicit Golden Scout request.')
        self.strategy_key, self.match_id, self.requested = strategy_key, match_id, requested
        if evidence_dir is None or not Path(evidence_dir).is_dir():
            raise ValueError('A private match evidence directory is required.')
        self.path = Path(evidence_dir).resolve() / f'ticket_{match_id}.jsonl'
        self.state = 'pending'
        self._before = None
        self._signature = None
        self._authorized_sample = None
        self._speed_sample = None
        self._expected_balance = None

    @classmethod
    def resume_balance(cls, path):
        """Restore only a durable speed proof; an uncertain input is never retried."""
        path = Path(path)
        if not re.fullmatch(r'ticket_[A-Za-z0-9_-]{1,128}\.jsonl', path.name, re.ASCII):
            raise ValueError('Invalid pending ticket journal path.')
        with path.open('rb') as stream:
            raw = stream.read(8193)
            signature = cls._file_signature(os.fstat(stream.fileno()))
        if len(raw) > 8192 or cls._file_signature(path.stat()) != signature:
            raise ValueError('Pending ticket evidence is too large or changed.')
        rows = [json.loads(line) for line in raw.decode('utf-8').splitlines()]
        if len(rows) not in (2, 3) or any(type(row) is not dict for row in rows):
            raise ValueError('The previous ticket input is uncertain; no further spend.')
        before, speed = rows[:2]
        match = before.get('match_id')
        if (set(before) != {'event','match_id','strategy_key','balance','cost','last_sample_id'}
                or before['event'] != 'before_input' or before['strategy_key'] != 'golden_scout_ten'
                or not isinstance(match, str) or not _MATCH_ID.fullmatch(match)
                or path.name != f'ticket_{match}.jsonl'
                or type(before['balance']) is not int or not 1 <= before['balance'] <= 999999
                or type(before['cost']) is not int or before['cost'] != 1
                or type(before['last_sample_id']) is not int or before['last_sample_id'] < 0
                or set(speed) != {'event','match_id','speed','first_sample_id','last_sample_id'}
                or speed['event'] != 'speed_verified' or speed['match_id'] != match or speed['speed'] != '2x'
                or type(speed['first_sample_id']) is not int or type(speed['last_sample_id']) is not int
                or not before['last_sample_id'] < speed['first_sample_id'] < speed['last_sample_id']):
            raise ValueError('The pending ticket speed journal is invalid.')
        gate = cls('golden_scout_ten', match, requested=True, evidence_dir=path.parent)
        gate._signature = signature
        gate._speed_sample = speed['last_sample_id']
        gate._expected_balance = before['balance'] - 1
        gate.state = 'pending_balance'
        if len(rows) == 3:
            settled = rows[2]
            if (set(settled) != {'event','match_id','context_id','source','balance','first_sample_id','last_sample_id'}
                    or settled['event'] != 'balance_settled' or settled['match_id'] != match
                    or type(settled['context_id']) is not str or not _CONTEXT_ID.fullmatch(settled['context_id'])
                    or settled['source'] not in _BALANCE_SOURCES
                    or type(settled['balance']) is not int or settled['balance'] != gate._expected_balance
                    or type(settled['first_sample_id']) is not int or type(settled['last_sample_id']) is not int
                    or not gate._speed_sample < settled['first_sample_id'] < settled['last_sample_id']):
                raise ValueError('The pending ticket settlement journal is invalid.')
            gate.state = 'confirmed'
            gate._speed_sample = settled['last_sample_id']
        return gate

    def _matching(self, first, second, *, after=False):
        if (type(first) is not SpeedObservation or type(second) is not SpeedObservation
                or first.match_id != self.match_id or second.match_id != self.match_id
                or type(first.sample_id) is not int or type(second.sample_id) is not int
                or first.sample_id < 0 or second.sample_id <= first.sample_id):
            return False
        fields = ('speed', 'balance') if after else ('speed', 'balance', 'available', 'control_verified', 'cost')
        return all(getattr(first, field) == getattr(second, field)
                   and type(getattr(first, field)) is type(getattr(second, field)) for field in fields)

    def assess(self, first, second):
        if self.state != 'pending':
            raise ValueError('This match has already been assessed.')
        if not self._matching(first, second) or first.speed != '1x':
            self.state = 'stopped'
            return self.state
        try:
            self.path.stat()
        except FileNotFoundError:
            pass
        except OSError:
            self.state = 'stopped'
            return self.state
        else:
            # Even an empty record may be a prior interrupted spend.
            self.state = 'stopped'
            return self.state
        if not self.requested:
            self.state = 'one_x'
            return self.state
        if first.available is False or (type(first.balance) is int and first.balance == 0):
            self.state = 'one_x'
            return self.state
        if (first.available is not True or type(first.balance) is not int or first.balance < 1
                or first.control_verified is not True or type(first.cost) is not int or first.cost != 1):
            self.state = 'stopped'
            return self.state
        self._before = second
        self.state = 'ready'
        return self.state

    @staticmethod
    def _file_signature(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def reserve_input(self):
        """Durably reserve the one possible input; this does not authorize a click."""
        if self.state != 'ready':
            raise ValueError('Ticket input is unavailable or was already reserved.')
        entry = {'event': 'before_input', 'match_id': self.match_id, 'strategy_key': self.strategy_key,
                 'balance': self._before.balance, 'cost': self._before.cost,
                 'last_sample_id': self._before.sample_id}
        raw = (json.dumps(entry, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        try:
            with self.path.open('xb') as stream:
                if stream.write(raw) != len(raw):
                    raise OSError('Incomplete ticket evidence')
                stream.flush()
                os.fsync(stream.fileno())
                written = os.fstat(stream.fileno())
            after = self.path.stat()
            if ((after.st_dev, after.st_ino) != (written.st_dev, written.st_ino)
                    or after.st_size != len(raw)):
                raise OSError('Ticket evidence changed')
            self._signature = self._file_signature(after)
        except OSError as exc:
            self.state = 'stopped'
            raise ValueError('Ticket transaction could not be recorded; no input is authorized.') from exc
        self.state = 'reserved'

    def authorize_input(self, fresh):
        """Check a new post-pointer observation immediately before one input.

        The caller must also apply the normal window, focus, cancellation and
        exact-control guards at the actual click. This method sends no input.
        """
        if self.state != 'reserved':
            raise ValueError('Ticket input was not reserved or was already authorized.')
        if not self._matching(self._before, fresh):
            self.state = 'stopped'
            return False
        try:
            reservation_intact = self._file_signature(self.path.stat()) == self._signature
        except OSError:
            reservation_intact = False
        if not reservation_intact:
            self.state = 'stopped'
            return False
        self._authorized_sample = fresh.sample_id
        self.state = 'pending_confirmation'
        return True

    def confirm(self, first, second):
        if self.state != 'pending_confirmation':
            raise ValueError('There is no pending ticket input to confirm.')
        if (not self._matching(first, second, after=True)
                or first.sample_id <= self._authorized_sample or first.speed != '2x'
                or type(first.balance) is not int or first.balance != self._before.balance - 1):
            self.state = 'stopped'
            return self.state
        entry = {'event': 'confirmed', 'match_id': self.match_id, 'speed': '2x',
                 'balance': first.balance, 'last_sample_id': second.sample_id}
        if not self._append_entry(entry):
            return self.state
        self.state = 'confirmed'
        return self.state

    def _append_entry(self, entry):
        raw = (json.dumps(entry, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        try:
            with self.path.open('r+b') as stream:
                before = os.fstat(stream.fileno())
                if self._file_signature(before) != self._signature:
                    raise OSError('Ticket evidence changed')
                stream.seek(0, os.SEEK_END)
                if stream.write(raw) != len(raw):
                    raise OSError('Incomplete ticket evidence')
                stream.flush()
                os.fsync(stream.fileno())
                written = os.fstat(stream.fileno())
                if ((written.st_dev, written.st_ino) != (before.st_dev, before.st_ino)
                        or written.st_size != before.st_size + len(raw)):
                    raise OSError('Ticket evidence changed')
            after = self.path.stat()
            if ((after.st_dev, after.st_ino, after.st_size)
                    != (written.st_dev, written.st_ino, written.st_size)
                    or after.st_mtime_ns != written.st_mtime_ns):
                raise OSError('Ticket evidence changed')
            self._signature = self._file_signature(after)
        except OSError:
            self.state = 'stopped'
            return False
        return True

    def confirm_speed(self, first, second):
        """Record two same-match 2x controls without inventing a visible balance."""
        if self.state != 'pending_confirmation':
            raise ValueError('There is no pending ticket speed to confirm.')
        if (not self._matching(first, second, after=True)
                or first.sample_id <= self._authorized_sample
                or first.speed != '2x'
                or first.control_verified is not True
                or second.control_verified is not True
                or first.balance is not None
                or second.balance is not None):
            self.state = 'stopped'
            return self.state
        entry = {'event': 'speed_verified', 'match_id': self.match_id,
                 'speed': '2x', 'first_sample_id': first.sample_id,
                 'last_sample_id': second.sample_id}
        if not self._append_entry(entry):
            return self.state
        self._speed_sample = second.sample_id
        self._expected_balance = self._before.balance - 1
        self.state = 'pending_balance'
        return self.state

    def settle_balance(self, first, second):
        """Settle N-1 from a later verified context using session-ordered sample IDs."""
        if self.state != 'pending_balance':
            raise ValueError('There is no pending ticket balance to settle.')
        if (type(first) is not BalanceObservation or type(second) is not BalanceObservation
                or type(first.context_id) is not str or type(second.context_id) is not str
                or first.context_id != second.context_id
                or not _CONTEXT_ID.fullmatch(first.context_id)
                or type(first.source) is not str or type(second.source) is not str
                or first.source not in _BALANCE_SOURCES
                or second.source not in _BALANCE_SOURCES
                or first.source != second.source
                or type(first.sample_id) is not int or type(second.sample_id) is not int
                or first.sample_id <= self._speed_sample
                or second.sample_id <= first.sample_id
                or type(first.balance) is not int or type(second.balance) is not int
                or first.balance != self._expected_balance
                or second.balance != self._expected_balance
                or first.control_verified is not True
                or second.control_verified is not True):
            self.state = 'stopped'
            return self.state
        entry = {'event': 'balance_settled', 'match_id': self.match_id,
                 'context_id': first.context_id, 'source': first.source,
                 'balance': first.balance, 'first_sample_id': first.sample_id,
                 'last_sample_id': second.sample_id}
        if not self._append_entry(entry):
            return self.state
        self.state = 'confirmed'
        return self.state
