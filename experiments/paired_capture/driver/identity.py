"""Offline package identity checks for a coexisting pair of Android test services.

No subprocess, device access, logging or installation authority. Pass the two
filtered PM observations for a single, independently verified Android user.
"""
import re


STOCK = "io.appium.uiautomator2.server"
ISOLATED = "dev.workbench.uiautomator2.server"
PAIR_NAMES = {name + suffix for name in (STOCK, ISOLATED) for suffix in ("", ".test")}
ROW = re.compile(r"(?:PackageName|package):([A-Za-z0-9_.]+)[ \t]+uid:([1-9][0-9]{0,9})")


def require(condition):
    if not condition:
        raise ValueError("Cannot confirm Android test package identity")


def _parse(listing):
    require(type(listing) is str and 0 < len(listing) <= 1024)
    entries = {}
    for line in listing.replace("\r\n", "\n").removesuffix("\n").split("\n"):
        match = ROW.fullmatch(line)
        require(match and match[1] in PAIR_NAMES and match[1] not in entries)
        uid = int(match[2])
        require(0 < uid <= 2**31 - 1 and uid not in entries.values())
        entries[match[1]] = uid
    return entries


def check_identity(package, current_user, app_id, installed, filtered, by_uid):
    """Return only a boolean. Filtered names can include an exact test sibling.

    app_id, installed are from the current user's independent PackageSetting
    check. by_uid must be the full --uid result without a package name filter.
    """
    require(package in PAIR_NAMES and type(current_user) is int and current_user >= 0
            and type(app_id) is int and 0 < app_id < 100_000 and installed is True)
    entries = _parse(filtered)
    allowed = {package, package + ".test"} if package in (STOCK, ISOLATED) else {package}
    require(package in entries and set(entries) <= allowed)
    require(all(uid // 100_000 == current_user for uid in entries.values()))
    require(divmod(entries[package], 100_000) == (current_user, app_id))
    require(_parse(by_uid) == {package: entries[package]})
    return True
