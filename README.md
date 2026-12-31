# Bt-DualSync

[![Tests](https://github.com/88338117777/Bt-DualSync/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/88338117777/Bt-DualSync/actions/workflows/tests.yml)
[MIT + No Claude](LICENSE) · [简体中文](README.zh-CN.md)

Sync Bluetooth pairing keys from Windows to Linux so you can switch operating systems without pairing again. You can also sync from Linux to Windows.

Bt-DualSync supports Bluetooth Classic devices such as headphones, as well as Bluetooth Low Energy (BLE) devices. Tested BLE models include the Logitech **MX Anywhere 3** and **MX KEYS S**.

![Bt-DualSync showing paired devices and the Windows to Linux sync option](docs/images/terminal.png)

## Quick start

Use the same Bluetooth adapter on both systems. Pair the device in Linux first, then in Windows. Boot back into Linux, unlock the Windows volume and mount it. A read-only mount is enough to import Windows pairings.

### Install

If you installed an RPM or DEB from [Releases](https://github.com/88338117777/Bt-DualSync/releases), run `sudo bt-dualsync`. To run from source, install Python 3.10+, BlueZ and chntpw.

```bash
# Fedora
sudo dnf install python3 bluez chntpw

# Ubuntu / Debian
sudo apt install python3 bluez chntpw
```

### Sync to Linux

To run from source, open the project directory and start Bt-DualSync. It automatically detects the mounted Windows volume.

```bash
sudo python3 -m dualsync
```

Use **↑ ↓** to select a device and press **Enter**. If prompted, select **Windows → Linux** with **← →** and press **Enter** to preview. Check the device address, then press **y** to confirm.

Bt-DualSync backs up your pairing data before writing. Bluetooth devices briefly disconnect when the service restarts.

> Before writing to Windows, disable Fast Startup and hibernation, shut Windows down completely, then mount the volume read-write.
