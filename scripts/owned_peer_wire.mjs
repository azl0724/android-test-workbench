// Detached UiAutomator2 core only. The station must deliver a *connected*
// one-shot local pipe to its transport broker, never a host, port or path.
// That broker still owns the final Android send guard and exit observation.
import {request} from 'node:http';
import {Socket} from 'node:net';
import {createHash} from 'node:crypto';
import {performance} from 'node:perf_hooks';
import {attachOwnedPeer, ownedProgress} from './owned-peer.js';

const consumed = new WeakSet();
const invalid = () => new Error('route_a_wire_unverified');

function decode(bytes, deleting) {
  const text = new TextDecoder('utf-8',{fatal:true}).decode(bytes);
  const body = JSON.parse(text);
  if (deleting) {
    if (!/^\s*\{\s*"value"\s*:\s*null\s*\}\s*$/.test(text)) throw invalid();
    return null;
  }
  const value = body?.value;
  // JSON.parse alone would silently select the last conflicting session.
  const keys = [...text.matchAll(/("(?:[^"\\]|\\.)*")(\s*:)?/gu)]
    .filter(m=>m[2]).map(m=>JSON.parse(m[1]));
  if (keys.filter(k=>k==='sessionId').length!==1 ||
      keys.filter(k=>k==='value').length!==1) throw invalid();
  if (!value || typeof value !== 'object' || Array.isArray(value) ||
      'error' in body || 'error' in value || 'status' in body ||
      'sessionId' in body || typeof value.sessionId !== 'string' ||
      !/^[a-zA-Z0-9_-]{1,128}$/.test(value.sessionId)) throw invalid();
  return value.sessionId;
}

function exchange(socket, path, payload, signal, remaining) {
  // createConnection returns this pipe directly. No agent, DNS, redirect,
  // default TCP connection, session search or retry.
  return new Promise((resolve,reject)=>{
    const fail = () => reject(invalid());
    const timer = setTimeout(()=>{socket.destroy(); fail();}, Math.ceil(remaining));
    socket.once('close',()=>clearTimeout(timer));
    const req = request({method:payload ? 'POST' : 'DELETE', path, signal,
      createConnection:()=>socket, headers:{Host:'127.0.0.1', Connection:'close',
        'Content-Type':'application/json','Content-Length':payload?.length ?? 0}}, res=>{
      const chunks=[];
      let size=0;
      if (res.statusCode!==200 || res.headers['content-encoding'] ||
          (!res.headers['content-length'] && res.headers['transfer-encoding']!=='chunked')) {
        fail();
        res.destroy();
        return;
      }
      res.on('error',fail);
      res.on('aborted',fail);
      res.on('data',chunk=>{
        size+=chunk.length;
        if (size>65536) {fail(); res.destroy();}
        else chunks.push(chunk);
      });
      res.on('end',()=>{
        if (!res.complete) return fail();
        try {resolve(decode(Buffer.concat(chunks), !payload));}
        catch {fail();}
      });
    });
    req.on('error',fail);
    req.on('upgrade',fail);
    req.end(payload);
  });
}

export function attachWirePeer(server, station) {
  if (!station || !Object.isFrozen(station) || consumed.has(station) ||
      !['launch','takeStream','exited'].every(k=>typeof station[k]==='function')) throw invalid();
  const {scope,peer,adb,proxy,signal,deadline,creationDigest}=station;
  if (typeof creationDigest!=='string' || !/^[a-f0-9]{64}$/.test(creationDigest)) throw invalid();
  async function send(instance,phase,path,payload) {
    const current = () => {
      const remaining=deadline-performance.now();
      if (signal.aborted || !(remaining>0 && remaining<=86400000) ||
          server.adb!==adb || server.jwproxy!==proxy ||
          ownedProgress(server,owner).phase!==phase) throw invalid();
      return remaining;
    };
    current();
    const socket=station.takeStream(scope,peer,instance,phase);
    if (!(socket instanceof Socket) || consumed.has(socket) || socket.connecting ||
        socket.remoteAddress!==undefined || !socket.readable || !socket.writable ||
        socket.bytesRead!==0 || socket.bytesWritten!==0) throw invalid();
    consumed.add(socket);
    try {
      const answer=await exchange(socket,path,payload,signal,current());
      current();
      return answer;
    } finally {
      socket.destroy();
    }
  }
  let payload;
  const owner=Object.freeze({scope,peer,adb,proxy,signal,deadline,
    prepare(caps) {
      if (payload) throw invalid();
      payload=Buffer.from(JSON.stringify({capabilities:{firstMatch:[caps],alwaysMatch:{}}}));
      if (payload.length>65536 ||
          createHash('sha256').update(payload).digest('hex')!==creationDigest) throw invalid();
    },
    launch: s=>station.launch(s),
    async open(instance) {
      const sessionId=await send(instance,'opening','/session',payload);
      return {instance,scope,peer,status:200,sessionId,ok:true};
    },
    async close(instance,p,s,sessionId) {
      const value=await send(instance,'closing','/session/'+sessionId,null);
      return {instance,scope,peer,status:200,sessionId,value};
    },
    exited: (...args)=>station.exited(...args),
  });
  attachOwnedPeer(server,owner);
  consumed.add(station);
  return owner;
}
