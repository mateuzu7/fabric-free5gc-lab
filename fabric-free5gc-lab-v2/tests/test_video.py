"""Testes locais dos campos de FPS, RTP e do comando de diagnóstico."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from video_test import fps_record, rtp_records, command

def test_parsers():
    line = 'last-message = rendered: 876, dropped: 0, current: 30.00, average: 29.85'
    assert fps_record(line) == {'frames_rendered':876,'frames_dropped':0,'fps_current':30.0,'fps_average':29.85}
    assert fps_record('EOS') is None
    line = r'''application/x-rtp-source-stats\,\ internal\=\(boolean\)false\,\ is-sender\=\(boolean\)true\,\ ssrc\=\(uint\)42\,\ clock-rate\=\(int\)90000\,\ packets-received\=\(guint64\)1661\,\ packets-lost\=\(int\)-1\,\ bitrate\=\(guint64\)512521\,\ jitter\=\(uint\)18\; application/x-rtp-source-stats\,\ internal\=\(boolean\)true\,\ is-sender\=\(boolean\)false'''
    rows = rtp_records(line)
    assert len(rows) == 1, rows
    assert rows[0]['jitter_ms'] == 0.2
    assert rows[0]['packets_lost_raw'] == -1
    assert rows[0]['bitrate_bps'] == 512521
    assert 'protocols=tcp' in command('10.2.0.4',30)
    assert 'location=rtsp://10.2.0.4:8554/live' in command('10.2.0.4',30)

if __name__ == '__main__':
    test_parsers()
    print('TESTE PASSOU: parser FPS/RTP e pipeline')
