#!/usr/bin/env python3
"""Teste de recepção de vídeo legítimo e exportação preliminar de logs.
Não é um coletor final instrumentado nem executa outros tipos de tráfego.
"""
import argparse
import csv
import datetime
import ipaddress
import json
import pathlib
import re
import subprocess
import threading
import time

FPS_RE = re.compile(r"rendered:\s*(\d+),\s*dropped:\s*(\d+),\s*current:\s*([\d.]+),\s*average:\s*([\d.]+)")
FIELDS_RE = re.compile(r"([\w-]+)=\([^)]+\)(-?\d+|true|false)")

def fps_record(line):
    m = FPS_RE.search(line)
    if not m:
        return None
    a, b, c, d = m.groups()
    return dict(frames_rendered=int(a), frames_dropped=int(b),
                fps_current=float(c), fps_average=float(d))

def rtp_records(line):
    """Os GValues em gst-launch -v são escapados; selecionar somente fontes remotas emissoras."""
    if 'application/x-rtp-source-stats' not in line:
        return []
    records = []
    for part in line.replace('\\', '').split('application/x-rtp-source-stats')[1:]:
        d = dict(FIELDS_RE.findall(part))
        if d.get('internal') != 'false' or d.get('is-sender') != 'true':
            continue
        fields = {'ssrc': 'ssrc', 'clock-rate': 'clock_rate',
                  'octets-received': 'payload_bytes', 'bytes-received': 'reported_bytes',
                  'packets-received': 'packets_received', 'packets-lost': 'packets_lost_raw',
                  'bitrate': 'bitrate_bps', 'jitter': 'jitter_rtp_units'}
        row = {out: int(d[k]) for k, out in fields.items() if k in d}
        if row.get('clock_rate', 0) > 0 and 'jitter_rtp_units' in row:
            row['jitter_ms'] = round(row['jitter_rtp_units'] * 1000 / row['clock_rate'], 6)
        records.append(row)
    return records

def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def command(dest, seconds):
    return ['kubectl','exec','-n','free5gc','deployment/ueransim-ue1','-c','gstreamer','--',
            'timeout','-k','5s','-s','INT',f'{seconds}s','gst-launch-1.0','-v',
            'rtspsrc',f'location=rtsp://{dest}:8554/live','protocols=tcp','latency=200',
            '!', 'rtph264depay','!','h264parse','!','avdec_h264','!',
            'fpsdisplaysink','video-sink=fakesink','text-overlay=false','sync=true','fps-update-interval=1000']

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', required=True)
    ap.add_argument('--dest', required=True)
    ap.add_argument('--seconds', type=int, default=30)
    ap.add_argument('--output', type=pathlib.Path, required=True)
    a = ap.parse_args()
    source = ipaddress.IPv4Address(a.source)
    dest = ipaddress.IPv4Address(a.dest)
    if source not in ipaddress.IPv4Network('10.1.0.0/16') or dest not in ipaddress.IPv4Network('10.2.0.0/16'):
        ap.error('IPs fora das redes UE1 e UE2 do laboratório.')
    if not 10 <= a.seconds <= 600:
        ap.error('Duração de teste: 10 a 600 segundos.')
    out = a.output
    out.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    meta = dict(start_utc=utc(), source=str(source), dest=str(dest), seconds_requested=a.seconds,
                codec='H264', nominal_fps=30, resolution='640x360', transport='RTSP/TCP',
                buffer_ms=200, timestamp_method='hora UTC de recepção da linha na N1, não do pipeline',
                scope='teste preliminar de streaming legítimo')
    fps_fields = ['timestamp_utc','elapsed_s','frames_rendered','frames_dropped','fps_current','fps_average']
    rtp_fields = ['timestamp_utc','elapsed_s','ssrc','clock_rate','payload_bytes','reported_bytes',
                  'packets_received','packets_lost_raw','bitrate_bps','jitter_rtp_units','jitter_ms']
    count = 0
    last = {}
    rtp_count = 0
    warnings = 0
    errors = 0
    rc = None
    killed = False
    try:
        with (out/'gstreamer.log').open('w') as raw, (out/'fps.csv').open('w',newline='') as f, (out/'rtp.csv').open('w',newline='') as r:
            fw, rw = csv.DictWriter(f,fieldnames=fps_fields), csv.DictWriter(r,fieldnames=rtp_fields)
            fw.writeheader(); rw.writeheader()
            proc = subprocess.Popen(command(dest,a.seconds), stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, bufsize=1)
            def stop():
                nonlocal killed
                if proc.poll() is None:
                    killed = True
                    proc.kill()
            timer = threading.Timer(a.seconds+40, stop)
            timer.daemon = True
            timer.start()
            try:
                for line in proc.stdout:
                    elapsed = round(time.monotonic()-start,6)
                    stamp = dict(timestamp_utc=utc(),elapsed_s=elapsed)
                    raw.write(line)
                    rec = fps_record(line)
                    if rec is not None:
                        fw.writerow({**stamp,**rec})
                        f.flush()
                        last = rec
                        count += 1
                        print('FPS: '+str(rec), flush=True)
                    for row in rtp_records(line):
                        rw.writerow({**stamp,**row})
                        rtp_count += 1
                        r.flush()
                    if re.search(r'(^|\b)(ERROR|WARNING):',line):
                        print(line.rstrip(),flush=True)
                        if 'ERROR:' in line:
                            errors += 1
                        else:
                            warnings += 1
                rc = proc.wait()
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    finally:
        meta.update(end_utc=utc(),elapsed_wall_s=round(time.monotonic()-start,3),exit_code=rc,
                    host_timeout=killed,fps_samples=count,rtp_samples=rtp_count,last_fps=last,warnings=warnings,errors=errors)
        meta['preliminary_pass'] = bool(rc == 124 and not killed and errors == 0 and last.get('frames_rendered',0)>0 and rtp_count>0)
        (out/'metadata.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n')
    print(f'Resultados: {out}',flush=True)
    if not meta['preliminary_pass']:
        raise SystemExit('Recepção preliminar não validada; examine os logs (não há reinício automático).')
    print('Recepção preliminar validada. Código 124 esperado por timeout.')
if __name__ == '__main__':
    main()
