"""Backup to a PRIVATE GitHub repository, and restore from it (Admin > Backup)."""
import base64
import re
import time

import requests

API = "https://api.github.com/repos/"
NAME = re.compile(r"^backup_[0-9_]+\.json$")


def _head(token, accept="application/vnd.github+json"):
    return {"Authorization": "Bearer " + token, "Accept": accept}


def check(repo, token):
    """(ok, message). Only a private repository is accepted: a backup holds passwords and keys."""
    if not re.match(r"^[\w.-]+/[\w.-]+$", repo or "") or not token:
        return False, "Enter the repository as username/repo and paste the token"
    try:
        r = requests.get(API + repo, headers=_head(token), timeout=10)
    except requests.RequestException:
        return False, "Could not reach GitHub"
    if r.status_code != 200:
        return False, "GitHub refused (HTTP %s): check the repository name and token" % r.status_code
    if not r.json().get("private"):
        return False, "This repository is PUBLIC. Make it private first"
    return True, "GitHub connected"


def upload(repo, token, name, raw):
    ok, msg = check(repo, token)
    if not ok:
        return ok, msg
    try:
        url = API + repo + "/contents/backups/" + name
        body = {"message": "Backup " + name, "content": base64.b64encode(raw).decode()}
        old = requests.get(url, headers=_head(token), timeout=20)
        if old.status_code == 200:
            body["sha"] = old.json()["sha"]
        r = requests.put(url, headers=_head(token), json=body, timeout=(10, 90))
    except requests.RequestException:
        return False, "GitHub upload failed (network)"
    if r.status_code in (200, 201):
        return True, "Saved to GitHub"
    return False, "GitHub upload failed (HTTP %s): the token needs Contents read and write" % r.status_code


def files(repo, token):
    """Backup file names in the repository, newest first."""
    if not repo or not token:
        return []
    try:
        r = requests.get(API + repo + "/contents/backups", headers=_head(token), timeout=8)
        if r.status_code != 200:
            return []
        return sorted((x["name"] for x in r.json() if NAME.match(x["name"])), reverse=True)[:30]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return []


def fetch(repo, token, name):
    if not NAME.match(name or ""):
        raise ValueError("Choose a backup file")
    r = requests.get(API + repo + "/contents/backups/" + name,
                     headers=_head(token, "application/vnd.github.raw+json"), timeout=(10, 90))
    if r.status_code != 200:
        raise ValueError("Could not download the backup from GitHub (HTTP %s)" % r.status_code)
    return r.content
