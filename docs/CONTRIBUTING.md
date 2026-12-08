# 协作开发与维护指南 (Workflow & Contributing)

本仓库 `main` 分支已开启保护，**禁止直接向 `main` 推送代码**。所有修改（包括管理员）均需通过 **Pull Request (PR)** 审核后合并。

本项目采用 **GPL-2.0** 协议，新建核心源码文件时请在文件头保留版权与协议声明。

---

## 一、组织内部成员开发流程（有写入权限）

1. **克隆仓库**（首次）：
```bash
git clone [https://github.com/Risaly-Noroki-Dev-Club/AME-Desktop-NG.git](https://github.com/Risaly-Noroki-Dev-Club/AME-Desktop-NG.git)
cd AME-Desktop-NG

```

2. **创建并切换到新分支**（切勿直接在 `main` 上改代码）：
```bash
git checkout main
git pull origin main
git checkout -b feat/你的功能名   # 或 fix/修复的问题名

```


3. **修改代码并提交**：
```bash
git add .
git commit -m "简短说明你改了什么"

```


4. **推送分支到组织仓库**：
```bash
git push -u origin feat/你的功能名

```


5. **发起 PR**：
打开 GitHub 仓库网页，点击顶部弹出的绿色按钮 **Compare & pull request**，填写修改说明并提交，等待审核。

---

## 二、组织外部贡献者开发流程（无写入权限）

1. **Fork 仓库**：点击本仓库右上角的 **Fork** 按钮，将项目复制到你自己的 GitHub 账号下。
2. **克隆你自己的仓库到本地**：
```bash
git clone [https://github.com/](https://github.com/)<你的用户名>/AME-Desktop-NG.git
cd AME-Desktop-NG

```


3. **关联上游仓库**（首次配置，用于后续同步主仓库更新）：
```bash
git remote add upstream [https://github.com/Risaly-Noroki-Dev-Club/AME-Desktop-NG.git](https://github.com/Risaly-Noroki-Dev-Club/AME-Desktop-NG.git)

```


4. **创建新分支、修改并推送到你自己的仓库**：
```bash
git checkout -b feat/你的功能名
# ...修改代码...
git add .
git commit -m "简短说明你改了什么"
git push -u origin feat/你的功能名

```


5. **发起跨仓库 PR**：
打开你自己 Fork 的仓库网页，点击 **Compare & pull request**，确认目标分支为组织仓库的 `main`，提交等待审核。

---

## 三、同步上游（`main`）最新代码

当组织仓库的 `main` 分支有新代码合入时，开发者需要同步本地代码以避免冲突。

### 组织成员同步方式

```bash
git checkout main
git pull origin main

# 如果正在开发新分支，把 main 的更新合并到当前开发分支
git checkout feat/你的功能名
git merge main

```

### 外部贡献者（Fork）同步方式

* **网页快捷同步**：打开自己 Fork 的仓库网页 -> 点击 **Sync fork** -> **Update branch**，然后在本地执行 `git pull origin main`。
* **纯命令行同步**：
```bash
git fetch upstream
git checkout main
git merge upstream/main
git push origin main

```



---

## 四、管理员：本地测试、审核与合并流程

收到 PR 后，**先拉到本地运行测试，确认无误后再合并**。

### 1. 拉取 PR 代码到本地测试

假设要测试的 PR 编号为 `#12`：

* **方法 A：使用 GitHub CLI（最省事，内外 PR 通用）**
```bash
gh pr checkout 12

```


* **方法 B：纯 Git 命令（无需安装额外工具，内外 PR 通用）**
```bash
git fetch origin pull/12/head:pr-12
git checkout pr-12

```



*(注：如果是组织内成员提的 PR，也可以直接 `git fetch origin` 后 `git checkout 对方的分支名`。)*

### 2. 本地运行与测试

此时你本地的代码已经完全切换到了该 PR 的状态，直接编译、运行、测试功能即可。

### 3. 网页审核与合并

打开 GitHub 对应 PR 页面，点击 **Files changed** -> 右上角 **Review changes**：

* **需要修改**：选择 **Request changes**，写明测试发现的问题并提交。对方修改并重新 `push` 后，你本地执行 `git pull` 即可重新测试。
* **测试通过**：选择 **Approve** 并提交。随后回到 PR 主页面点击 **Merge pull request** 完成合并（合并后可顺手点击 **Delete branch** 清理已无用的开发分支）。

### 4. 清理本地测试分支并同步主分支

```bash
git checkout main
git pull origin main
git branch -D pr-12    # 删除刚才创建的本地临时测试分支

```