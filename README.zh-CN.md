# Bt-DualSync

[![Tests](https://github.com/88338117777/Bt-DualSync/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/88338117777/Bt-DualSync/actions/workflows/tests.yml)
[MIT + No Claude](LICENSE) · [English](README.md)

把在 Windows 上配对好的蓝牙设备同步到 Linux，切换双系统时无需反复配对。也支持从 Linux 同步到 Windows。

支持蓝牙耳机等经典蓝牙（Classic）设备，以及低功耗蓝牙（BLE）设备。罗技 **MX Anywhere 3** 和 **MX KEYS S** 已通过实测。

![Bt-DualSync 终端界面，选中耳机并选择从 Windows 同步到 Linux](docs/images/terminal.png)

## 快速开始

### 准备工作

- 两个系统共用同一蓝牙适配器。先在 Linux 配对一次，再在 Windows 配对。
- 回到 Linux，解锁并挂载 Windows 系统分区。仅从 Windows 读取时，只读挂载即可。
- 需要 Python 3.10+、BlueZ 和 chntpw。按发行版选择一条命令安装依赖。

```bash
# Fedora
sudo dnf install python3 bluez chntpw

# Ubuntu / Debian
sudo apt install python3 bluez chntpw
```

### 同步到 Linux

通过 [Releases](https://github.com/88338117777/Bt-DualSync/releases) 的 RPM 或 DEB 包安装后，运行 `sudo bt-dualsync`。从源码运行时，在项目目录执行以下命令。程序会自动查找已挂载的 Windows 分区。

```bash
sudo python3 -m dualsync
```

用 **↑ ↓** 选中设备，按 **Enter**。如果提示选择方向，用 **← →** 选中 **Windows → Linux**，按 **Enter** 预览。核对设备和地址后按 **y** 确认。

程序会先备份，再写入配对信息并重启蓝牙。蓝牙设备会短暂断开。

> 反向写入 Windows 前，请关闭快速启动和休眠，完整关机后再以读写方式挂载系统分区。
