"""Document registry and index store."""
import copy
import hashlib
import json
import os
import time

from . import chunking, versions
from .retrieval import BM25Index


def _ver_tuple(v):
    try:
        return tuple(int(p) for p in v.split("."))
    except Exception:
        return (0,)


def _dir_writable(path):
    """Return True only if path exists (or can be created) and accepts a
    write probe. Never raises."""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _valid_entry(meta):
    """Entry-shape gate (0.1.10): 0.1.7 validated the manifest top level
    (must be a dict) but not the entries. A dict whose values are not
    well-formed registry entries (a string, a number, a dict missing
    "path") crashed _rebuild on meta["path"] — TypeError/KeyError in the
    Store constructor, server down at startup, crash loop on restart.
    A wrong-shape entry is now skipped (fail-closed per entry) instead
    of taking the whole registry down."""
    return (isinstance(meta, dict)
            and isinstance(meta.get("path"), str)
            and isinstance(meta.get("family"), str)
            and isinstance(meta.get("version"), str))


def _stamped_evidence_name(path):
    """0.1.20: 留证名同秒去重（trial.py 0.1.17 同款，store.py 两处留证口
    漏同步）。固定 .corrupt-<时戳> 在同秒内第二次留证时被 os.replace
    静默覆盖旧留证——崩溃循环重启、测试连续构造等场景下第一份损坏
    留证零痕迹消失。取第一个空闲 -N 后缀，同秒多份留证并存。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = path + ".corrupt-" + stamp
    candidate, n = base, 2
    while os.path.exists(candidate):
        candidate = "%s-%d" % (base, n)
        n += 1
    return candidate


class Store:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        # Degrade to in-memory operation when the data directory is not
        # writable (e.g. hosted sandboxes mounting site-packages read-only).
        # Import-time writes used to crash the whole server (exit code 1).
        self.writable = _dir_writable(data_dir)
        self.manifest_path = os.path.join(data_dir, "manifest.json")
        # v0.1.18: 判删是破坏性操作（登记永久移除＋manifest 覆盖），其留痕
        # 不得是易失的 last_rebuild_dropped——一次后续 rebuild 即覆盖、一次
        # 重启即归零，操作者错过当次就永久无迹（留证固定名覆盖/重置零回传
        # 同族，sop trial 0.1.17 同族封堵）。判删历史改 append-only 持久
        # 台账，带时戳追加不覆盖，registry_notice 携带。
        self.dropped_ledger_path = os.path.join(data_dir, "dropped_ledger.json")
        # 0.1.20: 台账自身的装载异常留痕（形状畸形/不可解析），经
        # registry_notice.ledger_notice 现形。
        self.ledger_error = None
        # v0.1.21: 判删/台账持久化失败现形（rebuild 判删静默复活族封堵）
        self.persist_error = None
        self.dropped_history = self._load_dropped_ledger()
        self.docs = {}       # doc_id -> meta
        self.load_error = None   # set when the stored manifest was unreadable
        self.last_rebuild_dropped = []  # docs dropped by the last rebuild
        self.last_rebuild_changed = []  # docs whose disk content no longer
        # matches the sealed sha (replaced after ingest); kept out of the
        # index until re-ingested
        self.last_rebuild_unreadable = []  # docs that exist on disk but
        # could not be read this rebuild (permissions, transient mount,
        # parse failure); registration kept, kept out of the index
        self.last_rebuild_unreachable = []  # docs whose path is invisible
        # AND whose parent directory cannot be listed right now — the
        # typical signature of an unmounted volume (NFS/network/USB),
        # not of a deletion; registration kept, kept out of the index
        self.index = BM25Index()
        self._load()

    # ---------- persistence ----------
    def _load_dropped_ledger(self):
        """装载判删历史台账（append-only；损坏时隔离留证不阻塞启动）。"""
        if not os.path.exists(self.dropped_ledger_path):
            return []
        loaded = None
        try:
            with open(self.dropped_ledger_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
        except (OSError, ValueError):
            loaded = None
        if not isinstance(loaded, list):
            # 0.1.20: 形状闸补齐（manifest 0.1.3/0.1.7、trial 0.1.10 同族
            # 漏修面——0.1.18 新建台账时只给了不可解析的损坏隔离，合法
            # JSON 但形状畸形（dict/标量）静默当空台账返回，文件原地
            # 不动，下一次判删追加即整文件覆盖——0.1.18 专门建的判删
            # 历史证据被静默销毁，零留证零回传）。现与 manifest 口同
            # 口径：留证带时戳＋同秒去重，ledger_error 经出口现形。
            candidate = _stamped_evidence_name(self.dropped_ledger_path)
            try:
                os.replace(self.dropped_ledger_path, candidate)
                self.ledger_error = (
                    "dropped_ledger.json was malformed; preserved as %s; "
                    "history restarted empty."
                    % os.path.basename(candidate))
            except OSError:
                self.ledger_error = (
                    "dropped_ledger.json is malformed and could not be "
                    "preserved; history restarted empty.")
            return []
        return loaded

    def _record_dropped(self, doc_ids, reason=None):
        """判删追加进持久台账（带时戳，append 不覆盖）。
        台账写失败（目录转只读）降级为仅内存留痕，不阻塞判删主流程。
        v0.1.21: 返回持久化结果——写失败由调用方现形，不再静默。
        v0.1.25: 条目可选携带 reason——同一本台账现在混记两类登记损失
        （磁盘确认消失的判删 / manifest 畸形条目剔除），无 reason 字段
        时操作者无法分辨损失性质，恢复动作也完全不同（找回归档 vs
        重新摄取）。"""
        if not doc_ids:
            return True
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        for doc_id in doc_ids:
            entry = {"dropped_at": stamp, "doc_id": doc_id}
            if reason:
                entry["reason"] = reason
            self.dropped_history.append(entry)
        if not self.writable:
            return False
        tmp_path = self.dropped_ledger_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.dropped_history, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self.dropped_ledger_path)
            return True
        except OSError:
            return False

    def _load(self):
        malformed_keys = []  # v0.1.25: identities of wrong-shape entries
        if os.path.exists(self.manifest_path):
            try:
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if not isinstance(loaded, dict):
                    # Valid JSON but not a registry object (array, scalar,
                    # null): same treatment as unreadable JSON (0.1.7) —
                    # a wrong-shape manifest must not crash the Store
                    # constructor (AttributeError on .items()) and take
                    # the server down at startup.
                    raise ValueError("manifest is not a registry object")
                # 0.1.10: drop wrong-shape entries instead of crashing
                # in _rebuild; surface the count so the operator knows
                # the registry was partially unrecoverable.
                # v0.1.25: 畸形条目剔除是登记损失（破坏性操作），但此前的
                # 留痕只有一条数量——键名身份既无证据文件（对比：整个
                # manifest 不可解析时有 .corrupt- 留证），也无台账记录
                # （对比：磁盘确认消失的判删有 dropped_ledger），而
                # load_error 只存内存，下次 _save 覆写 manifest 后身份
                # 永久销毁、一次重启连数量都归零（0.1.16/0.1.18 同族：
                # 留痕写了没人读/留痕易失等于没留痕）。现身份进
                # load_error（截前 10 个防回传膨胀）并记入判删台账
                # （reason=malformed_manifest_entry），跨重启可追溯。
                malformed = [k for k, v in loaded.items()
                             if not _valid_entry(v)]
                malformed_keys = list(malformed)
                for k in malformed:
                    loaded.pop(k, None)
                if malformed:
                    shown = ", ".join(repr(k) for k in malformed[:10])
                    if len(malformed) > 10:
                        shown += " … and %d more" % (len(malformed) - 10)
                    self.load_error = (
                        "manifest.json contained %d malformed entr%s; "
                        "skipped (re-ingest to restore): %s."
                        % (len(malformed), "y" if len(malformed) == 1
                           else "ies", shown))
                self.docs = loaded
            except Exception:
                # Corrupt manifest: keep the damaged file as evidence instead
                # of silently overwriting it with an empty registry, and
                # surface the failure so the operator can recover.
                # 0.1.20: 留证名同秒去重（trial 0.1.17 同款）——固定时戳名
                # 在同秒第二次留证时被 os.replace 静默覆盖旧留证。
                backup = _stamped_evidence_name(self.manifest_path)
                try:
                    os.replace(self.manifest_path, backup)
                    self.load_error = (
                        "manifest.json was unreadable; preserved as %s; "
                        "registry rebuilt empty, re-ingest to restore."
                        % os.path.basename(backup)
                    )
                except OSError:
                    self.load_error = (
                        "manifest.json is unreadable and could not be "
                        "preserved; registry rebuilt empty."
                    )
                self.docs = {}
        self._rebuild()
        # v0.1.25: 畸形条目身份入持久台账（在 _rebuild 之后记账——
        # _rebuild 会重置 persist_error，记账失败须叠加在其后才能经
        # registry_notice 现形）。写失败降级为仅内存留痕：后续任一次
        # 成功的 _record_dropped 全量 flush 会把内存历史补上盘。
        if malformed_keys:
            if not self._record_dropped(
                    malformed_keys, reason="malformed_manifest_entry"):
                msg = ("malformed-entry identities could not be persisted "
                       "to the dropped ledger; kept in memory only this "
                       "run: %s." % ", ".join(repr(k) for k in
                                              malformed_keys[:10]))
                self.persist_error = (
                    "%s; %s" % (self.persist_error, msg)
                    if self.persist_error else msg)

    def _save(self):
        if not self.writable:
            return False
        tmp_path = self.manifest_path + ".tmp"
        try:
            # Atomic write: a crash mid-write must never truncate the
            # existing manifest (the old direct write was itself a source
            # of manifest corruption).
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.docs, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self.manifest_path)
            return True
        except OSError:
            # FS turned unwritable mid-run: keep serving from memory.
            self.writable = False
            return False

    def _rebuild(self):
        index = BM25Index()
        dropped = []
        dropped_metas = {}
        changed = []
        unreadable = []
        unreachable = []
        for doc_id, meta in list(self.docs.items()):
            path = meta["path"]
            if not os.path.exists(path):
                # Distinguish "genuinely deleted" from "transiently
                # invisible" (0.1.6). An unmounted volume (NFS/network/
                # USB) makes the path not-exist — treating that as a
                # deletion let one remount miss wipe the whole registry
                # (0.1.5 only covered "exists but unreadable"). Probe the
                # parent: unreachable parent = keep the registration
                # (fail-closed); listable parent with the file gone = a
                # real deletion.
                parent = os.path.dirname(path)
                try:
                    parent_ok = os.path.isdir(parent) and \
                        os.listdir(parent) is not None
                except OSError:
                    parent_ok = False
                if not parent_ok:
                    unreachable.append(doc_id)
                    continue
                # file genuinely gone: drop from registry, but record it
                # so the operator can see what silently disappeared
                dropped.append(doc_id)
                dropped_metas[doc_id] = meta
                self.docs.pop(doc_id, None)
                continue
            chunks, err = chunking.build_chunks(path, doc_id)
            if err or not chunks:
                # file exists but cannot be read right now (permission
                # tightened, transient mount, parse failure). This used to
                # be treated as deleted: the registration was destroyed and
                # the manifest overwritten, so a transient failure at
                # startup wiped the whole registry. Fail closed instead:
                # keep the registration, keep the doc out of the index,
                # surface the state (0.1.5).
                unreadable.append(doc_id)
                continue
            # Integrity recheck (0.1.4): the manifest seals a sha256 per
            # document at ingest time, but the index is rebuilt from disk.
            # A same-name file swapped after ingest used to be indexed with
            # the OLD version label while its content (and fingerprint) had
            # silently changed — registered evidence and served content
            # diverged with zero trace. Now: refuse to index, keep the
            # original registration untouched, and surface the mismatch.
            # The recheck read is guarded (0.1.5): the file can change
            # between the chunk build and this read (TOCTOU), and an
            # unguarded OSError here crashed the whole Store constructor —
            # one racy document took the server down at startup.
            try:
                with open(path, "rb") as f:
                    sha_now = hashlib.sha256(f.read()).hexdigest()[:12]
            except OSError:
                unreadable.append(doc_id)
                continue
            if sha_now != meta.get("sha"):
                changed.append(doc_id)
                continue
            # 0.1.13: backfill the content fingerprint for legacy
            # manifest entries (registered before text_sha existed).
            # The sealed byte sha just proved the on-disk content is
            # the one that was ingested, so the freshly read text is
            # exactly what the fingerprint should seal. A failed read
            # leaves the field absent: the conflict detector stays
            # silent for that entry rather than guess.
            if not meta.get("text_sha"):
                try:
                    with open(path, "r", encoding="utf-8",
                              errors="replace") as f:
                        meta["text_sha"] = chunking.text_fingerprint(f.read())
                except OSError:
                    pass
            for c in chunks:
                c["family"] = meta["family"]
                c["version"] = meta["version"]
                c["version_tuple"] = _ver_tuple(meta["version"])
            index.add_chunks(chunks)
            meta["chunks"] = len(chunks)
        self.index = index
        self.persist_error = None
        self.last_rebuild_dropped = dropped
        self.last_rebuild_changed = changed
        self.last_rebuild_unreadable = unreadable
        self.last_rebuild_unreachable = unreachable
        saved = self._save()
        if dropped:
            if saved:
                if not self._record_dropped(
                        dropped, reason="confirmed_deleted"):
                    self.persist_error = (
                        "dropped-document ledger could not be persisted; "
                        "history kept in memory only this run.")
            else:
                # v0.1.21: 判删未持久化不得静默——0.1.15 给 remove 口补了
                # 「保存失败回滚内存登记」，但 rebuild 判删路径同族漏修：
                # 文件确认消失后内存判删生效、manifest 保存失败即静默分叉
                # （磁盘旧账仍含该登记），零回滚零现形，重启 _load 从旧
                # manifest 重载——被判删的登记复活，与判删台账自相矛盾。
                # 现回滚内存登记与磁盘旧账一致，判删不入台账（不写无中生
                # 有的判删记录），persist_error 经 registry_notice 现形。
                self.docs.update(dropped_metas)
                self.persist_error = (
                    "%d document(s) confirmed deleted on disk but the "
                    "manifest could not be updated (read-only "
                    "filesystem?); registration kept to match the "
                    "on-disk manifest, not searchable: %s"
                    % (len(dropped), ", ".join(sorted(dropped))))

    # ---------- operations ----------
    def ingest_folder(self, folder):
        added, skipped, errors = [], [], []
        if not os.path.isdir(folder):
            return {"error": "folder not found: %s" % folder}
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            doc_id = name  # full filename incl. extension: same SOP in
            # .pdf and .docx must not overwrite each other
            try:
                with open(path, "rb") as f:
                    sha = hashlib.sha256(f.read()).hexdigest()[:12]
            except OSError as e:
                # ingest guards the fingerprint read too (0.1.5): a file
                # vanishing or turning unreadable between listdir and the
                # read must not crash the whole ingest call
                errors.append({"file": name, "error": str(e)})
                continue
            if doc_id in self.docs and self.docs[doc_id].get("sha") == sha:
                skipped.append(doc_id)
                continue
            text, err = chunking.read_document(path)
            if err or text is None:
                errors.append({"file": name, "error": err})
                continue
            # Fingerprint recheck (0.1.7): the sealed sha and the text
            # come from two independent opens. If the file was swapped
            # in between, version/supersedes metadata would be extracted
            # from content that was never sealed; the rebuild recheck
            # keeps the swapped content out of the index, but once the
            # file is restored (matching the sealed fingerprint) the
            # poisoned version label rides along forever — version
            # drives ranking boost and conflict detection. Refuse the
            # registration when fingerprint and content diverge.
            try:
                with open(path, "rb") as f:
                    sha_now = hashlib.sha256(f.read()).hexdigest()[:12]
            except OSError as e:
                errors.append({"file": name, "error": str(e)})
                continue
            if sha_now != sha:
                errors.append({"file": name, "error":
                               "changed during ingest; fingerprint and "
                               "content diverged, registration refused "
                               "(retry after the file is stable)"})
                continue
            meta = {
                "path": os.path.abspath(path),
                "sha": sha,
                # 0.1.13: content-level fingerprint (whitespace-normalized
                # extracted text). The byte sha cannot tell "same procedure
                # saved in two formats" from "two different procedures
                # wearing the same version label"; the conflict detector
                # needs the former to stay silent and the latter to fire.
                "text_sha": chunking.text_fingerprint(text),
                "family": versions.doc_family(name),
                "version": versions.extract_version(text, name),
                "effective_date": versions.extract_effective_date(text),
                "supersedes": versions.extract_supersedes(text),
            }
            self.docs[doc_id] = meta
            added.append(doc_id)
        self._rebuild()
        return {
            "added": added,
            "skipped_unchanged": skipped,
            "errors": errors,
            "total_documents": len(self.docs),
            "total_chunks": len(self.index.chunks),
            # v0.1.9: 回传持久化状态——_save 失败后 writable=False 静默
            # 转内存模式，登记只在内存，重启全丢；调用方须能感知。
            "persisted": self.writable,
        }

    def remove_document(self, doc_id):
        # v0.1.14: 删除是治理动作，不可持久化的删除是假删除——
        # _save 失败后 writable=False 静默转内存模式，此前 remove 照常
        # pop 内存登记并返回成功，不回传持久化状态；重启后 _load 从
        # 磁盘重载，被删文档复活、过期程序版本重新可被检索（fail-unsafe）。
        # 0.1.9 已给 ingest 口补 persisted 回传，remove 口同族漏修。
        # 现补齐：降级模式下拒绝删除（fail-closed），成功路径回传 persisted。
        if not self.writable:
            return {"error": "store not writable: remove cannot be persisted, "
                             "refused to avoid silent resurrection of %s" % doc_id}
        if doc_id in self.docs:
            meta = self.docs.pop(doc_id)
            self._rebuild()
            # v0.1.15: 0.1.14 只挡「进班时已降级」，但 _rebuild 末尾的
            # _save 可能在删除过程中失败（磁盘中途转只读，OSError 静默
            # 置 writable=False）——此前 persisted=True 是硬编码，保存
            # 失败也照报成功，重启后 _load 从旧 manifest 重载，被删文档
            # 复活（与 ingest 口回传 persisted=self.writable 的实时口径
            # 不对等，同族多路径防线不一致）。现删除后核验真实持久化
            # 结果：保存失败即回滚内存登记（与磁盘旧账保持一致）并报错，
            # 不伪装成功。
            if not self.writable:
                self.docs[doc_id] = meta
                self._rebuild()
                return {"error": "store not writable: remove could not be "
                                 "persisted, rolled back to avoid silent "
                                 "resurrection of %s" % doc_id}
            return {"removed": doc_id, "persisted": True}
        return {"error": "unknown document: %s" % doc_id}

    def version_boost(self):
        # v0.1.8: boost 只统计当前真正入索引的文档。此前遍历全量登记
        # self.docs——被指纹复核拦在索引外的登记（changed_on_disk/
        # unreadable/unreachable）版本标签仍在此生效：同族投毒文件摄取
        # 后被换回合法内容，毒版本标签（如 9.9）留在登记里，把索引内
        # 合法文档按"过期版本"压分 0.45——幽灵登记在场外驱动排序。
        boost = {}
        for c in self.index.chunks:
            fam = c["family"]
            t = c["version_tuple"]
            if fam not in boost or t > boost[fam]:
                boost[fam] = t
        return boost

    def search(self, query, top_k=5):
        return self.index.search(query, top_k=top_k,
                                 version_boost=self.version_boost())

    def conflicts(self):
        # v0.1.9: 冲突检测只统计当前真正入索引的文档。此前把全量登记
        # self.docs 传给 find_conflicts——被指纹复核拦在索引外的幽灵
        # 登记（changed_on_disk/unreadable/unreachable）版本标签仍在
        # 场外制造假冲突：同族毒版本文件摄取后被换回合法内容，冲突
        # 报告仍含毒版本并建议「remove outdated files」，与实际可用
        # 面（索引）不符。与 0.1.8 version_boost 同族：同一群体口径
        # 须覆盖全部消费口。
        indexed = {}
        for c in self.index.chunks:
            if c["doc_id"] not in indexed:
                # 0.1.13: thread the content fingerprint through so
                # find_conflicts can tell same-content format duplicates
                # from same-version content conflicts.
                indexed[c["doc_id"]] = {"family": c["family"],
                                        "version": c["version"],
                                        "text_sha": self.docs.get(
                                            c["doc_id"], {}).get("text_sha")}
        return versions.find_conflicts(indexed)

    def registry_notice(self):
        # v0.1.16: 装载/重建留痕此前有写无读——load_error（manifest 损坏
        # 降级重建、畸形条目剔除）与 last_rebuild_dropped（文件判删）只
        # 存在 Store 内部属性上，_load 注释声称「surface the failure so
        # the operator can recover」「record it so the operator can see
        # what silently disappeared」，但 MCP 工具回传零携带：重启后操作
        # 者看到的是干净的空文档列表，无法分辨「从未摄取」「登记被毁」
        # 还是「文件被判删」，注释宣称的恢复路径不可达（兜底注释当已留
        # 痕同族——留痕写了没人读等于没留痕）。现统一出口：操作面各工具
        # 回传携带 registry_notice，损坏留痕与判删清单现形。
        return {"load_error": self.load_error,
                # 0.1.20: 台账装载异常（形状畸形/不可解析）留痕现形——
                # 留痕写了没人读等于没留痕（0.1.16 同族）。
                "ledger_notice": self.ledger_error,
                # v0.1.21: 判删/台账持久化失败现形——判删未持久化已回滚
                # 内存与磁盘旧账一致，操作者须能感知分叉风险与回滚事实。
                "persist_error": self.persist_error,
                "dropped_last_rebuild": list(self.last_rebuild_dropped),
                # v0.1.18: 判删历史持久留痕——跨 rebuild、跨重启可追溯
                # （recent 截最近 20 条防回传膨胀，total 给全量口径）。
                # 0.1.22: 读出口浅引用泄漏封堵（agent-eval-engine 0.4.3 /
                # constraint-runtime 0.8.3 同族）——list() 只拷列表壳，
                # 条目 dict 与内部 append-only 台账共享引用，调用方拿到
                # 回传后原地私改条目即毒化内存台账，下一次 _record_dropped
                # 全量 flush 把改写冲上盘 dropped_ledger.json，持久判删
                # 历史被无辜改写永久污染、与真实篡改不可分辨。现条目
                # deepcopy 快照出户，回传与内部账本脱钩。
                "dropped_history": {
                    "total": len(self.dropped_history),
                    "recent": [copy.deepcopy(e)
                               for e in self.dropped_history[-20:]],
                }}

    def list_documents(self):
        changed = set(self.last_rebuild_changed)
        unreadable = set(self.last_rebuild_unreadable)
        unreachable = set(self.last_rebuild_unreachable)
        return [
            {
                "doc_id": d,
                "version": m["version"],
                "effective_date": m.get("effective_date"),
                "sections": m.get("chunks"),
                "file": os.path.basename(m["path"]),
                # registered but not currently searchable:
                #   changed_on_disk — content no longer matches the sealed
                #     fingerprint (replaced after ingest); re-ingest to
                #     confirm and re-index.
                #   unreadable — file exists but could not be read this
                #     rebuild (permissions, transient mount, parse
                #     failure); registration kept, fix the source and
                #     re-ingest or restart to re-index.
                #   unreachable — path invisible AND parent directory
                #     unreachable right now (likely unmounted volume);
                #     registration kept, remount and restart to re-index.
                "integrity": ("changed_on_disk" if d in changed else
                              "unreadable" if d in unreadable else
                              "unreachable" if d in unreachable else
                              "ok"),
            }
            for d, m in sorted(self.docs.items())
        ]
