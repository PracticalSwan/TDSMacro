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


_HARDCORE_PROFILE = 'calibrations/wretched_front_hardcore_v2.json'
_HARDCORE_ARTIFACTS = (
    (_HARDCORE_PROFILE, '231a0527aa4682d9ac604cae7c81a3373ae237baaa36c0e2ceb7a48f0ce612c7'),
    ('strategies/hardcore_wretched_front_boomerang_crook_farm_v2.json',
     '3bc8761073a85cab3e14d68a547cc8777085c5910459400bd91d85432ef1e1ef'),
)

_STRATEGIES = (
    StrategyProfile(
        'golden_scout_ten', 1, 'Golden Scout — 10 Max / Dead Ahead / Easy',
        'golden_scout', 'calibrations/dead_ahead_vertical_ten_v031_v2202_trial.json',
        'Dead Ahead', 'Easy', 50, ('Golden Scout', '', '', '', ''),
        (('calibrations/dead_ahead_vertical_ten_v031_v2202_trial.json',
          '9e8d275853b1aabbf71459b7b9c943dba3a370da60501b4844de18328345b4af'),
         ('strategies/GOLDIE SCOUTO.vertical-ten-slot1-v031-2202.strat',
          'cad8d6e2432d100e5c8ed250480bd511d941f6498374bea31c5f9a6cf814a0f9')),
    ),
    StrategyProfile(
        'golden_scout_nine', 1, 'Golden Scout — 9 Scouts (legacy fallback)',
        'golden_scout', 'calibrations/dead_ahead_vertical_nine_v4.json',
        'Dead Ahead', 'Easy', 44, ('Golden Scout', '', '', '', ''),
        (('calibrations/dead_ahead_vertical_nine_v4.json',
          '5be0c99de86723ebb18174a3862aab6a59b5cb8a656f6654e3cbcb5308bc54e1'),
         ('strategies/GOLDIE SCOUTO.vertical-nine-slot1.strat',
          '59548c3cf386f63eb0ae9f820ec165747c600706bbb59c7ce6acbd4da133eafb')),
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

# These are planning references, not transaction quotes or evidence of
# ownership. Juggernaut's prior placement needs requalification with the current
# reserve policy; no optional profile is admitted on historical evidence alone.
_OPTIONAL_TOWERS = (
    OptionalTowerProfile('juggernaut', 1, 'Juggernaut', None, 10_000),
    OptionalTowerProfile('golden_scout', 1, 'Scout', 'Golden', 250),
    OptionalTowerProfile('operator', 1, 'Operator', None, 300),
    OptionalTowerProfile('enforcer', 1, 'Enforcer', None, 3_000),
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
    profile = STRATEGY_PROFILES.get(key) if isinstance(key, str) else None
    if profile is None or type(revision) is not int or revision != profile.revision:
        raise ValueError('Unknown or stale strategy profile; select a supported variant.')
    for relative, digest in profile.artifacts:
        _check_artifact(root, relative, digest)
    return profile


def migrate_legacy_strategy(engine_id, profile_name=None):
    """Map old IDs only when they identify one exact current variant."""
    if engine_id == 'golden_scout':
        mapping = {
            'dead_ahead_vertical_nine_v4.json': 'golden_scout_nine',
            'dead_ahead_vertical_ten_v031_v2202_trial.json': 'golden_scout_ten',
        }
        key = mapping.get(profile_name) if isinstance(profile_name, str) else None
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


def resolve_optional_tower(key, revision):
    """Only native-qualified profiles can authorize an optional placement."""
    profile = OPTIONAL_TOWERS.get(key) if isinstance(key, str) else None
    if profile is None or type(revision) is not int or revision != profile.revision or not profile.qualified:
        raise ValueError('Optional tower profile is unknown, stale, or not yet qualified.')
    return profile
