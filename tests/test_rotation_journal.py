"""Rotation counts verified receipts once, in the configured order."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from tds_auto import rotation_journal
from tds_auto.run_config import RunConfig


def golden_result(**changes):
    return {'status': 'victory', 'map_name': 'Dead Ahead', 'difficulty': 'Easy',
            'wave': 20, 'duration_seconds': 445, 'coins': 450,
            'full_strategy_verified': True,
            'strategy_sha256': 'cad8d6e2432d100e5c8ed250480bd511d941f6498374bea31c5f9a6cf814a0f9',
            'progress': {'next_step': 50, 'count': 10,
                         'levels': {str(i): 4 for i in range(1, 11)}}, **changes}


def hardcore_levels():
    levels = {**{f'F{i}': 3 for i in range(1, 11)},
              **{f'B{i}': 4 for i in range(1, 4)},
              **{f'C{i}': 3 for i in range(1, 6)}}
    return levels


def hardcore_result(**changes):
    return {'status': 'result_verified', 'outcome': 'defeat', 'result_wave': 30,
            'match_seconds': 463, 'displayed_gems': 137,
            'target_wave_verified': True, 'required_levels_verified': True,
            'core_confirmed_actions': 75, 'confirmed_actions': 75,
            'optional_tower_placed': None, 'levels': hardcore_levels(), **changes}


def gems_xp_result(placed=True, **changes):
    """A bound slot-4 receipt: 18 core towers, plus X1 at level 0 when placed."""
    levels = {**hardcore_levels(), **({'X1': 0} if placed is True else {})}
    overrides = {'optional_tower_placed': placed, 'optional_xp_tower': 'Enforcer',
                 'confirmed_actions': 75 + int(placed is True), 'levels': levels}
    return hardcore_result(**{**overrides, **changes})


def preflight(key):
    golden = key.startswith('golden_scout_')
    return {'strategy_key': key, 'strategy_revision': 1,
            'map_name': 'Dead Ahead' if golden else 'Wretched Front',
            'mode': 'Easy' if golden else 'Hardcore',
            'solo_verified': True, 'loadout_verified': True,
            'perk_verified': True, 'profile_verified': True}


def gems_xp_preflight(**changes):
    return {**preflight('hardcore_gems_xp'), 'optional_tower_key': 'enforcer',
            'optional_tower_revision': 1, **changes}


def gems_xp_config(objective):
    return RunConfig.from_dict({'version': 1, 'mode': 'rotation',
        'legs': [{'strategy_key': 'hardcore_gems_xp', 'strategy_revision': 1,
                  'optional_tower_key': 'enforcer', 'optional_tower_revision': 1,
                  'objective': objective, 'successful_runs': 1}]}, root=ROOT)


class RotationJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = RunConfig.from_dict({'version': 1, 'mode': 'rotation',
            'legs': [{'strategy_key': 'golden_scout_ten', 'strategy_revision': 1,
                      'successful_runs': 2},
                     {'strategy_key': 'hardcore_gems_three', 'strategy_revision': 1}]}, root=ROOT)

    def journal(self):
        cls = getattr(rotation_journal, 'RotationJournal', None)
        self.assertTrue(callable(cls), 'a durable rotation journal is required')
        return cls(self.root / 'rotation.jsonl', 'rotation_1', self.config, root=ROOT)

    def evidence(self, match_id, result):
        relative = Path('receipts') / f'{match_id}.json'
        (self.root / relative).parent.mkdir(exist_ok=True)
        (self.root / relative).write_text(json.dumps(result), encoding='utf-8')
        return relative.as_posix()

    def test_verified_quotas_advance_exactly_once_and_finish(self):
        journal = self.journal()
        receipt = golden_result()
        path = self.evidence('m1', receipt)
        first = journal.record(match_id='m1', loop_index=0, leg_index=0,
                               evidence=path, result=receipt, preflight=preflight('golden_scout_ten'))
        duplicate = journal.record(match_id='m1', loop_index=0, leg_index=0,
                                   evidence=path, result=receipt, preflight=preflight('golden_scout_ten'))
        self.assertTrue(first.credited)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual((journal.progress.leg_index, journal.progress.successful_runs), (0, 1))
        second = golden_result(coins=500)
        journal.record(match_id='m2', loop_index=0, leg_index=0,
                       evidence=self.evidence('m2', second), result=second,
                       preflight=preflight('golden_scout_ten'))
        self.assertEqual((journal.progress.leg_index, journal.progress.successful_runs), (1, 0))
        gems = hardcore_result()
        journal.record(match_id='m3', loop_index=0, leg_index=1,
                       evidence=self.evidence('m3', gems), result=gems,
                       preflight=preflight('hardcore_gems_three'))
        self.assertTrue(journal.progress.completed)
        self.assertEqual(len((self.root / 'rotation.jsonl').read_text().splitlines()), 3)

    def test_unverified_or_wrong_variant_does_not_advance_quota(self):
        journal = self.journal()
        bad = [golden_result(coins=None), golden_result(wave=19),
               golden_result(strategy_sha256='59548c3cf386f63eb0ae9f820ec165747c600706bbb59c7ce6acbd4da133eafb'),
               golden_result(diagnostic_error='final image could not be saved'),
               golden_result(progress={'next_step': 50, 'count': 10,
                                       'levels': {str(i): 3 for i in range(1, 11)}})]
        for index, receipt in enumerate(bad):
            name = f'bad{index}'
            recorded = journal.record(match_id=name, loop_index=0, leg_index=0,
                                      evidence=self.evidence(name, receipt), result=receipt,
                                      preflight=preflight('golden_scout_ten'))
            self.assertFalse(recorded.credited)
        self.assertEqual(journal.progress.successful_runs, 0)

    def test_hardcore_requires_all_core_actions_and_final_levels(self):
        config = RunConfig.from_dict({'version': 1, 'mode': 'rotation',
            'legs': [{'strategy_key': 'hardcore_gems_three', 'strategy_revision': 1}]}, root=ROOT)
        cls = getattr(rotation_journal, 'RotationJournal', None)
        self.assertTrue(callable(cls), 'a durable rotation journal is required')
        journal = cls(self.root / 'hardcore.jsonl', 'rotation_2', config, root=ROOT)
        for index, receipt in enumerate((hardcore_result(core_confirmed_actions=74),
                                         hardcore_result(required_levels_verified=False),
                                         hardcore_result(optional_tower_placed=0),
                                         hardcore_result(displayed_gems=133))):
            name = f'h{index}'
            outcome = journal.record(match_id=name, loop_index=0, leg_index=0,
                                     evidence=self.evidence(name, receipt), result=receipt,
                                     preflight=preflight('hardcore_gems_three'))
            self.assertFalse(outcome.credited)
        self.assertFalse(journal.progress.completed)

    def test_placement_objective_credits_a_fully_bound_placed_receipt(self):
        config = gems_xp_config('gems_and_placement')
        journal = rotation_journal.RotationJournal(self.root / 'placement.jsonl', 'placement_1',
                                                   config, root=ROOT)
        receipt = gems_xp_result(placed=True, optional_tower_key='enforcer',
                                 optional_tower_revision=1)
        outcome = journal.record(match_id='p1', loop_index=0, leg_index=0,
                                 evidence=self.evidence('p1', receipt), result=receipt,
                                 preflight=gems_xp_preflight())
        self.assertTrue(outcome.credited)
        self.assertTrue(journal.progress.completed)
        self.assertEqual(len(receipt['levels']), 19)

    def test_placement_objective_rejects_a_deferral_even_with_numeric_xp_fields(self):
        config = gems_xp_config('gems_and_placement')
        journal = rotation_journal.RotationJournal(self.root / 'placement.jsonl', 'placement_2',
                                                   config, root=ROOT)
        deferred = gems_xp_result(placed=False)
        numeric = gems_xp_result(placed=False, tower_xp_verified=True, tower_xp_gain=212,
                                 tower_xp_profile_key='enforcer', tower_xp_profile_revision=1,
                                 xp_reward_cycles=1)
        for index, receipt in enumerate((deferred, numeric)):
            outcome = journal.record(match_id=f'd{index}', loop_index=0, leg_index=0,
                                     evidence=self.evidence(f'd{index}', receipt), result=receipt,
                                     preflight=gems_xp_preflight())
            self.assertFalse(outcome.credited)
        self.assertEqual(journal.progress.successful_runs, 0)

    def test_default_gems_objective_still_credits_a_safe_deferral(self):
        config = gems_xp_config('gems')
        journal = rotation_journal.RotationJournal(self.root / 'deferred.jsonl', 'deferred_1',
                                                   config, root=ROOT)
        receipt = gems_xp_result(placed=False, optional_tower_key='enforcer',
                                 optional_tower_revision=1)
        outcome = journal.record(match_id='g1', loop_index=0, leg_index=0,
                                 evidence=self.evidence('g1', receipt), result=receipt,
                                 preflight=gems_xp_preflight())
        self.assertTrue(outcome.credited)
        self.assertTrue(journal.progress.completed)

    def test_placement_objective_requires_exact_result_and_preflight_bindings(self):
        config = gems_xp_config('gems_and_placement')
        journal = rotation_journal.RotationJournal(self.root / 'bindings.jsonl', 'bindings_1',
                                                   config, root=ROOT)
        receipts = (
            gems_xp_result(placed=True),
            gems_xp_result(placed=True, optional_tower_key='operator'),
            gems_xp_result(placed=True, optional_tower_revision=2),
            gems_xp_result(placed=True, optional_tower_revision=True),
        )
        for index, receipt in enumerate(receipts):
            outcome = journal.record(match_id=f'b{index}', loop_index=0, leg_index=0,
                                     evidence=self.evidence(f'b{index}', receipt), result=receipt,
                                     preflight=gems_xp_preflight())
            self.assertFalse(outcome.credited)
        placed = gems_xp_result(placed=True, optional_tower_key='enforcer',
                                optional_tower_revision=1)
        outcome = journal.record(match_id='bp', loop_index=0, leg_index=0,
                                 evidence=self.evidence('bp', placed), result=placed,
                                 preflight=gems_xp_preflight(optional_tower_revision=True))
        self.assertFalse(outcome.credited)

    def test_placement_objective_requires_76_actions_and_19_final_towers(self):
        config = gems_xp_config('gems_and_placement')
        journal = rotation_journal.RotationJournal(self.root / 'quota.jsonl', 'quota_1',
                                                   config, root=ROOT)
        core_only = hardcore_levels()
        bad = (
            gems_xp_result(placed=True, confirmed_actions=75),
            gems_xp_result(placed=True, core_confirmed_actions=74),
            gems_xp_result(placed=True, levels={**core_only, 'X1': 1}),
            gems_xp_result(placed=True, levels=core_only),
        )
        for index, receipt in enumerate(bad):
            outcome = journal.record(match_id=f'q{index}', loop_index=0, leg_index=0,
                                     evidence=self.evidence(f'q{index}', receipt), result=receipt,
                                     preflight=gems_xp_preflight())
            self.assertFalse(outcome.credited)
        self.assertFalse(journal.progress.completed)

    def test_repeat_advances_to_first_leg_only_after_both_quotas(self):
        config = RunConfig.from_dict({'version': 1, 'mode': 'rotation', 'repeat': True,
            'legs': [{'strategy_key': 'golden_scout_ten', 'strategy_revision': 1},
                     {'strategy_key': 'hardcore_gems_three', 'strategy_revision': 1}]}, root=ROOT)
        cls = getattr(rotation_journal, 'RotationJournal', None)
        self.assertTrue(callable(cls), 'a durable rotation journal is required')
        journal = cls(self.root / 'loop.jsonl', 'rotation_loop', config, root=ROOT)
        victory = golden_result()
        journal.record(match_id='g1', loop_index=0, leg_index=0,
                       evidence=self.evidence('g1', victory), result=victory,
                       preflight=preflight('golden_scout_ten'))
        self.assertEqual((journal.progress.loop_index, journal.progress.leg_index), (0, 1))
        gems = hardcore_result()
        journal.record(match_id='h1', loop_index=0, leg_index=1,
                       evidence=self.evidence('h1', gems), result=gems,
                       preflight=preflight('hardcore_gems_three'))
        self.assertEqual((journal.progress.loop_index, journal.progress.leg_index,
                          journal.progress.successful_runs, journal.progress.completed), (1, 0, 0, False))

    def test_unverified_perk_never_counts_even_with_a_complete_receipt(self):
        journal = self.journal()
        receipt = golden_result()
        proof = {**preflight('golden_scout_ten'), 'perk_verified': False}
        outcome = journal.record(match_id='m1', loop_index=0, leg_index=0,
                                 evidence=self.evidence('m1', receipt), result=receipt,
                                 preflight=proof)
        self.assertFalse(outcome.credited)
        self.assertEqual(journal.progress.successful_runs, 0)

    def test_conflicting_duplicate_or_mismatched_evidence_stops(self):
        journal = self.journal()
        receipt = golden_result()
        path = self.evidence('m1', receipt)
        args = dict(match_id='m1', loop_index=0, leg_index=0, evidence=path,
                    result=receipt, preflight=preflight('golden_scout_ten'))
        journal.record(**args)
        with self.assertRaises(ValueError):
            journal.record(**{**args, 'result': golden_result(coins=999)})
        with self.assertRaises(ValueError):
            journal.record(**{**args, 'match_id': 'm2'})
        with self.assertRaises(ValueError):
            journal.record(**{**args, 'match_id': 'm2', 'evidence': '../outside.json'})
        (self.root / path).write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.journal()

    def test_external_journal_truncation_stops_before_another_credit(self):
        journal = self.journal()
        first = golden_result()
        journal.record(match_id='m1', loop_index=0, leg_index=0,
                       evidence=self.evidence('m1', first), result=first,
                       preflight=preflight('golden_scout_ten'))
        (self.root / 'rotation.jsonl').write_bytes(b'')
        second = golden_result(coins=500)
        with self.assertRaises(ValueError):
            journal.record(match_id='m2', loop_index=0, leg_index=0,
                           evidence=self.evidence('m2', second), result=second,
                           preflight=preflight('golden_scout_ten'))
        self.assertEqual(journal.progress.successful_runs, 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows paths are case-insensitive')
    def test_different_path_case_cannot_credit_the_same_evidence_twice(self):
        journal = self.journal()
        receipt = golden_result()
        path = self.evidence('m1', receipt)
        journal.record(match_id='m1', loop_index=0, leg_index=0, evidence=path,
                       result=receipt, preflight=preflight('golden_scout_ten'))
        with self.assertRaises(ValueError):
            journal.record(match_id='m2', loop_index=0, leg_index=0, evidence=path.upper(),
                           result=receipt, preflight=preflight('golden_scout_ten'))

    def test_a_durable_write_precedes_progress_and_uncertain_writes_stop(self):
        journal = self.journal()
        receipt = golden_result()
        args = dict(match_id='m1', loop_index=0, leg_index=0,
                    evidence=self.evidence('m1', receipt), result=receipt,
                    preflight=preflight('golden_scout_ten'))
        observed = []
        with patch('tds_auto.rotation_journal.os.fsync',
                   side_effect=lambda fd: observed.append(journal.progress.successful_runs)):
            journal.record(**args)
        self.assertEqual(observed, [0])
        self.assertEqual(journal.progress.successful_runs, 1)

        second = golden_result(coins=500)
        args2 = dict(match_id='m2', loop_index=0, leg_index=0,
                     evidence=self.evidence('m2', second), result=second,
                     preflight=preflight('golden_scout_ten'))
        with patch('tds_auto.rotation_journal.os.fsync', side_effect=OSError('disk error')):
            with self.assertRaises(ValueError):
                journal.record(**args2)
        self.assertEqual(journal.progress.successful_runs, 1)
        with self.assertRaises(ValueError):
            journal.record(**args2)

    def test_journal_rejects_boolean_fields_changed_to_integers(self):
        journal = self.journal()
        receipt = golden_result()
        journal.record(match_id='m1', loop_index=0, leg_index=0,
                       evidence=self.evidence('m1', receipt), result=receipt,
                       preflight=preflight('golden_scout_ten'))
        path = self.root / 'rotation.jsonl'
        row = json.loads(path.read_text(encoding='utf-8'))
        row['credited'] = 1
        path.write_text(json.dumps(row) + '\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.journal()

    def test_existing_or_truncated_journal_never_automatically_resumes(self):
        journal = self.journal()
        receipt = golden_result()
        journal.record(match_id='m1', loop_index=0, leg_index=0,
                       evidence=self.evidence('m1', receipt), result=receipt,
                       preflight=preflight('golden_scout_ten'))
        reopened = self.journal()
        self.assertTrue(reopened.needs_manual_resume)
        self.assertEqual(reopened.progress.successful_runs, 1)
        next_receipt = golden_result(coins=500)
        with self.assertRaises(ValueError):
            reopened.record(match_id='m2', loop_index=0, leg_index=0,
                            evidence=self.evidence('m2', next_receipt), result=next_receipt,
                            preflight=preflight('golden_scout_ten'))
        with (self.root / 'rotation.jsonl').open('ab') as file:
            file.write(b'{"incomplete":')
        with self.assertRaises(ValueError):
            self.journal()

    def test_existing_empty_journal_also_requires_manual_verification(self):
        (self.root / 'rotation.jsonl').write_bytes(b'')
        reopened = self.journal()
        self.assertTrue(reopened.needs_manual_resume)
        receipt = golden_result()
        with self.assertRaises(ValueError):
            reopened.record(match_id='m1', loop_index=0, leg_index=0,
                            evidence=self.evidence('m1', receipt), result=receipt,
                            preflight=preflight('golden_scout_ten'))


if __name__ == '__main__':
    unittest.main()
