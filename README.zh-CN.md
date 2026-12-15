# spotify_deb2rpm

[English](README.md)

从 Spotify 官方稳定版 DEB 构建 **Fedora 45 x86_64** 原生 RPM。运行时只使用 Python 3.12+ 标准库和 Fedora 系统工具。

## 快速开始

```bash
sudo dnf install git python3 rpm-build redhat-rpm-config binutils coreutils \
  diffutils desktop-file-utils gnupg2 tar gzip
git clone https://github.com/OpenLinux21/spotify_deb2rpm.git
cd spotify_deb2rpm
python3 build.py --lang zh_CN
```

以普通用户构建，至少预留 2 GiB 磁盘空间。默认只构建和模拟安装。确认结果后，可执行：

```bash
python3 build.py install --lang zh_CN
```

只有 `install` 会调用 `sudo dnf install`。如果旧的 `alien` 包在卸载时会删除图标，请先单独卸载旧包，再安装本项目生成的 RPM。

## 命令

语法：`python3 build.py [命令] [选项]`。默认英语，`--lang zh_CN` 使用简体中文，`--verbose` 显示外部工具命令、ELF 依赖及 DNF 详情。

| 命令 | 功能 |
|---|---|
| `check` | 检查系统、工具和 Fedora RPM 宏 |
| `update` | 验证仓库签名并查询最新版本 |
| `download` | 查询版本后下载 DEB，校验通过的缓存会复用 |
| `inspect` | 下载后核对控制信息、ELF 动态库和依赖 |
| `build`（默认） | 执行完整流程，生成 RPM 和 SRPM，验证并模拟安装 |
| `verify` | 重新验证最近一次构建的产物，模拟安装 |
| `install` | 校验并安装最近构建的 RPM |
| `clean` | 删除 `build/` 和构建日志，保留 `cache/` 及 `dist/` |

可以先运行 `python3 build.py download`，再用 `python3 build.py --offline --lang zh_CN` 离线构建。离线模式仍验证已缓存的仓库签名和 DEB 摘要，跳过 DNF 模拟安装，不支持 `install`。

遇到临时网络故障会自动重试。下载中断后，重新运行原命令即可从 `cache/<sha256>.part` 续传。完整文件通过大小和 SHA256 校验后才会用于构建。

## 构建结果与排错

- `dist/<版本>/` 包含 RPM、SRPM、生成的 SPEC、`manifest.json` 和 `SHA256SUMS`。重复构建同版本会替换对应产物。RPM 为本地构建，未签名。
- `build/rpmbuild.log` 保存构建日志。遇到依赖变更时，请核对 `inspect` 输出和 `templates/spotify-client.spec.in`。
- 使用项目内的[官方公钥](https://download.spotify.com/debian/pubkey_5384CE82BA52C83A.asc)验证 `InRelease`，再核对索引和 DEB。签名指纹为 `E1096BCBFF6D418796DE78515384CE82BA52C83A`。密钥轮换时需先确认官方新指纹。
- RPM 自动解析 ELF 依赖，私有库放在 `/usr/lib64/spotify`，菜单、图标和 `spotify:` 协议交给 RPM 管理。构建时逐字节比对原始程序和动态库，不执行 DEB 维护脚本。
- FFmpeg ABI 61、60、58 按组合声明弱依赖。启用 RPM Fusion Free 后，DNF 可以选择 `compat-ffmpeg4`。构建验证不涵盖实际播放或 GPU 稳定性。

开发环境、质量检查和翻译更新参见[开发说明](README.md#development)。工具代码采用 [MIT 许可](LICENSE)。SRPM 中包含官方闭源 DEB，Spotify 客户端适用[官方条款](https://www.spotify.com/legal/end-user-agreement/)。
