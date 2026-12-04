"""30-day trial gate. Soft local enforcement: the production/managed
version is the paid tier; this gate marks the evaluation boundary."""
import json
import os
import time
import datetime

TRIAL_DAYS = 30


class LicenseUnreadableError(Exception):
    """license.json exists but is not parseable JSON (0.1.19).

    The caller (check_trial's corruption branch) must get a chance to
    preserve the file as evidence BEFORE anything overwrites it —
    silently reissuing inside get_license used to short-circuit the
    whole 0.1.17 evidence path for exactly the worst case (half-written
    JSON), leaving zero trace and a silently reset trial clock."""


def _data_dir(data_dir):
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        pass  # unwritable dir: license stays ephemeral (in-memory)
    return os.path.join(data_dir, "license.json")


def _atomic_write_json(path, payload):
    """tmp + fsync + os.replace (0.1.19): an interrupted in-place
    open("w") write used to destroy the previous file mid-write."""
    tmp = path + ".tmp-" + str(os.getpid()) + "-" + str(int(time.time()))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def get_license(data_dir):
    path = _data_dir(data_dir)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            # 0.1.19: a present-but-unparseable license.json is no longer
            # silently overwritten here — raise and let check_trial's
            # corruption branch preserve evidence and reissue visibly.
            raise LicenseUnreadableError(
                "license.json exists but is not parseable: %s" % e)
    now = time.time()
    lic = {
        "installed_at": datetime.datetime.utcfromtimestamp(now).strftime("%Y-%m-%d"),
        "expires_at": datetime.datetime.utcfromtimestamp(
            now + TRIAL_DAYS * 86400).strftime("%Y-%m-%d"),
        "type": "free-evaluation",
    }
    try:
        _atomic_write_json(path, lic)
    except OSError:
        pass  # read-only FS: serve the computed license without persisting
    return lic


def _parse_expires(lic):
    """Return a valid expires datetime or None (0.1.10): a hand-edited
    or partially corrupted license.json with valid JSON but a missing or
    non-date expires_at used to crash check_trial (KeyError/ValueError)
    and take the ingest tool down with it. A malformed license is
    treated as absent — a fresh evaluation license is issued."""
    if not isinstance(lic, dict):
        return None
    raw = lic.get("expires_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        return None


def _corrupt_evidence(data_dir):
    """Newest preserved corrupt-license evidence file, or None (0.1.17).

    Evidence files survive the reissue, so the corruption stays visible
    on every later call too — not just the call that did the reissue.
    The stamp suffix sorts chronologically; the legacy fixed name
    (0.1.10 ``license.json.corrupt``) matches the same prefix."""
    d = os.path.dirname(_data_dir(data_dir))
    try:
        cands = sorted(f for f in os.listdir(d)
                       if f.startswith("license.json.corrupt"))
    except OSError:
        return None
    return cands[-1] if cands else None


def check_trial(data_dir):
    try:
        lic = get_license(data_dir)
    except LicenseUnreadableError:
        # 0.1.19: unparseable JSON now reaches the corruption branch too —
        # preserve evidence, reissue, and surface the notice (the 0.1.17
        # path was unreachable for this case: get_license used to silently
        # overwrite the corrupt file before check_trial ever saw it).
        lic = None
    expires = _parse_expires(lic)
    notice = None
    if expires is None:
        # malformed persisted license: preserve it as evidence, reissue.
        # 0.1.17: the evidence name is stamped (.corrupt-<stamp>) — the
        # old fixed .corrupt name let a second corruption overwrite the
        # first evidence (store.py's manifest preservation has used the
        # stamped pattern since 0.1.3; the trial gate is the same family
        # and was missed). And the reissue itself is now surfaced: the
        # operator must be able to tell a clean first issue from "the
        # license was destroyed and the trial clock silently reset" —
        # preserving the file as evidence is not surfacing if no tool
        # ever reports it (0.1.16 same family: 留痕写了没人读等于没留痕).
        # 0.1.19: unparseable-JSON corruption reaches this branch as well.
        stamp = time.strftime("%Y%m%d-%H%M%S")
        src = _data_dir(data_dir)
        base = src + ".corrupt-" + stamp
        # same-second corruptions must not collide on one evidence name:
        # pick the first free -N suffix instead of letting os.replace
        # silently overwrite the earlier evidence
        candidate, n = base, 2
        while os.path.exists(candidate):
            candidate = "%s-%d" % (base, n)
            n += 1
        evidence_name = os.path.basename(candidate)
        try:
            os.replace(src, candidate)
        except OSError:
            evidence_name = None  # read-only FS: nothing was preserved
        try:
            lic = get_license(data_dir)
        except LicenseUnreadableError:
            lic = None  # cannot happen: src was just moved away
        expires = _parse_expires(lic)
        if expires is None:   # read-only FS: last resort, synthesize
            expires = datetime.datetime.utcnow() + datetime.timedelta(days=TRIAL_DAYS)
            lic = {"expires_at": expires.strftime("%Y-%m-%d"),
                   "type": "free-evaluation"}
        if evidence_name:
            notice = ("license.json was unreadable; preserved as %s; "
                      "a fresh evaluation license was issued."
                      % evidence_name)
        else:
            notice = ("license.json was unreadable and could not be "
                      "preserved; a fresh evaluation license was issued.")
    if notice is None:
        # 0.1.17: durable half of the notice — as long as corrupt-license
        # evidence exists in the data dir, every later call (including a
        # perfectly valid license) still reports the past corruption
        # instead of presenting a clean trial history.
        ev = _corrupt_evidence(data_dir)
        if ev:
            notice = ("license.json was corrupt on a previous start; "
                      "evidence preserved as %s." % ev)
    days_left = (expires - datetime.datetime.utcnow()).days
    r = {
        "ok": days_left >= 0,
        "days_left": max(days_left, 0),
        "expires_at": lic["expires_at"],
        "message": ("Trial active: %d days left (until %s). "
                    "Contact us to upgrade to the managed production version."
                    % (max(days_left, 0), lic["expires_at"])
                    if days_left >= 0 else
                    "Trial expired on %s. Contact us to upgrade to the "
                    "managed production version." % lic["expires_at"]),
    }
    if notice:
        r["license_notice"] = notice
    return r
