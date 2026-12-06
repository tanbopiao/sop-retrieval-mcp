#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SOP 检索核心模块回归测试（unittest，纯标准库，可在干净环境运行）。

回归范围：每次改动后必须全绿的历史用例——
  1. 版本元数据抽取：版本号/生效日期/替代关系/文档族归并/冲突检测；
  2. 分块与检索：分节、滑窗分块、BM25 索引与版本加权排序；
  3. 登记库闭环：摄取→检索→删除→持久化重建；
  4. 防篡改指纹：文件内容 sha256 指纹，改动即重索引现形（回归核心）；
  5. 试用闸：许可签发与到期判定。

运行：python3 -m unittest discover -s tests -t .   （仓库根目录下）
不依赖 docx/pypdf/mcp——server 壳与二进制解析不在本回归范围。
"""
import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO)

chunking = importlib.import_module("sop_mcp.chunking")
versions = importlib.import_module("sop_mcp.versions")
retrieval = importlib.import_module("sop_mcp.retrieval")
store_mod = importlib.import_module("sop_mcp.store")
trial = importlib.import_module("sop_mcp.trial")
sys.path.insert(0, os.path.join(_REPO, "tools"))
diagnose_cli = importlib.import_module("diagnose_cli")

SAMPLE = """SOP-WH-001: WAREHOUSE RECEIVING PROCEDURE
Version: 2.3
Effective Date: 2026-09-01
Supersedes: Version 2.2 dated 2026-03-15

1. PURPOSE
This procedure defines the receiving steps for inbound goods.

2. BEFORE UNLOADING
2.1 Verify the delivery vehicle seal number against the ASN.
2.2 Confirm the dock assignment on the dock schedule board.

3. INSPECTION
3.1 Check the temperature recorder for chilled goods.
3.2 Reject the delivery if the reading exceeds 8 degrees Celsius.
"""


def _write_sop(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class 版本抽取回归(unittest.TestCase):
    def test_版本号抽取(self):
        self.assertEqual(versions.extract_version(SAMPLE, "x.txt"), "2.3")

    def test_生效日期抽取(self):
        self.assertEqual(versions.extract_effective_date(SAMPLE), "2026-09-01")

    def test_替代关系抽取(self):
        self.assertIn("2.2", versions.extract_supersedes(SAMPLE))

    def test_文档族归并(self):
        self.assertEqual(versions.doc_family("SOP_v2.1.docx"),
                         versions.doc_family("SOP_v3.0.docx"))

    def test_同族多版本记冲突(self):
        docs = {
            "a.txt": {"family": "sop", "version": "1.0"},
            "b.txt": {"family": "sop", "version": "2.0"},
        }
        self.assertEqual(len(versions.find_conflicts(docs)), 1)

    def test_同族同版本异内容记冲突(self):
        """0.1.13：find_conflicts 旧判据 len(versions) > 1 只认「多版本」，
        同族两份文档版本标签相同（改版没 bump 版本号）时零告警——
        两套不同程序穿同一版本外衣恰恰是操作员拿错程序的高危场景。
        内容指纹不同须记 same_version_different_content 冲突。"""
        docs = {
            "a.txt": {"family": "sop", "version": "2.1",
                      "text_sha": "aaaa00000001"},
            "b.txt": {"family": "sop", "version": "2.1",
                      "text_sha": "bbbb00000002"},
        }
        confs = versions.find_conflicts(docs)
        self.assertEqual([c["type"] for c in confs],
                         ["same_version_different_content"])
        self.assertEqual(confs[0]["version"], "2.1")
        self.assertEqual(sorted(confs[0]["documents"]), ["a.txt", "b.txt"])

    def test_同族同版本同内容不误报(self):
        """0.1.13：同一份程序存成两种格式（字节 sha 必不同，内容指纹
        相同）不得被记成冲突——字节指纹做不了这个判断，内容指纹可以。"""
        docs = {
            "a.txt": {"family": "sop", "version": "2.1",
                      "text_sha": "aaaa00000001"},
            "b.md": {"family": "sop", "version": "2.1",
                     "text_sha": "aaaa00000001"},
        }
        self.assertEqual(versions.find_conflicts(docs), [])

    def test_缺指纹条目同版本不猜冲突(self):
        """0.1.13：旧版条目缺 text_sha 时不得凭空猜冲突（静默而非误报），
        与「兜旧版」重建补齐路径配合：补齐后检测即生效。"""
        docs = {
            "a.txt": {"family": "sop", "version": "2.1"},
            "b.md": {"family": "sop", "version": "2.1",
                     "text_sha": "bbbb00000002"},
        }
        self.assertEqual(versions.find_conflicts(docs), [])

    def test_冲突报告版本按数值排序(self):
        """0.1.13 附带面：报告 versions 列表按字符串排序时 "10.0" 排在
        "9.0" 前，报告口径失真——改数值排序。"""
        docs = {
            "a.txt": {"family": "sop", "version": "9.0"},
            "b.txt": {"family": "sop", "version": "10.0"},
        }
        confs = versions.find_conflicts(docs)
        self.assertEqual(confs[0]["versions"], ["9.0", "10.0"])


class 分块与检索回归(unittest.TestCase):
    def test_分节(self):
        text = "Intro line\n\nPURPOSE:\nDo the thing.\n\nSAFETY:\nBe careful."
        sections = chunking.split_sections(text)
        titles = [t.rstrip(":") for t, _ in sections]
        self.assertIn("PURPOSE", titles)
        self.assertTrue(any("SAFETY" in t for t in titles))
        self.assertTrue(any("Do the thing." in s for _, s in sections))

    def test_滑窗分块有重叠(self):
        chunks = chunking.chunk_text(SAMPLE * 3, target=200, overlap=40)
        self.assertGreater(len(chunks), 1)

    def test_分词(self):
        toks = chunking.tokenize("Verify the seal number")
        self.assertIn("verify", toks)

    def test_bm25检索命中(self):
        idx = retrieval.BM25Index()
        chunks = chunking.build_chunks(
            _write_sop(tempfile.mkdtemp(), "SOP-WH-001_Receiving.txt", SAMPLE),
            "SOP-WH-001_Receiving.txt")[0]
        idx.add_chunks(chunks)
        hits = idx.search("seal number", top_k=3)
        self.assertTrue(hits and "seal" in hits[0]["text"].lower())

    def test_中文分词非空(self):
        # 0.1.23 回归：旧正则 [a-z0-9]+ 纯 ASCII，中文文本零 token、
        # chunk 不入倒排索引、中文查询零结果，与「无匹配」不可分辨。
        toks = chunking.tokenize("仓库收货流程：核对封条编号")
        self.assertTrue(toks, "CJK text must produce tokens")
        self.assertIn("仓", toks)

    def test_中文文档中文查询命中(self):
        # 0.1.23 回归：中文 SOP 摄取成功后，中文查询必须命中，
        # 零结果与「无匹配」必须可分辨。
        cjk = ("PURPOSE:\n本规程用于仓库收货区的人员管理。\n\n"
               "SAFETY:\n操作叉车前必须佩戴安全帽，检查封条编号并登记。\n")
        idx = retrieval.BM25Index()
        chunks = chunking.build_chunks(
            _write_sop(tempfile.mkdtemp(), "SOP-WH-002_收货.txt", cjk),
            "SOP-WH-002_收货.txt")[0]
        self.assertTrue(chunks)
        idx.add_chunks(chunks)
        hits = idx.search("封条编号", top_k=3)
        self.assertTrue(hits, "CJK query must hit CJK corpus")
        self.assertIn("封条", hits[0]["text"])

    def test_英文对照检索不受CJK改动影响(self):
        # 0.1.23 回归：CJK 单字切分并入同一正则后，拉丁词干 token 仍原样。
        toks = chunking.tokenize("Verify the SEAL-123 number")
        self.assertEqual(toks, ["verify", "the", "seal", "123", "number"])

    def test_高版本加权靠前(self):
        idx = retrieval.BM25Index()
        for ver, text in (("1.0", SAMPLE), ("2.0", SAMPLE.replace("2.3", "2.0"))):
            for i, t in enumerate(chunking.chunk_text(text)):
                idx.add_chunks([{
                    "doc_id": "doc-" + ver,
                    "family": "doc",
                    "version_tuple": tuple(int(x) for x in ver.split(".")),
                    "section": "body",
                    "part": i,
                    "text": t,
                }])
        hits = idx.search("receiving steps", top_k=5, version_boost={"doc": (2, 0)})
        self.assertTrue(hits)
        self.assertEqual(hits[0]["doc_id"], "doc-2.0")

    def test_上下文带出处标注(self):
        # 0.1.2 回归：related context 每段必须带 doc/version/section/part
        # 出处标注，操作员可核验——裸文本即破口。
        idx = retrieval.BM25Index()
        long_doc = SAMPLE + "".join(
            "\n%d. APPENDIX SECTION %d\nAdditional verification step %d "
            "for the receiving dock and seal number.\n" % (10 + i, i, i)
            for i in range(8))
        chunks, err = chunking.build_chunks(
            _write_sop(tempfile.mkdtemp(), "SOP-WH-001_Receiving.txt", long_doc),
            "SOP-WH-001_Receiving.txt")
        for c in chunks:      # Store._rebuild 在真实链路中填充 version
            c["version"] = "2.3"
        idx = retrieval.BM25Index()
        idx.add_chunks(chunks)
        hits = idx.search("seal number", top_k=3)
        self.assertTrue(hits)
        ctx = hits[0].get("context", "")
        self.assertTrue(ctx, "context must not be empty")
        for seg in ctx.split("\n---\n"):
            self.assertRegex(seg, r"^\[SOP-WH-001_Receiving\.txt v\d+(\.\d+)* · §.+ · part \d+\]")

    def test_上下文取真相邻部分(self):
        # 0.1.2 回归：context 是同文档紧邻 part（±1），不再是任意前4块。
        idx = retrieval.BM25Index()
        for i in range(4):
            idx.add_chunks([{
                "doc_id": "doc-a", "family": "doc-a",
                "version_tuple": (1, 0), "section": "s", "part": i,
                "text": "part %d content about seal" % i,
            }])
        hits = idx.search("seal", top_k=1)
        self.assertTrue(hits)
        parts = [int(p) for p in
                 __import__("re").findall(r"part (\d+)", hits[0]["context"])]
        hit_part = hits[0]["part"]
        self.assertTrue(parts and all(abs(p - hit_part) == 1 for p in parts),
                        "context must only contain adjacent parts, got %s" % parts)


class 上下文同节配对回归(unittest.TestCase):
    """0.1.12 回归：part 按节重编号，上下文扩展曾把段内序号当全文位置——
    跨节 |part差|==1 配对无关章节（S1），同节无相邻块时兜底 sibs[:2]
    抓任意其他节开头（S2）。修复后上下文只出命中块自己的节。"""

    @staticmethod
    def _idx():
        idx = retrieval.BM25Index()
        chunks = [
            {"doc_id": "sop", "family": "sop", "version_tuple": (2, 0),
             "section": "RECEIVING", "part": 1,
             "text": "receiving dock inspection verify seal number manifest"},
            {"doc_id": "sop", "family": "sop", "version_tuple": (2, 0),
             "section": "RECEIVING", "part": 2,
             "text": "receiving count quantity discrepancy report supervisor"},
            {"doc_id": "sop", "family": "sop", "version_tuple": (2, 0),
             "section": "SAFETY", "part": 1,
             "text": "safety incident reporting injury escalation"},
            {"doc_id": "sop", "family": "sop", "version_tuple": (2, 0),
             "section": "SAFETY", "part": 2,
             "text": "safety fire drill schedule evacuation"},
            {"doc_id": "sop", "family": "sop", "version_tuple": (2, 0),
             "section": "CLEANUP", "part": 1,
             "text": "spill cleanup kit location absorbent"},
        ]
        idx.add_chunks(chunks)
        return idx

    def test_跨节part差一不配对(self):
        # S1：命中 §RECEIVING part1，§SAFETY part2 的 |part差|==1，
        # 修复前被当「紧邻」塞进上下文。
        hits = self._idx().search("receiving dock seal", top_k=1)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["section"], "RECEIVING")
        for sec, _ in __import__("re").findall(
                r"§(.+?) · part (\d+)", hits[0].get("context", "")):
            self.assertEqual(sec, "RECEIVING",
                             "context leaked cross-section passage §%s" % sec)

    def test_兜底不抓任意他节(self):
        # S2：命中 §CLEANUP part1（该节仅一块，无同节相邻），修复前
        # fallback sibs[:2] 抓来 RECEIVING/SAFETY 的块当上下文。
        hits = self._idx().search("spill cleanup kit", top_k=1)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["section"], "CLEANUP")
        ctx = hits[0].get("context", "")
        for sec, _ in __import__("re").findall(r"§(.+?) · part (\d+)", ctx):
            self.assertEqual(sec, "CLEANUP",
                             "fallback context leaked §%s" % sec)

    def test_同节紧邻不受影响(self):
        # 合法面：同节 ±1 紧邻配对照常工作。
        hits = self._idx().search("receiving dock seal", top_k=1)
        parts = [int(p) for p in __import__("re").findall(
            r"part (\d+)", hits[0].get("context", ""))]
        self.assertEqual(parts, [2])


class 登记库闭环回归(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.sops = os.path.join(self.tmp, "sops")
        os.makedirs(self.sops)
        _write_sop(self.sops, "SOP-WH-001_Receiving.txt", SAMPLE)
        _write_sop(self.sops, "SOP-WH-002_Putaway.txt",
                   SAMPLE.replace("RECEIVING", "PUTAWAY").replace("2.3", "1.1"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_摄取检索删除闭环(self):
        st = store_mod.Store(self.data)
        r = st.ingest_folder(self.sops)
        self.assertEqual(len(r["added"]), 2)
        self.assertTrue(st.search("seal number"))
        st.remove_document("SOP-WH-002_Putaway.txt")
        self.assertEqual(len(st.list_documents()), 1)

    def test_重复摄取按指纹跳过(self):
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        r2 = st.ingest_folder(self.sops)
        self.assertEqual(r2["skipped_unchanged"], sorted(os.listdir(self.sops)))

    def test_摄取口冲突打印同版本不同内容不崩(self):
        """0.1.24：ingest_cli 冲突打印面同族漏修——0.1.13 引入
        same_version_different_content 冲突类型（单数 version 键）后，
        ingest_cli 的冲突打印仍一律取 c["versions"]，改写忘升版场景
        （同族两文件、正文同标 2.1、内容不同）下摄取成功、打印冲突即
        KeyError 裸崩 exit 1——冲突恰恰在最该现形的摄取口把现形过程
        炸掉。现按类型分路渲染，摄取全程 exit 0 且冲突正常现形。"""
        import subprocess
        _write_sop(self.sops, "SOP-WH-009_Audit_v2.1.txt",
                   SAMPLE.replace("RECEIVING", "AUDIT").replace("2.3", "2.1"))
        _write_sop(self.sops, "SOP-WH-009_Audit_v2.2.txt",
                   SAMPLE.replace("RECEIVING", "AUDIT").replace("2.3", "2.1")
                         .replace("Verify the delivery vehicle seal number",
                                  "Check the pallet quality"))
        proc = subprocess.run(
            [sys.executable, os.path.join(_REPO, "tools", "ingest_cli.py"),
             self.sops, "--data-dir", self.data],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("same version 2.1 with different content", proc.stdout)
        self.assertIn("SOP-WH-009_Audit_v2.1.txt", proc.stdout)
        self.assertIn("SOP-WH-009_Audit_v2.2.txt", proc.stdout)

    def test_防篡改指纹现形(self):
        """文件被改后 sha256 指纹变化，重摄取不再跳过而是重索引——篡改现形。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        target = os.path.join(self.sops, "SOP-WH-001_Receiving.txt")
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n4. TAMPERED APPENDIX\n")
        r = st.ingest_folder(self.sops)
        self.assertIn("SOP-WH-001_Receiving.txt", r["added"])
        self.assertNotIn("SOP-WH-001_Receiving.txt", r["skipped_unchanged"])

    def test_持久化重建(self):
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        st2 = store_mod.Store(self.data)  # 新实例从 manifest 重建
        self.assertEqual(len(st2.list_documents()), 2)
        self.assertTrue(st2.search("temperature recorder"))

    def test_manifest损坏不静默清空(self):
        """manifest 损坏时保留损坏文件作据并报错，绝不拿空注册表覆盖。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            f.write("{corrupted json!!")
        st2 = store_mod.Store(self.data)
        self.assertEqual(st2.docs, {})
        self.assertTrue(st2.load_error)  # 损坏必须现形，不能无声
        leftovers = [n for n in os.listdir(self.data)
                     if n.startswith("manifest.json.corrupt-")]
        self.assertEqual(len(leftovers), 1)  # 损坏文件保留可追查

    def test_manifest原子写无临时残留(self):
        """正常写入后 manifest 可加载，且不留 .tmp 中间文件。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        self.assertEqual(os.listdir(self.data), ["manifest.json"])
        with open(os.path.join(self.data, "manifest.json"),
                  encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 2)

    def test_文件被删后重建记录丢弃清单(self):
        """源文件被移走时重建会丢弃该文档，但丢弃动作必须留痕可查。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        os.remove(os.path.join(self.sops, "SOP-WH-001_Receiving.txt"))
        st2 = store_mod.Store(self.data)  # 重建触发丢弃
        self.assertEqual(st2.last_rebuild_dropped,
                         ["SOP-WH-001_Receiving.txt"])
        self.assertEqual(len(st2.list_documents()), 1)

    def test_同名替换文件重建不复核指纹(self):
        """0.1.4：登记后同名文件被整体替换时，重建索引必须重算指纹——
        替换件不得顶着旧版本号进索引，登记指纹不得被静默覆盖。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        target = os.path.join(self.sops, "SOP-WH-001_Receiving.txt")
        sealed_sha = st.docs["SOP-WH-001_Receiving.txt"]["sha"]
        with open(target, "w", encoding="utf-8") as f:
            f.write("TOTALLY DIFFERENT CONTENT v9.9\n")
        st2 = store_mod.Store(self.data)  # 重建触发指纹复核
        self.assertEqual(st2.last_rebuild_changed,
                         ["SOP-WH-001_Receiving.txt"])
        # 替换件不进索引：检索不到替换后的内容
        self.assertFalse(st2.search("TOTALLY DIFFERENT"))
        # 登记指纹不被静默覆盖，留待操作员重新摄取确认
        self.assertEqual(st2.docs["SOP-WH-001_Receiving.txt"]["sha"],
                         sealed_sha)
        # 清单可见失合标记
        entry = [d for d in st2.list_documents()
                 if d["doc_id"] == "SOP-WH-001_Receiving.txt"][0]
        self.assertEqual(entry["integrity"], "changed_on_disk")
        # 重新摄取后指纹更新、恢复可检索
        r = st2.ingest_folder(self.sops)
        self.assertIn("SOP-WH-001_Receiving.txt", r["added"])
        self.assertTrue(st2.search("TOTALLY DIFFERENT"))

    def test_暂不可读不销毁登记(self):
        """0.1.5：文件存在但暂不可读（权限收紧、挂载未就绪、解析失败）时，
        重建不得把它当「已删除」清除登记——瞬时故障按 fail-closed 保留
        登记并显式标记，修复后重新摄取即恢复。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        target = os.path.join(self.sops, "SOP-WH-001_Receiving.txt")
        sealed_sha = st.docs["SOP-WH-001_Receiving.txt"]["sha"]
        os.remove(target)
        os.makedirs(target)  # 同路径变成目录：存在但不可读
        st2 = store_mod.Store(self.data)  # 重启触发重建
        # 登记保留，不被销毁
        self.assertIn("SOP-WH-001_Receiving.txt", st2.docs)
        self.assertEqual(st2.last_rebuild_unreadable,
                         ["SOP-WH-001_Receiving.txt"])
        self.assertEqual(st2.last_rebuild_dropped, [])
        # 不可读文档的内容不进索引
        hits = st2.search("seal number")
        self.assertNotIn("SOP-WH-001_Receiving.txt",
                         {h["doc_id"] for h in hits})
        # 清单显式标记 unreadable
        entry = [d for d in st2.list_documents()
                 if d["doc_id"] == "SOP-WH-001_Receiving.txt"][0]
        self.assertEqual(entry["integrity"], "unreadable")
        # 登记指纹未被覆盖；源文件恢复后重新摄取即恢复可检索
        self.assertEqual(st2.docs["SOP-WH-001_Receiving.txt"]["sha"],
                         sealed_sha)
        os.rmdir(target)
        _write_sop(self.sops, "SOP-WH-001_Receiving.txt", SAMPLE)
        r = st2.ingest_folder(self.sops)
        # 登记未销毁且内容与指纹一致：按 unchanged 跳过，重建时恢复进索引
        self.assertIn("SOP-WH-001_Receiving.txt", r["skipped_unchanged"])
        self.assertTrue(st2.search("seal number"))

    def test_指纹复核读取异常不崩构造(self):
        """0.1.5：分块成功后、指纹复核读取前文件被替换（TOCTOU）时，
        裸读取的 OSError 不得打崩 Store 构造——单个竞态文档不能让
        服务器启动即挂，应降级为 unreadable 显式留痕。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        target = os.path.join(self.sops, "SOP-WH-001_Receiving.txt")
        os.remove(target)
        os.makedirs(target)  # 指纹读取将遇 IsADirectoryError
        orig_build = chunking.build_chunks
        # 模拟「分块成功、指纹读取失败」的竞态窗口
        chunking.build_chunks = (
            lambda path, doc:
            ([{"doc_id": doc, "section": "S", "part": 1, "text": "t"}],
             None))
        try:
            st2 = store_mod.Store(self.data)  # 修复前此处裸崩
        finally:
            chunking.build_chunks = orig_build
        self.assertIn("SOP-WH-001_Receiving.txt", st2.docs)
        self.assertEqual(st2.last_rebuild_unreadable,
                         ["SOP-WH-001_Receiving.txt"])

    def test_挂载未就绪不销毁登记(self):
        """0.1.6：源目录整体暂不可见（网络盘/NFS/USB 未挂载的典型表现
        是路径不存在，而非存在但不可读）时，重建不得把它当「已删除」
        清空登记——0.1.5 只堵了「存在但不可读」，「暂不可见」是同一
        瞬时故障的另一半。父目录不可达时按 fail-closed 保留登记并
        显式标记 unreachable，重新挂载后重启即恢复；父目录完好而文件
        确实不在时才按真删除丢弃。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        sealed_sha = st.docs["SOP-WH-001_Receiving.txt"]["sha"]
        # 模拟挂载未就绪：源目录整体消失
        hidden = self.sops + "_unmounted"
        os.rename(self.sops, hidden)
        try:
            st2 = store_mod.Store(self.data)  # 重启触发重建
            # 登记保留，不被销毁（夹具两份登记全部处于不可达路径下）
            self.assertIn("SOP-WH-001_Receiving.txt", st2.docs)
            self.assertIn("SOP-WH-002_Putaway.txt", st2.docs)
            self.assertEqual(sorted(st2.last_rebuild_unreachable),
                             ["SOP-WH-001_Receiving.txt",
                              "SOP-WH-002_Putaway.txt"])
            self.assertEqual(st2.last_rebuild_dropped, [])
            # 不可达文档的内容不进索引
            hits = st2.search("seal number")
            self.assertNotIn("SOP-WH-001_Receiving.txt",
                             {h["doc_id"] for h in hits})
            # 清单显式标记 unreachable
            entry = [d for d in st2.list_documents()
                     if d["doc_id"] == "SOP-WH-001_Receiving.txt"][0]
            self.assertEqual(entry["integrity"], "unreachable")
            # 登记指纹未被覆盖
            self.assertEqual(st2.docs["SOP-WH-001_Receiving.txt"]["sha"],
                             sealed_sha)
        finally:
            os.rename(hidden, self.sops)
        # 重新挂载后重启：登记恢复、内容重新进索引
        st3 = store_mod.Store(self.data)
        self.assertEqual(st3.last_rebuild_unreachable, [])
        self.assertEqual(st3.last_rebuild_dropped, [])
        self.assertTrue(st3.search("seal number"))
        # 对照：父目录完好而文件确实不在 → 仍按真删除丢弃留痕
        os.remove(os.path.join(self.sops, "SOP-WH-002_Putaway.txt"))
        st4 = store_mod.Store(self.data)
        self.assertEqual(st4.last_rebuild_dropped,
                         ["SOP-WH-002_Putaway.txt"])
        self.assertNotIn("SOP-WH-002_Putaway.txt", st4.docs)

    def test_摄取期间文件被换拒绝登记(self):
        """0.1.7：摄取封印指纹与内容读取是两次独立打开，期间文件被整体
        替换时，version/supersedes 等元数据取自从未封印的内容；重建复核
        虽拦住替换件入索引，但文件恢复后（与封印指纹吻合）重建会把带毒
        版本标签永久打在合法内容上——版本号驱动排序加权与冲突检测。
        修复后：内容读取后复核指纹，不一致拒绝登记并留痕（fail-closed）。"""
        st = store_mod.Store(self.data)
        target = os.path.join(self.sops, "SOP-WH-001_Receiving.txt")
        poisoned = SAMPLE.replace("2.3", "9.9")
        orig_read = chunking.read_document

        def swapped_read(path, *a, **kw):
            if os.path.abspath(path) == os.path.abspath(target):
                with open(target, "w", encoding="utf-8") as f:
                    f.write(poisoned)
            return orig_read(path, *a, **kw)

        with mock.patch.object(chunking, "read_document", swapped_read):
            r = st.ingest_folder(self.sops)
        # 指纹与内容不一致：拒绝登记并留痕
        self.assertNotIn("SOP-WH-001_Receiving.txt", r["added"])
        self.assertIn("SOP-WH-001_Receiving.txt",
                      [e["file"] for e in r["errors"]])
        self.assertNotIn("SOP-WH-001_Receiving.txt", st.docs)
        # 文件恢复后重新摄取：版本标签来自封印内容，不带毒
        _write_sop(self.sops, "SOP-WH-001_Receiving.txt", SAMPLE)
        st2 = store_mod.Store(self.data)
        r2 = st2.ingest_folder(self.sops)
        self.assertIn("SOP-WH-001_Receiving.txt", r2["added"])
        self.assertEqual(st2.docs["SOP-WH-001_Receiving.txt"]["version"],
                         "2.3")

    def test_manifest形态异常不崩构造(self):
        """0.1.7：manifest 是合法 JSON 但不是登记字典（如数组、标量）时，
        不得让 Store 构造崩溃——与 0.1.3 的损坏处理同口径：保留作据、
        报告 load_error、登记重建为空。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump(["not", "a", "registry"], f)
        st2 = store_mod.Store(self.data)  # 不得抛异常
        self.assertEqual(st2.docs, {})
        self.assertTrue(st2.load_error)
        leftovers = [n for n in os.listdir(self.data)
                     if n.startswith("manifest.json.corrupt-")]
        self.assertEqual(len(leftovers), 1)

    def test_幽灵登记版本标签不驱动排序(self):
        """0.1.8：version_boost 只统计当前入索引的文档——被指纹复核拦在
        索引外的登记（changed_on_disk/unreadable/unreachable）版本标签
        不得压低同族合法文档排名。此前 boost 遍历全量登记：同族投毒文件
        摄取（毒版本合法封印）后被换回合法内容，毒版本标签留在登记里，
        索引内合法文档被按「过期版本」压分 0.45——幽灵登记在场外驱动
        排序，复现实测压幅 55%。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        clean_score = st.search("seal number", top_k=1)[0]["score"]
        # 同族投毒文档：文件名带 v9.9、内容自称 version 9.9，摄取时
        # 指纹与内容一致（毒版本合法封印入登记）
        poison_name = "SOP-WH-001_Receiving_v9.9.txt"
        _write_sop(self.sops, poison_name,
                   SAMPLE.replace("2.3", "9.9"))
        st.ingest_folder(self.sops)
        # 毒文件被换回合法内容 → 指纹复核拦住，不入索引（0.1.7 防线）
        _write_sop(self.sops, poison_name, SAMPLE)
        st2 = store_mod.Store(self.data)
        self.assertEqual(
            [d for d in st2.list_documents()
             if d["doc_id"] == poison_name][0]["integrity"],
            "changed_on_disk")
        self.assertNotIn(poison_name,
                         {c["doc_id"] for c in st2.index.chunks})
        # 幽灵登记的 9.9 不得进入 boost，合法文档排名不受压
        fam = versions.doc_family(poison_name)
        self.assertEqual(st2.version_boost().get(fam), (2, 3))
        ghost_score = st2.search("seal number", top_k=1)[0]["score"]
        self.assertAlmostEqual(ghost_score, clean_score, places=4)

    def test_幽灵登记不驱动冲突检测(self):
        """0.1.9：conflicts() 只统计当前入索引的文档——幽灵登记（被指纹
        复核拦在索引外的 changed_on_disk/unreadable/unreachable 登记）
        不得在场外制造假冲突。此前 conflicts() 把全量登记传给
        find_conflicts：同族毒版本文件摄取（毒版本合法封印）后被换回
        合法内容，冲突报告仍含毒版本并建议「remove outdated files」，
        与实际可用面（索引）不符。与 0.1.8 version_boost 同族。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        # 同族投毒文档：v9.9 摄取时指纹与内容一致（合法封印入登记）
        poison_name = "SOP-WH-001_Receiving_v9.9.txt"
        _write_sop(self.sops, poison_name,
                   SAMPLE.replace("2.3", "9.9"))
        st.ingest_folder(self.sops)
        # 毒文件被换回合法内容 → 指纹复核拦住，不入索引（0.1.7 防线）
        _write_sop(self.sops, poison_name, SAMPLE)
        st2 = store_mod.Store(self.data)
        self.assertEqual(
            [d for d in st2.list_documents()
             if d["doc_id"] == poison_name][0]["integrity"],
            "changed_on_disk")
        # 幽灵登记的 9.9 不得驱动冲突报告
        fam = versions.doc_family(poison_name)
        self.assertNotIn(fam, {c["family"] for c in st2.conflicts()})
        # 索引内真实的多版本冲突仍正常报告
        _write_sop(self.sops, "SOP-WH-003_Shipping_v1.0.txt",
                   SAMPLE.replace("RECEIVING", "SHIPPING")
                         .replace("2.3", "1.0"))
        _write_sop(self.sops, "SOP-WH-003_Shipping_v3.0.txt",
                   SAMPLE.replace("RECEIVING", "SHIPPING")
                         .replace("2.3", "3.0"))
        st3 = store_mod.Store(self.data)
        st3.ingest_folder(self.sops)
        ship_fam = versions.doc_family("SOP-WH-003_Shipping_v1.0.txt")
        self.assertIn(ship_fam, {c["family"] for c in st3.conflicts()})

    def test_幽灵登记不驱动诊断口冲突检测(self):
        """0.1.11：诊断工具口 check_version_conflicts 改收 Store、走
        store.conflicts() 索引群体口径——0.1.9 只修了 MCP 口，诊断口
        仍把全量登记 store.docs 传给 find_conflicts，幽灵登记
        （changed_on_disk）的毒版本标签场外制造 multiple_versions
        假冲突并建议「remove outdated files」。注意：run_diagnosis
        会重新摄取，内容变化且可解析的文件被设计内重索引；本例锁的
        是构造重建后（未重新摄取）幽灵在场时诊断口检测函数本身。"""
        _write_sop(self.sops, "SOP-WH-005_Picking_v1.0.txt",
                   SAMPLE.replace("RECEIVING", "PICKING").replace("2.3", "1.0"))
        _write_sop(self.sops, "SOP-WH-005_Picking_v2.0.txt",
                   SAMPLE.replace("RECEIVING", "PICKING").replace("2.3", "2.0"))
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        # 幽灵登记：v9.9 摄取时合法封印，随后被换回合法内容
        poison = "SOP-WH-005_Picking_v9.9.txt"
        _write_sop(self.sops, poison,
                   SAMPLE.replace("RECEIVING", "PICKING").replace("2.3", "9.9"))
        st.ingest_folder(self.sops)
        _write_sop(self.sops, poison,
                   SAMPLE.replace("RECEIVING", "PICKING").replace("2.3", "1.0"))
        st2 = store_mod.Store(self.data)  # 只构造重建，不重新摄取
        self.assertEqual(
            [d for d in st2.list_documents()
             if d["doc_id"] == poison][0]["integrity"],
            "changed_on_disk")
        # 诊断口不得产出具 9.9 毒版本标签的假冲突（v1.0/v2.0 真实冲突仍在）
        conflicts = diagnose_cli.check_version_conflicts(st2)
        self.assertNotIn("9.9", json.dumps(conflicts))
        fam = versions.doc_family(poison)
        self.assertIn(fam, {c["family"] for c in conflicts})

    def test_不可读幽灵登记诊断可见且无假冲突(self):
        """0.1.11 同族：unreadable 幽灵登记（文件被换成同名目录，重建
        读失败留登记）同样不得驱动诊断报告假冲突，且须在
        documents_not_indexed 中可见。"""
        _write_sop(self.sops, "SOP-WH-006_Returns_v1.0.txt",
                   SAMPLE.replace("RECEIVING", "RETURNS").replace("2.3", "1.0"))
        _write_sop(self.sops, "SOP-WH-006_Returns_v2.0.txt",
                   SAMPLE.replace("RECEIVING", "RETURNS").replace("2.3", "2.0"))
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        v2 = os.path.join(self.sops, "SOP-WH-006_Returns_v2.0.txt")
        os.remove(v2)
        os.mkdir(v2)  # 同名目录 → 重建读取失败，登记保留
        report = diagnose_cli.run_diagnosis(self.sops, data_dir=self.data)
        not_indexed = {d["document"]: d["state"]
                       for d in report["documents_not_indexed"]}
        self.assertEqual(not_indexed.get("SOP-WH-006_Returns_v2.0.txt"),
                         "unreadable")
        # 索引内只剩 v1.0，单版本不构成冲突
        ret_conflicts = [f for f in report["findings"]
                         if f["type"] == "multiple_versions"
                         and "RETURNS" in json.dumps(f).upper()]
        self.assertEqual(ret_conflicts, [])

    def test_manifest条目畸形不崩构造(self):
        """0.1.10：manifest 顶层是合法 dict 但条目形状畸形（字符串、
        缺 path 键）时，不得让 Store 构造崩溃——0.1.7 只验了顶层形状，
        条目畸形时 _rebuild 在 meta["path"] 上 TypeError/KeyError 裸崩，
        服务器启动即崩反复重启。畸形条目须逐条剔除（fail-closed）并
        留痕，合法条目不受牵连。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump({
                "good.txt": st.docs["SOP-WH-001_Receiving.txt"],
                "bad_str": "corrupted-entry",
                "bad_shape": {"sha": "abc", "family": "x", "version": "1.0"},
            }, f)
        st2 = store_mod.Store(self.data)  # 不得抛异常
        self.assertNotIn("bad_str", st2.docs)
        self.assertNotIn("bad_shape", st2.docs)
        self.assertIn("good.txt", st2.docs)
        self.assertTrue(st2.load_error)
        self.assertIn("malformed", st2.load_error)

    def test_摄取结果回传持久化状态(self):
        """0.1.9：ingest_folder 返回须携带 persisted 字段——_save 失败
        后 writable=False 静默转内存模式，登记只在内存，重启全丢；
        此前返回仍报 added 成功且无任何未持久化提示，调用方无法感知。"""
        st = store_mod.Store(self.data)
        r = st.ingest_folder(self.sops)
        self.assertTrue(r["persisted"])
        # 阻断原子写的临时落点（目录占位 manifest.json.tmp，open 报
        # IsADirectoryError）→ _save 捕获 OSError 转内存模式。不用
        # chmod 模拟：沙箱内 root 身份会绕过只读位，拦不住写入。
        os.makedirs(os.path.join(self.data, "manifest.json.tmp"))
        try:
            _write_sop(self.sops, "SOP-WH-004_Extra.txt",
                       SAMPLE.replace("RECEIVING", "EXTRA")
                             .replace("2.3", "1.0"))
            r2 = st.ingest_folder(self.sops)
            self.assertIn("SOP-WH-004_Extra.txt", r2["added"])
            self.assertFalse(r2["persisted"])
        finally:
            os.rmdir(os.path.join(self.data, "manifest.json.tmp"))

    def test_删除回传持久化状态且降级拒绝(self):
        """0.1.14：删除是治理动作，不可持久化的删除是假删除——
        _save 失败后 writable=False 静默转内存模式，此前 remove_document
        照常 pop 内存登记并返回成功、不回传持久化状态，重启后被删文档
        从磁盘重载复活、过期程序版本重新可被检索（fail-unsafe）。现修：
        降级模式拒绝删除（fail-closed），成功路径回传 persisted=True。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        # 降级模式：删除须被拒绝并留 error，不得照常成功
        st.writable = False
        r = st.remove_document("SOP-WH-002_Putaway.txt")
        self.assertIn("error", r)
        self.assertIn("SOP-WH-002_Putaway.txt", st.docs)  # 未被删
        # 可写模式：正常删除回传 persisted，重启不复活
        st.writable = True
        r2 = st.remove_document("SOP-WH-002_Putaway.txt")
        self.assertTrue(r2["persisted"])
        self.assertNotIn("SOP-WH-002_Putaway.txt", st.docs)
        st2 = store_mod.Store(self.data)
        self.assertNotIn("SOP-WH-002_Putaway.txt", st2.docs)

    def test_删除过程中保存失败不谎报成功(self):
        """0.1.15：0.1.14 只挡「进班时已降级」，但 _rebuild 末尾的 _save
        可能在删除过程中失败（磁盘中途转只读，OSError 静默置
        writable=False）——此前 persisted=True 硬编码，保存失败也照报
        成功，重启后从旧 manifest 重载、被删文档复活。现修：删除后核验
        真实持久化结果，保存失败即回滚内存登记并报错，不伪装成功。"""
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        # 用目录占位 manifest.json.tmp，让 _save 的 open(tmp,'w') 真实
        # OSError（root 下 chmod 拦不住写，这是无特权环境的最小手段）
        blocker = os.path.join(self.data, "manifest.json.tmp")
        os.makedirs(blocker)
        try:
            r = st.remove_document("SOP-WH-002_Putaway.txt")
            self.assertFalse(r.get("persisted"))
            self.assertNotIn("removed", r)
            self.assertIn("error", r)
            self.assertIn("rolled back", r["error"])
            # 回滚：内存登记与磁盘旧账一致，文档仍在且可检索
            self.assertIn("SOP-WH-002_Putaway.txt", st.docs)
        finally:
            shutil.rmtree(blocker, ignore_errors=True)
        # 恢复可写后正常删除不受影响（新实例重新探测可写；manifest 未被
        # 更新，文档仍在登记中）
        st1 = store_mod.Store(self.data)
        self.assertIn("SOP-WH-002_Putaway.txt", st1.docs)
        r2 = st1.remove_document("SOP-WH-002_Putaway.txt")
        self.assertTrue(r2["persisted"])
        st2 = store_mod.Store(self.data)
        self.assertNotIn("SOP-WH-002_Putaway.txt", st2.docs)

    def test_同版本异内容摄取后冲突现形(self):
        """0.1.13 端到端：同族同版本不同内容的两份文档摄取后，
        conflicts() 须报 same_version_different_content；同内容双格式
        不误报；旧版 manifest（无 text_sha）经重建补齐后检测生效。"""
        _write_sop(self.sops, "SOP-WH-001_Receiving_v2.3.md",
                   SAMPLE.replace("exceeds 8 degrees",
                                  "exceeds 9 degrees"))
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        types = {c["type"] for c in st.conflicts()}
        self.assertIn("same_version_different_content", types)
        # 同内容双格式：字节不同、内容相同 → 不误报
        _write_sop(self.sops, "SOP-WH-003_Shipping.txt",
                   SAMPLE.replace("RECEIVING", "SHIPPING"))
        _write_sop(self.sops, "SOP-WH-003_Shipping.md",
                   SAMPLE.replace("RECEIVING", "SHIPPING"))
        st2 = store_mod.Store(self.data)
        st2.ingest_folder(self.sops)
        for c in st2.conflicts():
            if c["type"] == "same_version_different_content":
                self.assertNotIn("SOP-WH-003_Shipping.md",
                                 c["documents"])
        # 旧版 manifest 兜旧版：抹掉 text_sha 后重建补齐，检测仍生效
        for meta in st2.docs.values():
            meta.pop("text_sha", None)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump(st2.docs, f)
        st3 = store_mod.Store(self.data)
        self.assertTrue(all(m.get("text_sha") for m in st3.docs.values()))
        types3 = {c["type"] for c in st3.conflicts()}
        self.assertIn("same_version_different_content", types3)


class 留痕出口回归(unittest.TestCase):
    """0.1.16：装载/重建留痕（load_error、last_rebuild_dropped）此前有写
    无读——_load 注释声称 surface 给操作者，但 MCP 工具回传零携带，重启后
    操作者看到干净的空列表，无法分辨「从未摄取」「登记被毁」「判删」。
    统一出口 registry_notice 必须让留痕在操作面现形。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.sops = os.path.join(self.tmp, "sops")
        os.makedirs(self.sops)
        _write_sop(self.sops, "SOP-WH-001_Receiving.txt", SAMPLE)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_干净库出口为空(self):
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        notice = st.registry_notice()
        self.assertIsNone(notice["load_error"])
        self.assertEqual(notice["dropped_last_rebuild"], [])

    def test_损坏留痕经出口现形(self):
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            f.write("{corrupted json!!")
        st = store_mod.Store(self.data)
        notice = st.registry_notice()
        self.assertTrue(notice["load_error"])
        self.assertIn("preserved", notice["load_error"])

    def test_畸形条目留痕经出口现形(self):
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"bad": {"path": 1}}, f)
        st = store_mod.Store(self.data)
        self.assertIn("malformed", st.registry_notice()["load_error"])

    def test_判删留痕经出口现形(self):
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        os.remove(os.path.join(self.sops, "SOP-WH-001_Receiving.txt"))
        st2 = store_mod.Store(self.data)  # 重建触发判删
        self.assertEqual(st2.registry_notice()["dropped_last_rebuild"],
                         ["SOP-WH-001_Receiving.txt"])


class 判删历史持久留痕回归(unittest.TestCase):
    """v0.1.18：判删是破坏性操作，留痕不得是易失的 last_rebuild_dropped
    （一次后续 rebuild 即覆盖、一次重启即归零）——判删历史改 append-only
    持久台账，registry_notice 携带（sop trial 0.1.17 留证覆盖同族封堵）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.sops = os.path.join(self.tmp, "sops")
        os.makedirs(self.sops, exist_ok=True)
        self.docA = _write_sop(self.sops, "A-规程.txt", SAMPLE)
        self.docB = _write_sop(self.sops, "B-规程.txt",
                               SAMPLE.replace("SOP-WH-001", "SOP-WH-002"))
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        self.st = st

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_判删入持久台账带时戳(self):
        os.remove(self.docA)
        self.st._rebuild()
        hist = self.st.dropped_history
        self.assertEqual([e["doc_id"] for e in hist], ["A-规程.txt"])
        self.assertTrue(hist[0].get("dropped_at"))
        self.assertTrue(os.path.exists(self.st.dropped_ledger_path))

    def test_后续rebuild不覆盖判删历史(self):
        os.remove(self.docA)
        self.st._rebuild()
        self.st.ingest_folder(self.sops)  # 触发再次 rebuild
        self.assertEqual([e["doc_id"] for e in self.st.dropped_history],
                         ["A-规程.txt"])

    def test_重启后判删历史仍可读(self):
        os.remove(self.docA)
        self.st._rebuild()
        st2 = store_mod.Store(self.data)
        self.assertEqual([e["doc_id"] for e in st2.dropped_history],
                         ["A-规程.txt"])

    def test_出口携带判删历史读口径(self):
        os.remove(self.docA)
        self.st._rebuild()
        dh = store_mod.Store(self.data).registry_notice()["dropped_history"]
        self.assertEqual(dh["total"], 1)
        self.assertEqual(dh["recent"][0]["doc_id"], "A-规程.txt")

    def test_干净路径判删历史为空(self):
        self.st.ingest_folder(self.sops)  # 无判删
        self.assertEqual(self.st.dropped_history, [])
        self.assertEqual(self.st.registry_notice()["dropped_history"]["total"], 0)

    def test_判删历史读出口快照出户不被回传私改毒化(self):
        # v0.1.22：读出口浅引用泄漏封堵（agent-eval-engine 0.4.3 /
        # constraint-runtime 0.8.3 同族）——list() 只拷列表壳，条目 dict
        # 与内部 append-only 台账共享引用，调用方原地私改回传条目即毒化
        # 内存台账，下一次 _record_dropped 全量 flush 把改写冲上盘。
        os.remove(self.docA)
        self.st._rebuild()
        recent = self.st.registry_notice()["dropped_history"]["recent"]
        # 回传条目与内部账本脱钩（快照出户）
        self.assertIsNot(recent[0], self.st.dropped_history[0])
        # 无辜改写：调用方拿到回传后原地整理字段
        recent[0]["doc_id"] = "TAMPERED-BY-CALLER"
        # 内存台账不被毒化
        self.assertEqual(self.st.dropped_history[0]["doc_id"], "A-规程.txt")
        # 后续判删 flush 上盘的历史同样不被毒化
        os.remove(self.docB)
        self.st._rebuild()
        with open(self.st.dropped_ledger_path, encoding="utf-8") as f:
            on_disk = json.load(f)
        self.assertEqual([e["doc_id"] for e in on_disk],
                         ["A-规程.txt", "B-规程.txt"])


class 畸形条目身份留痕回归(unittest.TestCase):
    """v0.1.25：畸形条目剔除是登记损失（破坏性操作），但 0.1.10 的留痕
    只有一条数量——键名身份无证据文件（对比：整个 manifest 不可解析时
    有 .corrupt- 留证）、无台账记录（对比：磁盘确认消失的判删有
    dropped_ledger），load_error 只存内存，下次 _save 覆写 manifest 后
    身份永久销毁、一次重启连数量都归零。现身份进 load_error 并入持久
    台账（reason=malformed_manifest_entry），跨重启可追溯、损失性质
    与判删可分辨。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.sops = os.path.join(self.tmp, "sops")
        os.makedirs(self.sops, exist_ok=True)
        _write_sop(self.sops, "A-规程.txt", SAMPLE)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _poisoned_manifest(self, extra=None):
        st = store_mod.Store(self.data)
        st.ingest_folder(self.sops)
        payload = {
            "good.txt": st.docs["A-规程.txt"],
            "bad_str": "corrupted-entry",
            "bad_shape": {"sha": "abc", "family": "x", "version": "1.0"},
        }
        if extra:
            payload.update(extra)
        with open(os.path.join(self.data, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump(payload, f)

    def test_畸形条目身份进load_error(self):
        self._poisoned_manifest()
        st2 = store_mod.Store(self.data)
        self.assertIn("'bad_str'", st2.load_error)
        self.assertIn("'bad_shape'", st2.load_error)

    def test_畸形条目身份入持久台账带reason(self):
        self._poisoned_manifest()
        st2 = store_mod.Store(self.data)
        entries = [e for e in st2.dropped_history
                   if e.get("reason") == "malformed_manifest_entry"]
        self.assertEqual([e["doc_id"] for e in entries],
                         ["bad_str", "bad_shape"])
        self.assertTrue(entries[0]["dropped_at"])
        with open(st2.dropped_ledger_path, encoding="utf-8") as f:
            on_disk = json.load(f)
        self.assertEqual(
            [e["doc_id"] for e in on_disk
             if e.get("reason") == "malformed_manifest_entry"],
            ["bad_str", "bad_shape"])

    def test_畸形条目台账记录跨重启可读(self):
        self._poisoned_manifest()
        store_mod.Store(self.data)
        st3 = store_mod.Store(self.data)  # manifest 已被 _save 洗净
        self.assertEqual(st3.load_error, None)
        entries = [e for e in st3.dropped_history
                   if e.get("reason") == "malformed_manifest_entry"]
        self.assertEqual([e["doc_id"] for e in entries],
                         ["bad_str", "bad_shape"])

    def test_判删与畸形条目损失性质可分辨(self):
        self._poisoned_manifest()
        st2 = store_mod.Store(self.data)
        os.remove(self.sops + "/A-规程.txt")
        st2._rebuild()
        reasons = {e["doc_id"]: e.get("reason")
                   for e in st2.dropped_history}
        self.assertEqual(reasons["bad_str"], "malformed_manifest_entry")
        self.assertEqual(reasons["good.txt"], "confirmed_deleted")

    def test_畸形条目超10个截断展示(self):
        extra = {"bad_%d" % i: {"nope": i} for i in range(12)}
        self._poisoned_manifest(extra=extra)
        st2 = store_mod.Store(self.data)
        self.assertIn("… and 4 more", st2.load_error)

    def test_台账写失败时畸形条目留痕现形(self):
        self._poisoned_manifest()
        # 阻断台账原子写的临时落点（目录占位 dropped_ledger.json.tmp）
        os.makedirs(os.path.join(self.data, "dropped_ledger.json.tmp"))
        st2 = store_mod.Store(self.data)
        # 身份仍以内存留痕兜底
        entries = [e for e in st2.dropped_history
                   if e.get("reason") == "malformed_manifest_entry"]
        self.assertEqual([e["doc_id"] for e in entries],
                         ["bad_str", "bad_shape"])
        self.assertTrue(st2.persist_error)
        self.assertIn("malformed-entry identities", st2.persist_error)
        self.assertIn("bad_str", st2.registry_notice()["persist_error"])


class 试用闸回归(unittest.TestCase):
    def test_许可签发与在期判定(self):
        tmp = tempfile.mkdtemp()
        try:
            lic = trial.get_license(tmp)
            self.assertEqual(lic["type"], "free-evaluation")
            r = trial.check_trial(tmp)
            self.assertTrue(r["ok"])
            self.assertGreater(r["days_left"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_畸形许可不崩重新签发(self):
        """0.1.10：license.json 是合法 JSON 但形状畸形（缺 expires_at、
        日期字段非日期、顶层非 dict）时，check_trial 不得 KeyError/
        ValueError 裸崩——此前畸形许可让 ingest 工具整个不可用。畸形
        许可须按缺失处理：保留作据＋重新签发试用许可。"""
        for bad in ({"installed_at": "2026-12-01"},
                    {"expires_at": "not-a-date"},
                    {"expires_at": 20261201},
                    ["not", "a", "license"]):
            tmp = tempfile.mkdtemp()
            try:
                with open(os.path.join(tmp, "license.json"), "w") as f:
                    json.dump(bad, f)
                r = trial.check_trial(tmp)  # 不得抛异常
                self.assertTrue(r["ok"])
                self.assertGreater(r["days_left"], 0)
                # 畸形件保留作据（0.1.17 起带时戳），新许可重新签发
                ev = [f for f in os.listdir(tmp)
                      if f.startswith("license.json.corrupt")]
                self.assertEqual(len(ev), 1)
                self.assertTrue(os.path.exists(
                    os.path.join(tmp, "license.json")))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def test_留证时戳化不覆盖(self):
        """0.1.17：畸形许可留证此前用固定名 .corrupt，同一数据目录
        第二次损坏时 os.replace 覆盖第一次留证（store.py manifest 留证
        0.1.3 起即带时戳，试用闸同族漏改）——改带时戳留证，同秒损坏
        加去重序号，两次损坏两份留证并存。"""
        tmp = tempfile.mkdtemp()
        try:
            for _ in range(2):
                with open(os.path.join(tmp, "license.json"), "w") as f:
                    json.dump({"expires_at": "not-a-date"}, f)
                trial.check_trial(tmp)
            ev = [f for f in os.listdir(tmp)
                  if f.startswith("license.json.corrupt")]
            self.assertEqual(len(ev), 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_损坏重发当次留痕(self):
        """0.1.17：畸形许可保留作据、新许可重新签发后，check_trial
        回传零携带——操作者看到干净的全新 30 天试用，无法分辨「正常
        首签」与「许可被毁后试用时钟被重置」（0.1.16 留痕有写无读同族：
        留证写了没人读等于没留痕）。当次回传须携带 license_notice。"""
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "license.json"), "w") as f:
                json.dump({"expires_at": "not-a-date"}, f)
            r = trial.check_trial(tmp)
            self.assertIn("license_notice", r)
            self.assertIn("corrupt", r["license_notice"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_损坏留痕跨次持久(self):
        """0.1.17：留证文件在重发后仍在数据目录，此后每次正常调用也
        须携带 license_notice——损坏历史不因重发而在操作面消失。"""
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "license.json"), "w") as f:
                json.dump({"expires_at": "not-a-date"}, f)
            trial.check_trial(tmp)
            r2 = trial.check_trial(tmp)  # 之后正常许可
            self.assertTrue(r2["ok"])
            self.assertIn("license_notice", r2)
            self.assertIn("corrupt", r2["license_notice"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_干净路径零噪音(self):
        """0.1.17：从未损坏过的数据目录，check_trial 回传不携带
        license_notice——留痕只在有据可依时出现，不误报。"""
        tmp = tempfile.mkdtemp()
        try:
            r = trial.check_trial(tmp)
            self.assertNotIn("license_notice", r)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_过期判定(self):
        tmp = tempfile.mkdtemp()
        try:
            lic = trial.get_license(tmp)
            lic["expires_at"] = "2020-01-01"
            with open(os.path.join(tmp, "license.json"), "w") as f:
                json.dump(lic, f)
            r = trial.check_trial(tmp)
            self.assertFalse(r["ok"])
            self.assertEqual(r["days_left"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class 半截JSON损坏留证回归(unittest.TestCase):
    """0.1.19：非法 JSON（半截/损坏）此前在 get_license 内被静默覆盖重签，
    0.1.17 损坏留证分支对最需要它的场景不可达——零留证零回传、试用时钟
    被静默重置（constraint-runtime 0.8.0 覆盖写零防线同族）。修复后非法
    JSON 与合法畸形同样走留证＋回传路径；license 写入改原子替换。"""

    def test_半截JSON损坏留证且回传(self):
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "license.json"), "w") as f:
                f.write('{"installed_at": "2026-12-05", "exp')  # 半截
            r = trial.check_trial(tmp)
            ev = [f for f in os.listdir(tmp)
                  if f.startswith("license.json.corrupt")]
            self.assertEqual(len(ev), 1, "半截损坏件必须留证")
            self.assertIn("license_notice", r, "当次回传必须携带损坏通知")
            self.assertIn("corrupt", r["license_notice"])
            self.assertTrue(os.path.exists(os.path.join(tmp, "license.json")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_半截JSON损坏跨次持续可见(self):
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "license.json"), "w") as f:
                f.write('{"exp')  # 半截
            trial.check_trial(tmp)
            r2 = trial.check_trial(tmp)  # 之后正常许可
            self.assertTrue(r2["ok"])
            self.assertIn("license_notice", r2, "损坏历史须跨次持续可见")
            self.assertIn("corrupt", r2["license_notice"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_半截JSON两次损坏两份留证(self):
        tmp = tempfile.mkdtemp()
        try:
            for _ in range(2):
                with open(os.path.join(tmp, "license.json"), "w") as f:
                    f.write('{"ex')
                trial.check_trial(tmp)
            ev = [f for f in os.listdir(tmp)
                  if f.startswith("license.json.corrupt")]
            self.assertEqual(len(ev), 2, "同秒两次损坏不得共用或覆盖留证")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_get_license对半截JSON响亮失败不覆盖(self):
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "license.json"), "w") as f:
                f.write('{"exp')
            with self.assertRaises(trial.LicenseUnreadableError):
                trial.get_license(tmp)
            # 原损坏件未被覆盖销毁（留证前提）
            with open(os.path.join(tmp, "license.json")) as f:
                self.assertEqual(f.read(), '{"exp')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_签发写入原子不留tmp残迹(self):
        tmp = tempfile.mkdtemp()
        try:
            trial.get_license(tmp)
            self.assertTrue(os.path.exists(os.path.join(tmp, "license.json")))
            leftovers = [f for f in os.listdir(tmp) if ".tmp-" in f]
            self.assertEqual(leftovers, [], "原子写不得残留 tmp 文件")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class 台账留证口回归(unittest.TestCase):
    """0.1.20：store.py 两个留证口漏同步 trial.py 已封堵的同族防线——
    ①台账形状闸漏配：dropped_ledger.json 合法 JSON 但非 list 时静默当空
    台账返回，文件原地不动，下一次判删追加即整文件覆盖，0.1.18 专门建
    的判删历史证据被静默销毁零留痕；②留证同秒撞名：manifest 损坏留证
    固定时戳名无去重，同秒第二次留证 os.replace 静默覆盖旧留证。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_台账形状畸形留证不静默销毁(self):
        data = os.path.join(self.tmp, "data")
        sops = os.path.join(self.tmp, "sops")
        os.makedirs(data)
        os.makedirs(sops)
        ledger = os.path.join(data, "dropped_ledger.json")
        legacy = '{"archived": "历史判删证据"}'
        with open(ledger, "w", encoding="utf-8") as f:
            f.write(legacy)
        st = store_mod.Store(data)
        # 留证不销毁：原件转存 .corrupt-<时戳>，ledger_error 现形
        self.assertEqual(st.dropped_history, [])
        self.assertTrue(any(n.startswith("dropped_ledger.json.corrupt-")
                            for n in os.listdir(data)))
        self.assertIn("malformed", st.registry_notice()["ledger_notice"])
        # 后续判删追加不再覆盖旧证据
        doc = _write_sop(sops, "A-规程.txt", SAMPLE)
        st.ingest_folder(sops)
        os.remove(doc)
        st._rebuild()
        with open(os.path.join(data, "dropped_ledger.json")) as f:
            self.assertNotIn(legacy, f.read())
        preserved = [n for n in os.listdir(data)
                     if n.startswith("dropped_ledger.json.corrupt-")]
        self.assertEqual(len(preserved), 1)
        with open(os.path.join(data, preserved[0]), encoding="utf-8") as f:
            self.assertEqual(f.read(), legacy)

    def test_台账不可解析同秒两份留证(self):
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        ledger = os.path.join(data, "dropped_ledger.json")
        # 预置同秒将生成的留证名，模拟同秒已有留证件
        stamp = time.strftime("%Y%m%d-%H%M%S")
        decoy = os.path.join(data, "dropped_ledger.json.corrupt-" + stamp)
        with open(decoy, "w", encoding="utf-8") as f:
            f.write("DECOY-1")
        with open(ledger, "w", encoding="utf-8") as f:
            f.write('{"half": ')
        store_mod.Store(data)
        self.assertFalse(os.path.exists(ledger))
        evs = sorted(n for n in os.listdir(data)
                     if n.startswith("dropped_ledger.json.corrupt-"))
        self.assertEqual(len(evs), 2, "同秒两次留证不得共用或覆盖")
        with open(decoy, encoding="utf-8") as f:
            self.assertEqual(f.read(), "DECOY-1")

    def test_manifest留证同秒不覆盖旧留证(self):
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        manifest = os.path.join(data, "manifest.json")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        decoy = os.path.join(data, "manifest.json.corrupt-" + stamp)
        with open(decoy, "w", encoding="utf-8") as f:
            f.write("DECOY-1")
        with open(manifest, "w", encoding="utf-8") as f:
            f.write('{"half": ')
        st = store_mod.Store(data)
        self.assertIn("unreadable", st.load_error)
        evs = sorted(n for n in os.listdir(data)
                     if n.startswith("manifest.json.corrupt-"))
        self.assertEqual(len(evs), 2, "同秒两次留证不得共用或覆盖")
        with open(decoy, encoding="utf-8") as f:
            self.assertEqual(f.read(), "DECOY-1")

    def test_干净路径零噪音(self):
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        st = store_mod.Store(data)
        notice = st.registry_notice()
        self.assertIsNone(notice["ledger_notice"])
        self.assertIsNone(notice["load_error"])


class Rebuild判删持久化失败回滚回归(unittest.TestCase):
    """v0.1.21: rebuild 判删路径静默复活封堵——0.1.15 给 remove 口补了
    「保存失败回滚内存登记」，rebuild 判删路径同族漏修：文件确认消失后
    内存判删生效、manifest 保存失败即静默分叉（磁盘旧账仍含该登记），
    零回滚零现形，重启 _load 从旧 manifest 重载——被判删的登记复活，
    与判删台账自相矛盾。现回滚内存与磁盘旧账一致、判删不入台账、
    persist_error 经 registry_notice 现形。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sopretr_1521_")
        self.data = os.path.join(self.tmp, "data")
        self.docs = os.path.join(self.tmp, "docs")
        os.makedirs(self.docs)
        with open(os.path.join(self.docs, "SOP_v2.1.txt"), "w") as f:
            f.write("version: 2.1\nstep one\nstep two\n")
        self.store = store_mod.Store(self.data)
        res = self.store.ingest_folder(self.docs)
        self.assertEqual(res["added"], ["SOP_v2.1.txt"])

    def test_判删保存失败回滚内存与磁盘一致并现形(self):
        os.unlink(os.path.join(self.docs, "SOP_v2.1.txt"))
        # 占位 manifest 的原子写 tmp 路径：open(tmp,"w") 即 OSError
        os.mkdir(self.store.manifest_path + ".tmp")
        self.store._rebuild()
        # 内存登记回滚，与磁盘旧账一致（不静默分叉）
        self.assertIn("SOP_v2.1.txt", self.store.docs)
        with open(self.store.manifest_path, encoding="utf-8") as f:
            disk = json.load(f)
        self.assertIn("SOP_v2.1.txt", disk)
        # 判删未持久化不得入台账（不写无中生有的判删记录）
        self.assertEqual(self.store.dropped_history, [])
        # 分叉风险与回滚事实经出口现形
        notice = self.store.registry_notice()
        self.assertIsNotNone(notice["persist_error"])
        self.assertIn("SOP_v2.1.txt", notice["persist_error"])
        # 重启无复活分叉：登记仍在（与磁盘一致），persist_error 随首查现形
        st2 = store_mod.Store(self.data)
        self.assertIn("SOP_v2.1.txt", st2.docs)
        self.assertIsNotNone(st2.registry_notice()["persist_error"])

    def test_判删正常持久化路径不变(self):
        os.unlink(os.path.join(self.docs, "SOP_v2.1.txt"))
        self.store._rebuild()
        self.assertNotIn("SOP_v2.1.txt", self.store.docs)
        self.assertEqual(self.store.dropped_history[-1]["doc_id"],
                         "SOP_v2.1.txt")
        self.assertTrue(os.path.exists(self.store.dropped_ledger_path))
        self.assertIsNone(self.store.registry_notice()["persist_error"])
        # 重启不复活：manifest 已更新
        st2 = store_mod.Store(self.data)
        self.assertNotIn("SOP_v2.1.txt", st2.docs)
