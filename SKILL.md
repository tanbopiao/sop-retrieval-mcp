---
name: sop-retrieval-mcp
description: 本地 SOP 规程检索自助评测包：摄取 PDF/DOCX/文本规程，版本感知检索，每条答案带文档名/版本/章节出处；文件指纹防篡改现形，中文可检索，文档不出机器。MCP stdio 服务＋离线诊断 CLI。
---

# 索骥 · SOP 检索自助评测包

当需要让操作员/智能体在仓库或现场规程里找「当下唯一正确的做法」时使用：本地摄取自己的 SOP 文档，提问返回最相关段落并附文档名、版本、章节出处，操作员先核验再执行。全程本机运行，文档不上传。

## 用法

```bash
# 安装（PyPI）
pip install sop-retrieval-mcp

# 或从源码：三步快速开始
python tools/ingest_cli.py /path/to/your/sop/folder   # 摄取，重复执行安全
python run_server.py                                   # 启动 MCP 服务（stdio）
```

MCP 客户端（Claude Desktop、Cursor 等）连接配置可用 `uvx` 免克隆：

```json
{
  "mcpServers": {
    "sop-retrieval": {
      "command": "uvx",
      "args": ["sop-retrieval-mcp"]
    }
  }
}
```

支持格式：`.pdf`（须含文本层）、`.docx`、`.txt`、`.md`、`.csv`、`.json`、`.log`。中文语料可检索（单字切分入倒排索引）。

服务提供五个工具：`ingest_documents`（摄取）、`search_procedure`（检索，带出处）、`list_documents`（已载文档与版本）、`check_versions`（版本冲突标记）、`trial_status`（评估期状态）。

只想做一次健康检查？用离线诊断 CLI：摄取一个文件夹并报告版本冲突、元数据缺失、陈旧文档、覆盖缺口与检索自测，见 DIAGNOSTIC_README.md。

架构逻辑见 ARCHITECTURE.md，路线图见 ROADMAP.md，范围与限制先读 SCOPE.md。

## 输出说明

- 每条检索结果附 `[文档 · 版本 · 章节]` 出处三元组与紧邻段落；同族多版本时高版本加权靠前，冲突经 `check_versions` 显式标记（含「同版本异内容」高危型：改版没升版本号的两套程序）；
- 文件被改动即指纹失配现形：`list_documents` 以 `integrity: changed_on_disk` 标记，替换件不进索引、登记不被静默覆盖；源文件暂不可读按 fail-closed 保留登记（`integrity: unreadable`），恢复后重新摄取即恢复；
- 检索结果是决策支持不是批准的作业规程：系统找并引用段落，不重写、不概括、不保证段落是完整答案，操作员必须对照引用原文核验后执行；
- 30 天免费评估期，自首次运行起计，文档数不限。
