# ExiliumPilot

面向《少女前线2：追放》（Girls' Frontline 2: Exilium）的 **100% 离线本地视觉自动化引擎与 Web 控制台**。

> **重要声明**：使用前请先阅读 [DISCLAIMER.md](./DISCLAIMER.md)。本项目严格遵循零侵入原则——不读取内存、不注入 DLL、不修改客户端文件或网络数据包，不绕过任何反作弊机制。

## 核心特点（Why ExiliumPilot）

- **纯本地零 API 成本**：仅依赖 `OpenCV` 模板匹配（支持 HSV 颜色门控）与本地 `RapidOCR`（`rapidocr-onnxruntime`），零云端 LLM / VLM 调用、零 Token 费用、完全离线可用。
- **目标驱动的人形养成闭环（Goal-Driven Doll Progression）**：输入目标人形与目标等级，引擎自动在整备室读取等级与突破上限、核算萨狄斯金与素材缺口；若触发金币保留线（`min_gold_reserve`）或作战报告/突破材料不足，自动调度补给本（支持突破素材「获取途径」`source_jump` 跳转）刷取，完成后自动返回继续升级与突破。
- **内置 Vision Studio 视觉工坊**：浏览器内直接捕获标准化 `1920x1080` 画面、框选 ROI、裁剪并保存 PNG 模板到 `assets/<server>/templates/`，自动生成可直接粘贴进 YAML 资产包的锚点片段。
- **确定性无头仿真（ScenarioMockController）**：无游戏客户端时也能完整跑通 CLI 回放、REST/WebSocket 遥测与端到端闭环测试。
- **硬编码安全护栏与 F10 全局急停**：强制禁止消耗坍塌晶条、基原信息核与自动购买体力，任何界面检测到危险关键词立即熔断中止。

## 架构总览

```mermaid
flowchart TD
    UI["WebUI SPA (web/src: Dashboard, Task Center, Vision Studio, Logs)"]
    CLI["Typer CLI (exilium: serve, run, verify-assets, replay)"]
    API["FastAPI Server + WebSocket Hub + LAN Auth (server/app.py, ws.py, auth.py)"]
    RUNNER["TaskRunner (tasks/runner.py)"]
    PLANNER["DollProgressionPlanner (tasks/doll_planner.py)"]
    SUPPLY["SupplyStageTask + BattlePolicy L1 (tasks/supply.py, battle_policy.py)"]
    NAV["PageGraph + DeterministicHealer + AssetLoader (navigation/)"]
    VIS["TemplateMatcher + LocalOcrEngine + Annotator (vision/)"]
    DRV["Controller (driver/base.py)"]
    WIN["Win32Controller (PrintWindow / BitBlt + SendInput / PostMessage + F10)"]
    MOCK["ScenarioMockController (driver/mock.py)"]
    ASSETS["YAML Asset Pack (assets/cn/: manifest, pages, popups, templates)"]

    UI --> API
    CLI --> API
    CLI --> RUNNER
    CLI --> MOCK
    API --> RUNNER
    API --> VIS
    RUNNER --> PLANNER
    RUNNER --> SUPPLY
    PLANNER --> SUPPLY
    PLANNER --> NAV
    SUPPLY --> NAV
    NAV --> ASSETS
    NAV --> VIS
    NAV --> DRV
    VIS --> DRV
    DRV --> WIN
    DRV --> MOCK
```

## 安全与零侵入原则

1. **不可变硬锁（`SafetyPolicy`）**：
   - `forbid_collapse_pieces = True`（禁止消耗坍塌晶条）
   - `forbid_neural_core = True`（禁止消耗基原信息核）
   - `allow_stamina_refill = False`（禁止自动补充/购买体力）
2. **可配置保护阈值**：
   - `min_gold_reserve`（默认 `50000`）：预计剩余萨狄斯金低于该值时自动转入刷金本或阻止升级。
   - `allow_auto_farm` / `max_farm_cycles_per_goal` / `stamina_floor` / `dry_run`。
3. **全局急停与异常熔断**：
   - 支持物理热键 `F10`（`VK_F10`）及 WebUI 顶部急停按钮随时中断执行。
   - 危险关键词（`坍塌晶条`、`购买晶条`、`基原信息核`）在每次导航、任务与弹窗恢复帧前强制扫描，命中即发布 `ERROR` 级别 `healer.guardrail` 事件并抛出 `HardGuardrailError` 熔断中止。
   - 无法识别的界面或连续导航环路自动暂停为 `PAUSED_NEEDS_INTERVENTION`；当 `DeterministicHealer` 遇到未恢复异常或连续失败达到阈值暂停时，会自动将脱敏诊断快照落盘至 `data/snapshots/`，绝不盲点。

详情请参阅 [DISCLAIMER.md](./DISCLAIMER.md)。

## 快速开始

### 环境要求

- **操作系统**：Windows 10 / 11 x64（真实 PC 客户端控制依赖 `pywin32`；离线 Mock 模式与测试可跨平台运行）
- **Python 包管理**：[`uv`](https://docs.astral.sh/uv/) + Python `3.12`（支持 `>=3.11,<3.14`）
- **Node.js（可选）**：仅在需要开发或重新构建 `web/` 前端时安装 Node.js `22` / `24` 与 npm

### 安装依赖

```powershell
uv sync --dev
```

如需构建前端控制台静态产物（`web/dist/`）：

```powershell
cd web
npm ci
npm run build
cd ..
```

### 桌面 App 模式（推荐，免命令行）

无需敲命令或手动打开浏览器，提供原生 Windows 桌面窗口（基于系统 Edge WebView2）：

- **本机直接双击**：在仓库根目录双击 `ExiliumPilot.vbs`（无黑框窗口），自动打开独立暗色桌面客户端；关闭窗口自动释放后台引擎与 `F10` 热键。
- **应用内切换实机 / 演示**：点击顶部状态栏的 **`LIVE 实机` / `MOCK 演示`** 按钮即可在空闲时热切换模式。
- **打包独立绿色版 `.exe`（用于 GitHub Releases 分发）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\build_app.ps1
  ```
  打包产物位于 `dist\ExiliumPilot\ExiliumPilot.exe`（附带可直接编辑的 `assets\` 目录），普通玩家下载解压后双击即可运行，无需安装 Python 或 Node.js。

### 离线演示（命令行模式，无需启动游戏客户端）

使用内置的 `ScenarioMockController` 启动 Web 控制台与实时遥测流：

```powershell
uv run exilium serve --mock --scenario tests/fixtures/demo_scenario.yaml
```

打开浏览器访问 `http://127.0.0.1:8765`，即可体验 `Dashboard`、`Task Center`、`Vision Studio` 与 `Logs & Snapshots`。

也可以直接运行无头状态机回放与资产包校验：

```powershell
uv run exilium verify-assets --server cn
uv run exilium replay tests/fixtures/demo_scenario.yaml
```

## 真实国服 PC 客户端接入与 10 分钟模板采集流程

> 本仓库不提交任何受版权保护的游戏截图。真实运行前，你需要用自己的客户端在 **16:9 窗口模式** 下采集少量 UI 按钮与角标模板 PNG。

1. **启动游戏并检查窗口**：将国服客户端设为 `16:9` 窗口化（如 `1920x1080` 或 `1280x720`，引擎会自动归一化到 `1920x1080`），确保启动 ExiliumPilot 的终端与游戏进程**权限等级一致**（避免提权不匹配导致 `SendInput` 被拦截）。
2. **启动服务**：
   ```powershell
   uv run exilium serve --host 127.0.0.1 --port 8765
   ```
3. **打开 Vision Studio（视觉工坊）**：
   - 在浏览器进入 `http://127.0.0.1:8765` → **Vision Studio**。
   - 依次切换到目标游戏画面（主界面、整备室、升级/突破预览、补给关卡、通用弹窗关闭按钮），点击 **Capture Live Frame** 抓取 `1920x1080` 画面。
   - 在画面上框选目标按钮/角标区域，填入模板相对路径（如 `lobby/btn_campaign`、`refitting/badge_room`、`supply/btn_sweep`）并保存，PNG 将写入 `assets/cn/templates/`，同时返回可粘贴进 `assets/cn/pages/*.yaml` 的锚点 YAML。
4. **必须采集的常用模板参考**：
   - `assets/cn/pages/` 与 `popups/` 引用：`lobby/btn_campaign.png`、`refitting/badge_room.png`、`battle/btn_auto.png`、`common/btn_close_x.png`
   - 养成/补给任务引用：`refitting/btn_confirm_level_up.png`、`refitting/btn_confirm_breakthrough.png`、`refitting/btn_source_jump.png`、`supply/btn_sweep.png`、`supply/btn_sweep_confirm.png`、`supply/btn_start_battle.png`、`battle/btn_deploy.png`、`battle/btn_auto_off.png`
5. **严格校验资产包**：
   ```powershell
   uv run exilium verify-assets --server cn --strict
   ```
6. **先用 `--dry-run` 试跑**：
   ```powershell
   uv run exilium run path/to/task.yaml --dry-run
   ```
   确认 OCR 与模板定位框准确无误后，再移除 `--dry-run` 执行真实操作。

## CLI 命令参考

所有命令均通过 `uv run exilium <command>` 调用：

| 命令 | 主要参数 | 说明 |
| --- | --- | --- |
| `app` | `--mock`、`--width`、`--height`、`--assets` | 以原生 Windows 桌面 App 窗口启动 ExiliumPilot（等价于直接运行 `exilium-app`）。 |
| `serve` | `--host`（默认 `127.0.0.1`）、`--port`（默认 `8765`）、`--mock`、`--scenario`、`--assets`、`--api-token`、`--lan-readonly` | 启动 FastAPI 控制服务、`/ws/stream` 遥测流，并在存在 `web/dist/index.html` 时托管 WebUI。 |
| `run` | `<config_yaml>`、`--dry-run`、`--mock`、`--scenario`、`--assets` | 执行单个 `TaskRequest` YAML 直至完成，并输出 JSON 结果摘要。 |
| `verify-assets` | `--server`（`cn`/`global`，默认 `cn`）、`--assets`、`--strict` | 校验 `manifest.yaml`、页面、弹窗与跳转目标；加 `--strict` 时强制要求所有模板 PNG 文件存在。 |
| `replay` | `<scenario_yaml>`、`--assets` | 对 `MockScenario` YAML 做确定性图遍历回放，报告状态转移与页面识别结果。 |

### `TaskRequest` YAML 示例

```yaml
kind: doll_progression
batch_runs: 3
goals:
  - doll_name: 可露凯
    target_level: 40
    allow_breakthrough: true
```

## 局域网访问安全选项

默认绑定 `127.0.0.1` 时免认证，方便本机直接使用。绑定到非回环地址（如 `--host 0.0.0.0` 或局域网 IP）时，服务端会自动启用保护策略：

- **Token 鉴权模式（推荐）**：
  ```powershell
  uv run exilium serve --host 0.0.0.0 --port 8765 --api-token "your-strong-token"
  ```
  HTTP 请求需携带 `Authorization: Bearer <token>`，WebSocket `/ws/stream` 支持 `?token=<token>` 或 Bearer Header。
- **自动生成临时 Token**：若绑定非回环地址且未传 `--api-token` 与 `--lan-readonly`，启动时会自动生成 24 字节随机 Bearer Token 并打印在终端。
- **只读观战模式**：
  ```powershell
  uv run exilium serve --host 0.0.0.0 --port 8765 --lan-readonly
  ```
  允许局域网设备查看状态与实时画面，但所有写操作端点（启动/停止/恢复任务、修改配置、保存模板）及非 `ping` WebSocket 控制帧都会被拒绝（HTTP 返回 `403 Forbidden`，WS 返回 `403` 错误帧）。

## V2 路线图（Roadmap）

- **Tactical Copilot L2（战棋排轴抄作业协议）**：在现有 `BattlePolicy` 抽象上扩展回合制动作序列执行与棋盘格校验协议。
- **完整日常套件**：覆盖每日签到/委托/派遣/商店白嫖刷新等低风险日常流程（继续严守零晶条消耗硬锁）。
- **配件词条 OCR 筛选器**：自动识别配件主副词条并按规则锁定/分解建议（高风险操作默认仅标注不自动执行）。
- **Android 模拟器 ADB 控制器**：基于 `Controller` 抽象新增 `AdbController` 适配器，支持模拟器多分辨率缩放控制。
- **多服资产包扩展**：完善 `assets/global/` 与 `assets/jp/` 声明式配置。

## 参与贡献

欢迎提交新服资产包、模板采集指引、自定义 `BattlePolicy` / `Controller` 适配或缺陷修复。请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)。
