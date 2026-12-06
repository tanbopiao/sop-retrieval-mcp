# 回归用例沉淀（tests/）

本目录是索骥（sop-retrieval-mcp）核心模块的回归测试载体。每次改动
（分块、检索、登记库、版本冲突、试用闸）之后，回归测试必须全绿方可提交：

```bash
python3 -m unittest discover -s tests -t .    # 仓库根目录下运行
```

范围说明：本套件纯标准库，覆盖 `sop_mcp` 内核（chunking/versions/retrieval/store/trial）；
`e2e_test.py`（MCP 协议端到端）与二进制格式解析依赖 `mcp/docx/pypdf`，不在干净环境回归范围。

## 回归范围与历史

| 日期 | 触发改动 | 回归结论 |
| --- | --- | --- |
| 2026-12-05 | 0.1.20 台账留证口同族漏修（复制散布漏修面）：trial.py 0.1.17/0.1.10 已封堵的「留证同秒撞名覆盖」「形状闸漏配」未同步到 store.py 两个留证口——①dropped_ledger.json 合法 JSON 但非 list（dict/标量）时 _load_dropped_ledger 静默当空台账返回，文件原地不动，下一次判删追加即整文件覆盖，0.1.18 专门建的判删历史证据被静默销毁零留证零回传；②manifest 与台账损坏留证用固定时戳名无同秒去重，同秒第二次留证 os.replace 静默覆盖旧留证（崩溃循环重启/测试连续构造场景第一份留证零痕迹消失），复现 repro_sopretr_1143 修复前 2/2 HIT、修复后 0/2；修复：台账装载统一形状闸（非 list 与不可解析同口径——留证带时戳＋同秒去重，ledger_error 经 registry_notice.ledger_notice 现形），manifest/台账留证名改 _stamped_evidence_name 同秒去重（trial 0.1.17 同款 -N 后缀）；unittest 66 测（新增台账留证口回归 4 例：形状畸形留证不销毁且判删追加不覆盖、台账同秒两份留证、manifest 同秒不覆盖旧留证、干净路径零噪音）全绿 | 台账留证口回归 4 例 |
| 2026-12-05 | 0.1.19 半截 JSON 损坏留证短路：0.1.17 损坏留证分支只覆盖「合法 JSON 但形状畸形」，非法 JSON（半截/损坏）在 get_license 内被 except Exception: pass 静默覆盖重签——留证分支对最需要它的场景不可达，零留证零回传、试用时钟被静默重置（constraint-runtime 0.8.0 覆盖写零防线同族，复现 repro_sop_0735 修复前 2/3 HIT、修复后 0/3）；修复：get_license 对「存在但解析失败」改响亮失败（LicenseUnreadableError，不覆盖不重签），check_trial 捕获后走既有留证＋回传路径（时戳留证＋同秒去重＋license_notice 当次与跨次持续可见，语义与 0.1.17 完全一致）；license 签发写入改 tmp+fsync+os.replace 原子替换（中断半截写不再销毁原文件，且残留损坏件下次启动走留证分支可见）；unittest 62 测（新增半截 JSON 损坏留证回归 5 例：当次留证回传、跨次持续可见、两次损坏两份留证、get_license 响亮失败不覆盖、原子写零 tmp 残迹）全绿 | 半截 JSON 损坏留证回归 5 例 |
| 2026-12-05 | 0.1.18 判删留痕易失覆盖：判删是破坏性操作（登记永久移除＋manifest 覆盖），但留痕只存易失的 last_rebuild_dropped——一次后续 rebuild 即覆盖、一次重启即归零，操作者错过当次就永久无迹（sop trial 0.1.17 留证固定名覆盖/重置零回传同族，复现 repro_sop_0343 修复前 3/4 HIT、修复后 0/4）；修复：判删历史改 append-only 持久台账 dropped_ledger.json（带时戳追加不覆盖，损坏隔离留证不阻塞启动，写失败降级内存留痕不阻塞判删），registry_notice 携带 dropped_history（total＋recent 截 20 条防膨胀）；unittest 57 测（新增判删历史持久留痕回归 5 例）＋E2E 全绿 | 判删历史持久留痕回归 5 例 |
| 2026-11-28 | 首次建立 unittest 回归套件（原 tests 为脚本式，干净环境不可发现），覆盖版本抽取/分块检索/登记库闭环/防篡改指纹/试用闸五域 | 16 例全绿 |
| 2026-12-02 | 0.1.2 引用一致性修复：related_passages 改紧邻段落＋出处标注 | 18 例＋E2E 全绿 |
| 2026-12-02 | 0.1.3 manifest 损坏防静默清空：损坏文件保留作据＋load_error 报告；原子写防中断损坏；重建丢弃留痕（新增 3 例） | 21 例＋E2E 全绿 |
| 2026-12-02 | 0.1.4 重建索引指纹复核：登记后同名替换件拒绝进索引、登记指纹不静默覆盖、changed 留痕＋清单标记（新增 1 例） | 22 例＋E2E 全绿 |
| 2026-12-03 | 0.1.5 重建路径瞬时故障 fail-closed：暂不可读不再当已删销毁登记（unreadable 留痕＋清单标记）；指纹复核与摄取指纹读取加守卫，TOCTOU OSError 不再打崩 Store 构造（新增 2 例） | 24 例＋E2E 全绿 |
| 2026-12-03 | 0.1.6 重建路径真删除与挂载未就绪分流：路径不可见且父目录不可达（疑似未挂载）保留登记标记 unreachable，父目录完好才按真删除丢弃（新增 1 例） | 25 例＋E2E 全绿 |
| 2026-12-03 | 0.1.7 摄取双读指纹复核：封印 sha 与内容读取两次独立打开，期间文件被换时元数据取自未封印内容，恢复后带毒版本标签永久入索引（版本驱动排序加权与冲突检测）——内容读取后复核指纹，不一致拒绝登记留痕；manifest 合法 JSON 非字典不再崩构造，与 0.1.3 损坏处理同口径（新增 2 例） | 27 例＋E2E 全绿 |
| 2026-12-03 | 0.1.8 幽灵登记版本标签驱动排序：version_boost 遍历全量登记 self.docs，同族投毒文件被指纹复核拦在索引外（changed_on_disk）后毒版本标签仍压低索引内合法文档排名（复现压幅 55%，0.863→0.388）——改 boost 只统计入索引 chunk，与被压分对象同一群体（新增 1 例） | 34 例＋E2E 全绿 |
| 2026-12-03 | 0.1.9 幽灵登记驱动冲突检测（0.1.8 同族未修面）：conflicts() 把全量登记传给 find_conflicts，被指纹复核拦在索引外的幽灵登记毒版本标签仍制造 multiple_versions 假冲突并建议 remove outdated files——改冲突检测只统计入索引 chunk，与排序口同一群体口径；附带修复 _save 失败静默转内存模式后 ingest 仍报成功不提示未持久化，返回补 persisted 字段（新增 2 例） | 30 例全绿 |
| 2026-12-03 | 0.1.10 畸形持久化状态裸崩（0.1.7 同族未修面）：0.1.7 只验 manifest 顶层形状（非 dict），条目形状未验——顶层合法 dict 但条目为字符串/缺 path 键时，_rebuild 在 meta["path"] 上 TypeError/KeyError，Store 构造崩、服务器启动即崩反复重启（fail-crash 而非 fail-closed 降级）；同族试用闸：license.json 合法 JSON 但缺 expires_at/日期畸形/顶层非 dict 时 check_trial KeyError/ValueError 裸崩，ingest 工具整个不可用——改条目级形状闸逐条剔除畸形条目并 load_error 留痕（合法条目不受牵连），畸形许可保留作据（.corrupt）后按缺失重新签发（新增 2 例） | 32 例＋E2E 全绿 |
| 2026-12-04 | 0.1.11 幽灵登记驱动诊断报告（0.1.9 同族未修面）：0.1.9 修了 MCP 口 store.conflicts() 索引群体口径，诊断工具口 check_version_conflicts(store.docs) 仍把全量登记传给 find_conflicts——幽灵登记（changed_on_disk/unreadable）毒版本标签场外制造 multiple_versions 假冲突并建议 remove outdated files，且报告不含任何幽灵状态——改用 store.conflicts() 索引群体口径＋报告补 documents_not_indexed（changed_on_disk/unreadable/unreachable 可见，Markdown 补「Registered but not searchable」小节）（新增 2 例） | 34 例＋E2E 全绿 |
| 2026-12-04 | 0.1.12 上下文扩展把段内序号当全文位置：build_chunks 的 part 按节重编号（每节从 1 重新计数），BM25Index.search 上下文扩展却用全文档范围 \|part差\|==1 当「紧邻」判据——命中 A 节的上下文混进 B 节无关内容；同节无相邻块时兜底按全文档 part 排序抓前两块（重编号后即任意他节开头）——改紧邻判据限同节、兜底限同节最近块、同节无其他块诚实空上下文（新增 3 例） | 37 例＋E2E 全绿 |
| 2026-12-04 | 0.1.13 同族同版本异内容冲突漏报：find_conflicts 旧判据 len(versions) > 1 只认「多版本」，同族两份文档版本标签相同（改版没 bump 版本号）时零告警——两套不同程序穿同一版本外衣恰是操作员拿错程序的高危场景，而字节 sha 分不清「同程序双格式」（字节必不同）与「同版本异内容」——摄取补封内容级指纹 text_sha（空白归一化文本哈希）、冲突检测按内容指纹判同版本异内容（same_version_different_content 新类型）、旧版 manifest 缺指纹在重建时兜旧版补齐（读取失败保持静默不猜）、附带修复冲突报告版本列表按字符串排序 "10.0" 排 "9.0" 前的口径失真（新增 5 例） | 42 例＋E2E＋压测＋只读降级全绿 |
| 2026-12-04 | 0.1.14 删除静默降级不回传＋重启复活（0.1.9 同族未修面）：0.1.9 给 ingest 口补了 persisted 回传，remove 口漏——_save 失败静默转内存模式后 remove_document 照常 pop 内存登记并返回 {"removed"}，不回传持久化状态；重启后 _load 从磁盘重载，被删文档复活、过期程序版本重新可被检索（fail-unsafe，删除是治理动作，不可持久化的删除是假删除）——改降级模式拒绝删除（fail-closed 留 error），成功路径回传 persisted=True（新增 1 例） | 43 例＋E2E＋压测＋只读降级全绿 |

## 回归铁律

1. **防篡改指纹回归**：`test_防篡改指纹现形` 永不删除——文件改动必须经指纹重索引，静默替换不允许；
2. **重复摄取跳过回归**：未改动的文件按 sha256 指纹跳过，保证幂等；
3. **持久化重建回归**：manifest 重建后检索结果必须一致；
4. 新增行为先加回归用例再改实现（红→绿）。
| 2026-12-04 | 0.1.15 删除口 persisted 谎报（0.1.14 同族未修面）：0.1.14 只挡「进班时已降级」（前置 writable 检查），但 _rebuild 末尾的 _save 可能在删除过程中失败（磁盘中途转只读，OSError 静默置 writable=False）——persisted=True 是硬编码，保存失败也照报成功，重启后 _load 从旧 manifest 重载、被删文档复活；ingest 口回传 persisted=self.writable（_save 之后取实时值）口径正确，删除口同族多路径防线不对等——改删除后核验真实持久化结果，保存失败即回滚内存登记（与磁盘旧账一致）并报错不伪装成功（新增 1 例） | 44 例＋E2E＋压测＋只读降级全绿 |
| 2026-12-04 | 0.1.16 重建留痕有写无读（兜底注释当已留痕同族）：load_error（manifest 损坏降级重建、畸形条目剔除）与 last_rebuild_dropped（文件判删）只存在 Store 内部属性，_load 注释声称「surface the failure so the operator can recover」「record it so the operator can see what silently disappeared」，但 MCP 工具回传零携带——重启后操作者看到干净的空文档列表，无法分辨「从未摄取」「登记被毁」「判删」，宣称的恢复路径不可达；现 Store 新增 registry_notice() 统一出口，ingest/search/list/check_versions 四工具回传携带 registry_notice（新增 4 例） | 48 例＋E2E＋压测＋只读降级全绿 |
| 2026-12-04 | 0.1.17 试用闸留证覆盖＋损坏重发零回传（0.1.16 留痕有写无读同族）：①畸形许可留证用固定名 .corrupt，同一数据目录第二次损坏时 os.replace 覆盖第一次留证（store.py manifest 留证 0.1.3 起即带时戳，试用闸同族漏改；同秒损坏还会撞名）——改带时戳留证＋同秒去重序号，两次损坏两份留证并存；②畸形许可保留作据、新许可重新签发后 check_trial 回传零携带——操作者看到干净的全新 30 天试用，无法分辨「正常首签」与「许可被毁后试用时钟被重置」，留证写了没人读等于没留痕——改当次回传携带 license_notice，且留证在场期间每次后续调用持续携带（损坏历史不因重发在操作面消失），ingest_documents 口接线，trial_status 整包自动携带；干净路径零噪音不误报（新增 4 例＋改 1 例断言） | 52 例＋E2E＋压测＋只读降级全绿 |
| 2026-12-07 | 0.1.25 畸形条目身份零留痕销毁（0.1.16/0.1.18 留痕同族漏修面）：0.1.10 对 manifest 合法 JSON 但条目形状畸形只剔条目＋报数量——键名身份无证据文件（对比：整个 manifest 不可解析时有 .corrupt- 留证）、无台账记录（对比：磁盘确认消失的判删有 dropped_ledger），load_error 只存内存，下次 _save 覆写 manifest 后身份永久销毁、一次重启连数量都归零，操作者无法定位损失、无法针对性重摄取；现身份进 load_error（截前 10 个防膨胀）并记入判删台账（reason=malformed_manifest_entry，判删路径同步标注 confirmed_deleted，两类损失性质可分辨），写失败降级内存留痕并经 persist_error 现形（新增 6 例） | 85 例＋E2E＋压测＋只读降级全绿 |
