# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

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
