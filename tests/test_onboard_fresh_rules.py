"""Original fresh-onboard report and default decisions use literal acquired values."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from cf_workflows import configuration
from tests import onboard_fresh_component as source

DEFAULT_BYTES = (source.FIXTURE.parent / 'default-configuration.json').read_bytes()


class FreshOnboardRules(unittest.TestCase):
    def test_real_fresh_report_stays_incomplete_and_never_upgrades_uninspected_source(self):
        # Use actual procedure's report merger with a fixed helper inventory;
        # changes to business output cannot grant source inspection authority.
        inventory={'sources':[{'path':'AGENTS.md','resolved':'AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'selected','scope':'.'},
            {'path':'sub/AGENTS.md','resolved':'sub/AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'unselected','scope':'sub'}], 'gaps':[]}
        output={'sources':[{'path':'AGENTS.md','status':'inspected'},{'path':'sub/AGENTS.md','status':'uninspected'}],
            'rules':[{'text':'Preserve original intent.','source':'AGENTS.md','line':1,'scope':'.','authority':'selected repository rule'}],
            'facts':[],'configuration':[],'conflicts':[],'gaps':[],'outcome':'Original sources inspected with one explicit gap.'}
        current={'valid':True,'paths':[],'preferences':[]}
        result=configuration.check_report(output,inventory,current)
        self.assertEqual(result['status'],'incomplete');self.assertTrue(any(g['subject']=='sub/AGENTS.md'for g in result['gaps']))
        for injury in ('foreign-config','uninspected-rule','governing-evidence','missing-source'):
            with self.subTest(injury=injury):
                changed=copy.deepcopy(output)
                if injury=='foreign-config':changed['configuration']=[{'path':'foreign','status':'active'}]
                elif injury=='uninspected-rule':changed['rules'][0].update(source='sub/AGENTS.md')
                elif injury=='governing-evidence':changed['sources'][1]['status']='inspected';changed['rules'][0].update(source='sub/AGENTS.md')
                else:changed['sources'].pop()
                with self.assertRaises(ValueError):configuration.check_report(changed,inventory,current)

    def test_effective_default_input_and_public_path_matrices(self):
        expected = json.loads(DEFAULT_BYTES)
        paths = [{'path': p, 'status': 'active'} for p in expected['paths']]
        observed = [{'task': {'context': {'configuration': copy.deepcopy(expected)}},
            'output': {'configuration': copy.deepcopy(paths)}}]
        report = {'configuration': copy.deepcopy(paths)}
        def read(path):
            self.assertEqual(path, source.FIXTURE.parent / 'default-configuration.json')
            return DEFAULT_BYTES
        with patch.object(source, 'source_manifest', return_value={'qualification': 'literal acquired source'}), \
                patch.object(Path, 'read_bytes', read):
            self.assertEqual(source.check_effective_defaults(observed, report), paths)
            for injury in ('missing-input-path','extra-input-path','foreign-value','saved-provenance',
                    'missing-output-path','wrong-public-status','empty-public-report','extra-record'):
                with self.subTest(injury=injury):
                    records=copy.deepcopy(observed);changed=copy.deepcopy(report)
                    current=records[0]['task']['context']['configuration']
                    if injury=='missing-input-path':current['paths'].pop()
                    elif injury=='extra-input-path':current['paths'].append('permissions.foreign')
                    elif injury=='foreign-value':current['values']['permissions.push']['value']=True
                    elif injury=='saved-provenance':current['values']['options.turns']['source']='saved'
                    elif injury=='missing-output-path':records[0]['output']['configuration'].pop()
                    elif injury=='wrong-public-status':changed['configuration'][0]['status']='inactive'
                    elif injury=='empty-public-report':changed['configuration']=[]
                    else:records.append(copy.deepcopy(records[0]))
                    with self.assertRaises(AssertionError):source.check_effective_defaults(records,changed)
