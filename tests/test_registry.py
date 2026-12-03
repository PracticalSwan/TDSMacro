"""Strategy identity and migration must not silently change the run."""
import shutil
import sys
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import registry


class StrategyRegistryTests(unittest.TestCase):
    def resolver(self):
        resolve = getattr(registry, 'resolve_strategy', None)
        self.assertTrue(callable(resolve), 'v1 strategy resolution is required')
        return resolve

    def test_exact_variants_resolve_to_their_own_pinned_engine_profiles(self):
        resolve = self.resolver()
        ten = resolve('golden_scout_ten', 1, ROOT)
        hardcore = resolve('hardcore_gems_three', 1, ROOT)
        self.assertEqual((ten.engine_id, ten.actions), ('golden_scout', 50))
        self.assertNotEqual(ten.profile_path, hardcore.profile_path)
        self.assertEqual(hardcore.engine_id, 'hardcore_gem_grind_wretched_front_v2')
        self.assertEqual(hardcore.actions, 75)

    def test_unknown_or_stale_strategy_never_substitutes(self):
        resolve = self.resolver()
        for key, revision in [('unknown', 1), ('golden_scout_ten', 2),
                              ('golden_scout_ten', True)]:
            with self.subTest(key=key, revision=revision), self.assertRaises(ValueError):
                resolve(key, revision, ROOT)

    def test_profile_and_strategy_bytes_are_checked_before_resolution(self):
        resolve = self.resolver()
        paths = [
            Path('calibrations/dead_ahead_vertical_ten_v031_v2202_trial.json'),
            Path('strategies/GOLDIE SCOUTO.vertical-ten-slot1-v031-2202.strat'),
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for path in paths:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
            resolve('golden_scout_ten', 1, root)
            for path in paths:
                original = (root / path).read_bytes()
                (root / path).write_bytes(original + b' ')
                with self.subTest(path=path), self.assertRaises(ValueError):
                    resolve('golden_scout_ten', 1, root)
                (root / path).write_bytes(original)

    def test_profile_line_endings_may_differ_between_git_checkouts(self):
        resolve = self.resolver()
        paths = [Path(relative) for relative, _ in resolve('golden_scout_ten', 1, ROOT).artifacts]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for path in paths:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
            original = (root / paths[0]).read_bytes().replace(b'\r\n', b'\n')
            for content in (original, original.replace(b'\n', b'\r\n')):
                (root / paths[0]).write_bytes(content)
                self.assertEqual(resolve('golden_scout_ten', 1, root).actions, 50)

    def test_legacy_golden_id_requires_the_exact_profile_to_avoid_a_silent_swap(self):
        migrate = getattr(registry, 'migrate_legacy_strategy', None)
        self.assertTrue(callable(migrate), 'explicit legacy migration is required')
        with self.assertRaisesRegex(ValueError, 'retired.*Select a supported strategy'):
            migrate('golden_scout', 'dead_ahead_vertical_nine_v4.json')
        with self.assertRaisesRegex(ValueError, 'retired.*Select a supported strategy'):
            self.resolver()('golden_scout_nine', 1, ROOT)
        self.assertEqual(migrate('golden_scout', 'dead_ahead_vertical_ten_v031_v2202_trial.json'),
                         'golden_scout_ten')
        for profile in (None, 'other.json', '../dead_ahead_vertical_nine_v4.json'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                migrate('golden_scout', profile)

    def test_unqualified_optional_towers_are_not_authorized_by_name_or_reference_price(self):
        resolve = getattr(registry, 'resolve_optional_tower', None)
        self.assertTrue(callable(resolve), 'qualified tower resolution is required')
        for tower in ('juggernaut', 'golden_scout',
                      'kingpin', 'military_base', 'mecha_base', 'unknown'):
            with self.subTest(tower=tower), self.assertRaises(ValueError):
                resolve(tower, 1)

    def test_native_qualified_profiles_admit_gem_runs_without_claiming_xp_measurement(self):
        for key,name,price in (('enforcer','Enforcer',3000),('operator','Operator',300)):
            tower=registry.resolve_optional_tower(key,1)
            self.assertEqual((tower.name,tower.reference_price),(name,price))
            self.assertTrue(tower.qualified)
            self.assertFalse(tower.xp_qualified)
            with self.assertRaises(ValueError):
                registry.resolve_optional_tower(key,1,require_xp_qualified=True)


if __name__ == '__main__':
    unittest.main()
