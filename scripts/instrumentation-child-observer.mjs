// Passive, host-side half of an instrumentation observation. No start/stop,
// pid lookup, device I/O, or authority to finish a lease lives here.
import {ChildProcess} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {channel} from 'node:diagnostics_channel';

const used = new WeakSet();
const outstanding = new WeakMap();

export function armInstrumentation(server, {device, lease, session}) {
  if (![device, lease, session].every(s => typeof s === 'string' && s.length > 0))
    throw Error('missing_correlation');
  if (outstanding.has(server) || server.instrumentationProcess !== null)
    throw Error('host_launch_slot_not_empty');
  // These are caller correlation fields, not assertions of device ownership.
  const binding = Object.freeze({device, lease, session, generation: randomUUID()});
  let state = 'armed', pid = null, exitCode = null, signal = null, expectedWrapper, created;
  const record = () => Object.freeze({binding, state, pid, exitCode, signal,
    source: 'host_child_handle', deviceTerminal: 'unknown'});
  outstanding.set(server, binding);
  function lost() { state = 'observation_lost'; }
  return Object.freeze({
    record,
    // At createSubProcess return, before the wrapper has launched anything.
    // Looking up whichever process occupies the server slot later is not causal.
    expectWrapper(wrapper) {
      if (state !== 'armed' || server.instrumentationProcess !== null ||
          !wrapper || wrapper.proc !== null) {
        lost(); throw Error('unbound_host_launch');
      }
      expectedWrapper = wrapper; state = 'prepared';
    },
    // Bracket ONLY the fixed wrapper's synchronous submission. Node itself
    // publishes the native ChildProcess object inside its spawn implementation.
    // Neither a wrapper assignment nor a later 'spawn' event selects identity.
    observeStart(submit) {
      if (state !== 'prepared' || server.instrumentationProcess !== expectedWrapper ||
          expectedWrapper.proc !== null) { lost(); throw Error('unbound_host_launch'); }
      const starts=[], ends=[];
      const begin=channel('tracing:child_process.spawn:start'), end=channel('tracing:child_process.spawn:end');
      const onStart=x=>starts.push(x.process), onEnd=x=>ends.push(x.process);
      state='submitting'; begin.subscribe(onStart); end.subscribe(onEnd);
      try {
        const result=submit();
        if (starts.length===1 && ends.length===1 && starts[0]===ends[0] &&
            starts[0] instanceof ChildProcess && starts[0]===expectedWrapper.proc) {
          created=starts[0]; state='created';
        } else lost();
        return result;
      } catch(error) { lost(); throw error; }
      finally { begin.unsubscribe(onStart); end.unsubscribe(onEnd); }
    },
    // Call synchronously AFTER the fixed startInstrumentationProcess() has
    // submitted spawn, BEFORE yielding/awaiting its result. A late attachment
    // misses 'spawn' and cannot subsequently produce a verified close.
    capture() {
      if (state !== 'created') {
        if (state==='prepared') lost();
        throw Error('launch_capture_consumed');
      }
      const wrapper = expectedWrapper, child = created;
      if (server.instrumentationProcess !== wrapper || wrapper.proc !== child || used.has(child) ||
          !Number.isSafeInteger(child.pid) || child.pid < 1) {
        lost(); throw Error('missing_fresh_host_child');
      }
      used.add(child);
      state = 'submitted';
      child.once('error', lost);
      child.once('spawn', () => {
        if (state !== 'submitted' || server.instrumentationProcess !== wrapper ||
            wrapper.proc !== child) return lost();
        state = 'spawned'; pid = child.pid;
      });
      child.once('close', (code, sig) => {
        if (state !== 'spawned' || child.pid !== pid ||
            child.exitCode !== code || child.signalCode !== sig ||
            !(Number.isInteger(code) && sig === null || code === null && typeof sig === 'string') ||
            (server.instrumentationProcess !== null && server.instrumentationProcess !== wrapper) ||
            (wrapper.proc !== null && wrapper.proc !== child)) return lost();
        exitCode = code; signal = sig; state = 'host_closed';
        outstanding.delete(server);
      });
    },
  });
}
