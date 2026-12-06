# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.24] - 2026-12-06

### Fixed
- 摄取口冲突打印裸崩收口（0.1.13 同族漏修）：`tools/ingest_cli.py` 的冲突打印在 0.1.13 引入 `same_version_different_content` 冲突类型（单数 `version` 键）后仍一律取 `c["versions"]`——改写忘升版场景（同族两文件、正文同标同一版本、内容不同）下摄取成功、打印冲突即 `KeyError: 'versions'` 裸崩 exit 1，冲突恰恰在最该现形的摄取口把现形过程炸掉（MCP 口 `check_versions` 原样回传不受影响）。现按冲突类型分路渲染，未知类型回退 `get` 取值不再崩。复现 1/1→0/1；新增回归 1 例（73/73 全绿，子进程实跑 CLI 锁退出码）。

## [0.1.23] - 2026-12-05

### Fixed
- CJK 检索收口：`chunking.tokenize` 的分词正则 `[a-z0-9]+` 纯 ASCII——中文文档 chunk 零 token（不入倒排索引）、中文查询零 token（search 直接返回空列表），中文 SOP 语料摄取成功、登记正常却整体静默不可检索，零结果与「无匹配」不可分辨。现正则补 CJK 统一表意文字（含扩展A）单字切分 `[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff]`：无分词器依赖的纯正则方案下，单字粒度是 BM25 匹配中文的可用口径，与拉丁词干 token 同池计分。复现 4/4→0/4；新增回归 3 例（78/78 全绿）。

## [0.1.22] - 2026-12-05

### Fixed
- 读出口浅引用泄漏封堵（agent-eval-engine 0.4.3 / constraint-runtime 0.8.3 同族）：`registry_notice()` 的 `dropped_history.recent` 此前用 `list()` 浅拷贝——列表壳是新的，但条目 dict 与内部 append-only 判删台账共享引用，调用方拿到回传后原地私改条目即毒化内存台账，下一次 `_record_dropped` 全量 flush 把改写冲上盘 `dropped_ledger.json`，持久判删历史被无辜改写永久污染、与真实篡改不可分辨。现条目 `copy.deepcopy` 快照出户，回传与内部账本脱钩。复现 2/2→0/2；新增回归 1 例（75/75 全绿）。

## [0.1.21] - 2026-12-05

### Fixed
- rebuild 判删路径静默复活封堵（0.1.14/0.1.15 判删复活族漏修面）：文件确认消失后内存判删生效、manifest 保存失败即静默分叉（磁盘旧账仍含该登记，零回滚零现形），重启 _load 从旧 manifest 重载——被判删的登记复活，与判删台账自相矛盾。现保存失败即回滚内存登记与磁盘旧账一致、判删不入台账（不写无中生有的判删记录）、persist_error 经 registry_notice 现形；_save/_record_dropped 回传持久化结果。复现 3/3→0/3；新增回归 2 例。

## [0.1] - 2026-11-22

### Added
- Self-serve MCP server for SOP retrieval (`run_server.py`, stdio transport).
- Local evaluation package: answers carry document name, version and section citations; documents never leave your machine.
- Community files: CONTRIBUTING, CODE_OF_CONDUCT, SECURITY.
