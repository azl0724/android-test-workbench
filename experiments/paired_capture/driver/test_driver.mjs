// Offline only. No request reaches a socket, adb or Appium.
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import http from 'node:http';
import {syncBuiltinESMExports} from 'node:module';
import {Readable} from 'node:stream';

const script = 'mobile: atwCapturePair';
const tag = '123456789abcdef0123456789abcdef0';
const args = [{request_id: tag}];
const sent = [];
let response = value => value;
let occupied = false;
let after;
http.request = (url, options, cb) => {
  const req = new EventEmitter();
  req.end = raw => {
    if (typeof url === 'object') {
      assert.equal(url.hostname, '127.0.0.1');
      assert.equal(url.path, '/status');
      assert.equal(url.port, 8201);
      if (occupied) return options(Readable.from([]));
      const socket = new EventEmitter();
      req.emit('socket', socket);
      socket.emit('connect');
      req.emit('error', {code: 'ECONNRESET'});
      return;
    }
    sent.push({url, raw, method: options.method, agent: options.agent});
    const request_id = JSON.parse(raw).request_id;
    const value = {schema: 1, request_id, before: '<private_before/>', after: '<private_after/>',
      image: 'private_image', interval_ms: 2, bitmap_ms: 1, encode_ms: 3};
    const reply = response({value, sessionId: 'inner-1'});
    if (reply instanceof Error) return req.emit('error', reply);
    const bytes = Buffer.from(typeof reply === 'string' ? reply : JSON.stringify(reply));
    const res = Readable.from([bytes.subarray(0, 2), bytes.subarray(2)]);
    Object.assign(res, {statusCode: 200, complete: true, headers: {'content-length': String(bytes.length), 'content-encoding': 'identity'}});
    after?.(res);
    cb(res);
  };
  return req;
};
syncBuiltinESMExports();

const pkg = await import('appium-uiautomator2-driver');
const Driver = pkg.AndroidUiautomator2Driver;
assert.equal(Driver, pkg.default);
assert.equal(Driver, (await import('./node_modules/appium-uiautomator2-driver/build/lib/index.js')).default);
assert.equal(Driver.executeMethodMap[script].command, 'mobileAtwCapturePair');
assert.equal(Driver.executeMethodMap['mobile: old'].command, 'old');
assert.equal(Object.getPrototypeOf(Driver).executeMethodMap[script], undefined);
const profile = {
  appPackage: 'dev.fixture.app', preservePlatformPolicy: true, skipServerInstallation: true,
  skipDeviceInitialization: true, skipUnlock: true, skipLogcatCapture: true, autoGrantPermissions: false,
  autoLaunch: false, shouldTerminateApp: false, fullReset: false, noReset: true, disableWindowAnimation: false,
  disableSuppressAccessibilityService: true,
};
function instance() {
  const d = new Driver();
  Object.assign(d, {caps: {...profile}, opts: {...profile}, sessionId: 'outer', systemPort: 8201});
  return d;
}
async function start(d) {
  const server = await d.initUiAutomator2Server();
  await server.startSession({...profile});
  d.jwpProxyActive = true;
  return d;
}
const reject = fn => assert.rejects(fn, /^Error: ATW (capture rejected|device port in use)$/);
const d = instance();
assert.equal(await d.execute('mobile: old', []), 12);
await reject(() => d.execute(script, args));
for (const [key, v] of [['skipServerInstallation', false], ['autoGrantPermissions', true],
                        ['appPackage', 'wrong.app'], ['remoteAdbHost', 'not.local']]) {
  const unsafe = instance();
  unsafe.opts[key] = v;
  await reject(() => start(unsafe));
  assert.equal(unsafe.server, undefined);
}
occupied = true;
await reject(() => start(instance()));
occupied = false;
const mismatch = instance();
mismatch.rewritePackage = true;
await reject(() => start(mismatch));
assert.equal(mismatch.server.jwproxy.sessionId, null);
await start(d);
assert.equal(d.server.jwproxy.sessionId, 'inner-1');
assert.equal(d.server.jwproxy.pkg, profile.appPackage);
await reject(() => d.server.cleanupAutomationLeftovers(true));
for (const bad of [undefined, null, [], args[0], [null], [args[0], {}], [{}], [{request_id: 1}],
  [{request_id: tag.toUpperCase()}], [{request_id: tag + 'a'}], [{request_id: tag.slice(1)}],
  [{...args[0], appPackage: profile.appPackage}], [{...args[0], url: 'any'}],
  [{...args[0], sessionId: 'inner-1'}]]) {
  await reject(() => d.execute(script, bad));
}
await reject(() => d.execute(script + ' ', args));
await reject(() => d.execute('mobile:atwCapturePair', args));
for (const [obj, key, value] of [[d, 'sessionId', 'other'], [d.server.jwproxy, 'sessionId', 'other'],
  [d.server.jwproxy, 'didInstrumentationExit', true], [d, 'jwpProxyActive', false],
  [d, 'web', true], [d, 'systemPort', 8202], [d.opts, 'appPackage', 'other.pkg']]) {
  const old = obj[key];
  obj[key] = value;
  await reject(() => d.execute(script, args));
  obj[key] = old;
}
assert.equal(sent.length, 0);
const first = d.execute(script, args);
await reject(() => d.execute(script, args));
const data = await first;
assert.equal(data.request_id, tag);
assert.equal(Object.keys(data).length, 8);
assert.equal(data.sessionId, undefined);
assert.deepEqual(sent, [{url: 'http://127.0.0.1:8201/session/inner-1/appium/atw_pair',
  method: 'POST', raw: JSON.stringify(args[0]), agent: false}]);
await reject(() => d.execute(script, args));
await d.deleteSession();
assert.equal(d.deleted, true);
await reject(() => d.execute(script, args));
assert.equal(sent.length, 1);

for (const transform of [
  () => new Error('secret_body'),
  r => ({...r, sessionId: 'other'}),
  r => JSON.stringify(r).replace('"sessionId":', '"sessionId":"other","sessionId":'),
  r => JSON.stringify(r).replace('"schema":', '"schema":99,"schema":'),
  r => ({...r, other: true}),
  r => ({...r, value: {...r.value, request_id: 'other'}}),
  r => ({...r, value: {...r.value, extra: true}}),
  r => ({...r, value: {...r.value, bitmap_ms: -1}}),
  r => ({...r, value: {...r.value, image: null}}),
]) {
  const x = await start(instance());
  response = transform;
  const count = sent.length;
  await reject(() => x.execute(script, args));
  await reject(() => x.execute(script, args));
  assert.equal(sent.length, count + 1);
}
response = r => r;
// A native Netty response includes identity. An uncoded response may omit it.
after = r => { delete r.headers['content-encoding']; };
assert.equal((await (await start(instance())).execute(script, args)).request_id, tag);
for (const mutate of [
  r => { r.statusCode = 302; },
  r => { r.headers['content-encoding'] = 'gzip'; },
  r => { r.headers['content-encoding'] = 'identity, identity'; },
  r => { r.headers['content-encoding'] = ''; },
  r => { r.headers['content-length'] = '90000000'; },
  r => { r.complete = false; },
  (r, x) => { x.caps.appPackage = 'other.pkg'; },
  (r, x) => { x.server.jwproxy.sessionId = 'other'; },
  (r, x) => { void x.deleteSession(); },
]) {
  const x = await start(instance());
  after = res => mutate(res, x);
  await reject(() => x.execute(script, args));
}
