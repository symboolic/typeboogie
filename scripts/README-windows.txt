Typeboogie for Windows 10/11 x64 - experimental

Run the setup executable to install for the current user. The app uses Microsoft
Edge WebView2; setup may download that runtime if it is missing.

Open Typeboogie from Start. The tray icon opens the panel; closing the panel keeps
the music running. Toggle On or choose Quit from the tray menu to stop it.
The borderless panel has Mac-style red/yellow controls at the top left: red
hides it in the tray; yellow minimizes it. Drag the header to move the window.
Click the tray icon or launch Typeboogie again to restore a minimized/hidden panel.

No Input Monitoring permission or administrator access is required. Keyboard
events are observed without blocking typing. Ctrl, Alt/AltGr and Windows-key
shortcuts, injected events and key autorepeat are silent. Secure desktop/UAC,
elevated apps and remote sessions may not be observable. Windows does not offer
the macOS Secure Input guarantee: password-field typing can also generate music.
Pause Typeboogie from the tray whenever needed. No typed text is saved or sent.

Settings: %APPDATA%\KeyPiano\settings.json
Logs: %LOCALAPPDATA%\Typeboogie\logs\Typeboogie.log
Audio: DirectSound. Use wired speakers/headphones for lower latency. Device
latency is not reported by this backend and is shown as unavailable.
The panel reports the audio buffer duration separately; this excludes additional
driver/device latency. Connection type is read from Windows driver properties.

Ensemble needs a trusted private LAN and Windows Firewall access for the app
and engine. Discovery uses multicast and local broadcast UDP 47999/42799;
musical messages use dynamic unicast UDP ports. Ableton Link has its own LAN traffic. No automatic firewall changes
are made. If a VPN or Hyper-V/vEthernet changes routing, KEYPIANO_IFACE_IP can
select the LAN address. The selected interface address is written to the log.

Packaged apps check GitHub releases at startup and every six hours. Installation
from the panel requires a matching SHA-256 digest, valid Authenticode signatures
and the same signing certificate on the installed app and new installer. Unsigned
development builds must be updated manually:
https://github.com/symboolic/typeboogie/releases

This development build is not code-signed. The accompanying licenses retain
their terms; see THIRD_PARTY_NOTICES.md. Public distribution obligations and
native Windows validation still need to be completed before a public release.
