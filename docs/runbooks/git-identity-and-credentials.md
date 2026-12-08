# Git 身份与 GitHub 凭据（跨会话 / 跨仓库通用）

目标：**任何会话、任何目录**都能直接 `git commit` / `git push`，不需要每次重新登录或告知身份。

## 本机现状（2026-12-08 核对）

| 项 | 值 | 作用范围 | 来源 |
|---|---|---|---|
| `user.name` | `shaun1911` | 全部仓库 | `~/.gitconfig`（`--global`） |
| `user.email` | `shaun1911@petalmail.com` | 全部仓库 | `~/.gitconfig` |
| `credential.helper` | `manager` | 全部仓库 | `C:\Program Files\Git\etc\gitconfig`（`--system`） |
| GitHub 凭据 | `git:https://github.com` | 当前 Windows 用户 | Windows 凭据管理器 |
| remote | `https://github.com/shaun1911/anomaly-inspection-platform.git` | 本仓库 | `.git/config` |

仓库里**不再**写 `user.*`：身份只有一个来源（全局），避免"这个仓库是谁提交的"不一致。

## 新机器 / 新 Windows 用户上要做的三步

```powershell
# 1) 提交身份（全局，一次即可）
git config --global user.name  "shaun1911"
git config --global user.email "shaun1911@petalmail.com"

# 2) 凭据由 Git for Windows 自带的 manager 负责（通常已默认）
git config --system --get credential.helper      # 期望输出 manager

# 3) 第一次推送时登录一次，凭据会存进 Windows 凭据管理器
#    （用 GitHub 个人访问令牌 PAT 作为密码，scope 至少 repo）
git push origin main
```

之后**所有会话**都不再需要登录：凭据在操作系统层，跟会话无关。

## 验证（不改远端）

```powershell
git config --global user.name            # shaun1911
git config --global user.email           # shaun1911@petalmail.com
git config --show-origin --get-all credential.helper   # file:.../Git/etc/gitconfig  manager
cmdkey /list | findstr github            # 有 git:https://github.com
git push --dry-run origin main           # 只连远端做鉴权，不写入
```

## 边界（这几点不通用，别踩）

- **凭据按 Windows 用户存**：换 Windows 账号、或用服务账号跑，就看不到同一条凭据，需要重新登录一次
- **凭据按主机存**：`git:https://github.com` 只对 github.com 有效；换 GitLab/Gitee 要各自登录
- **令牌过期**：PAT 有有效期，过期后 `push` 会提示认证失败；重新登录一次即可（`manager` 会弹窗）
- **没有 `gh` CLI**：本机未装 `gh`，所以创建 PR / 改 issue / 查 Actions 只能走网页；需要的话 `winget install GitHub.cli` 后 `gh auth login`，它同样把凭据写进凭据管理器（也就同样跨会话）

## 常用只读检查

```powershell
git log --oneline origin/main..main    # 本地领先远端多少提交（空 = 已同步）
git ls-remote origin refs/heads/main   # 远端现在的 HEAD
```
