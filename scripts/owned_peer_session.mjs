// Isolated review build only. A lease-bound launcher must supply the handle
// in-process; there is no JSON/capability/URL path to it. No default ADB I/O.
const slots = new WeakMap();
const used = new WeakSet();

export function attachOwnedPeer(server, owner) {
  if (!owner || !Object.isFrozen(owner) || used.has(owner) || slots.has(server) ||
      server.host !== '127.0.0.1' || server.instrumentationProcess !== null ||
      !server.adb || !server.jwproxy || owner.adb !== server.adb || owner.proxy !== server.jwproxy ||
      !['launch', 'open', 'close', 'exited'].every(k => typeof owner[k] === 'function')) {
    throw Error('route_a_invalid_owner');
  }
  used.add(owner);
  slots.set(server, {owner, phase: 'idle'});
}

function unchanged(server, slot) {
  return slot.owner.adb === server.adb && slot.owner.proxy === server.jwproxy &&
         server.instrumentationProcess === null && slots.get(server) === slot;
}

// The owner must check generation and live transport inside each operation
// at actual dispatch. A caller-provided true or a session id is not a handle.
export async function startOwned(server, caps) {
  const slot = slots.get(server);
  if (!slot || slot.phase !== 'idle' || !unchanged(server, slot))
    throw Error('route_a_guest_start_claim_unavailable');
  slot.phase = 'launching';
  const instance = await slot.owner.launch();
  if (!instance || typeof instance !== 'object' || !unchanged(server, slot))
    throw Error('route_a_start_unverified');
  const peer = await slot.owner.open(instance, caps);
  if (!peer || typeof peer !== 'object' || peer === instance || !unchanged(server, slot))
    throw Error('route_a_peer_unverified');
  slot.instance = instance;
  slot.peer = peer;
  slot.phase = 'live';
}

export async function finishOwned(server) {
  const slot = slots.get(server);
  if (!slot || slot.phase !== 'live' || !unchanged(server, slot))
    throw Error('route_a_terminal_owner_unverified');
  slot.phase = 'closing'; // no retry following partial or ambiguous DELETE
  const receipt = await slot.owner.close(slot.instance, slot.peer);
  if (!receipt || receipt.instance !== slot.instance || receipt.peer !== slot.peer ||
      receipt.status !== 200 || receipt.value !== null || !unchanged(server, slot))
    throw Error('route_a_peer_delete_unverified');
  const exited = await slot.owner.exited(slot.instance, slot.peer);
  if (exited !== slot.instance || !unchanged(server, slot))
    throw Error('route_a_exit_unverified');
  slot.phase = 'closed';
}
