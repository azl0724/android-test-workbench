"""Closed capability construction; this is not a runtime or device permission."""
import re


def owned_adb_options(address):
    """Internal only: derive the reader and candidate options from one listener."""
    host, port = address
    if host!='127.0.0.1' or type(port) is not int or not 1024<=port<=65535 or port==5037:
        raise ValueError('driver_reader_binding')
    return {'appium:remoteAdbHost':host, 'appium:adbPort':port, 'appium:suppressKillServer':True}


def policy_capabilities(serial, package, activity, system_port):
    if (not isinstance(serial, str) or not serial or any(ord(c) <= 32 for c in serial) or
            not isinstance(package, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", package) or
            not isinstance(activity, str) or not re.fullmatch(r"[.A-Za-z_$][.A-Za-z0-9_$]*", activity) or
            type(system_port) is not int or not 1024 <= system_port <= 65535):
        raise ValueError("invalid device profile")
    return {
        "platformName": "Android", "appium:automationName": "UiAutomator2",
        "appium:preservePlatformPolicy": True, "appium:noReset": True, "appium:autoLaunch": False,
        "appium:skipDeviceInitialization": True, "appium:skipUnlock": True, "appium:skipLogcatCapture": True,
        "appium:skipServerInstallation": True,
        "appium:disableWindowAnimation": False, "appium:disableSuppressAccessibilityService": True,
        "appium:autoGrantPermissions": False, "appium:fullReset": False, "appium:shouldTerminateApp": False,
        "appium:udid": serial, "appium:appPackage": package, "appium:appActivity": activity,
        "appium:systemPort": system_port, "appium:newCommandTimeout": 60,
        "appium:uiautomator2ServerLaunchTimeout": 30000,
        "appium:uiautomator2ServerInstallTimeout": 120000,
        "appium:uiautomator2ServerReadTimeout": 30000,
    }
