'use strict';

// Preload only in the approved, single-driver Appium process. Appium's normal
// debug output includes command bodies, screenshots and XML. Keep lifecycle
// evidence for the original macOS handoff verifier, never arbitrary log text.
const {writeSync} = require('node:fs');
const {StringDecoder} = require('node:string_decoder');
const READY = 'ATW_CAPTURE_DRIVER_8_7_3_READY_V1';
const INVALID = 'ATW_CAPTURE_AUDIT_INVALID';
const LIMIT = 8192;

function lifecycle(line, truncated) {
  line = line.replace(/\x1b\[[0-9;]*m/g, '').replace(/\r$/, '');
  if (line === READY) return READY;
  if (line.startsWith('[Appium] Welcome to Appium ')) return 'Welcome to Appium';
  if (line.startsWith('[Appium] Appium REST http interface listener started'))
    return 'Appium REST http interface listener started';
  if (line.startsWith('[Appium] Requiring driver at '))
    return !truncated && /^\[Appium\] Requiring driver at [^\x00-\x1f<>"{}]+\/index\.js$/.test(line)
      ? line : INVALID;

  const msg = line.replace(/^(?:\[[^\]\r\n]+\]\s*)+/, '');
  // Only session creation/deletion is needed. Filter the URL before any
  // body parsing, and keep ambiguous lifecycle records as hard failures.
  const http = /^(-->|<--) (POST|DELETE) (\S+)(?: (.*))?$/.exec(msg);
  if (http) {
    const [, arrow, method, url, tail] = http;
    if (!url.startsWith('/session')) return;
    if (/^\/session\/[^/ ?]+\//.test(url)) return; // commands within a session
    if (method === 'POST' && url !== '/session') return INVALID;
    if (method === 'DELETE' && !/^\/session\/[a-f0-9-]+$/.test(url)) return INVALID;
    if (tail === undefined) return INVALID;
    if (arrow === '-->') return arrow + ' ' + method + ' ' + url + ' -';
    const status = /^(\d{3}) /.exec(tail);
    return status ? arrow + ' ' + method + ' ' + url + ' ' + status[1] + ' -' : INVALID;
  }
  if (/^(-->|<--) (POST|DELETE) \/session/.test(msg)) return INVALID;
  if (msg.startsWith('Encountered internal error running command: Error: policy_profile: unsupported capability'))
    return 'Encountered internal error running command: Error: policy_profile: unsupported capability';
  if (/^New .*session created successfully, session/.test(msg)) {
    const created = /^New [A-Za-z0-9._ -]+ session created successfully, session ([a-f0-9-]+)(?: added to master session list)?\s*$/.exec(msg);
    return created ? 'New driver session created successfully, session ' + created[1] : INVALID;
  }
  if (msg.startsWith('Removing session ')) {
    const removed = /^Removing session (['"]?)([a-f0-9-]+)\1 from (?:our master )?session list\b/.exec(msg);
    return removed ? 'Removing session ' + removed[2] + ' from session list' : INVALID;
  }
}

function install(stream, fd) {
  const decoder = new StringDecoder('utf8');
  let pending = '', truncated = false;
  stream.write = function (chunk, encoding, callback) {
    if (typeof encoding === 'function') callback = encoding;
    const text = typeof chunk === 'string' ? chunk : decoder.write(chunk);
    let start = 0;
    while (start < text.length) {
      const end = text.indexOf('\n', start);
      const length = (end === -1 ? text.length : end) - start;
      const take = Math.min(length, LIMIT - pending.length);
      pending += text.slice(start, start + take);
      truncated ||= take < length;
      if (end === -1) break;
      const entry = lifecycle(pending, truncated);
      if (entry) writeSync(fd, entry + '\n');
      pending = '';
      truncated = false;
      start = end + 1;
    }
    if (typeof callback === 'function') process.nextTick(callback);
    return true;
  };
}
install(process.stdout, 1);
install(process.stderr, 2);
