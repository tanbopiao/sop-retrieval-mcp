"""MCP server exposing SOP retrieval tools (stdio transport)."""
import os
import sys
import tempfile

from mcp.server.fastmcp import FastMCP

from .store import Store, _dir_writable
from . import trial


def _resolve_data_dir():
    """Pick the first writable data directory.

    Hosted sandboxes often mount the package tree read-only; the old
    package-adjacent default then crashed the server at import time.
    Order: SOP_MCP_DATA env -> package-adjacent data/ -> ~/.sop-mcp ->
    system temp dir. The returned dir is always writable (or, for the
    temp-dir last resort, the best available attempt).
    """
    env = os.environ.get("SOP_MCP_DATA")
    if env:
        return env
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(here, "data"),
        os.path.expanduser("~/.sop-mcp"),
        os.path.join(tempfile.gettempdir(), "sop-mcp-data"),
    ]
    for cand in candidates:
        if _dir_writable(cand):
            return cand
    return candidates[-1]


DATA_DIR = _resolve_data_dir()

mcp = FastMCP("sop-retrieval")
store = Store(DATA_DIR)


@mcp.tool()
def ingest_documents(folder_path: str) -> dict:
    """Load SOP documents (txt/md/csv/json/log) from a folder into the
    retrieval index. Re-ingesting unchanged files is a no-op."""
    lic = trial.check_trial(DATA_DIR)
    if not lic["ok"]:
        return {"error": lic["message"]}
    result = store.ingest_folder(folder_path)
    result["trial"] = lic["message"]
    # v0.1.17: 试用闸损坏重发留痕接入操作面——许可被毁重置试用时钟时
    # 操作者须能分辨，trial_status 整包已携带，ingest 口补接线
    if lic.get("license_notice"):
        result["license_notice"] = lic["license_notice"]
    # v0.1.16: 装载/重建留痕统一出口——损坏降级与判删清单须在操作面现形
    result["registry_notice"] = store.registry_notice()
    return result


@mcp.tool()
def search_procedure(query: str, top_k: int = 5) -> dict:
    """Search loaded SOPs for an answer to an operational question.
    Returns matching passages with full source attribution: document,
    version, section and excerpt. Latest document version is preferred
    when several versions of the same procedure are loaded."""
    hits = store.search(query, top_k=max(1, min(top_k, 20)))
    return {
        "query": query,
        "results": [
            {
                "answer_excerpt": h["text"],
                "related_passages": h.get("context", ""),
                "source": {
                    "document": h["doc_id"],
                    "version": h["version"],
                    "section": h["section"],
                    "part": h["part"],
                },
                "relevance": h["score"],
            }
            for h in hits
        ],
        "note": "Verify the version above is the one your operators should follow.",
        # v0.1.16: 检索零结果时操作者须能分辨「无匹配」与「登记被毁/判删」
        "registry_notice": store.registry_notice(),
    }


@mcp.tool()
def list_documents() -> dict:
    """List all loaded SOP documents with their detected versions."""
    # v0.1.16: 空列表不再沉默——损坏降级/判删留痕随回传现形
    return {"documents": store.list_documents(),
            "registry_notice": store.registry_notice()}


@mcp.tool()
def check_versions() -> dict:
    """Detect version conflicts: multiple versions of the same procedure
    loaded at once, which can cause operators to follow outdated steps."""
    return {"conflicts": store.conflicts(),
            "registry_notice": store.registry_notice()}


@mcp.tool()
def trial_status() -> dict:
    """Show evaluation period status."""
    return trial.check_trial(DATA_DIR)


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
