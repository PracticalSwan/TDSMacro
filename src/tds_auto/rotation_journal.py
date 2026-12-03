"""Durable, exact-once accounting for verified rotation results.

This module never sends game input. A recovered journal is read-only until a
separate, explicitly verified resume flow exists. One worker owns the journal.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

from .registry import ROOT, resolve_optional_tower, resolve_strategy
from .run_config import RunConfig
from .inventory_xp import TowerExperience, experience_gain

MAX_RECORD_BYTES = 262_144
_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z', re.ASCII)
_ENTRY_FIELDS = frozenset({'version', 'rotation_id', 'config_hash', 'match_id',
                           'loop_index', 'leg_index', 'strategy_key', 'strategy_revision',
                           'evidence', 'evidence_sha256', 'result', 'preflight',
                           'credited', 'timestamp'})


@dataclass(frozen=True)
class RotationProgress:
    loop_index: int = 0
    leg_index: int = 0
    successful_runs: int = 0
    completed: bool = False


@dataclass(frozen=True)
class RecordOutcome:
    credited: bool
    duplicate: bool = False


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Duplicate key in rotation evidence.')
        value[key] = item
    return value


def _json_object(text):
    def invalid_constant(_value):
        raise ValueError('Non-finite values are not valid rotation evidence.')
    try:
        value = json.loads(text, object_pairs_hook=_unique_object, parse_constant=invalid_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('Rotation evidence is not valid JSON.') from exc
    if type(value) is not dict:
        raise ValueError('Rotation evidence must be a JSON object.')
    return value


def _copy_object(value):
    if type(value) is not dict:
        raise ValueError('Rotation result and preflight must be objects.')
    try:
        text = json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(',', ':'))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError('Rotation data cannot be serialized safely.') from exc
    if len(text) > MAX_RECORD_BYTES:
        raise ValueError('Rotation data is too large.')
    return _json_object(text)


def _preflight_matches(leg, profile, proof):
    matched = (proof.get('strategy_key') == leg.strategy_key
            and type(proof.get('strategy_revision')) is int
            and proof['strategy_revision'] == leg.strategy_revision
            and proof.get('map_name') == profile.map_name
            and proof.get('mode') == profile.mode
            and proof.get('solo_verified') is True
            and proof.get('loadout_verified') is True
            and proof.get('perk_verified') is True
            and proof.get('profile_verified') is True)
    if not matched or profile.key != 'hardcore_gems_xp':
        return matched
    return (proof.get('optional_tower_key') == leg.optional_tower_key
            and type(proof.get('optional_tower_revision')) is int
            and proof['optional_tower_revision'] == leg.optional_tower_revision)


def _tower_experience(value):
    fields = {'tower_name', 'level', 'current', 'threshold'}
    if type(value) is not dict or set(value) != fields:
        return None
    if (not isinstance(value['tower_name'], str) or any(
            type(value[field]) is not int for field in ('level', 'current', 'threshold'))):
        return None
    try:
        return TowerExperience(**value)
    except TypeError:
        return None


def _verified_tower_xp(result, proof, tower):
    """Recompute the named gain; a worker boolean is never journal evidence."""
    if (result.get('tower_xp_profile_key') != tower.key
            or type(result.get('tower_xp_profile_revision')) is not int
            or result['tower_xp_profile_revision'] != tower.revision
            or proof.get('optional_tower_key') != tower.key
            or proof.get('optional_tower_revision') != tower.revision
            or result.get('optional_xp_tower') != tower.name
            or result.get('optional_tower_placed') is not True
            or result.get('post_result_state') != 'lobby'
            or result.get('tower_xp_verified') is not True
            or type(result.get('tower_xp_gain')) is not int):
        return None
    before = _tower_experience(result.get('tower_xp_before'))
    after = _tower_experience(result.get('tower_xp_after'))
    if (before is None or after is None
            or before.tower_name.casefold()!=tower.name.casefold()
            or after.tower_name.casefold()!=tower.name.casefold()):
        return None
    gain = experience_gain(before, after)
    return gain if gain is not None and gain == result['tower_xp_gain'] else None


def _levels_equal(actual, expected):
    return (type(actual) is dict and actual.keys() == expected.keys()
            and all(type(actual[key]) is int and actual[key] == value
                    for key, value in expected.items()))


def verified_success(leg, result, proof, *, root=ROOT):
    """Recheck the plan's strict receipt predicate; placement alone is not XP."""
    profile = resolve_strategy(leg.strategy_key, leg.strategy_revision, root)
    if (not _preflight_matches(leg, profile, proof) or result.get('diagnostic_error')
            or result.get('stop_kind') is not None):
        return False
    if profile.mode == 'Easy':
        count = 10
        levels = {str(number): 4 for number in range(1, count + 1)}
        progress = result.get('progress')
        strategy_sha = next(digest for path, digest in profile.artifacts if path.endswith('.strat'))
        return (result.get('status') == 'victory' and result.get('map_name') == 'Dead Ahead'
                and result.get('difficulty') == 'Easy'
                and type(result.get('wave')) is int and result['wave'] == 20
                and type(result.get('duration_seconds')) is int and result['duration_seconds'] > 0
                and type(result.get('coins')) is int and result['coins'] >= 0
                and result.get('full_strategy_verified') is True
                and result.get('strategy_sha256') == strategy_sha
                and type(progress) is dict
                and type(progress.get('next_step')) is int and progress['next_step'] == profile.actions
                and type(progress.get('count')) is int and progress['count'] == count
                and _levels_equal(progress.get('levels'), levels))

    if (result.get('status') != 'result_verified' or result.get('outcome') != 'defeat'
            or type(result.get('result_wave')) is not int or result['result_wave'] != 30
            or type(result.get('match_seconds')) is not int or result['match_seconds'] <= 0
            or type(result.get('displayed_gems')) is not int or result['displayed_gems'] != 137
            or result.get('target_wave_verified') is not True
            or result.get('required_levels_verified') is not True
            or type(result.get('core_confirmed_actions')) is not int
            or result['core_confirmed_actions'] != 75):
        return False
    placed = result.get('optional_tower_placed')
    if leg.strategy_key == 'hardcore_gems_three':
        if placed is not None and placed is not False:
            return False
        placed = False
    else:
        tower = resolve_optional_tower(leg.optional_tower_key, leg.optional_tower_revision)
        if (type(placed) is not bool or proof.get('optional_tower_key') != tower.key
                or proof.get('optional_tower_revision') != tower.revision
                or result.get('optional_xp_tower') != tower.name):
            return False
        if leg.objective == 'gems_and_tower_xp' and (
                not tower.xp_qualified or _verified_tower_xp(result, proof, tower) is None):
            return False
    if type(result.get('confirmed_actions')) is not int or result['confirmed_actions'] != 75 + int(placed):
        return False
    plan_path = next(path for path, _ in profile.artifacts if path.startswith('strategies/'))
    try:
        plan = _json_object((Path(root) / plan_path).read_text(encoding='utf-8'))
        expected = dict(plan['final_required_levels'])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError('The pinned Hardcore level requirements are unavailable.') from exc
    if placed:
        expected['X1'] = 0
    return _levels_equal(result.get('levels'), expected)


class RotationJournal:
    """One-worker JSONL journal with durable receipt-before-credit ordering."""
    def __init__(self, path, rotation_id, config, *, root=ROOT):
        if not isinstance(rotation_id, str) or not _ID.fullmatch(rotation_id):
            raise ValueError('Invalid rotation ID.')
        if type(config) is not RunConfig or config.mode != 'rotation':
            raise ValueError('A validated rotation configuration is required.')
        config.validate(root=root)
        self.path = Path(path)
        self.directory = self.path.parent.resolve()
        if not self.directory.is_dir() or self.path.is_symlink():
            raise ValueError('Rotation journal directory is unavailable or unsafe.')
        self.rotation_id, self.config, self.root = rotation_id, config, Path(root)
        self.progress = RotationProgress()
        self._records = {}
        self._evidence_paths = set()
        self._evidence_files = set()
        self._journal_identity = None
        self._poisoned = False
        try:
            with self.path.open('rb') as stream:
                while raw := stream.readline(MAX_RECORD_BYTES + 1):
                    if len(raw) > MAX_RECORD_BYTES or not raw.endswith(b'\n'):
                        raise ValueError('Rotation journal has a truncated or oversized record.')
                    self._replay(_json_object(raw.decode('utf-8')))
                self._journal_identity = self._file_signature(os.fstat(stream.fileno()))
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as exc:
            raise ValueError('Rotation journal cannot be read safely.') from exc
        # Reconciliation is read-only. Never restart the game merely because
        # a journal has valid prior receipts.
        self.needs_manual_resume = self._journal_identity is not None

    @staticmethod
    def _file_signature(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def _check_journal_unchanged(self):
        try:
            info = self.path.stat()
        except FileNotFoundError:
            if self._journal_identity is None:
                return
            raise ValueError('Rotation journal disappeared; manual review is required.')
        except OSError as exc:
            raise ValueError('Rotation journal cannot be verified.') from exc
        if (self.path.is_symlink() or self._journal_identity is None
                or self._file_signature(info) != self._journal_identity):
            raise ValueError('Rotation journal changed outside its worker; manual review is required.')

    def _evidence(self, relative):
        if (not isinstance(relative, str) or not relative or len(relative) > 1024
                or '\\' in relative or ':' in relative or relative.startswith('/')
                or any(part in ('', '.', '..') for part in relative.split('/'))):
            raise ValueError('Result evidence must be a safe relative path.')
        path = (self.directory / relative).resolve()
        if not path.is_relative_to(self.directory):
            raise ValueError('Result evidence leaves the rotation directory.')
        try:
            with path.open('rb') as stream:
                raw = stream.read(MAX_RECORD_BYTES + 1)
                info = os.fstat(stream.fileno())
        except OSError as exc:
            raise ValueError('Result evidence is unavailable.') from exc
        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError('Result evidence is too large.')
        try:
            receipt = _json_object(raw.decode('utf-8'))
        except UnicodeError as exc:
            raise ValueError('Result evidence must be UTF-8.') from exc
        identity = (os.path.normcase(str(path)), (info.st_dev, info.st_ino) if info.st_ino else None)
        return receipt, hashlib.sha256(raw).hexdigest(), identity

    def _entry(self, *, match_id, loop_index, leg_index, evidence, result, preflight):
        if not isinstance(match_id, str) or not _ID.fullmatch(match_id):
            raise ValueError('Invalid match ID.')
        if (type(loop_index) is not int or loop_index < 0 or type(leg_index) is not int
                or not 0 <= leg_index < len(self.config.legs)):
            raise ValueError('Invalid rotation loop or leg index.')
        result, preflight = _copy_object(result), _copy_object(preflight)
        receipt, digest, identity = self._evidence(evidence)
        if receipt != result:
            raise ValueError('Result does not match its saved evidence.')
        leg = self.config.legs[leg_index]
        return {'version': 1, 'rotation_id': self.rotation_id, 'config_hash': self.config.config_hash,
                'match_id': match_id, 'loop_index': loop_index, 'leg_index': leg_index,
                'strategy_key': leg.strategy_key, 'strategy_revision': leg.strategy_revision,
                'evidence': evidence, 'evidence_sha256': digest, 'result': result,
                'preflight': preflight, 'credited': verified_success(leg, result, preflight, root=self.root)}, identity

    def current_profile(self):
        leg=self.config.legs[self.progress.leg_index]
        return resolve_strategy(leg.strategy_key,leg.strategy_revision,self.root)

    def progress_data(self):
        progress=self.progress
        leg=self.config.legs[progress.leg_index]
        next_index=progress.leg_index+1
        next_leg=(self.config.legs[next_index] if next_index<len(self.config.legs)
                  else self.config.legs[0] if self.config.repeat else None)
        return {'loop':progress.loop_index+1,'leg':progress.leg_index+1,'legs':len(self.config.legs),
                'strategy_key':leg.strategy_key,'successful_runs':progress.successful_runs,
                'quota':leg.successful_runs,'completed':progress.completed,
                'next_strategy_key':next_leg.strategy_key if next_leg is not None else None}

    def _remember_evidence(self, identity):
        path, file_id = identity
        if path in self._evidence_paths or (file_id is not None and file_id in self._evidence_files):
            raise ValueError('Two matches cannot share one result evidence file.')
        self._evidence_paths.add(path)
        if file_id is not None:
            self._evidence_files.add(file_id)

    def _next_progress(self, entry):
        state = self.progress
        if state.completed or (entry['loop_index'], entry['leg_index']) != (state.loop_index, state.leg_index):
            raise ValueError('Receipt is out of the configured rotation order.')
        successes = state.successful_runs + int(entry['credited'])
        if successes < self.config.legs[state.leg_index].successful_runs:
            return RotationProgress(state.loop_index, state.leg_index, successes)
        if state.leg_index + 1 < len(self.config.legs):
            return RotationProgress(state.loop_index, state.leg_index + 1, 0)
        if self.config.repeat:
            return RotationProgress(state.loop_index + 1, 0, 0)
        return RotationProgress(state.loop_index, state.leg_index, successes, True)

    def _replay(self, entry):
        if (set(entry) != _ENTRY_FIELDS or type(entry.get('version')) is not int or entry['version'] != 1
                or type(entry.get('credited')) is not bool or type(entry.get('strategy_revision')) is not int):
            raise ValueError('Invalid rotation journal record.')
        if (entry.get('rotation_id') != self.rotation_id or entry.get('config_hash') != self.config.config_hash
                or not isinstance(entry.get('timestamp'), str) or not entry['timestamp']):
            raise ValueError('Rotation journal belongs to another plan or has an invalid timestamp.')
        candidate, identity = self._entry(match_id=entry['match_id'], loop_index=entry['loop_index'],
                                          leg_index=entry['leg_index'], evidence=entry['evidence'],
                                          result=entry['result'], preflight=entry['preflight'])
        if candidate != {key: value for key, value in entry.items() if key != 'timestamp'}:
            raise ValueError('Rotation journal record does not match its evidence.')
        if entry['match_id'] in self._records:
            raise ValueError('Rotation journal contains a duplicate match ID.')
        self._remember_evidence(identity)
        self.progress = self._next_progress(candidate)
        self._records[entry['match_id']] = candidate

    def record(self, *, match_id, loop_index, leg_index, evidence, result, preflight):
        if self._poisoned:
            raise ValueError('A previous journal write was uncertain; stop for manual review.')
        self._check_journal_unchanged()
        self.config.validate(root=self.root)
        entry, identity = self._entry(match_id=match_id, loop_index=loop_index, leg_index=leg_index,
                                      evidence=evidence, result=result, preflight=preflight)
        previous = self._records.get(match_id)
        if previous is not None:
            if previous != entry:
                raise ValueError('The same match ID has conflicting evidence.')
            return RecordOutcome(previous['credited'], duplicate=True)
        if self.needs_manual_resume:
            raise ValueError('Prior rotation needs manual verification before continuing.')
        if (identity[0] in self._evidence_paths
                or (identity[1] is not None and identity[1] in self._evidence_files)):
            raise ValueError('Two matches cannot share one result evidence file.')
        next_progress = self._next_progress(entry)
        stamped = {**entry, 'timestamp': datetime.now(timezone.utc).isoformat(timespec='milliseconds')}
        raw = (json.dumps(stamped, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError('Rotation journal record is too large.')
        try:
            mode = 'xb' if self._journal_identity is None else 'r+b'
            with self.path.open(mode) as stream:
                before = os.fstat(stream.fileno())
                if self._journal_identity is not None and self._file_signature(before) != self._journal_identity:
                    raise OSError('Journal changed before append')
                stream.seek(0, os.SEEK_END)
                if stream.write(raw) != len(raw):
                    raise OSError('Incomplete journal write')
                stream.flush()
                os.fsync(stream.fileno())
                written = os.fstat(stream.fileno())
            after = self.path.stat()
            if ((after.st_dev, after.st_ino) != (written.st_dev, written.st_ino)
                    or after.st_size != before.st_size + len(raw)):
                raise OSError('Journal changed after append')
            self._journal_identity = self._file_signature(after)
        except OSError as exc:
            self._poisoned = True
            raise ValueError('Rotation journal write was uncertain; no replay is authorized.') from exc
        self.progress = next_progress
        self._records[match_id] = entry
        self._remember_evidence(identity)
        return RecordOutcome(entry['credited'])
