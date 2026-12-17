# xa-buddy Skill Registry

`xa-buddy` 官方扩展技能仓库，托管外部技能元数据与多架构发布索引。

- **在线索引地址（GitHub Pages）**：`https://lanx-x.github.io/xa-buddy-registry/index.json`
- **主项目仓库**：[lanx-x/xa-buddy](https://github.com/lanx-x/xa-buddy)

## 目录结构

```text
.
├── skills/
│   └── _template.json        # 技能声明模板（下划线开头文件会被构建脚本自动忽略）
├── scripts/
│   └── build_index.py        # 校验 skills/*.json 并生成 dist/index.json
└── .github/workflows/
    ├── validate.yml          # PR 自动校验
    └── publish.yml           # 推送 main / 定时 / 手动触发，自动发布 index.json 到 GitHub Pages
```

## 如何提交或更新技能

1. 在 `skills/` 目录下新建 `<skill-id>.json`（可参考 `skills/_template.json`）。
2. 支持两种产物声明方式：
   - **方式 A（推荐，关联 GitHub Release 自动同步）**：填写 `release.repo`、`release.tag`、`release.asset_map`，GitHub Actions 会自动读取对应 Release 的下载链接、文件大小与 `sha256`（优先读取 Release 里的 `checksums.txt` / `SHA256SUMS`）。
   - **方式 B（静态声明 `assets`）**：直接填写各平台键（如 `linux-x86_64-musl`、`linux-aarch64-musl`、`any`）对应的 `url`、`sha256` 与 `size`。
3. 本地验证：
   ```bash
   python3 scripts/build_index.py --check --out dist/index.json
   ```
4. 提交 PR 或合并到 `main` 后，GitHub Actions 会自动生成并发布最新的 `index.json`。

## 运行环境

原生技能省略顶层 `runtime`。Python 3 脚本声明 `"runtime": "python"`，还需 uv 时声明 `"runtime": "python-uv"`，与技能包中的 `skill.toml` 保持一致。索引保留该声明，技能中心据此提示用户选择 `XA_RT=py`。平台键 `any` 只代表不限制系统和架构。

## 标准平台键（Platform Keys）

- `linux-x86_64-musl` / `linux-aarch64-musl`（推荐：静态链接，兼容 Alpine 与 Debian/Ubuntu）
- `linux-x86_64-gnu` / `linux-aarch64-gnu`
- `darwin-aarch64` / `darwin-x86_64`
- `windows-x86_64`
- `any`（平台无关脚本技能）
