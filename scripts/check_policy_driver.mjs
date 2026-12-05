// Executes real installed driver methods with explicit ADB/host protocol mocks.
// No Android process, network request or real ADB operation is started here.
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import path from 'node:path';

const root = path.resolve(process.argv[2]);
const {performPreExecSetup, initServer} = await import(pathToFileURL(path.join(root, 'build/lib/uiautomator2-server/session.js')));
const {UiAutomator2Server} = await import(pathToFileURL(path.join(root, 'build/lib/uiautomator2-server/core.js')));
const {AndroidUiautomator2Driver} = await import(pathToFileURL(path.join(root, 'build/lib/driver.js')));
const outcomes = [];
for (const preserve of [false, true]) {
  const counts = {hiddenStart: 0, hiddenStop: 0, initDevice: 0, idleWhitelist: 0, mediaProbe: 0};
  const d = new AndroidUiautomator2Driver();
  d.systemPort = 8299;
  d.opts = {preservePlatformPolicy: preserve, noReset: true, skipUnlock: true};
  d.adb = {
    getApiLevel: async () => 29,
    setHiddenApiPolicy: async () => {counts.hiddenStart++;},
    setDefaultHiddenApiPolicy: async () => {counts.hiddenStop++;},
    stopLogcat: async () => {},
    addToDeviceIdleWhitelist: async () => {counts.idleWhitelist++;},
  };
  d.getLaunchInfo = async () => ({appPackage: 'com.example.fixture'});
  d.initDevice = async () => {counts.initDevice++;};
  d.stopChromedriverProxies = async () => {};
  d.mobileIsMediaProjectionRecordingRunning = async () => {counts.mediaProbe++; return false;};
  d.releaseSystemPort = async () => {};
  d.releaseMjpegServerPort = async () => {};
  await performPreExecSetup.call(d);
  const install = UiAutomator2Server.prototype.installServerApk;
  UiAutomator2Server.prototype.installServerApk = async () => {};
  try {await initServer.call(d);} finally {UiAutomator2Server.prototype.installServerApk = install;}
  await d.deleteSession();
  const expected = preserve ? 0 : 1;
  assert.deepEqual(counts, {hiddenStart: expected, hiddenStop: expected, initDevice: expected,
                          idleWhitelist: expected, mediaProbe: expected});
  outcomes.push({preservePlatformPolicy: preserve, counts});
}
// Platform failures still propagate; this profile never fabricates a response.
const d = new AndroidUiautomator2Driver();
d.opts = {preservePlatformPolicy: true};
d.adb = {getApiLevel: async () => {throw new Error('fixture_platform_failure');}};
await assert.rejects(performPreExecSetup.call(d), /fixture_platform_failure/);
let deviceProbes = 0;
const rejected = new AndroidUiautomator2Driver();
rejected.getDeviceInfoFromCaps = async () => {deviceProbes++; throw new Error('unexpected_probe');};
await assert.rejects(rejected.createSession({alwaysMatch: {platformName: 'Android'}}), /policy_profile/);
assert.equal(deviceProbes, 0);
// Exercise the method installed by actual createSession, not only the helper.
const bounded = new AndroidUiautomator2Driver();
bounded.getDeviceInfoFromCaps = async () => {throw new Error('fixture_before_device');};
bounded.deleteSession = async () => {};
const caps = {
  platformName: 'Android', 'appium:automationName': 'UiAutomator2',
  'appium:preservePlatformPolicy': true, 'appium:noReset': true, 'appium:autoLaunch': false,
  'appium:skipDeviceInitialization': true, 'appium:skipUnlock': true, 'appium:skipLogcatCapture': true,
  'appium:skipServerInstallation': true,
  'appium:disableWindowAnimation': false, 'appium:disableSuppressAccessibilityService': true,
  'appium:autoGrantPermissions': false, 'appium:fullReset': false, 'appium:shouldTerminateApp': false,
  'appium:udid': 'SYNTHETIC', 'appium:appPackage': 'com.example.fixture', 'appium:appActivity': '.MainActivity',
};
await assert.rejects(bounded.createSession({alwaysMatch:caps}), /fixture_before_device/);
let stops = 0;
bounded.adb = {forceStop: async pkg => {assert.equal(pkg,'com.example.fixture'); stops++; return '';}};
assert.equal(await bounded.terminateApp('com.example.fixture'), true);
await assert.rejects(bounded.terminateApp('com.other.app'), /scope/);
assert.equal(stops,1);
console.log(JSON.stringify({evidence_kind: 'driver_protocol_mock', outcomes, platform_failure: 'propagated',
                           rejected_profile_device_probes: deviceProbes, target_only_force_stops:stops}));
