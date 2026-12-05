# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.21] - 2026-12-05

### Fixed
- rebuild 判删路径静默复活封堵（0.1.14/0.1.15 判删复活族漏修面）：文件确认消失后内存判删生效、manifest 保存失败即静默分叉（磁盘旧账仍含该登记，零回滚零现形），重启 _load 从旧 manifest 重载——被判删的登记复活，与判删台账自相矛盾。现保存失败即回滚内存登记与磁盘旧账一致、判删不入台账（不写无中生有的判删记录）、persist_error 经 registry_notice 现形；_save/_record_dropped 回传持久化结果。复现 3/3→0/3；新增回归 2 例。

## [0.1] - 2026-11-22

### Added
- Self-serve MCP server for SOP retrieval (`run_server.py`, stdio transport).
- Local evaluation package: answers carry document name, version and section citations; documents never leave your machine.
- Community files: CONTRIBUTING, CODE_OF_CONDUCT, SECURITY.
