# 海信除湿机 CF24BD/UW · Hisense Dehumidifier for Home Assistant

把**海信 CF24BD/UW 除湿机**（仅此型号实测）通过海信智慧家云端接入 Home Assistant 的集成。基于 [manymuch/HisenseHA](https://github.com/manymuch/HisenseHA)（MIT）修改，保留原仓库的空调、冰箱支持，**除湿机部分按真机实测重写了指令映射**。

> 域名 `hisense`，与上游一致。已安装上游 HisenseHA 的用户请先在 HACS 中卸载上游版本，再安装本仓库，避免两个仓库同时管理同一集成。

## 安装

### 通过 HACS

1. HACS → 集成 → 右上角菜单 → **自定义存储库（Custom repositories）**
2. 填 `https://github.com/perryhan/ha-hisense-dehumidifier`，类别选 **Integration**，添加
3. 搜索 **Hisense Dehumidifier CF24BD/UW** → 下载 → 重启 Home Assistant

### 通过 Home Assistant 2026.11+ 内置的 Marketplace

设置 → Marketplace → 右上角 **Add from link** → 填仓库地址 → 安装。

### 手动安装

把 `custom_components/hisense/` 整个复制到 HA 配置目录的 `custom_components/` 下，重启 HA。

安装后：设置 → 设备与服务 → 添加集成 → 搜索 **Hisense Dehumidifier CF24BD/UW** → 填海信智慧家的手机号与密码 → 选家庭 → 勾选除湿机。

## 除湿机实体（真机实测）

| 实体 | 类型 | 说明 |
|---|---|---|
| `switch.…_power` | 开关 | 电源，cmdId=1（parm 1=开 / 0=关） |
| `sensor.…_current_humidity` | 传感器 | 当前室内湿度，读 `index[24]`，与 APP 一致 |
| `sensor.…_target_humidity` | 传感器 | 目标湿度，读 `index[5]`（30–80） |
| `sensor.…_pm2_5` | 传感器 | PM2.5，读 `index[23]` |
| `sensor.…_water_level` | 传感器 | 水箱状态：`正常` / `已满`，读 `index[18]` |
| `number.…_target_humidity` | 数值 | 设置目标湿度 30–80，cmdId=7 写 `index[5]`；关机或水箱满时不可用 |
| `select.…_dehumidifier_mode` | 下拉 | 模式：**智能 / 正常 / 干衣**，cmdId=3 写 `index[3]` |
| `select.…_fan_speed` | 下拉 | 风速：**自动风 / 低风 / 高风**，cmdId=2 写 `index[0]` |
| `button.…_force_refresh` | 按钮 | 立即刷新状态 |
| `button.…_refresh_token` | 按钮 | 手动刷新云端令牌 |

### 真机实测的云端数组映射（CF24BD/UW）

云端 `deviceStatus` 是 29 位整型数组。下面这些位是对照 APP 逐条改值、比对 `preStatus` 回显确认的：

| 含义 | 索引 | 取值 |
|---|---|---|
| 电源 | `index[8]`（回退 `index[4]`） | 1=开，0=关 |
| 模式 | `index[3]` | 0=干衣，1=正常，2=智能 |
| 风速 | `index[0]` | 0=低风，1=高风，2=自动风 |
| 目标湿度 | `index[5]`（回退 `index[8]`） | 30–80 |
| 当前湿度 | `index[24]` | % |
| 水箱 | `index[18]` | 1=已满，0=正常 |
| PM2.5 | `index[23]` | μg/m³ |

指令号：`cmdId=1` 电源，`cmdId=2` 风速，`cmdId=3` 模式，`cmdId=7` 目标湿度。

### 几个和上游不一样、踩过坑的地方

- **目标湿度用 `cmdId=7`**。旧代码用 `cmdId=4` 会写到 `index[11]` 并扰动其他位，导致「调湿度把机器关掉/打开」；`cmdId=1` 是电源，用 1 设湿度也会误开关机。现在湿度只走 7，电源只走 1。
- **设置目标湿度前先确认开机**。关机状态下调用会被拒绝（`设备未开机或离线，无法设置目标湿度`），不会把机器「顺便打开」。
- **模式读 `index[3]` 而不是 `index[0]`**。0=干衣、1=正常、2=智能 是对照 APP 逐个切换确认的；旧映射把 0 和 2 弄反了。
- **风速读 `index[0]` 而不是 `index[13]`**。
- **当前湿度读 `index[24]`**。`index[21]` 是过期缓存，设置湿度后还会被扰动成 1。
- **不提供温度实体**。CF24BD/UW 不上报室温：云端 `index[22]` 恒为 30 的占位值，APP 里也没有温度显示。
- **除湿机 10 秒轮询**（空调/冰箱仍是 30 秒）。每条控制指令成功后都会**立即回读一次云端状态**，不用等下一个轮询周期。
- **水箱满告警**：`water_level` 变为 `已满` 时，电源/目标湿度/模式/风速实体会变为不可用，并发送持久通知；若配置了 `notify.mobile_app_*` 还会推送到手机。

## 说明与已知限制

- 走海信官方云端接口（`api-wg.hismarttv.com` / `bas-wg.hismarttv.com`），需要联网，不是本地直连。
- 除湿机相关的位偏移、指令号只在这台 CF24BD/UW 上实测过；其它型号不保证一致。
- 空调与冰箱部分沿用上游实现，未做改动。
- 本仓库仅重写了 `custom_components/hisense/` 内的代码，未包含上游的图片等资源。

## 许可

MIT。原始版权 (c) 2024 Jiaxin（[manymuch/HisenseHA](https://github.com/manymuch/HisenseHA)），修改部分 (c) 2026 perryhan。见 [LICENSE](LICENSE)。
