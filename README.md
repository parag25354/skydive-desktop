<div align="center">

<img src="docs/skydive.png" width="100%" alt="Skydive — Codex Desktop on Linux. A parachute carries a mouse pointer over the mountains." />

# Skydive for Codex Desktop

**Share one monitor with Codex and let it use your real mouse and keyboard on Linux.**

[![Fedora KDE](https://img.shields.io/badge/Fedora-44%20KDE-8ab4ff?style=for-the-badge&logo=fedora&logoColor=white&labelColor=222339)](#install)
[![Wayland](https://img.shields.io/badge/Wayland-PipeWire-84efd0?style=for-the-badge&labelColor=222339)](#support)
[![Codex plugin](https://img.shields.io/badge/Codex-Plugin%200.4.3-c5a6ff?style=for-the-badge&labelColor=222339)](#codex)
[![License](https://img.shields.io/badge/License-Apache%202.0-ffc889?style=for-the-badge&labelColor=222339)](LICENSE)

<a href="#install"><kbd>  Install   </kbd></a> 
<a href="#codex"><kbd>  Connect to Codex   </kbd></a> 
<a href="#gallery"><kbd>  Gallery   </kbd></a> 
<a href="#help"><kbd>  Troubleshooting   </kbd></a>

</div>

## 🪂 Why I built Skydive

I got tired of taking screenshots, pasting them into chat and explaining what changed after every click. I wanted to tell Codex what to do on my Fedora KDE laptop and watch my own cursor do it.

I tried it in Brave. I asked Codex to search Google for `chatgpt` and open the official result. Skydive moved my cursor to the search box, typed the query and opened [chatgpt.com](https://chatgpt.com/).

> [!TIP]
> Already installed? Open a **new Codex chat** and say **“Use Skydive to open the panel.”** You only need the terminal for setup.

<div align="center">

⭐ <a href="https://github.com/parag25354/skydive-desktop"><strong>Star the repo</strong></a> if Skydive helps you.

</div>

<a id="gallery"></a>
## 📸 Gallery

<div align="center">
  <img src="docs/panel.png" width="48%" alt="Sharing off. Select a monitor, share with control or paste a screenshot. The default limit is five minutes." />
  <img src="docs/active.png" width="48%" alt="Control live. The centered timer shows 15 minutes and a red square that stops the session." />
</div>

| 🔴 Sharing off | 🟢 Control live |
| :--- | :--- |
| Pick a monitor and review the private preview. You can cancel before Codex sees a frame. | The green ring shows the time left. Click the red square to stop. When you minimize Skydive, the same button floats above your apps. |

<a id="install"></a>
## 🚀 Install on Fedora KDE

I tested Skydive on **Fedora 44 KDE Plasma with Wayland**. Use Python 3.11 or newer, [Codex Desktop](https://developers.openai.com/codex/app/) and the [Codex CLI](https://developers.openai.com/codex/cli/) under the same Linux account.

### Run once

Clone the repo using an account with access. Run setup from a terminal inside your graphical desktop as your regular user.

```bash
git clone https://github.com/parag25354/skydive-desktop.git
cd skydive-desktop
bash install.sh
```

**Using the [GitHub ZIP](https://github.com/parag25354/skydive-desktop/archive/refs/heads/main.zip)?** Extract the whole folder, including its hidden files, and run `bash install.sh` beside this README.

Setup checks your desktop packages, asks before running DNF and adds Skydive to your app menu. It also installs the Codex plugin. Sharing starts **off**. Keep the checkout if you want to update the local marketplace later.

<details>
<summary><strong>Other install options</strong></summary>

| Command | Use it to |
| --- | --- |
| `bash install.sh --check` | Check dependencies before installing |
| `bash install.sh --standalone` | Install and open the panel without registering a plugin |
| `bash install.sh --no-launch` | Install the panel and plugin without opening the window |
| `~/.local/bin/skydive` | Open the panel manually from the same desktop session |

</details>

<details>
<summary><strong>Install only the Codex plugin from GitHub</strong></summary>

If you already have the [desktop dependencies](#dependencies), use the commands below instead of registering a local checkout. The marketplace name is `skydive-linux` and the plugin name is `skydive`.

```bash
codex plugin marketplace add parag25354/skydive-desktop
codex plugin add skydive@skydive-linux
```

</details>

<a id="codex"></a>
## 🔌 Connect to Codex

Open a **new chat** after installation. Select Skydive from Plugins or mention `@Skydive`. Try these prompts.

| Say this in Codex | What you should see |
| --- | --- |
| **Use Skydive to check my sharing status.** | “Sharing is off” before your first session |
| **Open the Skydive panel.** | The local window opens in your desktop session |
| **Stop Skydive.** | If sharing is active, the session ends and the ring turns red |

<details>
<summary><strong>Verify the connection and see all five tools</strong></summary>

Run these commands in the repository folder.

```bash
codex plugin list --marketplace skydive-linux --json
python3 -B check_plugin.py
```

Look for `"installed": true` and `"enabled": true` in the plugin list. The second command tests the bundled MCP server in an isolated runtime. It checks tool discovery and the status card without capturing your screen. To read your current session’s text status, run `python3 -B check_plugin.py --local-status`.

| Codex tool | What it does |
| --- | --- |
| `skydive_panel` | Open the local approval window |
| `skydive_status` | Read the session mode and time left |
| `skydive_view` | Request a frame while sharing is approved |
| `skydive_act` | Perform one action in control mode and return the next frame |
| `skydive_stop` | End access immediately |

</details>

## 🖱️ Start a session

1. **Choose what to share.** Use **Paste screenshot** for a cropped image, **Select monitor** for viewing or **Share + control** for mouse and keyboard access.
2. **Review the preview.** Choose one monitor in KDE. For control, grant both pointer and keyboard access. Make sure the preview shows the intended monitor.
3. **Set your timer.** The default is **5 minutes**. Choose **Start sharing** or **Review control**. Read the prompt and click **Accept and start**. The dialog defaults to **Cancel**.
4. **Give Codex a task.** Bring the target app to the front. Try “Use Skydive to move my cursor to the middle of this monitor once, without clicking. Then stop sharing.”

> [!IMPORTANT]
> **Stop immediately** by clicking the red square inside the countdown ring. You can also use KDE’s sharing indicator or run `~/.local/bin/skydive stop`.

<details>
<summary><strong>Sharing modes and time limits</strong></summary>

**Share once** allows one read of the preview within two minutes. **Start sharing** lets Codex request fresh images while you switch apps. **Share + control** also allows mouse and keyboard input.

Timed shares last 5, 10, 15, 30, 60, 120 or 240 minutes. **Unlimited** requires a separate risk checkbox. Stop it yourself, lock the desktop or end your session. The next session defaults to five minutes.

</details>

> [!WARNING]
> Images Codex requests enter your chat. Programs running as your Linux user can access an active grant. Keyboard input follows focus, even across monitors. Close sensitive apps and keep the intended window in front. [Read the security notes](SECURITY.md).

<a id="support"></a>
## 🐧 Linux support and test results

[Linux checks on GitHub Actions](https://github.com/parag25354/skydive-desktop/actions/workflows/linux.yml) · [Local tests](#run-the-tests)

### Distro compatibility

| Distribution | Desktop / session | Status | Setup |
| --- | --- | --- | --- |
| **Fedora 44** | KDE Plasma · Wayland | 🟢 Tested | Automatic Fedora setup |
| Fedora (other versions) | KDE / GNOME · Wayland | 🟢 Expected | Fedora installer available |
| **Arch Linux** | KDE Plasma · Wayland | 🟢 Expected | Manual dependencies |
| EndeavourOS | KDE Plasma · Wayland | 🟢 Expected | Manual dependencies |
| Manjaro | KDE Plasma · Wayland | 🟢 Expected | Manual dependencies |
| CachyOS | KDE Plasma · Wayland | 🟢 Expected | Manual dependencies |
| Garuda Linux | KDE Plasma · Wayland | 🟢 Expected | Manual dependencies |
| Ubuntu / Kubuntu | GNOME / KDE · Wayland | 🟡 Untested | Manual dependencies |
| Debian | GNOME / KDE · Wayland | 🟡 Untested | Manual dependencies |
| Linux Mint | Cinnamon · X11 / Wayland | 🟡 Untested | Manual setup; portal support may vary |
| Pop!_OS | COSMIC / GNOME · Wayland | 🟡 Untested | Manual setup; portal support may vary |
| openSUSE Leap / Tumbleweed | KDE / GNOME · Wayland | 🟡 Untested | Manual dependencies |
| NixOS | KDE / GNOME · Wayland | 🟡 Untested | Manual environment setup |
| Other Linux distros | Varies | 🟡 Untested | Manual setup; depends on desktop services |

🟢 **Tested** means I used this setup. 🟢 **Expected** means the setup should work with similar desktop services, but I haven't tested that distro. 🟡 **Untested** means I can't confirm it works yet. The installer only offers automatic package installation on Fedora.

For manual setup, you need Python 3.11+, PySide6, PyGObject, Pillow, GStreamer with PipeWire, and the desktop's xdg-desktop-portal backend. See [dependencies](#dependencies), then run `bash install.sh --check`. Screen sharing and control depend on the session and portal features available on your desktop. X11 view-only checks passed under Xvfb; a physical X11 desktop and X11 control still need testing.

### What I tested

| Test | Result |
| --- | --- |
| Fedora 44 · KDE · Wayland | Selected one monitor through KDE, captured frames with PipeWire and used real mouse and keyboard input. |
| Brave · Google | Searched for `chatgpt` and verified that the official result opened. |
| Local form | Clicked five fields and checked all five fictional entries. Nothing was submitted. |
| Codex Desktop | A fresh connection found all five tools, opened the panel and reported sharing off. |

If monitor capture is unavailable, you can paste a screenshot for one-time sharing. If you test another distro, please open an issue with the distro version, desktop, session type and what worked.

<a id="dependencies"></a>
<details>
<summary><strong>📦 Fedora packages and the Qt fallback</strong></summary>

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

</details>

<a id="help"></a>
## 🛠️ Troubleshooting

| What happened | What to try |
| --- | --- |
| **Transport closed** | Start a new Codex chat. If the connection still fails, restart Codex Desktop and run the [connection checks](#codex). |
| **Skydive is missing from Plugins** | Run `bash install.sh --no-launch` in the checkout, then open a new chat. |
| **The panel won’t open** | Open **Skydive** from the KDE menu. Check that Codex and Skydive use the same Linux account and runtime directory. |
| **Codex can see the screen but can’t type** | Stop the view-only session. Choose **Share + control**, allow both devices in KDE and accept locally. |
| **An action timed out** | Ask Codex to check the screen before retrying. The first action may already have reached the app. |

<details>
<summary><strong>🔄 Update or remove the Codex integration</strong></summary>

For a local Git checkout, stop sharing and close the panel before updating.

```bash
git pull --ff-only
bash install.sh --no-launch
```

To remove the plugin and its marketplace from Codex, run the following.

```bash
codex plugin remove skydive@skydive-linux
codex plugin marketplace remove skydive-linux
```

The standalone launcher and desktop menu entry remain available.

</details>

## 🔧 How it works

The [Codex plugin](plugins/skydive) uses a local Python MCP server to talk to the Qt panel over a per-user Unix socket. KDE handles screen capture and input permissions. Each action checks the target against a fresh frame and normally returns the next image in the same call.

<a id="run-the-tests"></a>
<details>
<summary><strong>Run the Linux checks</strong></summary>

```bash
PYTHONPATH=plugins/skydive python3 -B -m unittest discover -s tests
# Optional synthetic test with Xvfb installed
PYTHONPATH=plugins/skydive python3 -B tests/isolated.py
```

</details>

## 💜 Credits

I used ChatGPT and LM Studio with Qwen and other models to help build and debug Skydive.

[Plugin source](plugins/skydive) · [Security](SECURITY.md) · [Apache 2.0 license](LICENSE) · [Attribution](NOTICE)
