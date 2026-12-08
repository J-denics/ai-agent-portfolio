"""Explicit live integration check; requires network and a running local app."""
import argparse
import json
import urllib.request
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser()
parser.add_argument('--chat', action='store_true')
args = parser.parse_args()
base = 'http://127.0.0.1:8765'
for symbol in ['KOSPI', 'KOSDAQ', '005930']:
    with urllib.request.urlopen(base + '/api/market?symbol=' + symbol, timeout=25) as r:
        result = json.load(r)
    url = 'https://fchart.stock.naver.com/sise.nhn?timeframe=day&count=3&requestType=0&symbol=' + symbol
    with urllib.request.urlopen(url, timeout=20) as r:
        chart = ET.fromstring(r.read().decode('euc-kr')).find('chartdata')
    print(json.dumps({'symbol': symbol, 'as_of': result['as_of'], 'close': result['metrics']['close'],
                      'source_attributes': chart.attrib}, ensure_ascii=False), flush=True)
if args.chat:
    with urllib.request.urlopen(base+'/api/status', timeout=5) as r:
        status = json.load(r)
    if not status['models']:
        raise RuntimeError('No local models installed')
    question = '삼성전자 최근 흐름을 5문장으로 분석해 줘. 기준일과 RSI를 포함해 줘.'
    request = urllib.request.Request(base+'/api/chat',
        data=json.dumps({'question':question, 'model':status['default_model'] if status['default_model'] in status['models'] else status['models'][0]}).encode(),
        headers={'Content-Type':'application/json','X-Session-Token':status['token']})
    answer, done = '', False
    with urllib.request.urlopen(request, timeout=240) as response:
        for line in response:
            item=json.loads(line)
            if item['type']=='token': answer += item['text']
            elif item['type']=='done': done=True
            elif item['type']=='error': raise RuntimeError(item['text'])
            elif item['type']=='warning': raise RuntimeError(item['text'])
    if not done or not answer.strip(): raise RuntimeError('No completed answer')
    print(answer)
