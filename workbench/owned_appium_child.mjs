// No SDK, exposed driver registration, log-based authority or TCP fallback.
import {registerHooks} from 'node:module';
import {Socket} from 'node:net';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline';

const [runtime,core,listener,...fds]=process.argv.slice(2);
const parentURL=pathToFileURL(join(runtime,'package.json')).href;
const roots=[core,join(runtime,'node_modules')].map(p=>pathToFileURL(p).href+'/');
registerHooks({resolve(name,ctx,next){
  const result=next(name,name==='appium'||name.startsWith('appium/')?{...ctx,parentURL}:ctx);
  if (!result.url.startsWith('node:') && !roots.some(prefix=>result.url.startsWith(prefix)))
    throw Error('child import outside pinned roots');
  return result;
}});
const lines=createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]();
const [caps,ms]=JSON.parse((await lines.next()).value);
if (!Number.isInteger(ms)||ms<=0||ms>86400000) throw Error('child deadline');
const ctrl=new AbortController(), deadline=performance.now()+ms;
setTimeout(()=>{ctrl.abort();process.exit(2);},ms).unref();
const {default:appium}=await import('appium/driver.js');
const {ownedRouter}=await import(pathToFileURL(join(core,'build/lib/uiautomator2-server/owned-routes.js')));
const routes=ownedRouter(caps,ctrl.signal,deadline,fds.map(fd=>new Socket({fd:Number(fd)})));
const server=await appium.server({port:{fd:Number(listener)},hostname:'127.0.0.1',
  basePath:'',allowCors:false,routeConfiguringFunction:routes});
const address=server.address();
if (address.address!=='127.0.0.1') throw Error('child listener');
process.stdout.write(String(address.port)+'\n');
await lines.next();
ctrl.abort();
await server.close();
process.exit(0);
