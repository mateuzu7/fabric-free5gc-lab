#!/usr/bin/env python3
"""Provisionamento idempotente no WebUI API; sem MongoDB write direto."""
import argparse, copy, getpass, json, os, pathlib, re, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]


def api(method, uri, body=None, token=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Token"] = token
    request = urllib.request.Request(f"http://127.0.0.1:35000{uri}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = resp.read().decode()
            return resp.status, (json.loads(data) if data else None)
    except urllib.error.HTTPError as exc:
        content = exc.read().decode(errors="replace")
        try:
            parsed = json.loads(content)
        except ValueError:
            parsed = content[:400]
        return exc.code, parsed


def build_profile(sample, item):
    """Adapta a amostra da versão instalada, evitando JSON estático de outra versão."""
    p = copy.deepcopy(sample)
    supi, plmn, sst, sd, dnn = item['supi'], item['plmn'], item['sst'], item['sd'], item['dnn']
    if not (supi.startswith('imsi-') and len(sd) == 6 and sst == 1):
        raise RuntimeError('Supi/SST/SD inválidos no preset experimental')
    if not all(re.fullmatch(r'[0-9a-fA-F]{32}', item[k]) for k in ('key','opc')):
        raise RuntimeError('K e OPc precisam ter 32 dígitos hexadecimais')
    p['ueId'], p['plmnID'] = supi, plmn
    auth = p['AuthenticationSubscription']
    auth['authenticationMethod'] = '5G_AKA'
    auth['permanentKey']['permanentKeyValue'] = item['key']
    auth.setdefault('opc', {})['opcValue'] = item['opc']
    auth['opc'].setdefault('encryptionAlgorithm', 0)
    auth['opc'].setdefault('encryptionKey', 0)
    auth.pop('milenage', None)  # escolhemos OPc, não OP
    auth['sequenceNumber'] = '000000000000'
    nssai = {'sst': sst, 'sd': sd}
    access = p['AccessAndMobilitySubscriptionData']
    access.setdefault('nssai', {})['defaultSingleNssais'] = [nssai]
    access['nssai']['singleNssais'] = [nssai]
    template_sm = copy.deepcopy(p['SessionManagementSubscriptionData'][0])
    template_sm['singleNssai'] = nssai
    original_dnns = template_sm['dnnConfigurations']
    template_sm['dnnConfigurations'] = {dnn: copy.deepcopy(next(iter(original_dnns.values())))}
    p['SessionManagementSubscriptionData'] = [template_sm]
    smf_key = f'{sst:02x}{sd.lower()}'
    p['SmfSelectionSubscriptionData']['subscribedSnssaiInfos'] = {smf_key: {'dnnInfos': [{'dnn': dnn}]}}
    pol = p['SmPolicyData']['smPolicySnssaiData']
    pol.clear()
    pol[smf_key] = {'snssai': nssai, 'smPolicyDnnData': {dnn: {'dnn': dnn}}}
    return p


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--profiles', default=str(ROOT / 'config/subscribers.local.json'))
    args = parser.parse_args()
    profiles = json.loads(pathlib.Path(args.profiles).read_text())
    if not profiles:
        raise SystemExit('Nenhum assinante configurado')
    password = os.environ.get('WEBUI_PASSWORD') or getpass.getpass('Senha do WebUI (padrão do testbed: free5gc): ')
    user = os.environ.get('WEBUI_USER', 'admin')
    forward = subprocess.Popen(['kubectl', '-n', 'free5gc', 'port-forward', 'deployment/free5gc-webui', '35000:5000'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for i in range(45):
            if forward.poll() is not None:
                raise RuntimeError('port-forward encerrado inesperadamente')
            try:
                code, body = api('POST', '/api/login', {'username': user, 'password': password}, timeout=2)
                if code == 200:
                    break
                if code == 403:
                    raise RuntimeError('Credenciais do WebUI rejeitadas')
            except (urllib.error.URLError, TimeoutError):
                pass
            time.sleep(2)
        else:
            raise RuntimeError('WebUI não respondeu ao login após 90 segundos')
        token = (body or {}).get('access_token')
        if not token:
            raise RuntimeError(f'Login sem access_token (resposta {code})')
        code, sample = api('GET', '/api/sample', token=token)
        if code != 200 or not isinstance(sample, dict):
            raise RuntimeError(f'API /api/sample não disponível: HTTP {code}, {str(sample)[:200]}')
        for item in profiles:
            path = f"/api/subscriber/{item['supi']}/{item['plmn']}"
            code, result = api('GET', path, token=token)
            if code == 200:
                print(f"[OK] Assinante {item['supi']} já cadastrado. Não alterado.")
                continue
            if code not in (404, 204):
                raise RuntimeError(f"Consulta {item['supi']} HTTP {code}: {str(result)[:200]}")
            profile = build_profile(sample, item)
            code, result = api('POST', path, body=profile, token=token)
            if code not in (200, 201):
                raise RuntimeError(f"Falha no cadastro {item['supi']}: HTTP {code}: {str(result)[:300]}")
            print(f"[OK] Assinante {item['supi']} criado pela API")
    finally:
        forward.terminate()
        try:
            forward.wait(timeout=5)
        except subprocess.TimeoutExpired:
            forward.kill()

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'[ERRO] {exc}', file=sys.stderr)
        sys.exit(1)
