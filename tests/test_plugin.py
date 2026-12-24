"""Check the actual stdio server in a temporary runtime with sharing off."""
import json
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'plugins' / 'skydive'


class Package(unittest.TestCase):
    def test_discovery_and_off(self):
        portable = json.loads((ROOT / 'mcp.json').read_text())['mcpServers']['skydive']
        legacy = json.loads((ROOT / '.mcp.json').read_text())['mcpServers']['skydive']
        self.assertEqual(portable, {'type':'stdio', **{k:v for k,v in legacy.items() if k != 'env_vars'}})
        self.assertEqual(set(legacy['env_vars']), {
            'XDG_RUNTIME_DIR', 'WAYLAND_DISPLAY', 'DISPLAY', 'XDG_SESSION_TYPE',
            'XDG_CURRENT_DESKTOP', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_SESSION_DESKTOP'})
        requests = [
            ('initialize', {'protocolVersion':'2025-06-18','clientInfo':{'name':'test','version':'1'},'capabilities':{}}),
            ('tools/list', {}),
            ('tools/call', {'name':'skydive_status'}),
            ('resources/read', {'uri':'ui://skydive/panel.html'}),
            ('tools/call', {'name':'skydive_view'}),
            ('tools/call', {'name':'skydive_act','arguments': {'command':'enter'}})]
        lines = [json.dumps({'jsonrpc':'2.0', 'id':i, 'method':method, 'params':params})
                 for i,(method,params) in enumerate(requests)]
        with tempfile.TemporaryDirectory() as private:
            args = [s.replace('${PLUGIN_ROOT}',str(ROOT)) for s in legacy['args']]
            result = subprocess.run([legacy['command'], *args], cwd=ROOT, check=True,
                                     input='\n'.join(lines)+'\n', text=True, capture_output=True,
                                     env={'XDG_RUNTIME_DIR':private, 'HOME':private, 'PATH':os.environ['PATH']},
                                     timeout=8)
        data = [json.loads(line)['result'] for line in result.stdout.splitlines()]
        self.assertEqual(len(data[1]['tools']), 5)
        self.assertIn('off', data[2]['content'][0]['text'])
        self.assertIn('ui/initialize',data[3]['contents'][0]['text'])
        self.assertTrue(data[4]['isError'] and data[5]['isError'])

    def test_repository_connection_script(self):
        directory = ROOT.parents[1]
        verify = subprocess.run([sys.executable, "-B", "check_plugin.py"], cwd=directory,
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertIn("5 tools", verify.stdout)
        self.assertIn("Sharing is off", verify.stdout)
