# 索骥 · 架构逻辑

> 按图索骥：规程检索的本质，是沿着**版本**这条线索找到当下唯一正确的做法。命名即架构，全仓结构由这个名字生长而来。

## 一、设计立场

仓库/现场作业里最贵的事故，往往是操作员手里拿的是旧版规程。索骥把「规程检索」做成一个可自证清白的本地组件，立场四条：

1. **检索可溯源**：每条答案必须带出处——文档名、版本、章节，操作员先核验再执行；
2. **版本即线索**：文档族按版本归并，同族多版本并存时高版本加权靠前，冲突显式标记不静默；
3. **防篡改现形**：文件改动即指纹失配，重索引不静默覆盖，登记不被静默清空；
4. **本地即边界**：一切在本机运行，文档不出机器；范围承诺以 SCOPE.md 为准，范围外不承诺。

## 二、数据流（摄取 → 索引 → 检索 → 出证）

```
tools/ingest_cli.py（或 MCP 工具 ingest_documents）
   │  支持 .pdf/.docx/.txt/.md/.csv/.json/.log；重复摄取安全
   ▼
chunking.read_document ──► split_sections ──► chunk_text（目标长度＋重叠）
   │  PDF 取文本层；DOCX 解析；文本指纹 sha256[:12]
   ▼
versions.py：抽取版本号 / 生效日期 / 替代关系（supersedes），按文档族归并
   │
   ▼
store.Store（登记层，manifest 原子写）
   │  未变文件按指纹跳过；改动即现形（integrity: changed_on_disk）
   │  源文件暂不可读按 fail-closed 保留登记不进索引（integrity: unreadable）
   ▼
retrieval.BM25Index（纯 Python 检索，无外部服务）
   │  命中带 doc_id / version / section 出处；同族高版本 version_boost 加权
   ▼
server.py（MCP，stdio 传输）
   ingest_documents / search_procedure / list_documents / check_versions / trial_status
```

外围两件：

- **冲突检测**（`versions.find_conflicts`）：两型冲突分开记——同族多版本（`multi_version`）与同族同版本异内容（`same_version_different_content`，按空白归一化内容指纹 `text_sha` 判定，改版没升版本号的两套程序现形，同程序双格式不误报）；版本列表按数值排序，不犯 "10.0" 排 "9.0" 前的口径失真；
- **离线诊断 CLI**（`tools/`，DIAGNOSTIC_README）：一次跑完摄取体检——版本冲突、元数据缺失、陈旧文档、覆盖缺口、检索自测，不外传任何文档文本。

## 三、关键设计

1. **登记层完整性纪律（fail-closed，不静默）**：manifest 损坏保留为 `manifest.corrupt-<时间戳>` 供追查、原子写防中断损坏；重建时源文件缺失被丢弃的记入 `last_rebuild_dropped`、暂不可读的保留登记并留痕 `last_rebuild_unreadable`——一次瞬时故障不允许销毁全部登记证据；指纹复核带 TOCTOU 守卫，文件在分块后、取指纹前被替换时降级 `unreadable` 显式留痕，不裸崩不静默。
2. **指纹双口径**：文件级 sha256[:12] 管「同一文件变没变」；内容级 `text_sha`（空白归一化文本哈希）管「同版本外衣下内容是否两套」——字节哈希分不清同程序双格式与改版未升号，内容指纹才分得清。
3. **只读降级**：数据目录只读时降级为内存运行，不启动即崩；恢复可写后重新摄取即落盘。
4. **试用闸**：30 天评估期，期限与状态可查（`trial_status`），凭证原子写、损坏留证，不静默重置。
5. **零重依赖检索**：BM25 纯 Python 实现，无向量库、无网络调用——检索质量依赖文档本身（清晰的标题、章节、版本标记），系统找并引用段落，不重写不概括、不保证段落是完整答案。

## 四、目录

```
sop_mcp/chunking.py     文档读取（PDF 文本层/DOCX/文本）、分节分块、指纹
sop_mcp/versions.py     版本/生效日期/替代关系抽取、文档族归并、冲突检测
sop_mcp/store.py        登记层：manifest 原子写、指纹跳过、完整性标记
sop_mcp/retrieval.py    BM25 检索（纯 Python），出处三元组返回
sop_mcp/server.py       MCP 服务（stdio），五个工具
sop_mcp/trial.py        30 天评估闸
tools/ingest_cli.py     一条命令摄取
tests/                  五域回归＋E2E＋压测＋只读降级；tests/regression.md
SCOPE.md                范围与限制（先读）
DIAGNOSTIC_README.md    离线诊断 CLI 用法
```

## 五、诚实边界

- 检索结果是决策支持，不是批准的作业规程，不带任何合规认证；操作员必须对照引用原文核验后执行；
- 扫描版 PDF 无文本层不可提取；文档质量决定检索质量；
- 无用户管理、无权限、无审计——本机可访问者皆可查询；多站点共享、ERP 集成属托管生产版，不在本包承诺内；
- 文档更新后需重新摄取，无后台监听服务。
