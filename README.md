# Skydive for Codex Desktop

A Linux plugin that lets Codex see the monitor I choose, move my real cursor and type into the app I’m using.

## Open from Codex

Once installed, start a new Codex Desktop chat and say **“Use Skydive to open the panel.”** The plugin opens the native window in your Linux desktop session. You can also ask **“Is Skydive sharing?”** or **“Stop Skydive.”** No terminal command is needed for normal use.

## Why I built it

I kept taking screenshots, pasting them into chat and explaining what changed after each click. On my Fedora KDE laptop, I also wanted Codex to switch between apps using the same cursor I use.

I built Skydive so I could approve one monitor, set a timer and stop sharing in one click. I tested it in Brave by asking Codex to search Google for `chatgpt` and open the official result.

⭐ [Star the repo](https://github.com/parag25354/skydive-desktop) if you find it useful.

**[Install](#quick-start-on-fedora-kde) · [Connect to Codex](#check-the-plugin-connection) · [Start sharing](#start-a-session) · [Troubleshooting](#troubleshooting) · [Security](SECURITY.md)**

![Skydive panel with sharing off and a five-minute timer](docs/panel.png)

## Test results

| Desktop or test | What I checked |
| --- | --- |
| Fedora 44 KDE · Wayland | Shared a monitor through PipeWire and used the real mouse and keyboard. |
| Brave · Google Search | Opened a new tab, clicked Google’s search box, typed `chatgpt` and opened chatgpt.com. |
| Local form | Clicked five fields and verified all five fictional entries. Nothing was submitted. |
| Codex plugin | A fresh Codex session found all five tools. The status check worked with sharing off. |
| X11 | Tested viewing on a disposable Xvfb desktop. Hardware X11 is still unverified. |

## Quick start on Fedora KDE

Use Python 3.11 or newer and the [Codex CLI](https://developers.openai.com/codex/cli/) in your Linux desktop session. Run these commands as your regular user. You need GitHub access to clone a private copy.

```bash
git clone https://github.com/parag25354/skydive-desktop.git
cd skydive-desktop
bash install.sh
```

If you downloaded a ZIP, extract the entire folder and run **`bash install.sh`** beside this README. The hidden `.agents` and `.codex-plugin` folders are part of the install.

The script checks the desktop packages and asks before running DNF on Fedora. It installs a local launcher, registers the Skydive marketplace and opens the panel with sharing off. The first session defaults to five minutes. You approve every share.

| Command | What it does |
| --- | --- |
| `bash install.sh --check` | Check dependencies |
| `bash install.sh --standalone` | Install and open the panel only |
| `bash install.sh --no-launch` | Install the helper and plugin without opening the window |
| `~/.local/bin/skydive` | Open the panel manually from your desktop session |
| `~/.local/bin/skydive stop` | End the share |

## Check the plugin connection

Open a **new Codex chat**. Select Skydive from Plugins or mention `@Skydive`. Ask **“Use Skydive to check my sharing status.”** You should see **Sharing is off** before you approve anything.

From the repository folder, run these checks if you want to verify the installation yourself.

```bash
codex plugin list --marketplace skydive-linux --json
python3 -B check_plugin.py
```

The first command should report Skydive as installed and enabled. The second checks both plugin manifests, starts the MCP server over standard input and output, checks the inline panel and lists all five tools in an isolated runtime. It never captures your desktop. Use `python3 -B check_plugin.py --local-status` to read your actual session’s timer.

| Codex tool | What it does |
| --- | --- |
| `skydive_panel` | Open the local approval window |
| `skydive_status` | Read the session mode and time left |
| `skydive_view` | Request a frame while sharing is approved |
| `skydive_act` | Perform one action in control mode and return the next frame |
| `skydive_stop` | End access immediately |

## Start a session

1. Say **Open the Skydive panel** in Codex. You can also run `./skydive` directly.
2. Choose **Select monitor** for viewing or **Share + control** for your cursor and keyboard. Approve one monitor in KDE. Check the private preview.
3. Pick a session limit. Choose **Start sharing** or **Review control**. Read the local prompt and click **Accept and start**. Cancel is the default.
4. Switch to your target app. Ask Codex to look at the screen or give it a specific task. For example, “Use Skydive to search Google for chatgpt in Brave.”
5. Click the **center stop button** to stop immediately. You can also use KDE’s sharing indicator, ask Codex to stop, or run `./skydive stop`.

![Live control with a centered stop button](docs/active.png)

Red means off. A green ring and countdown mean sharing is live. Click the red square inside the ring to stop. The ring shows the fraction remaining. Pick 5, 10, 15, 30, 60, 120 or 240 minutes. **Unlimited** requires a separate risk checkbox. It stays on until you disconnect, lock the desktop or end the session. New sessions default to five minutes.

**Share once** gives Codex the preview for one request within two minutes. For a single app, copy a cropped screenshot and choose **Paste screenshot**.

## Desktop dependencies

Fedora KDE Wayland supports viewing and control through PipeWire and the desktop portals. X11 supports viewing with a compatible lock service. Other setups can use pasted screenshots. The Codex app and the window need the same Linux user and runtime directory.

```bash
sudo dnf install python3-pyside6 python3-gobject python3-pillow python3-gstreamer1 pipewire-gstreamer gstreamer1-plugins-base gstreamer1-plugins-good xdg-desktop-portal xdg-desktop-portal-kde
```

If PySide6 is unavailable in your Fedora repositories, keep the other system packages and install Qt in a user environment.

```bash
python3 -m venv --system-site-packages ~/.local/share/skydive/venv
~/.local/share/skydive/venv/bin/python -m pip install 'PySide6-Essentials>=6.7,<7'
```

An existing `~/.local/bin/skydive` can also launch the desktop window. Use the latest version. The bundled MCP server uses Python 3.11+ and communicates over stdio. There is no API key to set up.

Other Linux desktops can use the panel when they provide the required libraries and portal interfaces. The installer only offers DNF on Fedora. A compatible Python environment can be selected with `SKYDIVE_PYTHON=/path/to/venv/bin/python bash install.sh`.

## Troubleshooting

- **Transport closed** — open a new Codex chat after updating the plugin. If it persists, restart Codex Desktop, run the connection checks above and make sure the panel is running under the same Linux user.
- **Missing tools** — check that Skydive is enabled in Plugins. Run `bash install.sh --no-launch` in the checkout to refresh the cached plugin, then start a new chat.
- **No desktop session** — run `~/.local/bin/skydive` from your KDE terminal. Codex and the panel need the same user and runtime directory.
- **No input** — choose **Share + control**, approve both devices in KDE and accept in Skydive. A view-only session only allows images. If an action times out, inspect the screen before trying anything else.

## How it works

The [Codex plugin](plugins/skydive) starts a local Python MCP server over stdio. The server talks to the native Qt panel over a per-user Unix socket. KDE provides the monitor stream and input permissions. Each action checks the target against a fresh observation and normally returns the next frame in the same call.

Codex receives requested frames in your chat. Other programs running as your Linux user can also access an active grant. Keep private apps off the selected monitor and check which window has keyboard focus. Read [SECURITY.md](SECURITY.md) before sharing.

## Install from GitHub with the Codex CLI

If you already installed the desktop dependencies and have Git access to this repo, you can register just the plugin from GitHub. Use one installation method per marketplace.

```bash
codex plugin marketplace add parag25354/skydive-desktop
codex plugin add skydive@skydive-linux
```

For a local install, keep the checkout for future updates. To remove the integration, stop sharing, run `codex plugin remove skydive@skydive-linux` and then `codex plugin marketplace remove skydive-linux`.

## Run the tests

The self-contained plugin lives under [plugins/skydive](plugins/skydive). It includes a skill, a Python MCP server, an inline status card for compatible hosts, and the native Qt panel. Only the desktop panel can issue grants.

```bash
PYTHONPATH=plugins/skydive python3 -B -m unittest discover -s tests
# Optional synthetic test with Xvfb installed
PYTHONPATH=plugins/skydive python3 -B tests/isolated.py
```

## Project notes

I used ChatGPT and LM Studio with Qwen and other models to help build and debug Skydive.

[Plugin source](plugins/skydive) · [Security](SECURITY.md) · [Apache 2.0 license](LICENSE) · [Attribution](NOTICE)
