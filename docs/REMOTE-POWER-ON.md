# Turning the PC on remotely: what's possible and what isn't

Phonemote controls a PC that is already running. **With the PC off there is no server, so Phonemote cannot turn
it on**: no process is listening on port 8765 and there is no API action for it. `/api/wol` answers 404
"not available" on purpose: the contract does not include power-on. To "wake" the PC you need another
device acting from outside: a smart plug, the network, the router or an always-on device.

This document explains why Wake-on-LAN is not the solution on this machine and which alternatives
actually work, ordered by reliability and cost.

## The problem on this machine

Observed facts:

- Windows 11 desktop PC connected over **Wi-Fi**.
- The Wi-Fi adapter has **"Wake on Magic Packet: Enabled"**.
- The PC uses **Modern Standby (S0)**: no S3 and no hibernation enabled.

With that, the "shut it fully down and turn it on from the phone" scenario is not viable over Wi-Fi:

1. **Wi-Fi and full shutdown**: in full shutdown (S5) the Wi-Fi card is usually powered off or not
   associated with the access point, so it cannot receive the magic packet. WoWLAN works only on some
   adapters and only from sleep, not from S5.
2. **Modern Standby (S0) is not S3**: in S0 the machine keeps background connections, but network and
   wake behavior depend on the vendor and the driver. It is not the classic S3 sleep where Wake-on-LAN
   is reliable. On top of that, in S0 the PC may disconnect Wi-Fi after a while.
3. **The router would have to forward the magic packet**: to wake over LAN, the router (or the sending
   device) needs the PC's MAC and a static ARP entry; if the PC is off, its ARP entry expires and the
   packet is lost. You need a reserved IP + static ARP on the router.
4. **The server is not running**: even if the packet arrived, Phonemote plays no part in power-on.

### Data observed on the development PC

| Item | Value |
|---|---|
| Connection | Wi-Fi, no Ethernet cable connected |
| Wi-Fi adapter | "Wake on Magic Packet" = Enabled |
| Ethernet adapter | Present, no cable connected |
| Power states (`powercfg /a`) | Only "Standby (S0 Low Power Idle) Network Connected". S3 and hibernation unavailable. |
| `powercfg /devicequery wake_armed` | HID keyboard, mouse and the Ethernet controller (not Wi-Fi) |

Conclusion: forget about waking this PC over Wi-Fi with WOL. The options left are the ones below. The
Ethernet card is capable of waking the machine; if a cable ever arrives, option 3 becomes much more
attractive.

## (1) Don't turn it off: keep it on or sleeping, with autostart

The simplest and most reliable approach: leave the PC on and let the server start automatically at
logon.

**How to do it**

1. Install the autostart (user task, no admin):
   `powershell -ExecutionPolicy Bypass -File .\install-task.ps1`
2. Let the screen turn off on its own and keep the machine from sleeping if you want permanent access:

   ```powershell
   # Turn off only the monitor after 10 minutes (plugged in)
   powercfg /change monitor-timeout-ac 10
   # Never sleep or hibernate while plugged in
   powercfg /change standby-timeout-ac 0
   powercfg /change hibernate-timeout-ac 0
   ```

3. Use the app to shut down cleanly when you are done, if you do not need it.

**Power cost**: a desktop at idle draws on the order of 30-60 W. At 40 W, 24 hours a day: about
350 kWh/year; at $0.15/kWh, about $50/year. If the PC sits unused for long stretches, option 2 pays off
sooner.

**Sleep (the `sleep` action)**: in Modern Standby the machine may keep responding for a few minutes, but
it is not guaranteed. Test it: put it to sleep from the app and check from the phone whether
`/api/health` answers. If it does not, do not use sleep for remote access: leave the PC on.

**Pros**: it works for sure, it does not depend on the BIOS, the router or Wi-Fi, and the server is
always available.

**Cons**: power consumption and noise; the PC stays on.

## (2) Smart plug + BIOS "Restore on AC Power Loss" — the most reliable for a real shutdown

This is the option that lets you power on from a full shutdown without Ethernet and without touching the
router: the plug restores power and the PC starts by itself because the BIOS is configured for it.

**Hardware** (~$10-20): a Wi-Fi smart plug with an app: TP-Link Tapo P100/P110, Shelly Plug S, Meross
MSS110/MSS310. Any plug with a phone app and scheduling works.

**BIOS/UEFI setup**

1. Restart and enter the BIOS (Del, F2 or F12 depending on the board).
2. Look for `Power Management`, `APM Configuration` or similar.
3. Set **`Restore on AC Power Loss`** (also shown as `AC Power Recovery`, `AC Back` or
   `After Power Loss`) to **`Power On`** / `Always On`. Do not leave it on `Last State` or `Power Off`.
4. If present, disable `ErP Ready` (cuts power to peripherals when the PC is off) and `Deep Sleep`;
   with them enabled the PC may not respond when power returns.
5. Save and exit (`F10`).

**How to test it**

1. Boot Windows, shut it down from the Start menu and wait until it is fully off.
2. Cut power from the plug's app and wait 5 seconds.
3. Turn the plug on: the PC must start by itself, without pressing the button.

**Daily use**

1. From Phonemote: `shutdown` and wait for the countdown and for Windows to turn off.
2. From the plug's app: turn the plug off (or schedule it).
3. When you want the PC: turn the plug on. The PC boots and, if a session logs in automatically, the
   server comes back through the scheduled task.

**Risks and how to avoid them**

- **Cutting power while Windows is running corrupts the disk or the system.** Golden rule: first
  `shutdown` from the app and wait, then cut the plug. Never cut power abruptly.
- **Not every BIOS has the option.** Check before buying the plug; if it is missing, this route does not
  work.
- **The BIOS may revert to "Power Off" after a power loss**: check the option after the first test and
  after replacing the CMOS battery.
- **Plug reliability**: it depends on the vendor's cloud and on having internet at home. Some remember
  their state, but not all. Schedule power-on from the plug's own app as a backup.
- **Power outages**: if power goes out while the PC is on, there is nothing to do (a UPS is worth it if
  you have important data). When power returns, the PC will boot by itself: that is exactly what you
  want.
- **Do not use a power strip with a switch or a plug you cannot control from the phone**: it adds
  nothing.

**Pros**: powers on from a real shutdown, no admin on the PC, no ports to open, no Ethernet.

**Cons**: depends on the BIOS, you must shut down cleanly, and boot takes until the server is ready (a
few seconds; the UI does not respond until then).

## (3) Ethernet cable + Wake-on-LAN from the router or an always-on device

It only makes sense if you can run an Ethernet cable to the PC. With a cable, WOL is reliable in S3/S5
if the BIOS and the card allow it. On this machine the Ethernet card (Realtek PCIe GbE) already appears
among the devices that can wake the machine; the cable is missing, and the BIOS must allow power-on.

**Requirements**

- Ethernet cable to the PC (a USB-Ethernet adapter works too, if it supports WOL).
- In the BIOS: `Wake on LAN`, `Power On by PCI-E/PCI` or `Resume by LAN` set to **Enabled**.
- In Windows: network adapter → Properties → Advanced tab → `Wake on Magic Packet` = Enabled, and
  `Shutdown Wake-On-Lan` if present. In Power Management: allow this device to wake the computer, magic
  packet only.
- A reserved IP for the PC's MAC and, if the router supports it, **static ARP**; otherwise the router
  may not know which port to send the packet to while the PC is off.
- A sender that is always on and on the same network: the router's "Wake on LAN" app (many routers have
  one), a Raspberry Pi, a NAS, another PC or an ESP32.

**Magic packet from an always-on device (standalone script)**

Phonemote includes no power-on action; if you want to do it from a device on the network, this standalone
script (not part of the project) sends the magic packet:

```python
# wol.py - usage: py wol.py MAC
import socket
import sys

mac = sys.argv[1].replace(":", "").replace("-", "")
packet = b"\xff" * 6 + bytes.fromhex(mac) * 16
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.sendto(packet, ("255.255.255.255", 9))
print("magic packet sent to", sys.argv[1])
```

You can run it from a Raspberry Pi/NAS with `py wol.py AA-BB-CC-DD-EE-FF`, or use a phone app such as
"Wake On Lan" connected to the same network. You can also try it from the PC itself while asleep, not
off.

**Why Wi-Fi does not work**: the magic packet would have to cross the access point and the Wi-Fi
adapter would have to be listening while the PC is off. On this machine that is not reliable: ruled out.

## (4) Home automation alternatives (Home Assistant and similar)

If you already have home automation, you can centralize power-on:

- **Home Assistant** with the smart plug integration (Tapo, Shelly, Meross) and a button or "Turn on
  PC" automation.
- The HA **Wake on LAN** integration to send the magic packet if there is Ethernet.
- Automations: "when I get home, turn the plug on"; "if the PC has been off for 2 hours, cut the plug".
- A **switch/relay** (Shelly 1) instead of a plug, if you prefer to hide it.

This does not change the core of the problem: you still need the BIOS with `Restore on AC Power Loss`
or Ethernet + WOL. It only adds convenience and automation. It is not required for this setup.

## How to enable and verify WOL (reference only)

Even though on this PC it is not the practical route, this is how you check the real state. Adapter
configuration commands may require administrator rights.

```powershell
# Supported power states: look for "Standby (S3)" or "S0 Low Power Idle"
powercfg /a

# Which devices can wake the machine
powercfg /devicequery wake_armed

# What woke the machine last time
powercfg /lastwake

# Adapters and MACs
Get-NetAdapter | Select-Object Name, Status, MacAddress, LinkSpeed

# Wake properties of the Wi-Fi adapter
Get-NetAdapterAdvancedProperty -Name 'Wi-Fi' |
  Where-Object DisplayName -like '*Wake*' |
  Format-Table DisplayName, DisplayValue, RegistryKeyword -AutoSize
```

Enable "Wake on Magic Packet" from the console (if the property exists):

```powershell
Set-NetAdapterAdvancedProperty -Name 'Wi-Fi' `
  -DisplayName 'Wake on Magic Packet' -DisplayValue 'Enabled'
```

In the graphical UI: Device Manager → Network adapters → your adapter → Properties → **Advanced**
(`Wake on Magic Packet`, `Wake on Pattern Match`, `Shutdown Wake-On-Lan`) and **Power Management**
(allow this device to wake the computer; magic packet only).

In the BIOS, besides `Wake on LAN` / `Power On by PCI-E`, check `ErP Ready` (off) and `Deep Sleep`
(off).

The MAC is also shown by the command above; it is the one you register in the DHCP reservation and in
the router's WOL app.

## Concrete recommendation for this setup

The PC is on Wi-Fi, without S3 or hibernation, and there is no administrator session. The practical route
is one of these two, in this order:

1. **Smart plug + BIOS "Restore on AC Power Loss" = Power On.** It is what lets you really shut down
   and turn it back on from the phone reliably, without Ethernet and without touching the router. Buy a
   Tapo P100 or similar (~$15), confirm first in the BIOS that the option exists, and use the app to
   shut down first and cut power after.
2. **Leave the PC on** with the autostart task and the screen turning itself off. Zero configuration and
   zero risk; in exchange, about $50/year of electricity if the machine draws 40 W.

If you can run an Ethernet cable to the PC, move option 3 forward: the Realtek card is already enabled
to wake the machine, and WOL from the router is cleaner than cutting power.

Ruled out: powering on over Wi-Fi with Wake-on-LAN from off. The adapter has "Wake on Magic Packet:
Enabled", but with Modern Standby S0, without Ethernet and without S3 it is not reliable in practice.

If you ever switch to Ethernet and the BIOS allows it, then yes: WOL from the router or from a
Raspberry Pi/NAS, with a reserved IP and static ARP.
