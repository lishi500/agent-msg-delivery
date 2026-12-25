#!/usr/bin/env python3
"""Minimal MCP App: no inbox, credentials, network, Auto, or model messages."""
import json
import sys

URI = 'ui://agent-msg-sandbox-resume-probe/v1/index.html'
MIME = 'text/html;profile=mcp-app'
HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>Sandbox resume probe</title></head>
<body><h2>Sandbox resume probe</h2><p id="status">HTML loaded; starting App handshake.</p>
<p>This probe does not read messages, run Auto, or send anything to the model.</p>
<p id="health">Host pings: 0</p><script>
(()=>{'use strict';const parent=window.parent;let boundOrigin,pings=0;
const status=document.getElementById('status'),health=document.getElementById('health');
window.addEventListener('message',event=>{
 if(event.source!==parent||(boundOrigin!==undefined&&event.origin!==boundOrigin))return;
 const m=event.data;if(!m||m.jsonrpc!=='2.0')return;
 if(m.method==='ping'&&(typeof m.id==='number'||typeof m.id==='string')){
  pings++;health.textContent='Host pings: '+pings;parent.postMessage({jsonrpc:'2.0',id:m.id,result:{}},'*');return;}
 if(m.method==='ui/resource-teardown'&&'id' in m){parent.postMessage({jsonrpc:'2.0',id:m.id,result:{}},'*');return;}
 if(m.id===1&&!m.method){if(m.error){status.textContent='App handshake rejected';return;}
  boundOrigin=event.origin;status.textContent='App handshake ready at '+new Date().toISOString();
  parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/initialized'},'*');}
});
parent.postMessage({jsonrpc:'2.0',id:1,method:'ui/initialize',params:{protocolVersion:'2026-01-26',appInfo:{name:'Sandbox resume probe',version:'0.1.0'},appCapabilities:{availableDisplayModes:['inline','fullscreen','pip']}}},'*');
})();</script></body></html>'''


def main():
    ready = False
    ui = False
    for line in sys.stdin:
        request = None
        try:
            if len(line.encode()) > 65536:
                raise ValueError('Request too large')
            request = json.loads(line)
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                raise ValueError('Invalid request')
            if 'id' not in request:
                continue
            method = request.get('method')
            args = request.get('params') or {}
            if not isinstance(args, dict):
                raise ValueError('Invalid parameters')
            if method == 'initialize':
                caps = args.get('capabilities') or {}
                types = caps.get('extensions', {}).get('io.modelcontextprotocol/ui', {}).get('mimeTypes', [])
                ui = MIME in types if isinstance(types, list) else False
                ready = True
                result = {'protocolVersion': args.get('protocolVersion') or '2025-11-25',
                          'serverInfo': {'name': 'agent-msg-sandbox-resume-probe', 'version': '0.1.0'},
                          'capabilities': {'tools': {}, **({'resources': {}, 'extensions': {'io.modelcontextprotocol/ui': {'mimeTypes': [MIME]}}} if ui else {})}}
            elif method == 'ping':
                result = {}
            elif not ready:
                raise ValueError('Initialize first')
            elif method == 'tools/list':
                tool = {'name': 'sandbox_probe_open', 'description': 'Open a minimal diagnostic App. Does not access any messages or send to the model.',
                        'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
                        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
                if ui:
                    tool['_meta'] = {'ui': {'resourceUri': URI}}
                result = {'tools': [tool]}
            elif method == 'tools/call' and args.get('name') == 'sandbox_probe_open' and not args.get('arguments'):
                result = {'content': [{'type': 'text', 'text': 'Opening diagnostic App.' if ui else 'Host did not negotiate MCP Apps; no native diagnostic view.'}]}
            elif method == 'resources/list' and ui:
                result = {'resources': [{'uri': URI, 'name': 'Sandbox resume probe', 'mimeType': MIME}]}
            elif method == 'resources/templates/list' and ui:
                result = {'resourceTemplates': []}
            elif method == 'resources/read' and ui and args.get('uri') == URI:
                result = {'contents': [{'uri': URI, 'mimeType': MIME, 'text': HTML,
                          '_meta': {'ui': {'prefersBorder': True, 'csp': {'connectDomains': [], 'resourceDomains': [], 'frameDomains': []}}}}]}
            else:
                raise ValueError('Unsupported method or resource')
            response = {'jsonrpc': '2.0', 'id': request['id'], 'result': result}
        except Exception:
            response = {'jsonrpc': '2.0', 'id': request.get('id') if isinstance(request, dict) else None,
                        'error': {'code': -32602, 'message': 'Invalid diagnostic request'}}
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + '\n')
        sys.stdout.flush()


if __name__ == '__main__':
    main()
