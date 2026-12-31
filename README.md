# Bt-DualSync

在 Linux 上离线比较、同步同一蓝牙适配器在 Windows 和 BlueZ 中的配对记录。Python 3.10+，运行时只依赖标准库和 chntpw 提供的 reged。项目从零实现，未复制 bt-dualboot 代码。许可证待维护者决定。

**开发预览版。** 已在合成 SYSTEM hive 和假 BlueZ 记录上测试，未在实体设备或可启动的 Windows 分区上验证。请先在可丢弃的副本中验证。不要把真实 SYSTEM、info、.reg、备份或原始 reged 输出提交到仓库或问题报告中。

## 兼容性

目标环境为 Linux、Python 3.10+、BlueZ 默认存储目录 /var/lib/bluetooth、chntpw 的 reged。默认通过 systemctl 重启 bluetooth.service。没有 systemd 或使用自定义服务时，加 --no-restart 并在写入后自行重启蓝牙。缺少 Python curses 时，默认入口降级为只读文本列表。

| 平台 | 核查结果 |
| --- | --- |
| Fedora 45 x86_64 | 本地运行环境安装了 BlueZ 5.88 和 chntpw 140201。Python 3.11、3.12、3.13、3.15 均通过离线测试。 |
| Ubuntu 22.04、24.04、26.04 LTS | [默认 Python](https://documentation.ubuntu.com/ubuntu-for-developers/reference/availability/python/) 分别为 3.10、3.12、3.14。发行版提供 [22.04 的 reged](https://packages.ubuntu.com/jammy/amd64/chntpw/filelist)、[24.04 的 chntpw](https://packages.ubuntu.com/en/noble/amd64/chntpw) 和 [26.04 的 chntpw](https://packages.ubuntu.com/en/resolute/chntpw)。需启用 Universe。 |
| Debian 12、13 | [Debian 12](https://packages.debian.org/bookworm/amd64/chntpw/filelist) 和 [Debian 13](https://packages.debian.org/trixie/amd64/chntpw/filelist) 提供 /usr/sbin/reged。 |
| Arch Linux | [chntpw](https://archlinux.org/packages/extra/x86_64/chntpw/files/) 提供 /usr/bin/reged。未做发行版实测。 |

软件包可用只说明满足部分前提。离线测试使用合成 SYSTEM 和 BlueZ 数据，模拟服务重启，不能验证真实 Windows 启动、NTFS 权限、驱动和设备重连。其他发行版请先用 python3 -m unittest discover -v 验证，并确认集成测试没有跳过。

## 交互界面

~~~sh
sudo python3 -m dualsync
~~~

用 ↑ ↓ 选择设备，按 Enter 查看可用操作。两侧都有不同密钥时用 ← → 选择方向，再按 Enter 预览。核对设备地址、目标系统和挂载点后按 y 写入。Esc 取消，i 切换详情，r 刷新，q 退出。写入 Linux 配对文件后自动重启蓝牙服务，蓝牙键鼠和音频会短暂断开。仅想试用界面时加 --dry-run。

Linux 和 Windows 列按当前适配器和设备 MAC 显示配对记录。✓ 表示存在可解析的配对密钥，— 表示没有记录，? 表示记录异常。两边都有记录也可能密钥不同，是否一致看状态列。这些标记不代表实时连接状态。

list 和 diff 在交互终端打开只读视图。加 --non-interactive 或重定向输出可获取简短文本。-v 显示详细信息。批量同步、地址迁移、备份和恢复继续用下方命令。界面使用 Python 标准库 curses，要求 UTF-8 终端，至少 54 列 × 16 行。

## 第一次使用

1. 在同一台机器、同一适配器上分别配对设备。最后一次成功配对的系统通常持有设备当前接受的密钥。记下该系统和设备地址。重启蓝牙前建议备好有线输入设备。
2. 仅从 Windows 导入 Linux 时可使用只读挂载，无需关闭休眠。休眠期间磁盘上的配对信息可能不是最新的。若要写入 Windows，请在 Windows 中关闭快速启动和休眠，完整关机后启动 Linux。管理员执行 `powercfg /hibernate off` 会同时禁用休眠功能。参见 [Microsoft 快速启动说明](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/distinguishing-fast-startup-from-wake-from-hibernation)。切勿强制挂载休眠卷或删除 hiberfil.sys。
3. 确认 Windows 已解锁，系统分区已挂载，根目录下有 Windows/System32/config/SYSTEM。读取时推荐只读挂载。写 Windows 时需安全地读写挂载。仅操作自己信任的系统盘，工具以 root 身份调用 reged。先准备独立的系统备份和恢复介质。
4. Fedora 可尝试 sudo dnf install chntpw，Debian/Ubuntu 可用 sudo apt install chntpw。确保 sudo 环境可以找到 reged。以下命令从可信的项目根目录运行。也可在虚拟环境安装项目后使用 bt-dualsync 入口。

所有命令默认从 /proc/self/mountinfo 查找已挂载的 NTFS 分区（含 ntfs3、ntfs-3g 常用的 fuseblk），检查分区根目录下的 SYSTEM 文件。唯一匹配时自动使用该路径。未找到或有多个候选时停止，多个候选会列出路径。工具不会挂载、解锁分区或切换读写模式。

可加 --win-mount 跳过自动查找，例如 sudo python3 -m dualsync list --win-mount /mnt/windows。连接了其他 Windows 磁盘时，建议在预览和正式写入时明确指定同一可信路径。

~~~sh
sudo python3 -m dualsync list
sudo python3 -m dualsync diff
sudo python3 -m dualsync backup
~~~

以下示例假定设备最近在 Windows 配对。先预览，再更新 Linux。预览仅使用 /run 下的私有临时副本，不提交数据、状态或备份。预览不会尝试 reged 导入，实际写入仍可能因空间、权限或回读校验失败。

~~~sh
dev=CC:AA:BB:00:00:22
sudo python3 -m dualsync sync "$dev" --to linux --dry-run
sudo python3 -m dualsync sync "$dev" --to linux
~~~

成功后尝试直接连接，通常无需重新配对。如果最近在 Linux 配对，改用下列方向。写完后正常卸载 Windows 分区，再启动 Windows。

~~~sh
sudo python3 -m dualsync sync "$dev" --to windows --dry-run
sudo python3 -m dualsync sync "$dev" --to windows
~~~

## 选择与冲突

- 以适配器 MAC 和设备 MAC 定位。支持带冒号或连续 12 位十六进制地址。同一设备命中多个适配器时使用 --adapter 11:22:33:44:55:66。不跨适配器迁移。
- list 和 diff 只读。diff 显示不同字段名。synced 表示规范化字段相同，linux-only 和 windows-only 表示单侧存在，unsupported 表示数据不可用。批量跳过时默认只显示数量，用 -v 查看原因。时间按 FILETIME 解释为 UTC，仅作最近使用参考，无法判断最后一次配对。
- sync MAC 或 sync --all 根据 /var/lib/bt-dualsync/state.json 中上次同步的 SHA-256 指纹、时间和转换选项决定方向。首次相同则记录基准，单侧改变则从改变侧同步。首次不同显示 unbased，双侧改变显示 conflict。交互时输入来源 linux 或 windows，非交互或 --non-interactive 下取消整个未提交批次。
- --prefer windows 或 --prefer linux 只裁决首次差异和冲突。--to 则强制指定目标，会覆盖自动判断。批量跳过不支持的记录，单设备拒写返回非零。已同步后 Windows 记录消失不会自动重建。
- sync 或 restore 写入 Linux 配对文件后，程序自动执行一次 sudo systemctl restart bluetooth 并核对配对密钥。预览、只写 Windows 或仅记录基准不重启。同步时请暂停配对。若服务重启失败，文件已经提交，可手动执行上述命令。若重启后发现记录变化，请检查备份和 diff 输出。

~~~sh
sudo python3 -m dualsync sync --all --prefer windows --dry-run
~~~

## 设备与转换范围

| 类型 | 当前行为 |
| --- | --- |
| Classic，例 EDIFIER W820NB | 两侧直接复制 16 字节 LinkKey，沿用 BlueZ Type 和 PINLength。支持在已有 Windows 适配器下添加值。仅 Windows 有记录时，须用 --to linux --link-type N 明确指定已核实的类型，新记录 PINLength 为 0。 |
| BLE，MX Anywhere 3 和 MX KEYS S | 支持两种型号的静态地址轮换识别。双向更新已有记录。需要已有 Linux 角色模板。Windows 端新建需单设备 --to windows --create-ble，仅实验性写入 Keys 子键，不创建驱动、服务或 Devices 元数据。 |
| 未知 BLE、缺字段、角色密钥不一致、调试 LTK、两侧密钥组不一致 | 提示并跳过。无法仅凭名称推断密钥角色。双模记录需两侧组匹配。 |

Windows 读取 Select\Current 对应 ControlSet 的 BTHPORT\Parameters\Keys 和 Devices。优先使用 BLE Address，按小端解析 ERand 和 Address，EDIV、KeyLength 对应 EDiv、EncSize。按 AuthReq 的 SC、MITM 位映射 Authenticated 0–3，反向保留其他位。此映射是 profile 假设，无法证明实际协商方式。BlueZ 可读取 0–4，接受 0x 密钥和十六进制 Rand，纯数字无前缀按十进制。写回使用十进制 Rand，保留已有 LongTermKey、PeripheralLongTermKey、SlaveLongTermKey 分组及其他配置项，注释和空白可能改变。参考 [BlueZ 5.88 adapter.c](https://github.com/bluez/bluez/blob/5.88/src/adapter.c) 和 [device.c](https://github.com/bluez/bluez/blob/5.88/src/device.c)。

IRK 默认直接复制，已确认设备需要反序时加 --reverse-irk。有 CSRK 时须单设备显式选择 --csrk local 或 --csrk remote，且两侧存在对应字段。签名密钥改变时 Linux 计数器置零，未同步 Windows 签名计数器。不支持同时迁移两套签名密钥。每次比对与同步应沿用相同选项。

**地址轮换**。同一适配器下，仅比较型号一致、MAC 前五个字节相同的静态 BLE 地址。按末字节数值递增选最新候选，不要求固定步长。跨度达到 128、跨前缀或 Windows 最近使用时间与递增顺序冲突时不推断迁移。此规则无法证明两个地址属于同一个实体或通道。

Windows 保留旧配对时，旧地址仍会标为“旧地址”。若最新地址仅在 Windows，界面会在“新地址”行显示最近的 Linux 旧地址与偏移量。按 Enter 预览，确认属于同一设备及通道后按 y 迁移。批量同步不执行迁移。Windows 历史记录保留，其他同名设备保持独立。以下命令用 Windows 的新地址定位，迁移 Linux 旧设备目录并更新 info。检查预览后去掉 --dry-run，程序会自动重启蓝牙。不会自动合并同名设备，也不会改写适配器 cache 下的旧缓存。

~~~sh
sudo python3 -m dualsync sync CC:AA:BB:00:00:22 --to linux \
  --from-mac CC:AA:BB:00:00:1C --dry-run
~~~

## 清理旧地址

确认新地址能连接并且旧地址不属于其他通道后，选中“旧地址”，按 d 预览，按 y 清理或 Esc 取消。只有新地址在两侧密钥一致时才开放清理。地址递增是线索，不能保证旧通道已停用。每次只处理指定的旧 MAC，不按名称批量删除。

~~~sh
sudo python3 -m dualsync cleanup CC:AA:BB:00:00:1C --dry-run
sudo python3 -m dualsync cleanup CC:AA:BB:00:00:1C
~~~

BlueZ 重启后可能重新生成不含密钥的 info。仅 Linux 侧存在的空文件或纯设备元数据默认不列为配对设备。用 list -v 可查看这些条目，损坏或无法识别的密钥仍会显示。

清理前自动备份，可用 restore 恢复。删除旧地址的 BlueZ info、Windows BLE Keys 子键和同步基准，保留无关文件、缓存和 Windows Devices 元数据。只清理 Linux 时无需写 Windows。若旧配对也存在于 Windows，需完整关机并安全读写挂载，休眠或只读时整次清理取消。

## 备份与恢复

写入前保存 SYSTEM、所有已发现的 info、原状态和校验清单到 /var/lib/bt-dualsync/backups/。目录仅限 root，备份包含明文配对密钥和其他敏感系统配置。确认两侧可用后及时安全清理，保留必要的离线恢复副本。

~~~sh
sudo ls /var/lib/bt-dualsync/backups
# 将 BACKUP_ID 换成上一步的目录名
sudo python3 -m dualsync restore BACKUP_ID --dry-run
sudo python3 -m dualsync restore BACKUP_ID
~~~

自动备份恢复本次涉及的文件和地址迁移。手工 backup 恢复快照中记录的文件，不清除之后新出现的其他设备。恢复前也会备份当前数据。**恢复 SYSTEM 会覆盖整个 hive 中备份之后的其他系统更改**，仅在确认同一安装、同一挂载路径且无后续重要变更时使用。若 Windows 已启动并更新系统，请先评估整库恢复风险。当前 hive 丢失、损坏或无法正常挂载时需使用独立恢复环境。

所有 reged 导入在私有副本上执行，固定使用 -E，原位更新已有值时另加 -N。新建值或子键需要允许分配空间。检查返回码和导入结果，并重新导出比较整个 Keys 子树。按文件临时写入、fsync 和原子替换，异常时逆序回滚。跨文件系统无法保证断电原子性。NTFS 驱动、ACL、扩展属性与 Windows 启动恢复行为未实机验证。不要在活动、共享或来历不明的系统盘运行。

## 排错和测试

- 找不到 SYSTEM 时检查大小写、挂载位置、权限及 BitLocker。工具不解密分区。头校验或序列号异常时返回 Windows 正常关机。仅在写入或恢复 SYSTEM 时检查 hiberfil.sys，非零文件头会阻止写入 Windows。文件不可见或检查通过也不能证明系统已完整关机。
- reged 失败时确认安装版本支持 -C、-E、-N、-I 和 -x，检查 /run、备份分区和目标分区空间。不会自动放宽安全参数。勿公开调试导出内容。
- 无需 root 或硬件，在仓库根目录运行 python3 -m unittest discover -v。测试临时生成空 hive、假密钥和 info，使用真实 reged 验证读写。缺少 reged 时跳过集成测试。CI 配置包含 Python 3.10、3.13 和 Ubuntu 22.04/24.04/26.04、Debian 12/13 原生容器。请以实际工作流运行结果为准。
