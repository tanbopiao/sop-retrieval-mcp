"""30-day trial gate. Soft local enforcement: the production/managed
version is the paid tier; this gate marks the evaluation boundary."""
import json
import os
import time
import datetime

TRIAL_DAYS = 30


def _data_dir(data_dir):
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        pass  # unwritable dir: license stays ephemeral (in-memory)
    return os.path.join(data_dir, "license.json")


def get_license(data_dir):
    path = _data_dir(data_dir)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    now = time.time()
    lic = {
        "installed_at": datetime.datetime.utcfromtimestamp(now).strftime("%Y-%m-%d"),
        "expires_at": datetime.datetime.utcfromtimestamp(
            now + TRIAL_DAYS * 86400).strftime("%Y-%m-%d"),
        "type": "free-evaluation",
    }
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(lic, f, indent=2)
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


def check_trial(data_dir):
    lic = get_license(data_dir)
    expires = _parse_expires(lic)
    if expires is None:
        # malformed persisted license: preserve it as evidence, reissue
        try:
            os.replace(_data_dir(data_dir),
                       _data_dir(data_dir) + ".corrupt")
        except OSError:
            pass
        lic = get_license(data_dir)
        expires = _parse_expires(lic)
        if expires is None:   # read-only FS: last resort, synthesize
            expires = datetime.datetime.utcnow() + datetime.timedelta(days=TRIAL_DAYS)
            lic = {"expires_at": expires.strftime("%Y-%m-%d"),
                   "type": "free-evaluation"}
    days_left = (expires - datetime.datetime.utcnow()).days
    return {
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
