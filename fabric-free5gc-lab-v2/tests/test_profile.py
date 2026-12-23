import importlib.util
from pathlib import Path
import copy

ROOT = Path(__file__).resolve().parents[1]
s = importlib.util.spec_from_file_location('subs', ROOT / 'scripts/subscribers.py')
mod = importlib.util.module_from_spec(s)
s.loader.exec_module(mod)

def test_profile():
    sample = {
        'AuthenticationSubscription': {
            'authenticationMethod': '5G_AKA',
            'permanentKey': {'permanentKeyValue': ''},
            'opc': {'opcValue': ''},
            'milenage': {'op': {'opValue': ''}},
        },
        'AccessAndMobilitySubscriptionData': {'nssai': {}},
        'SessionManagementSubscriptionData': [{
            'singleNssai': {'sst': 1, 'sd': '010203'},
            'dnnConfigurations': {'internet': {'pduSessionTypes': {'defaultSessionType': 'IPV4'}}}
        }],
        'SmfSelectionSubscriptionData': {'subscribedSnssaiInfos': {}},
        'SmPolicyData': {'smPolicySnssaiData': {'foo': 'bar'}},
    }
    items = __import__('json').loads((ROOT / 'config/subscribers.example.json').read_text())
    items[1]['key'] = '1'*32
    items[1]['opc'] = '2'*32
    p = mod.build_profile(sample, items[1])
    assert p['SessionManagementSubscriptionData'][0]['singleNssai']['sd'] == '000002'
    assert set(p['SessionManagementSubscriptionData'][0]['dnnConfigurations']) == {'streaming'}
    assert set(p['SmfSelectionSubscriptionData']['subscribedSnssaiInfos']) == {'01000002'}
    assert p['AuthenticationSubscription']['permanentKey']['permanentKeyValue'] == items[1]['key']
    assert 'milenage' not in p['AuthenticationSubscription']
    assert sample['SmPolicyData'] == {'smPolicySnssaiData': {'foo': 'bar'}}

if __name__ == '__main__':
    test_profile()
    print('TESTE PASSOU: profile UE2 gerado da amostra sem mutar entrada')
