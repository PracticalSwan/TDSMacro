"""The Golden rotation must commit each receipt before any next match input."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from tds_auto.registry import resolve_strategy
from tds_auto.recording import write_json
from tds_auto.rotation_journal import RotationJournal
from tds_auto.run_config import RunConfig
from tds_auto.session import Session


class RotationRuntimeTests(unittest.TestCase):
    def test_two_golden_legs_use_one_worker_and_finish_on_the_last_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)
            config=RunConfig.from_dict({'version':1,'mode':'rotation','legs':[
                {'strategy_key':'golden_scout_ten','strategy_revision':1},
                {'strategy_key':'golden_scout_nine','strategy_revision':1},
            ]})
            journal=RotationJournal(output/'rotation.jsonl','rotation_test',config)
            first=resolve_strategy('golden_scout_ten',1)
            session=Session(SimpleNamespace(wait=lambda seconds: None),output,ROOT/first.profile_path,
                            strategy_profile=first,rotation=journal)
            events=[]
            session.status=lambda *args,**kwargs: None
            session.preflight=lambda: events.append(('preflight',session.strategy_profile.key))
            session.choose_map=lambda: events.append(('map',session.strategy_profile.key))
            session.prepare_camera=lambda **kwargs: None
            def transition(route,**kwargs):
                count=len((output/'rotation.jsonl').read_text(encoding='utf-8').splitlines())
                events.append((route,count))
                self.assertEqual(kwargs['uncredited_result']['status'],'victory')
                return 'lobby'
            session.transition=transition

            def playback(path,driver,folder,**kwargs):
                actions=len(session.strategy.steps)
                digest=session.profile['strategy_sha256']
                count=10 if actions==50 else 9
                levels={str(i):4 for i in range(1,count+1)}
                if count==9:
                    levels['9']=3
                folder.mkdir()
                receipt={'status':'victory','coins':450,'difficulty':'Easy','map_name':'Dead Ahead',
                         'duration_seconds':600,'wave':20,'full_strategy_verified':True,
                         'strategy_sha256':digest,
                         'progress':{'next_step':actions,'count':count,'levels':levels}}
                def play(**kwargs):
                    events.append(('play',actions))
                    write_json(folder/'result.json',receipt)
                    return receipt
                return SimpleNamespace(profile=session.profile,output=folder,play=play)

            with patch('tds_auto.session.Playback',side_effect=playback):
                result=session.run(continuous=True)
            self.assertEqual(result['status'],'rotation_complete')
            self.assertEqual(result['wins'],2)
            self.assertEqual(result['coins_total'],900)
            self.assertEqual(events,[('preflight','golden_scout_ten'),('map','golden_scout_ten'),
                                    ('play',50),('return_victory',1),('preflight','golden_scout_nine'),
                                    ('map','golden_scout_nine'),('play',44)])
            records=[json.loads(row) for row in (output/'rotation.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([entry['strategy_key'] for entry in records],['golden_scout_ten','golden_scout_nine'])
