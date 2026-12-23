"""Validação sintática das saídas dos patches sem precisar de cluster."""
import importlib.util
import pathlib
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('lab', root / 'scripts/lab.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
lab.OV = pathlib.Path(tempfile.mkdtemp(prefix='lab-render-'))
for ue, node in [('ueransim-ue1', 'n2'), ('ueransim-ue2', 'n3')]:
    suffix = 'ue1' if node == 'n2' else 'ue2'
    lab.overlay(ue, f'ueransim/ueransim-ue/{suffix}', node, patches=['services-patch.yaml'])
    lab.generate_ue_patches(ue)
    patch = (lab.OV / ue / 'services-patch.yaml').read_text()
    assert 'name: route-keeper' in patch
    assert 'uesimtun0' in patch
    assert ('name: siege' if node == 'n2' else 'name: nginx') in patch
lab.overlay('free5gc', 'free5gc', 'n1', patches=['upf1-wrapper-patch.yaml', 'upf2-wrapper-patch.yaml'])
lab.setup_upf_patches()
assert '10.2.0.0/16 via 10.10.3.2' in (lab.OV / 'free5gc/upf1-wrapper-patch.yaml').read_text()
assert '10.1.0.0/16 via 10.10.3.1' in (lab.OV / 'free5gc/upf2-wrapper-patch.yaml').read_text()
try:
    import yaml
    for f in lab.OV.rglob('*.yaml'):
        assert isinstance(yaml.safe_load(f.read_text()), dict), f
except ImportError:
    print('PyYAML ausente: teste estrutural realizado sem parsing YAML')
print('TESTES PASSARAM: geração de patches UE1, UE2 e UPFs')
ue1=(lab.OV/'ueransim-ue1/services-patch.yaml').read_text()
ue2=(lab.OV/'ueransim-ue2/services-patch.yaml').read_text()
assert 'name: gstreamer' in ue1 and 'imagePullPolicy: Never' in ue1
assert 'name: mediamtx' in ue2 and 'name: ffmpeg' in ue2
assert 'testsrc2=size=640x360:rate=30' in ue2
assert 'rtsp://127.0.0.1:8554/live' in ue2
print('TESTES PASSARAM: patches de streaming')
