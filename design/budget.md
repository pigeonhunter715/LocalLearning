# 模型、硬件与运行预算

[返回系统设计](README.md)　·　[资源表](resources.csv)　·　[参数](defaults.json)

**四个数先看清**　首选模型相关的七个下载文件共 4.953 GB，推理程序与配套运行库再加 0.769 GB，共 5.723 GB，不含 Python 依赖。建议预留 15 GB 安装与解压空间，另设 10 GB 工作缓存。下载体积、安装占用、运行内存和显存是四种不同口径。文件大小采用十进制 GB，设备容量与内存门槛标为 GiB 或 MiB。

## 1　机器条件与调度

本机检查为 Windows 11 专业版、Ryzen 7 7435H（8 核 16 线程）、内存 15.74 GiB 可用总量、RTX 4060 Laptop 8188 MiB、D 盘当时空闲约 529 GiB。检查期间空闲显存一度只有 548 MiB，内存也曾低于 2 GiB。以下是起测门槛，不能替代实机测量。

| 情况 | 调度决策 |
|---|---|
| 空闲内存低于 2 GiB | 暂停批处理，允许看状态与轻量索引查询 |
| 空闲内存 2–4 GiB | 做去重、流式解码和文字解析。空闲达到 3 GiB 才试向量检索 |
| 空闲内存 ≥4 GiB、显卡忙 | 单个 CPU 任务，优先转写、OCR、建索引，4 线程起，视觉排队 |
| 空闲内存 ≥6 GiB、空闲显存 ≥5632 MiB | 试启动 4B 视觉模型，单并发、4096 上下文、每次最多三帧 |
| 显存余量小于 768 MiB 或推理失败 | 缩至单帧、降低图像尺寸，仍失败则卸载并保存进度。不能从单帧得出运镜结论 |

每 30 秒复查资源，重任务串行，合并同类请求降低加载次数，空闲 90 秒释放 GPU。不主动关掉游戏、ComfyUI 或其他软件。建议先在空闲时跑 10 分钟素材。若多次因内存等待影响日常使用，再核对机型规格考虑 32 GB 内存。加内存无法增加独立显存。

## 2　首选清单和替换依据

| 职责 | 选择与格式 | 下载量 | 为什么这样选 |
|---|---|---:|---|
| 规划、文字归纳、视觉分析 | [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) 的 [Unsloth GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/main) Q4_K_M ＋同仓 mmproj F16 | 2,741 + 672 MB | 一套模型兼顾中文与多帧理解。先关闭思考输出，结构化提取后再综合 |
| 多语种语音识别 | [Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) 的 [sherpa-onnx INT8 转换包](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) ＋ Silero VAD | 879 + 0.64 MB | CPU 跑语音，不占用显卡。用语音活动检测的区间定位片段 |
| 幻灯片、字幕、菜单 | [PP-OCRv5 mobile](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/OCR.html) 检测与识别，[RapidOCR ONNX](https://rapidai.github.io/RapidOCRDocs/main/en/model_list/) | 4.82 + 16.63 MB | 只识别变化区域，优先中英文，可在原始分辨率检查具体数值 |
| 语义检索 | [Qwen3-Embedding-0.6B Q8_0](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/tree/main) | 639 MB | CPU、1024 维，支持跨语种。用查询指令和关键词双路找证据 |
| 文本及图像推理 | [llama.cpp b13171 Windows CUDA 12.4 x64](https://github.com/ggml-org/llama.cpp/releases/tag/b13171) ＋ 同版 cudart | 378 + 391 MB | 与系统 PyTorch 分离。视觉投影器需与所用模型配套 |
| 分镜、转码、索引 | FFmpeg / FFprobe、PySceneDetect、OpenCV、SQLite FTS5、NumPy | 依赖另计 | 本机已有 FFmpeg 8.1.2、uv 和 Python 3.11，独立环境便于回滚 |

**4B 和 9B 怎么选。** [Qwen 官方模型卡](https://huggingface.co/Qwen/Qwen3.5-4B)中 VideoMME 有字幕成绩为 83.5 和 84.5，无字幕为 76.9 和 78.4。对应 [9B 量化文件](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/tree/main)加投影器约 6.60 GB，4B 约 3.41 GB。9B 权重约多 93%，在 8 GiB 显卡上会挤占图像编码、上下文和桌面的空间。官方原模型分数只用于筛选，不能当作选帧后本地量化版的成绩。优先对照 4B 的 Q5_K_M，额外约 403 MB，复用 4B 投影器。9B 仅当困难样本改善足够大再试，必要时部分层放 CPU。

**语音识别看中文和英文的差异。** [Qwen 自报的对照实验](https://huggingface.co/Qwen/Qwen3-ASR-0.6B)中，0.6B 和 1.7B 在 WenetSpeech net 的错误率分别为 5.97 和 4.97，LibriSpeech clean 为 2.11 和 1.63。这里选 CPU INT8 是对资源与质量的折中，上述数字不是转换版本地成绩。已有 faster-whisper small 仅作免费对照与故障备用，必须实测。若嘈杂中英混讲仍有大量术语错误，才对困难段测试 1.7B。要逐词定位可另测 ForcedAligner，不计入首装。

**先用文字和画面描述检索。** [Embedding 模型说明](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)给出查询指令格式。仅查询加任务描述，资料不加，末 token 池化并归一化。以文本检索为主，第一版不支持可靠的按图找相似镜头。若目标变成视觉相似检索，再单独评估图文联合向量模型；若已召回正确证据但排序差，再评估重排模型。

## 3　资源准备与自检

1. 按 [resources.json](resources.json) 的 path 分目录保存 default_models 和 runtime 共 9 个文件。JSON 内有精确字节数和上游摘要。Hugging Face 链接固定仓库提交，GitHub 固定发布记录，OCR 使用 [RapidOCR 配置](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml)中的 ModelScope 路径。第三方转换模型与原始模型分开记录，替换前复核许可与摘要。备选组不参与首装。
2. Python 用单独的 3.11 x64 虚拟环境。[依赖表](requirements-win311.txt)已用 uv 按可用 wheel 解析，尚未安装或联调。只保留 opencv-python-headless，避免多个 cv2 包相互覆盖。已有全局环境无需改动。部署时按清单指定 OCR 权重、关闭额外方向分类器，固定识别字典。ASR 解压后需 frontend、encoder、decoder 和 tokenizer。
3. 运行 [verify.py](verify.py) 可复查清单一致性、内存 SQLite 和 FFmpeg。提供可选参数时，再核对 9 个已下载文件的长度与 SHA-256。它不下载、不写入数据库、不访问网络。

```powershell
Set-Location -LiteralPath 'D:\LocalLearning\design'
$python = uv python find 3.11
& $python .\verify.py
# 下载完成后可另行核验
# & $python .\verify.py 'D:\LocalLearning'
```

下列为拟用的 [llama-server 参数](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)，在资源根目录下运行。正式服务由任务进程管理，启用本机鉴权。先测各自能否工作，避免同时拉起。视觉输入用带时间的多张图片，参见[多模态加载说明](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md)。

```text
llama-server -m models/vlm4/Qwen3.5-4B-Q4_K_M.gguf --mmproj models/vlm4/mmproj-F16.gguf -ngl 99 -c 4096 -np 1 --reasoning off --host 127.0.0.1 --port 8111
llama-server -m models/emb/Qwen3-Embedding-0.6B-Q8_0.gguf --embedding --pooling last -ngl 0 -c 2048 -np 1 --host 127.0.0.1 --port 8112
```

## 4　按学习量算成本

**容量。** 以平均总码率 3 Mbps、每小时 240 张代表图、每张约 100 KB、其余文本及索引每小时 6 MB 为规划值。原片每小时约 1.35 GB，新增知识数据每小时约 0.030 GB。原片已在本机且只记录路径时，新增原片空间按零算。按 100 小时计，全部另存约 138 GB，保留一成约 16.5 GB，只保留知识数据约 3 GB。后两种方案中，缺少原片的条目可能无法重新取帧。实际图片、码率与索引需按试跑测得的平均数替换。

- 累计新增 GB ≈ 小时数 ×（0.45 × 总码率 Mbps × 新增原片保留比例 + 0.030）。另留 15 GB 安装区、10 GB 临时区和备份。初始资料配额 100 GB，可调，D 盘剩余不足 60 GiB 暂停下载，不自动删除用户资料。
- 1024 维 float32 向量每条 4,096 字节，10 万条约 410 MB 裸向量，未含索引和出处。避免常驻大数组。缓存放入按月清理的独立目录，已复核的证据另存。

**网络成本。** 未授权前搜索与云端推理分别关闭，月预算 0 元。若要无人值守联网，需申请相应接口，启用后建议先设人民币 10 元的月上限，超限转本地或等待。部分服务可能需要独立账号、可用地域与访问凭据。

| 项目 | 单价口径 | 示例 |
|---|---|---|
| [OpenSearch 上海 Lite](https://help.aliyun.com/zh/open-search/ai-search-open-platform/billing-methods-and-billing-items) | 12 元 / 千次，按调用量折算，显式选 lite | 每任务 12 次约 0.144 元，30 个任务约 4.32 元 |
| [百炼 qwen3.5-flash 北京](https://help.aliyun.com/zh/model-studio/qwen3-5-flash) 可选文字复核 | 单请求输入 ≤128k 时，每百万输入 0.2 元、输出 2 元，普通非缓存价 | 每次 6,000 入、800 出约 0.0028 元，100 次约 0.28 元 |
| 本地推理 | 本机计算期间无云端模型调用费 | 若额外功率 80 W、运行 20 小时、电价 0.6 元/度，约 0.96 元，须按实际功率替换 |

示例搜索与复核合计约 4.60 元/月。费用按公开单价估算，未含其他服务、Codex 使用、免费额度、额外工具、重试或变动价。云端复核只发送允许外发的少量文字及去标识化上下文。疑难画面优先本地多帧复核。若大量任务只需生成短摘要且无保密要求，先比较云端小额调用与本机排队时间，再决定是否启用。搜索费与模型 token 是两笔账。

**速度。** 不用参数量猜本机速度。试跑时记录冷启动、热启动、每小时语音处理秒数、每组图片耗时、峰值占用、排队时间。串行总时长约等于解码分段时间 + 语音时长 × 语音实时因子 + 视觉组数 × 每组秒数 + OCR、归纳与索引耗时。单独列出等待用户显卡的时间。相同素材第二次处理只重跑未命中的缓存项。

## 5　如何验证性能和性价比

第一轮先做 10 分钟小样，再使用固定的 60 分钟验证集。建议各 15 分钟的中文课、中英混合讲解、软件录屏、无对白运动镜头。另选 2 篇 PDF、2 篇网页和 30 个有参考答案的问题。样本只使用可处理的材料，给每题标注来源、秒数或页码，分开调参与验收素材。以下为拟定门槛，没有实测结果。

| 关卡 | 指标和目标 | 不达标时的动作 |
|---|---|---|
| 战胜低成本基线 | 语音对比 Qwen ASR 与本机 Whisper。安静中文字符错误率目标 ≤8%，另报英语词错误率、专名命中和秒数 | 先调 VAD 切段和术语表，再只对困难片段测更大 ASR |
| 视觉 | 至少 30 个动作片段人工标注，运动方向和先后顺序正确 ≥85%，无依据的精确镜头参数为零 | 比较单帧、三帧、补采。先改善取样，再试 Q5 和 9B |
| OCR | 至少 50 个菜单或参数项，数值完全匹配 ≥90% | 优先重新裁剪与放大原图，失败标待核实 |
| 检索 | 30 题中至少 26 题在前 5 条命中正确证据，同时比较 FTS5 与混合检索 | 复查切块、查询词和字幕偏移，能召回却排错才试重排器 |
| 引用与权限 | 对已确认条目抽查 30 条，均可定位。过期、删除、无权外发的条目泄漏为零 | 停止相关发布，检查引用、派生缓存和项目隔离 |
| 可恢复性 | 重复导入不重复付费，断点重启不丢记录，连续 1 小时无显存溢出 | 限制分辨率和并发，失败任务回队列 |
| 长期效果 | 固定 10 个新任务，对比有无知识库的可采纳率、人工修订分钟数 | 修正通用规则，失效案例退出推荐，未通过的 Skill 保持草稿 |

在同一机器、相同样本、相同输入预算下，每种配置至少三次热运行取中位数，冷启动另记。优先通过质量、引用、隐私与稳定性门槛的配置，再比较**每条通过复核的独立知识成本**，即搜索、云端推理、电费和人工修订成本之和除以有效条数。没有有效条目时直接判失败。若新配置质量只相差两三道题，扩大验证集再做决定。

## 6　当前验证记录

已确认 Windows 本地 Python 3.11.13 的 SQLite 3.47.1 可运行给出的 schema，重复初始化、中文 FTS5、片段定位、撤权、过期、冲突与级联删除测试通过。FFmpeg 合成一秒音频转 16 kHz 单声道 PCM 通过。资源清单的长度、摘要字段格式及引用一致性通过。没有下载新权重，实际文件 SHA-256、视觉推理、ASR 和搜索效果尚未测试。

