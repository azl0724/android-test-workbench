// Narrow candidate profile, validated before upstream createSession or cleanup.
// Not an authorization source: the workbench must separately bind runtime/scope.
export function validatePolicyCaps(...envelopes) {
  const supplied = envelopes.filter(x => x !== undefined && x !== null);
  // Appium 3.9 passes the same processed object in all three legacy argument
  // slots. Accept that alias, never merge conflicting or alternative objects.
  if (!supplied.length || supplied.some(x => x !== supplied[0])) {
    throw new Error('policy_profile: one W3C envelope required');
  }
  const envelope = supplied[0];
  if (!envelope || typeof envelope !== 'object' || Array.isArray(envelope) ||
      Object.keys(envelope).some(k => !['alwaysMatch', 'firstMatch'].includes(k))) {
    throw new Error('policy_profile: invalid envelope');
  }
  const matches = envelope.firstMatch ?? [{}];
  if (!Array.isArray(matches) || matches.length !== 1 || !matches[0] ||
      Array.isArray(matches[0]) || typeof matches[0] !== 'object' || Object.keys(matches[0]).length) {
    throw new Error('policy_profile: alternative capabilities are not supported');
  }
  const caps = envelope.alwaysMatch;
  if (!caps || typeof caps !== 'object' || Array.isArray(caps)) throw new Error('policy_profile: capabilities required');
  const required = {
    platformName: 'Android', 'appium:automationName': 'UiAutomator2',
    'appium:preservePlatformPolicy': true, 'appium:noReset': true, 'appium:autoLaunch': false,
    'appium:skipDeviceInitialization': true, 'appium:skipUnlock': true, 'appium:skipLogcatCapture': true,
    'appium:skipServerInstallation': true,
    'appium:disableWindowAnimation': false, 'appium:autoGrantPermissions': false,
    'appium:fullReset': false, 'appium:shouldTerminateApp': false,
  };
  const strings = ['appium:udid', 'appium:appPackage', 'appium:appActivity'];
  const numbers = ['appium:systemPort', 'appium:newCommandTimeout', 'appium:uiautomator2ServerLaunchTimeout',
                   'appium:uiautomator2ServerInstallTimeout', 'appium:uiautomator2ServerReadTimeout'];
  const allowed = new Set([...Object.keys(required), ...strings, ...numbers, 'appium:app',
                           'appium:disableSuppressAccessibilityService']);
  if (Object.keys(caps).some(k => !allowed.has(k))) throw new Error('policy_profile: unsupported capability');
  for (const [key, value] of Object.entries(required)) {
    if (caps[key] !== value) throw new Error(`policy_profile: invalid ${key}`);
  }
  if (typeof caps['appium:disableSuppressAccessibilityService'] !== 'boolean') {
    throw new Error('policy_profile: explicit accessibility mode required');
  }
  for (const key of strings) {
    if (typeof caps[key] !== 'string' || !caps[key].trim()) throw new Error(`policy_profile: missing ${key}`);
  }
  if ('appium:app' in caps && (typeof caps['appium:app'] !== 'string' || !caps['appium:app'].startsWith('/') ||
                              !caps['appium:app'].endsWith('.apk'))) throw new Error('policy_profile: local APK required');
  for (const key of numbers) {
    if (key in caps && (!Number.isSafeInteger(caps[key]) || caps[key] <= 0 || caps[key] > 120000)) {
      throw new Error(`policy_profile: invalid ${key}`);
    }
  }
  if ('appium:systemPort' in caps && caps['appium:systemPort'] > 65535) throw new Error('policy_profile: invalid port');
  return caps;
}

// Acknowledges only an exact-package force-stop command. This deliberately does
// not report whether the app was previously running or enumerate its processes.
// The workbench still verifies the next foreground/home observation separately.
export function boundTerminateApp(packageName) {
  if (typeof packageName !== 'string' ||
      !/^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$/.test(packageName)) {
    throw new Error('policy_profile: invalid termination target');
  }
  return async function(appId, options = {}) {
    if (appId !== packageName || !options || typeof options !== 'object' ||
        Array.isArray(options) || Object.keys(options).length) {
      throw new Error('policy_profile: termination scope mismatch');
    }
    const output = await this.requireAdb().forceStop(packageName);
    if (typeof output !== 'string' || output.trim()) {
      throw new Error('policy_profile: force-stop acknowledgement missing');
    }
    return true;
  };
}
