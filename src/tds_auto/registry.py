"""Built-in strategy and optional-tower profiles for v1 configuration.

Reference prices do not qualify a tower.  A profile becomes usable only after
its native identity, placement and result evidence have been reviewed.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
from types import MappingProxyType

ROOT = Path(__file__).resolve().parents[2]
MAX_ARTIFACT_BYTES = 200_000
GOLDEN_SCOUT_PROFILE = 'calibrations/dead_ahead_vertical_ten_v031_v2202_trial.json'
RETIRED_GOLDEN_SCOUT_KEY = 'golden_scout_nine'
RETIRED_GOLDEN_SCOUT_PROFILE = 'dead_ahead_vertical_nine_v4.json'
RETIRED_GOLDEN_SCOUT_MESSAGE = 'Golden Scout 9 was retired. Select a supported strategy explicitly.'


@dataclass(frozen=True)
class StrategyProfile:
    key: str
    revision: int
    label: str
    engine_id: str
    profile_path: str
    map_name: str
    mode: str
    actions: int
    loadout: tuple[str, str, str, str, str]
    artifacts: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class OptionalTowerProfile:
    key: str
    revision: int
    name: str
    perk: str | None
    reference_price: int | None
    qualified: bool = False
    xp_qualified: bool = False


_HARDCORE_PROFILE = 'calibrations/wretched_front_hardcore_v2.json'
_HARDCORE_ARTIFACTS = (
    (_HARDCORE_PROFILE, '231a0527aa4682d9ac604cae7c81a3373ae237baaa36c0e2ceb7a48f0ce612c7'),
    ('strategies/hardcore_wretched_front_boomerang_crook_farm_v2.json',
     '3bc8761073a85cab3e14d68a547cc8777085c5910459400bd91d85432ef1e1ef'),
)

_STRATEGIES = (
    StrategyProfile(
        'golden_scout_ten', 1, 'Golden Scout — 10 Max / Dead Ahead / Easy',
        'golden_scout', GOLDEN_SCOUT_PROFILE,
        'Dead Ahead', 'Easy', 50, ('Golden Scout', '', '', '', ''),
        ((GOLDEN_SCOUT_PROFILE,
          '9e8d275853b1aabbf71459b7b9c943dba3a370da60501b4844de18328345b4af'),
         ('strategies/GOLDIE SCOUTO.vertical-ten-slot1-v031-2202.strat',
          'cad8d6e2432d100e5c8ed250480bd511d941f6498374bea31c5f9a6cf814a0f9')),
    ),
    StrategyProfile(
        'hardcore_gems_three', 1, 'Hardcore Gem Grind — 3 Towers / Solo',
        'hardcore_gem_grind_wretched_front_v2', _HARDCORE_PROFILE,
        'Wretched Front', 'Hardcore', 75,
        ('Boomerang', 'regular Crook Boss', 'Farm', '', ''), _HARDCORE_ARTIFACTS,
    ),
    StrategyProfile(
        'hardcore_gems_xp', 1, 'Hardcore Gems + Tower XP — Slot 4 / Solo',
        'hardcore_gem_xp_wretched_front_v2', _HARDCORE_PROFILE,
        'Wretched Front', 'Hardcore', 75,
        ('Boomerang', 'regular Crook Boss', 'Farm', 'selected optional tower', ''),
        _HARDCORE_ARTIFACTS,
    ),
)
STRATEGY_PROFILES = MappingProxyType({profile.key: profile for profile in _STRATEGIES})

# Reference prices never replace live quotes. Enforcer and Operator have guarded
# X1 placement, complete core/Gem receipts and native damage evidence.
# Other profiles remain unavailable pending their native placement qualification.
_OPTIONAL_TOWERS = (
    OptionalTowerProfile('juggernaut', 1, 'Juggernaut', None, 10_000),
    OptionalTowerProfile('golden_scout', 1, 'Scout', 'Golden', 250),
    OptionalTowerProfile('operator', 1, 'Operator', None, 300, qualified=True),
    OptionalTowerProfile('enforcer', 1, 'Enforcer', None, 3_000, qualified=True),
    OptionalTowerProfile('kingpin', 1, 'Kingpin', None, 3_600),
    OptionalTowerProfile('military_base', 1, 'Military Base', None, 1_400),
    OptionalTowerProfile('mecha_base', 1, 'Mecha Base', None, 12_000),
)
OPTIONAL_TOWERS = MappingProxyType({profile.key: profile for profile in _OPTIONAL_TOWERS})


def _check_artifact(root, relative, expected):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError('A strategy artifact leaves the application directory.')
    try:
        with path.open('rb') as stream:
            data = stream.read(MAX_ARTIFACT_BYTES + 1)
    except OSError as exc:
        raise ValueError(f'Strategy artifact is unavailable: {relative}.') from exc
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ValueError(f'Strategy artifact is too large: {relative}.')
    # Git declares JSON as LF text, but an existing Windows checkout can still
    # contain CRLF. This ignores line-ending differences only, not JSON edits.
    if path.suffix == '.json':
        data = data.replace(b'\r\n', b'\n')
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'Strategy artifact changed: {relative}.')


def resolve_strategy(key, revision, root=ROOT):
    """Resolve an exact supported variant only after its artifacts match."""
    if key == RETIRED_GOLDEN_SCOUT_KEY:
        raise ValueError(RETIRED_GOLDEN_SCOUT_MESSAGE)
    profile = STRATEGY_PROFILES.get(key) if isinstance(key, str) else None
    if profile is None or type(revision) is not int or revision != profile.revision:
        raise ValueError('Unknown or stale strategy profile; select a supported variant.')
    for relative, digest in profile.artifacts:
        _check_artifact(root, relative, digest)
    return profile


def migrate_legacy_strategy(engine_id, profile_name=None):
    """Map old IDs only when they identify one exact current variant."""
    if engine_id == RETIRED_GOLDEN_SCOUT_KEY or profile_name == RETIRED_GOLDEN_SCOUT_PROFILE:
        raise ValueError(RETIRED_GOLDEN_SCOUT_MESSAGE)
    if engine_id == 'golden_scout':
        key = 'golden_scout_ten' if profile_name == Path(GOLDEN_SCOUT_PROFILE).name else None
    elif profile_name in (None, 'wretched_front_hardcore_v2.json'):
        key = {
            'hardcore_gem_grind_wretched_front_v2': 'hardcore_gems_three',
            'hardcore_gem_xp_wretched_front_v2': 'hardcore_gems_xp',
        }.get(engine_id) if isinstance(engine_id, str) else None
    else:
        key = None
    if key is None:
        raise ValueError('The old strategy is ambiguous or unsupported; choose a profile explicitly.')
    return key


def resolve_optional_tower(key, revision, *, require_xp_qualified=False):
    """Only native-qualified profiles can authorize placement or an XP quota."""
    profile = OPTIONAL_TOWERS.get(key) if isinstance(key, str) else None
    if (profile is None or type(revision) is not int or revision != profile.revision
            or not profile.qualified):
        raise ValueError('Optional tower profile is unknown, stale, or not yet qualified.')
    if require_xp_qualified and not profile.xp_qualified:
        raise ValueError('The exact slot-4 profile is not qualified for the Tower XP objective.')
    return profile
