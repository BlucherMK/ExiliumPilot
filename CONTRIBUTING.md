# 贡献指南 / Contributing to ExiliumPilot

感谢关注并参与 ExiliumPilot 开发！请在提交 PR 前阅读本指南，确保所有改动符合项目安全原则、零版权风险与 CI 标准。

## 1. 基本原则

- **零侵入底线**：不接受任何涉及内存读写、DLL 注入、封包/文件篡改或反作弊绕过的 PR。
- **零外部付费依赖**：视觉与控制核心必须保持纯本地离线可用，不引入强制云端 LLM / VLM API。
- **零版权截图**：禁止向 Git 提交受版权保护的游戏全屏截图或解包美术资源。测试必须使用 `tests/fixtures/synthetic.py` 生成的合成图像与 `ScenarioMockController`。

## 2. 贡献新服资产包（如 `assets/global/`、`assets/jp/`）

资产包遵循 `AssetLoader`（`src/exilium_pilot/navigation/assets.py`）的目录约定：

```text
assets/<server>/
  manifest.yaml       # server, canonical_width/height (1920x1080), ocr_lang, danger_keywords
  pages/
    lobby.yaml
    refitting.yaml
    supply.yaml
    battle.yaml
  popups/
    common.yaml       # 务必包含该服对应语言的危险消费关键词弹窗（safe: false）
  templates/          # 本地捕获的小尺寸 UI 锚点 PNG（PR 中仅提交 YAML 结构或极小通用图标说明）
```

> 若需要扩展 `ServerRegion` 字面量类型，请同步更新 `src/exilium_pilot/models/common.py`、`src/exilium_pilot/cli.py` 与相关测试。

提交前使用 CLI 校验资产包结构（如引用了新 YAML 节点）：

```powershell
uv run exilium verify-assets --server cn
```

## 3. 使用 Vision Studio 采集 1920x1080 模板（避免提交版权截图）

1. 将客户端调整为 `16:9` 窗口化模式，启动 `uv run exilium serve`。
2. 打开 WebUI → **Vision Studio**，点击 **Capture Live Frame** 抓取 `1920x1080` 画面。
3. 仅框选最小必要的 UI 按钮/角标区域（避免包含角色立绘、剧情背景或完整界面）。
4. 输入目标相对路径（如 `refitting/badge_room`）并保存，将返回的 YAML 锚点片段合并到对应的 `assets/<server>/pages/*.yaml` 中。
5. 运行 `uv run exilium verify-assets --server <server> --strict` 验证路径引用与文件完整性。
6. **提交 PR 时注意**：不要 `git add` 任何全屏截图、`data/snapshots/` 诊断图或玩家隐私信息（UID、昵称等）。

## 4. 扩展自定义 `BattlePolicy` 或 `Controller` 适配器

### 自定义战斗策略（`BattlePolicy`）

在 `src/exilium_pilot/tasks/battle_policy.py` 中继承 `BattlePolicy` 并实现 `step(frame, ctx) -> BattleStepResult`：

- 每步先调用 `ctx.check_cancelled()` 与 `ctx.guard_no_collapse_pieces(frame, task_name="battle")`。
- 返回 `CONTINUE` / `VICTORY` / `DEFEAT` / `ABORT`。
- 参照现有 `AutoBattlePolicy` 编写对应单元测试（基于合成帧与 Mock OCR）。

### 自定义设备控制器（`Controller`）

在 `src/exilium_pilot/driver/` 下继承 `Controller`（`src/exilium_pilot/driver/base.py`），实现以下抽象接口：

- `capture() -> np.ndarray`（返回标准化 `(1080, 1920, 3)` BGR `uint8` 帧）
- `click`、`long_press`、`drag`、`scroll`、`press_key`
- `get_window_info() -> WindowInfo`
- `is_dry_run` 属性、`set_dry_run(dry_run)` 及 `close()`

确保 `capture()` 与所有输入动作在执行前检查急停信号与 `dry_run` 标志（如未来接入 ADB 模拟器控制器时同样适用）。

## 5. 本地 CI 检查命令

提交 PR 前，请确保以下检查全部通过且无报错/警告：

### Python（PowerShell / Bash 通用）

```powershell
uv sync --dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
uv run pytest -v
uv run exilium verify-assets --server cn
uv run exilium replay tests/fixtures/demo_scenario.yaml
```

### WebUI（PowerShell）

```powershell
cd web
npm ci
npm run typecheck
npm run build
cd ..
```

若使用 Bash：

```bash
cd web && npm ci && npm run typecheck && npm run build
```

## 6. 提交信息规范

建议使用简洁的 Conventional Commits 前缀，例如：`feat:`、`fix:`、`docs:`、`test:`、`refactor:`。
