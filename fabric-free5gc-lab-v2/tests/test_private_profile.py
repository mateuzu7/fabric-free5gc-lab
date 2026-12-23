"""Verifica geração local de perfil sem material de autenticação no exemplo."""
import importlib.util
import json
import pathlib
import tempfile

def test_private_profile():
    root=pathlib.Path(__file__).resolve().parents[1]
    spec=importlib.util.spec_from_file_location('lab',root/'scripts/lab.py')
    lab=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lab)
    with tempfile.TemporaryDirectory() as tmp:
        lab.ROOT=pathlib.Path(tmp)
        lab.UPSTREAM_5G=lab.ROOT/'upstream'
        config=lab.ROOT/'config'; config.mkdir()
        cfg=(root/'config/subscribers.example.json').read_text()
        (config/'subscribers.example.json').write_text(cfg)
        for i,item in enumerate(json.loads(cfg),1):
            assert item['key']==item['opc']==''
            path=lab.UPSTREAM_5G/'ueransim'/'ueransim-ue'/f'ue{i}'/f'ue{i}.yaml'
            path.parent.mkdir(parents=True)
            path.write_text(f"supi: '{item['supi']}'\nmcc: '001'\nmnc: '01'\nopType: 'OPC'\nkey: '{'1'*32}'\nop: '{'2'*32}'\n")
        local=config/'subscribers.local.json'
        assert lab.resolve_profiles(local)==str(local)
        assert local.stat().st_mode & 0o777 == 0o600
        assert json.loads(local.read_text())[0]['key']=='1'*32
        assert lab.resolve_profiles(local)==str(local)

if __name__ == '__main__':
    test_private_profile()
    print('TESTE PASSOU: geração de perfil local')
