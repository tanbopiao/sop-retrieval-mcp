#!/usr/bin/env python3
"""One-command ingestion: load a folder of SOP files and print a summary.

Usage:
    python tools/ingest_cli.py <folder> [--data-dir DIR]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sop_mcp.store import Store
from sop_mcp import trial


def main():
    ap = argparse.ArgumentParser(description="Ingest SOP documents")
    ap.add_argument("folder")
    ap.add_argument("--data-dir", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))
    args = ap.parse_args()

    lic = trial.check_trial(args.data_dir)
    print("Trial: %s" % lic["message"])
    if not lic["ok"]:
        sys.exit(1)

    store = Store(args.data_dir)
    result = store.ingest_folder(args.folder)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    conflicts = store.conflicts()
    if conflicts:
        print("\nVersion conflicts detected:")
        for c in conflicts:
            # v0.1.24: 冲突打印面同族漏修——0.1.13 引入
            # same_version_different_content 冲突类型（单数 version 键）后，
            # 本打印仍一律取 c["versions"]，改写忘升版场景下摄取成功、
            # 打印冲突即 KeyError 裸崩（exit 1）。现按类型分路渲染，
            # 未知类型回退 get 取值不再崩。
            if c.get("type") == "same_version_different_content":
                print(" - %s: same version %s with different content (%s)" % (
                    c["family"], c.get("version", "?"),
                    ", ".join(c.get("documents", []))))
            else:
                print(" - %s: versions %s (%s)" % (
                    c["family"], ", ".join(c.get("versions", ["?"])),
                    ", ".join(c.get("documents", []))))
    print("\nDone. Start the MCP server with: python run_server.py")


if __name__ == "__main__":
    main()
