// Detached review build: lifecycle routes only, not a network listener or
// an admission mechanism. The host must own both the client and the core.
import {isDeepStrictEqual} from 'node:util';
import {Socket} from 'node:net';
import appium from 'appium/driver.js';
import {validatePolicyCaps} from '../workbench-policy.js';
import {UiAutomator2Server} from './core.js';
import {attachWirePeer} from './owned-wire.js';
import {ownedProgress} from './owned-peer.js';

const invalid = () => new Error('route_a_dispatch_unverified');

const claimed=new WeakSet();
async function confirm(pipe,req,nonce,station) {
  const remaining=station.deadline-performance.now();
  if (!(remaining>0 && remaining<=86400000)) throw invalid();
  const timer=setTimeout(()=>pipe.destroy(),Math.ceil(remaining));
  const socket=req.socket;
  const expected=JSON.stringify([req.method,req.originalUrl,nonce,socket.remotePort,socket.localPort]);
  try {
    let raw=Buffer.alloc(0);
    for await (const block of pipe) {
      if (raw.length+block.length>1024) throw invalid();
      raw=Buffer.concat([raw,block]);
    }
    if (!pipe.readableEnded || !raw.equals(Buffer.from(expected)) || socket.destroyed ||
        socket.remoteAddress!=='127.0.0.1' || socket.localAddress!=='127.0.0.1')
      throw invalid();
  } finally {
    clearTimeout(timer);
    pipe.destroy();
  }
}

export function lifecycleRoutes(core, station, expected, createPipe, deletePipe) {
  if (!(core instanceof UiAutomator2Server) || !Object.isFrozen(station)) throw invalid();
  for (const pipe of [createPipe,deletePipe]) {
    if (!(pipe instanceof Socket) || claimed.has(pipe) || pipe.remoteAddress!==undefined ||
        !pipe.readable || pipe.connecting || pipe.bytesRead || pipe.bytesWritten) throw invalid();
    claimed.add(pipe);
  }
  const envelope = {alwaysMatch:structuredClone(expected),firstMatch:[{}]};
  const caps = validatePolicyCaps(envelope);
  if ('appium:app' in caps || caps['appium:disableSuppressAccessibilityService'] !== true)
    throw invalid();
  const owner = attachWirePeer(core,station);
  let phase='idle', session=null;
  const current = state => {
    if (station.signal.aborted || performance.now() >= station.deadline ||
        ownedProgress(core,owner).phase !== state) throw invalid();
  };

  // Do not inherit the Android driver's discovery, install or package-stop
  // methods. BaseDriver owns only the outer W3C id. Never proxy arbitrary URLs.
  class LifecycleDriver extends appium.BaseDriver {
    async executeCommand(cmd,...args) {
      if (!(cmd==='createSession' && phase==='creating' ||
            cmd==='deleteSession' && phase==='deleting')) throw invalid();
      try {
        return await super.executeCommand(cmd,...args);
      } catch (err) {
        phase='uncertain';
        throw err;
      }
    }
    async createSession(...args) {
      if (phase!=='creating' || !isDeepStrictEqual(validatePolicyCaps(...args),caps))
        throw invalid();
      phase='opening';
      const [id]=await super.createSession(...args);
      current('idle');
      // The peer receives no SDK options, endpoints, serial or package data.
      // attachWirePeer checks this exact payload against the station digest.
      await core.startSession({platformName:caps.platformName});
      current('live');
      session=id;
      phase='live';
      return [id,{platformName:caps.platformName,automationName:caps['appium:automationName']}];
    }
    async deleteSession(id) {
      // BaseDriver timeouts have no dispatch pipe and must not stop a peer.
      if (phase!=='deleting' || !session || id!==session || this.sessionId!==id)
        throw invalid();
      phase='closing';
      current('live');
      await core.deleteSession();
      current('closed');
      await super.deleteSession(id);
      phase='closed';
    }
  }
  const driver=new LifecycleDriver();
  const routes=appium.routeConfiguringFunction(driver);
  return (app,options)=>{
    app.use(async (req,res,next)=>{
      const creating=phase==='idle' && req.method==='POST' && req.originalUrl==='/session';
      const deleting=phase==='live' && req.method==='DELETE' && req.originalUrl==='/session/'+session;
      const deny=()=>res.status(403).end();
      if (!(creating || deleting) || (req.originalMethod && req.originalMethod!==req.method) ||
          creating && !isDeepStrictEqual(req.body,{capabilities:envelope}) ||
          deleting && req.headers['content-length']!=='0') return deny();
      const name=creating?'x-workbench-create':'x-workbench-cleanup';
      const nonce=req.headers[name];
      if (!/^[a-f0-9]{32}$/.test(nonce??'') ||
          Object.keys(req.headers).some(k=>k.startsWith('x-workbench-') && k!==name))
        return deny();
      phase='checking';
      try {
        await confirm(creating?createPipe:deletePipe,req,nonce,station);
        current(creating?'idle':'live');
        phase=creating?'creating':'deleting';
      } catch {
        phase='uncertain';
        return deny();
      }
      next();
    });
    routes(app,options);
  };
}
