"""Immutable, versioned configuration for an explicitly started run.

Parsing a ticket request records intent only; it never authorizes ticket input.
The worker must separately require a qualified speed implementation and call
``validate`` again before using this configuration.
"""
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile

from .registry import (RETIRED_GOLDEN_SCOUT_KEY, RETIRED_GOLDEN_SCOUT_MESSAGE, ROOT,
                       STRATEGY_PROFILES, migrate_legacy_strategy,
                       resolve_optional_tower, resolve_strategy)

MAX_CONFIG_BYTES = 65_536
MAX_LEGS = 100


def _object(value, *, allowed, required, label):
    if type(value) is not dict or not required <= value.keys() or set(value) - allowed:
        raise ValueError(f'{label} contains missing or unknown fields.')
    return value


def _boolean(value, label):
    if type(value) is not bool:
        raise ValueError(f'{label} must be true or false.')
    return value


@dataclass(frozen=True)
class LegConfig:
    strategy_key: str
    strategy_revision: int
    optional_tower_key: str | None = None
    optional_tower_revision: int | None = None
    preset_name: str | None = None
    successful_runs: int = 1
    objective: str = 'victory'
    use_time_scale_tickets: bool = False

    def __post_init__(self):
        if self.strategy_key == RETIRED_GOLDEN_SCOUT_KEY:
            raise ValueError(RETIRED_GOLDEN_SCOUT_MESSAGE)
        profile = STRATEGY_PROFILES.get(self.strategy_key) if isinstance(self.strategy_key, str) else None
        if (profile is None or type(self.strategy_revision) is not int
                or self.strategy_revision != profile.revision):
            raise ValueError('Unknown or stale strategy profile.')
        if type(self.successful_runs) is not int or not 1 <= self.successful_runs <= 100:
            raise ValueError('A leg requires 1–100 successful runs.')
        _boolean(self.use_time_scale_tickets, 'Time Scale ticket request')
        if self.use_time_scale_tickets and profile.mode != 'Easy':
            raise ValueError('Time Scale tickets are available only for Golden Scout.')
        if (self.preset_name is not None and
                (not isinstance(self.preset_name, str) or not self.preset_name
                 or len(self.preset_name) > 64 or self.preset_name.strip() != self.preset_name
                 or not self.preset_name.isprintable())):
            raise ValueError('The preset name must be exact, printable text of at most 64 characters.')
        if self.strategy_key == 'hardcore_gems_xp':
            if self.objective == 'gems_and_tower_xp':
                raise ValueError('The Gem plus Tower XP objective is retired. '
                                 'Select Gems or Gems + placed tower explicitly.')
            if self.objective not in ('gems', 'gems_and_placement'):
                raise ValueError('Choose the Gems or Gems + placed tower objective.')
            resolve_optional_tower(self.optional_tower_key, self.optional_tower_revision)
        else:
            if self.optional_tower_key is not None or self.optional_tower_revision is not None:
                raise ValueError('This strategy does not accept an optional tower profile.')
            expected = 'victory' if profile.mode == 'Easy' else 'gems'
            if self.objective != expected:
                raise ValueError('The objective does not match the selected strategy.')

    @classmethod
    def from_dict(cls, data):
        allowed = {'strategy_key', 'strategy_revision', 'optional_tower_key',
                   'optional_tower_revision', 'preset_name', 'successful_runs',
                   'objective', 'use_time_scale_tickets'}
        _object(data, allowed=allowed, required={'strategy_key', 'strategy_revision'}, label='Leg')
        key = data['strategy_key']
        default_objective = 'victory' if key == 'golden_scout_ten' else 'gems'
        return cls(**{**data, 'objective': data.get('objective', default_objective)})


@dataclass(frozen=True)
class RunConfig:
    mode: str
    legs: tuple[LegConfig, ...]
    repeat: bool = False
    auto_recover: bool = True
    version: int = 1
    manual_loadout_changes: bool = False

    def __post_init__(self):
        if type(self.version) is not int or self.version != 1:
            raise ValueError('Unsupported run configuration version.')
        if self.mode not in ('single', 'rotation'):
            raise ValueError('Choose single or rotation mode.')
        if (type(self.legs) is not tuple or not 1 <= len(self.legs) <= MAX_LEGS
                or any(type(leg) is not LegConfig for leg in self.legs)):
            raise ValueError('A run requires an ordered list of valid strategy legs.')
        _boolean(self.repeat, 'Repeat')
        _boolean(self.auto_recover, 'Automatic recovery')
        _boolean(self.manual_loadout_changes, 'Manual loadout changes')
        if self.mode == 'single' and (len(self.legs) != 1 or self.repeat):
            raise ValueError('Single mode requires exactly one leg and no rotation repeat.')
        if self.manual_loadout_changes and self.mode != 'rotation':
            raise ValueError('Manual loadout changes apply only to rotation.')

    def validate(self, *, root=ROOT):
        """Recheck built-in profiles and tower qualification at a worker boundary."""
        for leg in self.legs:
            resolve_strategy(leg.strategy_key, leg.strategy_revision, root)
            if leg.strategy_key == 'hardcore_gems_xp':
                resolve_optional_tower(leg.optional_tower_key, leg.optional_tower_revision)
        return self

    @classmethod
    def from_dict(cls, data, *, root=ROOT):
        allowed = {'version', 'mode', 'legs', 'repeat', 'auto_recover', 'manual_loadout_changes'}
        _object(data, allowed=allowed, required={'version', 'legs'}, label='Run configuration')
        legs = data['legs']
        if type(legs) is not list or not 1 <= len(legs) <= MAX_LEGS:
            raise ValueError('Run configuration requires an ordered list of legs.')
        result = cls(mode=data.get('mode', 'single'),
                     legs=tuple(LegConfig.from_dict(leg) for leg in legs),
                     repeat=data.get('repeat', False),
                     auto_recover=data.get('auto_recover', True), version=data['version'],
                     manual_loadout_changes=data.get('manual_loadout_changes', False))
        return result.validate(root=root)

    @classmethod
    def from_json(cls, text, *, root=ROOT):
        if not isinstance(text, str):
            raise ValueError('Run configuration must be UTF-8 JSON text.')
        try:
            if len(text.encode('utf-8')) > MAX_CONFIG_BYTES:
                raise ValueError('Run configuration is too large.')

            def unique_object(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError(f'Duplicate configuration key: {key}.')
                    result[key] = value
                return result

            def invalid_constant(_value):
                raise ValueError('Non-finite configuration values are not allowed.')

            data = json.loads(text, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError('Invalid run configuration JSON.') from exc
        return cls.from_dict(data, root=root)

    @classmethod
    def from_legacy(cls, data, *, root=ROOT):
        _object(data, allowed={'strategy_id', 'profile_name', 'auto_recover'},
                required={'strategy_id'}, label='Legacy configuration')
        key = migrate_legacy_strategy(data['strategy_id'], data.get('profile_name'))
        return cls.from_dict({'version': 1, 'mode': 'single',
                              'auto_recover': data.get('auto_recover', True),
                              'legs': [{'strategy_key': key, 'strategy_revision': 1}]}, root=root)

    def to_dict(self):
        data = {'version': self.version, 'mode': self.mode,
                'legs': [asdict(leg) for leg in self.legs],
                'repeat': self.repeat, 'auto_recover': self.auto_recover}
        if self.manual_loadout_changes:
            data['manual_loadout_changes'] = True
        return data

    def to_json(self, *, indent=None):
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=indent)

    def to_canonical_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    @property
    def config_hash(self):
        return hashlib.sha256(self.to_canonical_json().encode('utf-8')).hexdigest()


def worker_config_path(output):
    output = Path(output)
    return output.with_name(output.name + '.run.json')


def load_run_preferences(path, *, root=ROOT):
    """Missing preferences mean first launch. Invalid data needs a fresh choice."""
    try:
        raw = _read_config_bytes(path)
    except FileNotFoundError:
        return None
    return RunConfig.from_json(raw.decode('utf-8'), root=root)


def save_run_preferences(path, config, *, root=ROOT):
    config.validate(root=root)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.run-preferences-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(config.to_json(indent=2) + '\n')
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _read_config_bytes(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError('Run configuration is too large.')
    return raw


def load_worker_config(path, expected_hash, *, root=ROOT):
    """Load an immutable single-run snapshot, rejecting unfinished features.

    A configuration value cannot enable a feature whose native evidence and
    worker integration have not been completed. This is checked before the
    worker opens a native input owner.
    """
    if not isinstance(expected_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_hash, re.ASCII):
        raise ValueError('The expected run configuration digest is invalid.')
    try:
        config = RunConfig.from_json(_read_config_bytes(path).decode('utf-8'), root=root)
    except (OSError, UnicodeError) as exc:
        raise ValueError('Run configuration is unavailable or not UTF-8.') from exc
    if not hmac.compare_digest(config.config_hash, expected_hash):
        raise ValueError('Run configuration changed before worker startup.')
    return config, resolve_worker_profile(config, root=root)


def resolve_worker_profile(config, *, root=ROOT):
    """Share worker readiness checks with the GUI before it requests focus."""
    for leg in config.legs:
        if leg.use_time_scale_tickets:
            from .time_scale import GOLDEN_TICKETS_QUALIFIED
            if not GOLDEN_TICKETS_QUALIFIED:
                raise ValueError('Time Scale ticket controls have not been natively qualified.')
        if leg.preset_name is not None:
            raise ValueError('Preset switching requires positive lobby verification of all five ordered slots and required perks.')
        if config.mode == 'single' and leg.successful_runs != 1:
            raise ValueError('A single-strategy quota is not supported by this worker.')
        if (config.mode == 'rotation' and leg.strategy_key.startswith('hardcore_')
                and not config.manual_loadout_changes):
            raise ValueError('Hardcore rotation requires verified lobby switching or explicit manual loadout changes.')
        if config.mode == 'rotation' and leg.strategy_key == 'hardcore_gems_xp':
            raise ValueError('Slot-4 rotation requires native qualification of its loadout handoff.')
        if leg.objective == 'gems_and_placement':
            resolve_optional_tower(leg.optional_tower_key, leg.optional_tower_revision)
    config.validate(root=root)
    leg = config.legs[0]
    return STRATEGY_PROFILES[leg.strategy_key]
