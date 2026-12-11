// Detached build only. The independent owner retains actual recovery
// responsibility; no URL, JSON or capability can supply these handles.
import {performance} from 'node:perf_hooks';
const slots = new WeakMap();
const used = new WeakSet();
const fresh = obj => obj !== null && typeof obj === 'object' && !used.has(obj);

export function attachOwnedPeer(server, owner) {
  if (!fresh(owner) || !Object.isFrozen(owner) || slots.has(server) ||
      server.host !== '127.0.0.1' || server.instrumentationProcess !== null ||
      !server.adb || owner.adb !== server.adb || owner.proxy !== server.jwproxy ||
      !(owner.signal instanceof AbortSignal) || !Number.isFinite(owner.deadline) ||
      !['launch','open','close','exited'].every(k => typeof owner[k] === 'function'))
    throw Error('route_a_invalid_owner');
  const {scope,peer,proxy,signal,deadline} = owner;
  const claims = [owner,scope,peer,proxy];
  if (!claims.every(fresh) || new Set(claims).size !== claims.length ||
      signal.aborted || performance.now() >= deadline) throw Error('route_a_invalid_owner');
  claims.forEach(x => used.add(x));
  const s={owner,scope,peer,proxy,signal,deadline,phase:'idle',began:null};
  slots.set(server,s);
  signal.addEventListener('abort',()=>{
    if (s.phase!=='closed') s.phase='uncertain';
  },{once:true});
}

function current(server,s,phase) {
  return s && s.phase === phase && s.owner.adb === server.adb &&
    s.proxy === server.jwproxy && server.host === '127.0.0.1' &&
    server.instrumentationProcess === null && !s.signal.aborted &&
    performance.now() < s.deadline;
}

export function ownedSessionId(server,owner) {
  const s=slots.get(server);
  if (!s || s.owner!==owner || !['live','closed'].includes(s.phase) ||
      !current(server,s,s.phase)) throw Error('route_a_invalid_owner');
  return s.sessionId;
}

export function ownedProgress(server,owner) {
  const s=slots.get(server);
  if (!s || owner !== s.owner) throw Error('route_a_invalid_owner');
  return Object.freeze({phase:s.phase,began:s.began,recovery:s.phase==='uncertain'});
}

export async function startOwned(server,caps) {
  const s=slots.get(server);
  if (!current(server,s,'idle')) throw Error('route_a_guest_start_claim_unavailable');
  try {
    s.phase='preparing';
    s.owner.prepare?.(caps);
    if (!current(server,s,'preparing')) throw Error('route_a_start_unverified');
    s.phase='launching';
    s.began='launch';
    const instance=await s.owner.launch(s.scope);
    if (!fresh(instance)) throw Error('route_a_start_unverified');
    used.add(instance);
    if (!current(server,s,'launching')) throw Error('route_a_start_unverified');
    s.instance=instance;
    s.phase='opening';
    s.began='open';
    const r=await s.owner.open(instance,caps,s.scope,s.peer);
    const sessionId=r?.sessionId;
    if (!r || r.ok!==true || 'error' in r || r.status!==200 || r.scope!==s.scope ||
        r.instance!==instance || r.peer!==s.peer || typeof sessionId!=='string' || !sessionId.trim() ||
        !current(server,s,'opening')) throw Error('route_a_peer_unverified');
    s.sessionId=sessionId;
    s.phase='live';
  } catch (err) {
    s.phase='uncertain';
    throw err;
  }
}

export async function finishOwned(server) {
  const s=slots.get(server);
  if (!current(server,s,'live')) {
    if (s && ['idle','preparing','launching','opening','live'].includes(s.phase)) s.phase='uncertain';
    throw Error('route_a_terminal_owner_unverified');
  }
  try {
    s.phase='closing';
    s.began='delete';
    const r=await s.owner.close(s.instance,s.peer,s.scope,s.sessionId);
    if (!r || r.instance!==s.instance || r.peer!==s.peer || r.scope!==s.scope ||
        r.sessionId!==s.sessionId || r.status!==200 || r.value!==null ||
        !current(server,s,'closing')) throw Error('route_a_peer_delete_unverified');
    const exited=await s.owner.exited(s.instance,s.peer,s.scope,s.sessionId);
    if (exited!==s.instance || !current(server,s,'closing')) throw Error('route_a_exit_unverified');
    s.phase='closed';
  } catch (err) {
    s.phase='uncertain';
    throw err;
  }
}
