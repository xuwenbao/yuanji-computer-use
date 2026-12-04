---
name: release-notes
description: >-
  从 pyproject.toml 的版本、git 区间和已合并 PR 起草面向安装用户的 yuanji-computer-use
  更新说明；用户明确要求发布时，再创建对应的 GitHub Release 并附上安装包。当用户要求
  「总结某版本更新内容」「写发布说明」「发 release」「整理 changelog」，或要求把版本变更
  改写成用户能看懂的描述时使用。
---

# Release Notes

给安装并使用 yuanji-computer-use 的人写这一版的更新说明。读者让 Cursor、Claude、Codex 或 WorkBuddy 通过它操作自己的电脑，不是改这个仓库的人。

仓库是 `https://github.com/xuwenbao/yuanji-computer-use`。日常开发在 `dev`，默认分支是 `main`。用 `gh` 读写 GitHub。说明草稿写在仓库外（如 `/tmp/`），不要留在仓库里，也不要为此另建提交。

对外名称是 **yuanji-computer-use**。安装包是 `yuanji-computer-use-<version>.exe`，必须和同名的 `-1.bin` 放在一起。装好后程序仍是 `clicker.exe`，命令仍是 `clicker mcp`、`clicker status`、`clicker setup`，目录是 `%LOCALAPPDATA%\Programs\clicker`。这些内部名字只在用户需要知道「文件叫什么、命令怎么敲」时出现。

## 流程

```text
- [ ] 1. 确定版本区间
- [ ] 2. 采集变更
- [ ] 3. 分诊：留用户可感知的，删纯工程的
- [ ] 4. 按模板改写，把正文交给用户
- [ ] 5. 仅当用户这次明确要求发布时，创建 GitHub Release
```

只要求写说明或整理 changelog 时，做到第 4 步就停。不要创建标签，不要 `gh release create`。

## 1. 确定版本区间

版本以 `pyproject.toml` 的 `version` 为准。标签名是 `v` 加上这个版本，例如 `0.1.1` 对应 `v0.1.1`。标题与标签原名一致。

```bash
python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
git tag -l 'v*' --sort=-creatordate | head -5
gh release list --limit 5
git ls-remote --tags origin 'v*'
```

- 已有远端标签时，沿用它的原名，不要改名或另起一个。
- 没有上一个 Release 时，这一版就是首发：写「装上这一版你得到什么」，不要把建仓以来的重构逐条翻成更新说明。
- 有上一个标签时，区间是 `<上一个 tag>..<本次 tag 或 HEAD>`。用户指定了别的区间就用用户的。
- 发布所用的提交是用户指定的那个；没指定时用当前 `HEAD`，并核对它的 `pyproject.toml` 版本就是要写的这一版。

## 2. 采集变更

只看 merge commit 拿到 PR 号，再读 PR 正文。PR 的 Summary 是人写的，比 commit message 好用。

```bash
git log --merges --oneline <prev>..<tag-or-HEAD>
for n in <PR 号列表>; do
  gh pr view $n --json number,title,body --jq '"#\(.number) \(.title)\n\(.body[0:800])\n"'
done
```

没有 merge commit 的区间，改读 `git log --oneline <prev>..<tag-or-HEAD>`，仍以提交说明里用户能感知的行为为准。

需要核对产品行为时读 `openspec/specs/<capability>/spec.md` 和 `docs/`。规格写的是契约，不是实现。

## 3. 分诊

| 处理 | 类型 | 例子 |
| --- | --- | --- |
| 写进去 | 用户能看到、感觉到、需要重新安装或重新接入的 | 安装包改名、接入说明里的产品名、推荐先用 `run_goal`、图标认出的名字更准、旧目录里的 `.env` 会复制一次 |
| 删掉 | 只有开发者关心的 | helper 改成类、rebase、ruff、测试补齐、`uv.lock`、只改版本号 |

判据：**用户会不会因为这条去问「这一版和上一版有什么不一样」？** 不会就不写。

禁止写「若干优化与修复」「性能提升」这类没有具体内容的条目。

版本号本身是标题，不是一条更新。只有版本号变了、行为没变时，正文写明这一点，不要编造条目。

## 4. 按模板改写

```markdown
**这版的主角：<一句话说清用户现在能做什么以前做不到的事>。** <1-2 句补充>

## 新增

**<加粗一句收益>。** <怎么用、在哪操作、边界>

## 改进

**<加粗一句收益>。** <改前什么样、改后什么样>

## 修复

**<加粗一句"哪里不再烦你">。** <之前的具体症状>

---

延伸阅读：[<文档标题>](https://github.com/xuwenbao/yuanji-computer-use/blob/<tag>/docs/<file>.md)

**Full Changelog**: https://github.com/xuwenbao/yuanji-computer-use/compare/<prev>...<tag>
```

首发没有 `<prev>` 时，删掉 Full Changelog 那一行。某一类没有内容时，整节删掉，不留空标题。

用户会打开的文档优先链这些：`docs/agent-install.md`、`docs/agent-start.md`、`docs/helper.md`、`docs/windows.md`。链接指向 **tag**，不指向 `dev` 或 `main`。

### 写作规则

- **开头一句话定调**：整版最重要的那件事放最前面，只读这一句也能决定要不要重装。
- **每条先说收益，再说机制**：加粗部分单独读得通。
- **用「你」说话**：「你让智能体做事时，它会先自己跑完一整段」，不是「服务器把 run_goal 列为第一个工具」。
- **带上在哪儿操作**：「安装包旁要留着同名的 `-1.bin`」「在智能体的 MCP 配置里服务名是 yuanji-computer-use」。
- **修复条目写具体症状**：「接入说明开头仍写着 jev，和装好的程序对不上」，不是「修复了文案问题」。
- **界面和说明里的原话用引号照抄**，方便用户对上号。
- **内部标识只在用户必须用到它、或它从用户眼前消失时出现**，例如「命令仍是 `clicker setup`」「旧的 `jev` 服务条目会删掉」。
- 每条 1-3 句。复杂的链到 `docs/`，不在正文里展开。
- 写完把正文交给用户，不要直接发布。

## 5. 发布 GitHub Release

只在用户**这一次**明确要求发布时做。先确认标签和安装包，再创建。

标签不存在时，在第 1 步核对过的那个提交上创建附注标签，名字是 `v<version>`，然后推送标签。不要改已有标签，不要 force push。

```bash
git tag -a v<version> -m "v<version>" <commit>
git push origin v<version>
```

`dist/` 里要有同一版本的三个文件，缺任何一个就停下来说明，不要只上传 exe：

- `dist/yuanji-computer-use-<version>.exe`
- `dist/yuanji-computer-use-<version>-1.bin`
- `dist/yuanji-computer-use-<version>.sha256`

写说明本身不构建安装包。文件不在时告诉用户，等用户要求再构建。

```bash
gh release create <tag> \
  --title "<tag>" \
  --notes-file /tmp/yuanji-computer-use-<tag>.md \
  --verify-tag \
  dist/yuanji-computer-use-<version>.exe \
  dist/yuanji-computer-use-<version>-1.bin \
  dist/yuanji-computer-use-<version>.sha256
```

约定：

- **title 只写标签名**，不加主题描述。
- 标签名含 `rc`、`alpha` 或 `beta` 时加 `--prerelease`。`0.x` 本身不加。
- `--verify-tag` 要求标签已经在远端。
- 发布后回读：`gh release view <tag> --json name,isPrerelease,isDraft,url,assets`

## 分诊示例

一组改动是「安装后的说明仍自称 jev，用户选了连产品名、MCP 服务名、安装包显示名、数据目录一起改」。里面同时有 helper 改成类、测试、rebase。说明里只留用户碰得到的：

- 接入说明和安装包显示名改称 yuanji-computer-use。
- 智能体配置里的服务名是 yuanji-computer-use；指向 `clicker.exe` 且参数为 `mcp` 的旧 `jev` 条目会去掉。
- 数据改到新目录；旧目录里的 `.env` 在新目录还没有这份文件时复制一次。

「helper 改成类」「冲突解决」「测试通过」不写。
