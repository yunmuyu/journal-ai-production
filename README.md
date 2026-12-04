# 期刊 AI 生产工作台

唯一生产入口为 `node journal.mjs`。工作台、PDF、JPG和批量回传共用一份外置配置，不另选私有server、localflow或旧runtime。新电脑按[安装说明](docs/NEW-COMPUTER.md)接续。

[下载当前生产版](https://github.com/yunmuyu/journal-ai-production/releases/latest) · [安装、升级与回滚](docs/NEW-COMPUTER.md) · [更新日志](CHANGELOG.md)

## 内部组件

| 用途 | 入口 | 说明 |
|---|---|---|
| 普通制作与已有稿修订 | [portable-production](portable-production/README.md) | 核对来源与路线，公共 raster 处理JPG，direct-pdf处理可编辑PDF，独立质量门检查 |
| 密集矢量卡顿修订 | [局部栅格化](portable-production/direct-pdf/docs/AGENT-ENTRY.md#密集矢量数据导致卡顿) | 只替换经核实的密集曲线或散点组，输出 PDF 和必报记录 |
| 批量任务证据与独立复核 | [任务质量协议](portable-production/task-quality-workflow.md) | 输入契约、产物检查、复核记录；不替代视觉与语义判断 |
| 工作台派单、反馈与候选回传 | [执行器接入](docs/workbuddy-executor.md) | 兼容Agent领取持久任务，按路线调用公共工具，回传待终审 |
| 必要特殊格式或原生 Adobe 格式 | [兼容路线](docs/RELEASE-GUIDE.md#工作台与-adobe-兼容路线) | 保留production-runtime和协作工具；常规照片、截图与组合JPG不依赖Photoshop |

生产顺序：查历史成稿 → 核对当前 Word 与图源 → 选择支持的加工路线 → 生成候选 → 自动检查与实际视觉复核 → 发布 → 登记用户终审。已有稿优先修订；已验收文件受哈希保护，不能由普通候选覆盖。

主要目录如下。

```text
rules/                    机器可读的出版规则
portable-production/
  direct-pdf/             可编辑矢量、字体、出图和成品审计
  raster/                 JPG 路线
  preflight/              输入与密集矢量检查
  headless/               无头生产和来源识别
workbench/               任务、反馈、候选回传
production-runtime/      Adobe 兼容和原生格式
docs/                    操作说明与规则对照
tests/                   仓库回归和合成样例
```

起止框使用两端半圆的终止形状。带标题分隔线的分组按实际描边检查上下净距，图例和数据标注按实际墨迹测量。字号、线宽、栏宽和净距的数值取自 [期刊图件规则](rules/journal-rules.yaml)。SVG 转换须通过 Cairo 可用性和字形覆盖检查。源码候选通过检查后仍须另行验证正式环境再发布。

## 快速开始

1. 从 Release 下载 `journal-ai-production.zip` 与 `.sha256`，按安装指南校验后解压。
2. 使用 Python 3.12 或以上版本；复用已验证环境，或在独立环境安装锁定依赖。字体、Cairo DLL、Adobe 不随包分发。
3. 在包外准备机器配置和合法字体，运行依赖检查、字体检查与一次真实样本验收，再开始新批次。

```powershell
python scripts/release_bundle.py verify --root .
node journal.mjs doctor
node journal.mjs produce --input '<期次目录>' --output '<交付目录>'
node journal.mjs start --config '<机器配置.json>'
node journal.mjs produce --config '<机器配置.json>' --request '<本轮任务.json>'
```

不带工作台的做法见 [无头生产](docs/无头生产.md)。现行尺寸、字体和留白以 [规则对照](docs/规则对照.md) 为准。工作台仍可用于审校，默认不必启动。Illustrator 保留给合并和本机交互，不作为画图路线。

produce委托现有production-runner，JPG由同一执行器分流raster-batch。内部组件文档的直调示例只用于开发和特殊兼容，不是其他生产入口。具备条件时至少5图并行，Adobe串行；已有候选先复用，卡点记录并跳过，终审由用户完成。

### Linux 上从已核对的 PDF/SVG 出版出图

适用于已完成稿件和图号绑定、已明确来源及加工范围、已有 direct-pdf 批次规格的图件。云端 Linux 和 Ubuntu CI 可运行现有出图与物理检查。用 Node.js 和 Python 3.12 或以上版本，在独立 Python 环境安装 `portable-production/direct-pdf/requirements.txt`。SVG 路线还需系统 Cairo 运行库（Ubuntu 为 `libcairo2`），并确保 Cairo 能使用 SVG 所需字形。

```bash
node journal.mjs configure --python /path/to/venv/bin/python \
  --fonts /path/to/fonts.json --data /path/to/local-workspace \
  --config /path/to/machine.local.json

# 仅 SVG 来源需要此步。使用已核对的来源 SHA-256。
node journal.mjs prepare-vector --config /path/to/machine.local.json \
  --input /path/to/source.svg --sha256 '<已核对的 SHA-256>' \
  --output /path/to/intermediate.pdf --report /path/to/conversion.json

node journal.mjs figure-candidates --config /path/to/machine.local.json \
  --batch /path/to/batch.json --output /path/to/new-candidates
```

Linux 配置可省略 Word 目录。机器配置与字体方案留在仓库外，使用当前机器可访问的路径。字体文件相对路径以字体方案所在目录为准。生产缺少配置指定的字体时拦停。CI 只在临时目录生成合成字体和合成图。SVG 转换得到中间件后，将原 SVG、转换报告里的中间件哈希、页码和裁区绑定到制作证据，再按规格出图。候选目录与素材目录隔离。检查候选报告中的实际 PDF 栏宽、字号、字体嵌入、线宽、灰度及其他门禁，终审仍按现有流程执行。

Linux 的两种 `produce` 用法都可通过 `JFW_PATH_MAP_FILE` 读取本机映射表。表的格式为 `{"mappings":[["D:/图件","/mnt/图件"]]}`，目标请填写本机绝对路径。工作台配置、任务和素材原件无需为换机器改写，现有运行时锁和来源哈希照常核验。无头 `--input` 仍按原有路线处理，已核对的 PDF/SVG 批次规格可继续使用上面的 `figure-candidates`。

Word 批量取源与子图拆分、Visio/Office COM 导出、Windows OCR 自动遮罩均需在 Windows 工作机完成。先在工作机完成必要的取源和核对，再交接已绑定的 PDF/SVG 与制作规格。所需证据尚未确认或已被现有门禁拦停的图件继续留在原流程。

### 本地交付目录清点

从已核对的 Word 图号准备包外 JSON。例如目录内有“01 示例作者”，图 2 已确定拆成两个分图：

~~~json
[{"folder":"01 示例作者","author":"示例作者","numbers":["1","2.1","2.2"]}]
~~~

~~~powershell
node journal.mjs inventory --input '<交付根目录>' --expected '<预期图号.json>'
~~~

命令仅扫描指定作者目录的根层，按“作者-图号.pdf/.jpg/.jpeg”识别成品。缺图、额外图号、重复格式、主图与分图混放均报告并返回非零。清点通过时，标准输出按预期清单顺序列出相对路径和 SHA-256，可用于汇总置入前对照。

正式替换后可加 `--verify-pdf`，用安装了 PyMuPDF 的生产 Python（通过 `JFW_PYTHON` 指定）重新读取作者目录里的实际文件。页数、物理页框、裁切框或文件哈希不符时返回非零。页外文字对象和同一作者不同稿件同号图完全重复时列入人工核对项。可在每篇的输入中加 `verifiedHashes`（图号到 SHA-256 的映射），把已对照 Word 和原图的候选与最终交付绑定。哈希应在候选核对通过后登记，不应从待核对的成品反向填写。

临时探查成品 PDF 或原图可使用公共 PDF 环境中的 `python -m journal_pdf inspect <图件路径> --output <报告.json>`，查看 PDF 页尺寸、字体、文字、矢量路径和图像资源。可编辑成品的字号、线宽和渲染灰度继续复用 [direct-pdf 的成品审计](portable-production/direct-pdf/README.md)。

### 批量准备 Word 图源

独立候选的语义流程统一用 `node journal.mjs figure-agent prepare --config '<机器配置>' --job '<候选任务目录>' <来源图>`。同一入口支持 `complete`、`revision-brief`、`status` 和 `review`。完成时从机器配置读取字体方案，其他任务参数见 [语义入口说明](portable-production/direct-pdf/docs/AGENT-ENTRY.md)。

`node journal.mjs prepare-figures --input '<作者目录或批次根目录>' --output '<批次过程目录>'` 支持直接读取作者目录中的唯一 Word，也支持从批次根目录逐个读取作者子目录。输出包含图号、图题、媒体成员、裁切参数和文件哈希。续跑按稿件哈希和提取工具版本复用证据，并核对已提取素材的字节。终端提供唯一配对数和待判断清单，组合图、无唯一稿件和无法唯一配对等情况列明原因。没有成功提取任何稿件时，命令保留诊断并以非零状态退出。唯一配对表示取得 Word 媒体证据，制作前仍须核对原始附件、图件语义和是否拆分。

`sourceHints` 报告同图号唯一匹配、含原生文字和矢量图形的 SVG 候选。Word 对应多个媒体时优先核对各子图对应关系。确认附件对应后，可用 `node journal.mjs prepare-vector --config '<机器配置>' --input '<SVG>' --sha256 '<来源哈希>' --output '<中间PDF>' --report '<报告.json>'` 生成矢量中间件。候选仅凭文件名和对象类型匹配，仍须核对内容与子图顺序。

`routeDecisions` 逐图列出 PDF 真实绘制类型、Office 页件、Word 内嵌 EMF/WMF 或可解码位图及其来源证据。PDF 和位图探测使用装有生产依赖的 Python（`JFW_PYTHON`）。缺运行依赖、同图号竞争、多媒体或跨页、无法确定附件配对时保留待核状态。单个 Word 对象也可能含多个子图，`source-preparation` 仅允许准备保矢量中间件，子图范围仍须核对。

需要比较 SVG、Office 和 EMF/WMF 的实际画面时，为 `JFW_PYTHON` 指定安装了 `scripts/requirements-figure-pairing.txt` 的解释器，并给 `prepare-figures` 加 `--preview-cache '<过程缓存目录>'`。CairoSVG 与 Office 后台导出中间 PDF，缓存校验源文件、转换代码和中间件哈希。PyMuPDF 用来定位内容并渲染候选页，ImageHash 比对整图，OpenCV 定位局部。多页附件必须只有一页匹配。报告单列转换与其余耗时；局部定位坐标基于比对用的去白边预览，制作前须绑定到 PDF 原页坐标。

同号唯一候选采用 256 位 pHash 距离不超过 20。局部匹配采用 OpenCV 得分至少 0.72，并用局部 pHash 复核。多子图信号优先拦截，之后才按来源类型、图题和有效 DPI 进入加工队列。需要人工或模型复核的画面可通过 `--review-thumbnails '<独立目录>'` 输出为最长边 800 px 的拼图。返回 `visualReview`，包括需要核对的图件、四个可选标签与无法形成完整预览的原因。

已有直接 PDF 批次规格时，可用 `node journal.mjs figure-candidates --config '<机器配置>' --batch '<批次规格.json>' --output '<新候选目录>'` 制作本地候选。修改规格后，在另一个空候选目录运行并加 `--reuse-from '<上一轮候选目录>'`。素材快照、字号字体配置、规则和引擎一致时，可复用规格及全部校验文件字节一致的图。修改某张规格只重渲染该张，素材快照发生变化则重新验证全部候选。报告分别列出 `reused_ids` 和 `newly_rendered_ids`。该入口保留上一轮成果，仍需对新候选终审。

## 发布与维护

- 正式版本以 Git tag、GitHub Release、`RELEASE.json` 和下载包校验和共同确定。`files` 保持旧 runtime 安装契约，`portableFiles` 锁定当前制作程序。
- 后续小修从此基线建立短期分支，带针对性回归与更新记录发布补丁；不重写既有历史。
- 仓库保留完整工作台与兼容工具。本迁移包包含当前制作路线、工作台与公共脚本；GitHub 自动生成的 Source code 包包含完整仓库。
- 作者 Word、图件、字体、机器配置、缓存、生产台账和过程截图不进入公开发布包。交接这些资料应使用授权的私有归档。
- `HANDOFF-*`、旧 release notes 与 `CLOSEOUT-STATUS.md` 是历史证据，不代表当前任务状态。组件内部旧版号记录其沿革，整体交付版本以根目录 `RELEASE.json` 为准。

## 验收边界

软件测试、PDF 解析/渲染、字体描述完整性、视觉审核、InDesign 实际置入和印刷验收是不同检查。正式发布不表示任意图种全自动合格，也不表示已认证所有 Adobe、印刷 RIP 或新机器环境。统计图不得根据猜测数据重绘；不支持的输入应保留原件并明确转人工处理。
