"""Verify plugin discovery and an MCP handshake. No screen read or desktop input."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import select

ROOT = Path(__file__).resolve().parent
EXPECTED = {"skydive_status", "skydive_view", "skydive_panel", "skydive_act", "skydive_stop"}


def verify(tmp, local=False):
    catalog = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
    item = next(p for p in catalog["plugins"] if p["name"] == "skydive")
    plugin = (ROOT / item["source"]["path"]).resolve()
    if plugin != (ROOT / "plugins/skydive").resolve():
        raise ValueError("Unexpected marketplace entry")
    manifest = json.loads((plugin / "plugin.json").read_text())
    compat = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
    if manifest["name"] != compat["name"] or manifest["version"] != compat["version"]:
        raise ValueError("Manifest versions differ")
    if not (plugin / compat["skills"] / "skydive/SKILL.md").is_file():
        raise ValueError("Missing skill")
    target = json.loads((plugin / compat["mcpServers"]).read_text())["mcpServers"]["skydive"]
    portable = json.loads((plugin / "mcp.json").read_text())["mcpServers"]["skydive"]
    if not {"WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"} <= set(target.get("env_vars", [])):
        raise ValueError("Codex desktop-session forwarding is missing")
    if portable != {"type": "stdio", **{k:v for k,v in target.items() if k != "env_vars"}}:
        raise ValueError("The MCP transport definitions disagree")
    if target["command"] != "python3" or target["args"] != ["-B", "-I", "${PLUGIN_ROOT}/server.py"]:
        raise ValueError("Unexpected plugin entry point")
    env = os.environ.copy()
    if not local:
        env.update(HOME=tmp, XDG_RUNTIME_DIR=tmp)
    cmd = [target["command"], *[v.replace("${PLUGIN_ROOT}", str(plugin)) for v in target["args"]]]
    child = subprocess.Popen(cmd, cwd=plugin, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        def send(method, params=None, number=None):
            packet = {"jsonrpc":"2.0", "method":method, "params":params or {}}
            if number is not None:
                packet["id"] = number
            print(json.dumps(packet), file=child.stdin, flush=True)
            if number is not None:
                if not select.select([child.stdout], [], [], 8)[0]:
                    raise TimeoutError("MCP handshake timed out")
                response = json.loads(child.stdout.readline())
                if response.get("id") != number or "result" not in response:
                    raise ValueError("Unexpected MCP response")
                return response["result"]

        hello = send("initialize", {"protocolVersion":"2025-06-18", "capabilities":{},
                                    "clientInfo":{"name":"skydive-check","version":"1.0.0"}}, 1)
        if hello["serverInfo"]["version"] != manifest["version"]:
            raise ValueError("Server and plugin versions differ")
        send("notifications/initialized")
        names = {tool["name"] for tool in send("tools/list",number=2)["tools"]}
        if names != EXPECTED:
            raise ValueError("Unexpected Skydive tools")
        card = send("resources/read", {"uri":"ui://skydive/panel.html"}, 3)
        if "ui/initialize" not in card["contents"][0]["text"]:
            raise ValueError("Panel unavailable")
        state = send("tools/call", {"name":"skydive_status","arguments":{}}, 4)
        print(f"Skydive {manifest['version']} · {len(names)} tools · MCP connected")
        print(state["content"][0]["text"])
    finally:
        child.stdin.close()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        child.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-status", action="store_true", help="Check the current desktop grant by text only")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as runtime:
        verify(runtime, args.local_status)
