#!/usr/bin/env python3
"""Controlador experimental FABRIC / Free5GC; executado localmente em cada VM.

Propositalmente NÃO usa kubeadm reset, PVC delete, namespace delete ou upgrades.
Usa somente Python stdlib + binários do testbed-automator e kubectl.
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
STATE = ROOT / '.state'
LOGS = ROOT / 'logs'
OV = HOME / 'overlay'
UPSTREAM_TB = HOME / 'testbed-automator'
UPSTREAM_5G = HOME / 'free5gc-k8s'
ENVFILE = STATE / 'network.env'
LOCAL_VIDEO_IMAGE = 'docker.io/library/gstreamer-client:v1'
RESULTS = ROOT / 'results'


def log(message):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')
    print(f'[{stamp}] {message}', flush=True)


def shell(args, *, cwd=None, capture=False, check=True, timeout=None):
    cmd = args if isinstance(args, list) else ['bash', '-lc', args]
    log('$ ' + shlex.join(cmd))
    p = subprocess.run(cmd, cwd=cwd, text=True,
                       stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.PIPE if capture else None,
                       timeout=timeout)
    if check and p.returncode:
        if capture:
            log('STDOUT: ' + (p.stdout or '')[-1500:])
            log('STDERR: ' + (p.stderr or '')[-1500:])
        raise RuntimeError(f'Comando falhou ({p.returncode}): {shlex.join(cmd)}')
    return p.stdout.strip() if capture else p.returncode


def query(*args):
    return shell(list(args), capture=True)


def guarded(cond, error):
    if not cond:
        raise RuntimeError(error)


def wait_until(description, fn, timeout=600, interval=5):
    log(f'Aguardando: {description} (limite {timeout}s)')
    start = time.monotonic()
    last = None
    while time.monotonic() - start < timeout:
        try:
            val = fn()
            if val:
                log(f'OK: {description}')
                return val
        except Exception as e:
            last = str(e)
        time.sleep(interval)
    raise RuntimeError(f'Tempo esgotado: {description}. Último erro: {last}')


def get_ip(iface='enp7s0'):
    output = query('ip', '-4', '-o', 'addr', 'show', 'dev', iface)
    match = re.search(r'\binet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)', output)
    guarded(match, f'Sem IP em {iface}. Reaplique seu configurar_ips.py APÓS o reboot.')
    return str(ipaddress.IPv4Address(match.group(1)))


def preflight():
    guarded(os.geteuid() != 0, 'Execute como usuário ubuntu (sem sudo no lab.sh).')
    guarded((HOME / '.bashrc').exists(), 'Use o usuário ubuntu, não root.')
    kern = query('uname', '-r')
    guarded(kern.startswith('5.15.'),
            f'Kernel {kern} encontrado. O laboratório foi validado no 5.15; não instalar gtp5g automaticamente em outro kernel.')
    ip = get_ip()
    log(f'IP de dados atual: {ip}; kernel {kern}')
    return ip


def clone_repo(path, url):
    if path.is_dir() and (path / '.git').exists():
        log(f'Repositório já existe, sem atualizar automaticamente: {path}')
        return
    guarded(not path.exists(), f'{path} existe mas não é um checkout git. Examine manualmente.')
    shell(['git', 'clone', url, str(path)])


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


def store_ips(n1, n2=None, n3=None):
    STATE.mkdir(parents=True, exist_ok=True)
    vals = { 'N1_IP': n1 }
    if n2:
        vals['N2_IP'] = n2
    if n3:
        vals['N3_IP'] = n3
    write(ENVFILE, ''.join(f'{k}={v}\n' for k, v in vals.items()))


def load_ips():
    vals = {}
    if ENVFILE.exists():
        for line in ENVFILE.read_text().splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                vals[k] = v
    return vals


def valid_ip(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except (ValueError, ipaddress.AddressValueError):
        raise RuntimeError(f'IP inválido: {value}')


def init_n1(args):
    n1 = preflight()
    n2 = valid_ip(args.n2_ip) if args.n2_ip else None
    n3 = valid_ip(args.n3_ip) if args.n3_ip else None
    store_ips(n1, n2, n3)
    clone_repo(UPSTREAM_TB, 'https://github.com/niloysh/testbed-automator.git')
    config = UPSTREAM_TB / 'kubeadm-config.yaml'
    if not Path('/etc/kubernetes/admin.conf').exists():
        if not (UPSTREAM_TB / 'kubeadm-config.yaml.upstream').exists():
            (UPSTREAM_TB / 'kubeadm-config.yaml.upstream').write_bytes(config.read_bytes())
        write(config, f'''apiVersion: kubeadm.k8s.io/v1beta3
kind: InitConfiguration
localAPIEndpoint:
  advertiseAddress: {n1}
  bindPort: 6443
nodeRegistration:
  kubeletExtraArgs:
    node-ip: {n1}
---
apiVersion: kubelet.config.k8s.io/v1beta1
kind: KubeletConfiguration
cgroupDriver: systemd
---
apiVersion: kubeadm.k8s.io/v1beta3
kind: ClusterConfiguration
networking:
  podSubnet: "10.244.0.0/16"
''')
        shell(['./install.sh'], cwd=UPSTREAM_TB)
    else:
        log('Control-plane existente: instalador Kubernetes NÃO executado.')
    wait_until('API Kubernetes em N1', lambda: query('kubectl', 'get', 'node', 'n1', '-o', 'name'), timeout=300)
    cmd = ['kubectl', '-n', 'kube-flannel', 'get', 'ds', 'kube-flannel-ds',
           '-o', 'jsonpath={.spec.template.spec.containers[0].args}']
    args_str = query(*cmd)
    if '--iface=enp7s0' not in args_str:
        shell(['kubectl', '-n', 'kube-flannel', 'patch', 'ds', 'kube-flannel-ds', '--type=json',
               '-p', '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--iface=enp7s0"}]'])
    shell(['kubectl', '-n', 'kube-flannel', 'rollout', 'status', 'ds/kube-flannel-ds', '--timeout=300s'])
    join_cmd = query('sudo', 'kubeadm', 'token', 'create', '--print-join-command')
    guarded(join_cmd.startswith(f'kubeadm join {n1}:6443'),
            f'Endpoint no join é inesperado: {join_cmd.split(" --token")[0]}')
    joinfile = STATE / 'join-command.sh'
    write(joinfile, '#!/usr/bin/env bash\nset -e\nsudo ' + join_cmd + '\n', 0o600)
    print(f'\nAção manual: no N2 e N3, rode ./lab.sh worker-init e depois o join.\n'
          f'O comando de join está em {joinfile} (TOKEN SECRETO, NÃO COMMITAR).\n'
          'Em N2: ./lab.sh worker-tunnels --n1-ip ' + n1 + '\n', flush=True)


def init_worker(args):
    n_ip = preflight()
    guarded(args.node in ('n2', 'n3'), 'worker-init aceita apenas n2 ou n3')
    hostname = query('hostname', '-s')
    guarded(hostname == args.node, f'Você está em {hostname}; informado {args.node}.')
    clone_repo(UPSTREAM_TB, 'https://github.com/niloysh/testbed-automator.git')
    if not Path('/etc/kubernetes/kubelet.conf').exists():
        shell(['sudo', './install.sh', '--worker'], cwd=UPSTREAM_TB)
        shell(['sudo', 'bash', '-c', f'printf "%s\\n" "KUBELET_EXTRA_ARGS=--node-ip={n_ip}" > /etc/default/kubelet'])
        log('Worker preparado. Agora execute o comando sudo kubeadm join gerado na N1.')
    else:
        log('Worker já associado ao cluster. Não reinstalado.')
    if args.node == 'n2' and not args.skip_video_image:
        prepare_video_image()


def prepare_video_image(rebuild=False):
    guarded(query('hostname', '-s') == 'n2', 'Prepare a imagem local apenas na N2.')
    guarded(shutil.which('docker') and shutil.which('ctr'),
            'Docker e ctr são necessários para a imagem local. Se usar uma imagem em registro, consulte --skip-video-image e --video-image.')
    current = query('sudo', 'ctr', '-n', 'k8s.io', 'images', 'ls', '-q').splitlines()
    if LOCAL_VIDEO_IMAGE in current and not rebuild:
        log('Imagem GStreamer já presente no namespace k8s.io. Não reconstruída.')
        return
    shell(['sudo','docker','build','-t','gstreamer-client:v1',str(ROOT/'images/gstreamer')])
    shell(['sudo','docker','run','--rm','gstreamer-client:v1','gst-launch-1.0','--version'])
    shell(['sudo','docker','run','--rm','gstreamer-client:v1','python3','-c',
           "import gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; Gst.init(None); print(Gst.version_string())"])
    STATE.mkdir(mode=0o700, exist_ok=True)
    archive = STATE / 'gstreamer-client-v1.tar'
    shell(['sudo','docker','save','gstreamer-client:v1','-o',str(archive)])
    shell(['sudo','ctr','-n','k8s.io','images','import',str(archive)])
    current = query('sudo', 'ctr', '-n', 'k8s.io', 'images', 'ls', '-q').splitlines()
    guarded(LOCAL_VIDEO_IMAGE in current, 'Imagem GStreamer não encontrada após importação.')
    log('GStreamer importado e disponível para Kubernetes na N2.')



def ip_node(name):
    raw = query('kubectl', 'get', 'node', name, '-o', 'jsonpath={.status.addresses[?(@.type=="InternalIP")].address}')
    guarded(raw and ' ' not in raw, f'IP inválido para {name}: {raw!r}')
    return valid_ip(raw)


def wait_workers():
    for node in ('n1', 'n2', 'n3'):
        shell(['kubectl', 'wait', f'node/{node}', '--for=condition=Ready', '--timeout=1200s'])
    current = get_ip()
    guarded(ip_node('n1') == current,
            'O IP de dados atual da N1 difere do InternalIP do kubelet. Evite continuar com cluster antigo.')
    vals = {n: ip_node(n) for n in ('n1', 'n2', 'n3')}
    store_ips(vals['n1'], vals['n2'], vals['n3'])
    log('NÓS: ' + ', '.join(f'{n}={ip}' for n, ip in vals.items()))
    return vals


def vxlan(bridge, port, remote, key):
    shell(['sudo', 'ovs-vsctl', '--may-exist', 'add-port', bridge, port, '--',
           'set', 'Interface', port, 'type=vxlan', f'options:remote_ip={remote}', f'options:key={key}'])


def n1_tunnels(vals):
    vxlan('n2br', 'vxlan-n2', vals['n2'], 100)
    vxlan('n2br', 'vxlan-n3', vals['n3'], 100)
    vxlan('n3br', 'vxlan3-n2', vals['n2'], 200)


def worker_tunnels(args):
    guarded(query('hostname', '-s') == 'n2', 'Esta topologia exige túneis worker somente na N2.')
    preflight()
    n1 = valid_ip(args.n1_ip)
    vxlan('n2br', 'vxlan-n1', n1, 100)
    vxlan('n3br', 'vxlan3-n1', n1, 200)
    log('Túneis da N2 configurados. Não aplique túneis adicionais N2↔N3.')


def overlay(name, resources, node, *, extras='', patches=None):
    folder = OV / name
    patches = patches or []
    text = f'''resources:\n  - ../../free5gc-k8s/{resources}\npatches:\n  - target: {{kind: Deployment}}\n    patch: |-\n      - op: add\n        path: /spec/template/spec/nodeSelector\n        value: {{{'free5gc-node: "true"' if node == 'n1' else 'kubernetes.io/hostname: '+node}}}\n'''
    if node == 'n1':
        text += '''  - target: {kind: StatefulSet}\n    patch: |-\n      - op: add\n        path: /spec/template/spec/nodeSelector\n        value: {free5gc-node: "true"}\n'''
    for path in patches:
        text += f'  - path: {path}\n'
    if extras:
        text += extras
    write(folder / 'kustomization.yaml', text)
    return folder


def setup_upf_patches():
    folder = OV / 'free5gc'
    for cm, sub, prefix, dest, via in (
        ('upf-configmap', 'upf1-wrapper-patch.yaml', '10.1.0.0/16', '10.2.0.0/16', '10.10.3.2'),
        ('upf2-configmap', 'upf2-wrapper-patch.yaml', '10.2.0.0/16', '10.1.0.0/16', '10.10.3.1')):
        write(folder / sub, f'''apiVersion: v1
kind: ConfigMap
metadata:
  name: {cm}
data:
  wrapper.sh: |
    #!/bin/bash
    set -e
    iptables -C FORWARD -j ACCEPT 2>/dev/null || iptables -A FORWARD -j ACCEPT
    iptables -t nat -C POSTROUTING -s {prefix} -o eth0 -j MASQUERADE 2>/dev/null || iptables -t nat -A POSTROUTING -s {prefix} -o eth0 -j MASQUERADE
    ip route replace {dest} via {via} dev n3
    exec /free5gc/upf --config /free5gc/config/upfcfg.yaml
''')


def generate_ue_patches(name, video_image=LOCAL_VIDEO_IMAGE):
    guarded(re.fullmatch(r"[A-Za-z0-9./_:@-]+", video_image), "Referência de imagem inválida.")
    folder = OV / name
    dest = '10.2.0.0/16' if name.endswith('ue1') else '10.1.0.0/16'
    keeper_script = (ROOT / 'scripts/route-keeper.sh').read_text()
    script_lines = '\n'.join('              ' + line for line in keeper_script.rstrip().splitlines())
    containers = ''
    if name.endswith('ue1'):
        siege_cmd = (ROOT / 'scripts/run-siege.sh').read_text()
        siege_lines = '\n'.join('              ' + line for line in siege_cmd.rstrip().splitlines())
        containers = f'''        - name: siege
          image: alpine:3.21
          command: ["/bin/sh", "-ec"]
          args:
            - |
{siege_lines}
          resources:
            requests: {{cpu: 50m, memory: 64Mi}}
            limits: {{cpu: 500m, memory: 256Mi}}
'''
    else:
        containers = '''        - name: nginx
          image: nginx:alpine
          ports:
            - {containerPort: 80, name: http, protocol: TCP}
          resources:
            requests: {cpu: 50m, memory: 64Mi}
            limits: {cpu: 250m, memory: 256Mi}
'''
    # Aplicações multimídia no mesmo namespace de rede dos UEs.
    if name.endswith('ue1'):
        pull = 'Never' if video_image == LOCAL_VIDEO_IMAGE else 'IfNotPresent'
        containers += f'''        - name: gstreamer
          image: {video_image}
          imagePullPolicy: {pull}
          command: ["sleep", "infinity"]
          resources:
            requests: {{cpu: 100m, memory: 128Mi}}
            limits: {{cpu: 750m, memory: 512Mi}}
'''
    else:
        containers += '''        - name: mediamtx
          image: bluenviron/mediamtx:1.22.1
          imagePullPolicy: IfNotPresent
          ports:
            - {containerPort: 8554, name: rtsp, protocol: TCP}
          env:
            - {name: MTX_RTSPTRANSPORTS, value: "tcp"}
            - {name: MTX_RTMP, value: "no"}
            - {name: MTX_HLS, value: "no"}
            - {name: MTX_WEBRTC, value: "no"}
            - {name: MTX_SRT, value: "no"}
            - {name: MTX_MOQ, value: "no"}
          resources:
            requests: {cpu: 100m, memory: 128Mi}
            limits: {cpu: 500m, memory: 512Mi}
        - name: ffmpeg
          image: bluenviron/mediamtx:1.22.1-ffmpeg
          imagePullPolicy: IfNotPresent
          command: ["ffmpeg"]
          args: ["-re", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "500k", "-an", "-f", "rtsp", "-rtsp_transport", "tcp", "rtsp://127.0.0.1:8554/live"]
          resources:
            requests: {cpu: 100m, memory: 128Mi}
            limits: {cpu: 750m, memory: 512Mi}
'''
    write(folder / 'services-patch.yaml', f'''apiVersion: apps/v1
kind: Deployment
metadata:
  name: {name}
spec:
  template:
    spec:
      containers:
{containers}        - name: route-keeper
          image: alpine:3.21
          command: ["/bin/sh", "-ec"]
          args:
            - |
{script_lines}
          env:
            - {{name: DEST_SUBNET, value: "{dest}"}}
          securityContext:
            capabilities:
              add: [NET_ADMIN]
          resources:
            requests: {{cpu: 10m, memory: 32Mi}}
            limits: {{cpu: 100m, memory: 96Mi}}
''')


def apply_kustom(path):
    shell(['kubectl', 'kustomize', str(path)], capture=True)
    shell(['kubectl', 'apply', '-k', str(path), '-n', 'free5gc'])


def deployment_ready(name, timeout=600):
    shell(['kubectl', 'rollout', 'status', 'deployment/' + name, '-n', 'free5gc',
           '--timeout=' + str(timeout) + 's'])


def run_pdu(ue):
    def check():
        p = subprocess.run(['kubectl', 'exec', '-n', 'free5gc', 'deployment/' + ue,
                            '-c', 'ue', '--', 'ip', '-4', '-o', 'addr', 'show', 'dev', 'uesimtun0'],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        return bool(p.returncode == 0 and 'inet ' in p.stdout)
    wait_until(f'PDU {ue} e interface uesimtun0', check, timeout=360)


def ue_ip(name):
    out = query('kubectl', 'exec', 'deploy/' + name, '-n', 'free5gc', '-c', 'ue', '--',
                'ip', '-4', '-o', 'addr', 'show', 'dev', 'uesimtun0')
    m = re.search(r'\binet (\d+\.\d+\.\d+\.\d+)/', out)
    guarded(m, f'UE sem IPv4 na uesimtun0: {name}')
    return m.group(1)


def check_route(ue, ip):
    def check():
        p = subprocess.run(['kubectl', 'exec', '-n', 'free5gc', 'deploy/' + ue,
                            '-c', 'route-keeper', '--', 'ip', 'route', 'get', ip],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        return p.returncode == 0 and 'dev uesimtun0' in p.stdout
    wait_until(f'Rota de {ue} até {ip} via uesimtun0', check, timeout=120)


def resolve_profiles(path):
    """Mantém material de autenticação fora do repositório Git."""
    path = Path(path)
    if path.is_file():
        return str(path)
    guarded(path == ROOT/'config/subscribers.local.json', f'Arquivo de perfis não encontrado: {path}')
    items = json.loads((ROOT/'config/subscribers.example.json').read_text())
    def scalar(text, field):
        # Formato de escalares simples usado pelos YAMLs de UE do upstream.
        match = re.search(r"(?m)^" + re.escape(field) + r"\s*:\s*['\"]?([^\s'\"]+)", text)
        guarded(match, f'Campo {field} ausente em YAML do UE; forneça perfil local manualmente.')
        return match.group(1)
    for index,item in enumerate(items,1):
        ue = f'ue{index}'
        cfg = UPSTREAM_5G/'ueransim'/'ueransim-ue'/ue/f'{ue}.yaml'
        guarded(cfg.is_file(), f'Configuração {cfg} não encontrada; clone o upstream ou use --profiles.')
        raw = cfg.read_text()
        guarded(scalar(raw,'opType').upper()=='OPC','Perfil automático requer OPc.')
        guarded(scalar(raw,'supi')==item['supi'] and scalar(raw,'mcc')+scalar(raw,'mnc')==item['plmn'],
                'Identidade do YAML não coincide com o perfil experimental.')
        item['key'],item['opc']=scalar(raw,'key'),scalar(raw,'op')
        guarded(all(re.fullmatch(r'[0-9a-fA-F]{32}',item[k]) for k in ('key','opc')),
                'Material de autenticação inválido no YAML local.')
    # Criação exclusiva com modo 600; não sobrescreve perfil existente.
    with open(path, 'x', opener=lambda name,flags: os.open(name,flags,0o600)) as f:
        json.dump(items,f,indent=2); f.write('\n')
    log('Perfil privado criado a partir dos YAMLs locais dos UEs (não versionar).')
    return str(path)


def deploy(args):
    n1 = preflight()
    guarded(Path('/etc/kubernetes/admin.conf').exists(), 'Execute n1-init na N1 primeiro.')
    existing = subprocess.run(['kubectl', 'get', 'deployment/ueransim-ue1', '-n', 'free5gc'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    guarded(existing.returncode != 0 or args.allow_existing,
            'Já existe um UE1 implantado: bloqueado para preservar o cluster funcional. Use --allow-existing apenas após conferir o diff e backups.')
    vals = wait_workers()
    guarded(vals['n1'] == n1, 'N1 com endereço novo e cluster antigo; não prossiga.')
    n1_tunnels(vals)
    log('N2 precisa dos túneis N2↔N1 criados com worker-tunnels (veja README).')
    clone_repo(UPSTREAM_5G, 'https://github.com/niloysh/free5gc-k8s.git')
    shell(['kubectl', 'label', 'node', 'n1', 'free5gc-node=true', '--overwrite'])
    overlay('mongodb', 'mongodb', 'n1', extras='images:\n  - name: bitnami/mongodb\n    newName: docker.io/bitnamilegacy/mongodb\n    newTag: 4.4.5\n')
    overlay('free5gc', 'free5gc', 'n1', patches=['upf1-wrapper-patch.yaml', 'upf2-wrapper-patch.yaml'])
    setup_upf_patches()
    overlay('free5gc-webui', 'free5gc-webui', 'n1')
    overlay('ueransim-gnb', 'ueransim/ueransim-gnb', 'n2')
    for u, path, node in [('ue1','ueransim/ueransim-ue/ue1','n2'),('ue2','ueransim/ueransim-ue/ue2','n3')]:
        name = 'ueransim-' + u
        overlay(name, path, node, patches=['services-patch.yaml'])
        generate_ue_patches(name, args.video_image)
    if not query('kubectl', 'get', 'ns', 'free5gc', '--ignore-not-found', '-o', 'name'):
        shell(['kubectl', 'create', 'namespace', 'free5gc'])
    apply_kustom(OV / 'mongodb')
    shell(['kubectl', 'rollout', 'status', 'statefulset/mongodb', '-n', 'free5gc', '--timeout=900s'])
    shell(['kubectl', 'apply', '-k', str(UPSTREAM_5G / 'networks5g'), '-n', 'free5gc'])
    if 'gtp5g' not in query('lsmod'):
        shell(['./install-gtp5g.sh'], cwd=UPSTREAM_5G / 'bin')
    guarded('gtp5g' in query('lsmod'), 'gtp5g não carregou')
    apply_kustom(OV / 'free5gc')
    for name in ('free5gc-amf', 'free5gc-smf', 'free5gc-smf2', 'free5gc-upf', 'free5gc-upf2', 'free5gc-nrf'):
        deployment_ready(name, timeout=900)
    apply_kustom(OV / 'free5gc-webui')
    deployment_ready('free5gc-webui', timeout=600)
    if args.provision:
        shell([sys.executable, str(ROOT / 'scripts/subscribers.py'), '--profiles', resolve_profiles(args.profiles)])
    else:
        log('CADASTRO ASSINANTES PENDENTE. Rode ./lab.sh subscribers antes de implantar gNB/UEs.')
        return
    apply_kustom(OV / 'ueransim-gnb')
    deployment_ready('ueransim-gnb')
    wait_until('NG Setup no gNB',
               lambda: 'NG Setup procedure is successful' in query('kubectl', 'logs',
                        '-n', 'free5gc', 'deployment/ueransim-gnb', '--tail=120'), timeout=240)
    for u in ('ueransim-ue1', 'ueransim-ue2'):
        apply_kustom(OV / u)
        deployment_ready(u, timeout=900)
        run_pdu(u)
    test_end_to_end()
    wait_until('MediaMTX anuncia stream live disponível',
               lambda: 'stream is available and online' in query(
                   'kubectl','logs','-n','free5gc','deployment/ueransim-ue2','-c','mediamtx','--tail=100'),
               timeout=120)
    video_test(30)
    log('Implantação funcional concluída. Se aparecerem falhas de readiness, examine logs e retome o estágio.')


def test_end_to_end():
    a = ue_ip('ueransim-ue1')
    b = ue_ip('ueransim-ue2')
    log(f'IPs de sessão PDU atuais: UE1={a}, UE2={b}')
    check_route('ueransim-ue1', b)
    check_route('ueransim-ue2', a)
    for u, target in [('ueransim-ue1', b), ('ueransim-ue2', a)]:
        shell(['kubectl', 'exec', 'deploy/' + u, '-n', 'free5gc', '-c', 'ue', '--',
               'ping', '-I', 'uesimtun0', '-c', '3', '-W', '2', target])
    for u in ('ueransim-ue1', 'ueransim-ue2'):
        shell(['kubectl', 'exec', 'deploy/' + u, '-n', 'free5gc', '-c', 'ue', '--',
               'ping', '-I', 'uesimtun0', '-c', '2', '-W', '2', '8.8.8.8'])
    wait_until('NGINX HTTP 200 via UE1',
               lambda: '200' in query('kubectl', 'exec', '-n', 'free5gc', 'deploy/ueransim-ue1',
                                      '-c', 'siege', '--', 'curl', '--silent', '--output', '/dev/null',
                                      '--write-out', '%{http_code}', '--connect-timeout', '4', f'http://{b}/'), timeout=120)
    log('HTTP 200 pela rota 5G confirmado. Siege: ./lab.sh benchmark')


def video_test(seconds):
    guarded(10 <= seconds <= 600, 'Duração de teste de vídeo: 10 a 600 segundos.')
    run_pdu('ueransim-ue1')
    run_pdu('ueransim-ue2')
    a = ue_ip('ueransim-ue1')
    b = ue_ip('ueransim-ue2')
    # Não modifica a rede. Verifica a rota realmente usada pelo cliente.
    def verify():
        out = query('kubectl','exec','-n','free5gc','deployment/ueransim-ue1',
                    '-c','gstreamer','--','ip','route','get',b)
        return 'dev uesimtun0' in out and f'src {a}' in out
    wait_until('Rota do GStreamer pela sessão PDU', verify, timeout=90)
    ret = query('kubectl','exec','-n','free5gc','deployment/ueransim-ue2',
                '-c','ue','--','ip','route','get',a,'from',b)
    guarded('dev uesimtun0' in ret, 'Rota de retorno do UE2 incorreta.')
    # O teste de recepção é a prova funcional; não depender de logs antigos.
    name = datetime.datetime.now(datetime.timezone.utc).strftime('video-%Y%m%dT%H%M%S-%fZ')
    out = RESULTS / name
    shell([sys.executable, str(ROOT/'scripts/video_test.py'),
           '--source',a,'--dest',b,'--seconds',str(seconds),'--output',str(out)],
           timeout=seconds+60)
    logs = query('kubectl','logs','-n','free5gc','deployment/ueransim-ue2','-c','mediamtx','--tail=30')
    write(out/'mediamtx.log',logs+'\n')
    log('Teste de vídeo concluído. Resultados em '+str(out))
    return out


def video_series(args):
    """Série preliminar somente de vídeo legítimo, sem reset ou mudanças no core."""
    guarded(1 <= args.runs <= 10, 'Escolha de 1 a 10 repetições.')
    guarded(10 <= args.seconds <= 600, 'Duração de teste de vídeo: 10 a 600 segundos.')
    guarded(0 <= args.pause <= 300, 'Pausa entre testes: 0 a 300 segundos.')
    series = RESULTS / datetime.datetime.now(datetime.timezone.utc).strftime('series-%Y%m%dT%H%M%S-%fZ.json')
    manifest = dict(scope='serie preliminar de streaming, sem cenários adicionais', runs=args.runs,
                    seconds=args.seconds, pause=args.pause, completed=[], status='running')
    series.parent.mkdir(parents=True, exist_ok=True)
    try:
        for i in range(args.runs):
            log(f'Repetição de streaming {i+1}/{args.runs}')
            manifest['completed'].append(str(video_test(args.seconds).relative_to(ROOT)))
            write(series, json.dumps(manifest,indent=2,ensure_ascii=False)+'\n')
            if i+1 < args.runs:
                time.sleep(args.pause)
        manifest['status']='complete'
    except BaseException:
        manifest['status']='interrupted_or_failed'
        raise
    finally:
        write(series, json.dumps(manifest,indent=2,ensure_ascii=False)+'\n')
        log(f'Índice da série em {series}')


def benchmark(args):
    b = ue_ip('ueransim-ue2')
    check_route('ueransim-ue1', b)
    guarded(1 <= args.concurrency <= 100, 'Limite preventivo: concorrência de 1 a 100 na primeira versão.')
    guarded(5 <= args.seconds <= 120, 'Limite preventivo: duração 5 a 120 segundos.')
    shell(['kubectl', 'exec', '-n', 'free5gc', 'deployment/ueransim-ue1', '-c', 'siege', '--',
           'siege', '-b', '-c', str(args.concurrency), '-t', f'{args.seconds}S', f'http://{b}/'])


def status():
    log('IP local da enp7s0: ' + get_ip())
    for args in ([ 'kubectl','get','nodes','-o','wide'],
                 ['kubectl','get','pods','-n','free5gc','-o','wide']):
        shell(args, check=False)


def recover():
    current = preflight()
    guarded(Path('/etc/kubernetes/admin.conf').exists(), 'Sem kubeadm no nó atual.')
    actual = ip_node('n1')
    guarded(current == actual, f'N1 mudou de {actual} para {current}: NÃO atualizar control-plane automaticamente. ' 
            'Ajuste atribuição original dos IPs da FABRIC ou crie cluster novo.')
    vals = wait_workers()
    n1_tunnels(vals)
    log('Confirme túneis em N2; veja README. Nenhuma sessão PDU foi reiniciada por este comando.')


def main():
    p = argparse.ArgumentParser(description='Automação experimental Free5GC sobre FABRIC (somente laboratório).')
    sub = p.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('n1-init', help='Instala o control-plane N1 e gera token de join')
    a.add_argument('--n2-ip', help='IP de dados atual N2, opcional')
    a.add_argument('--n3-ip', help='IP de dados atual N3, opcional')
    a = sub.add_parser('worker-init', help='Prepara worker N2/N3; join manual depois')
    a.add_argument('--node', choices=['n2', 'n3'], required=True)
    a.add_argument('--skip-video-image', action='store_true', help='Ignora preparação local GStreamer na N2 (se optar por imagem em registro)')
    a = sub.add_parser('worker-tunnels', help='Executar na N2 após join')
    a.add_argument('--n1-ip', required=True)
    a = sub.add_parser('deploy', help='Instala core, assinantes, UEs, NGINX, Siege e streaming')
    a.add_argument('--video-image', default=LOCAL_VIDEO_IMAGE, help='Imagem GStreamer local ou imagem compatible em registro')
    a.add_argument('--provision', action='store_true', help='Autoriza cadastro via API WebUI')
    a.add_argument('--allow-existing', action='store_true', help='Permite alterar deployments já instalados (cautela)')
    a.add_argument('--profiles', default=str(ROOT / 'config/subscribers.local.json'))
    a = sub.add_parser('subscribers', help='Cadastrar assinantes via WebUI API sem navegador')
    a.add_argument('--profiles', default=str(ROOT / 'config/subscribers.local.json'))
    a = sub.add_parser('benchmark', help='Siege sobre HTTP autorizado no laboratório')
    a.add_argument('--concurrency', type=int, default=5)
    a.add_argument('--seconds', type=int, default=30)
    a = sub.add_parser('prepare-video-image', help='Prepara a imagem local de vídeo na N2')
    a.add_argument('--rebuild', action='store_true', help='Reconstrói a imagem deliberadamente')
    a = sub.add_parser('video-test', help='Valida recepção e grava métricas preliminares (sem reiniciar pods)')
    a.add_argument('--seconds', type=int, default=30)
    a = sub.add_parser('video-series', help='Repete somente o teste legítimo de vídeo, sem reiniciar o laboratório')
    a.add_argument('--runs', type=int, default=10)
    a.add_argument('--seconds', type=int, default=600)
    a.add_argument('--pause', type=int, default=60)
    sub.add_parser('status')
    sub.add_parser('recover')
    args = p.parse_args()
    if args.cmd == 'n1-init':
        init_n1(args)
    elif args.cmd == 'worker-init':
        init_worker(args)
    elif args.cmd == 'worker-tunnels':
        worker_tunnels(args)
    elif args.cmd == 'deploy':
        deploy(args)
    elif args.cmd == 'subscribers':
        shell([sys.executable, str(ROOT / 'scripts/subscribers.py'), '--profiles', resolve_profiles(args.profiles)])
    elif args.cmd == 'benchmark':
        benchmark(args)
    elif args.cmd == 'prepare-video-image':
        prepare_video_image(args.rebuild)
    elif args.cmd == 'video-test':
        video_test(args.seconds)
    elif args.cmd == 'video-series':
        video_series(args)
    elif args.cmd == 'status':
        status()
    elif args.cmd == 'recover':
        recover()

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        log('Interrompido sem executar limpeza destrutiva.')
        sys.exit(130)
    except Exception as exc:
        log(f'ERRO: {exc}')
        sys.exit(1)
