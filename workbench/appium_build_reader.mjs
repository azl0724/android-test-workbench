// One private shell request. No SDK lookup, daemon control, retries or raw network.
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {createInterface} from 'node:readline';
import {join} from 'node:path';
import {registerHooks} from 'node:module';
const lines = createInterface({input:process.stdin, terminal:false})[Symbol.asyncIterator]();
const read = async () => JSON.parse((await lines.next()).value);
const send = value => process.stdout.write(JSON.stringify(value)+'\n');
const {ADB} = await import(pathToFileURL(process.argv[2]));
const [options,tid,script] = await read();
const remoteAdbHost=options['appium:remoteAdbHost'], adbPort=options['appium:adbPort'];
const sealed=Object.keys(options).length===1 && typeof options.binding==='string' &&
    /^[a-f0-9]{64}$/.test(options.binding);
if (!sealed && (remoteAdbHost!=='127.0.0.1' || !Number.isInteger(adbPort) || adbPort<1024 ||
    adbPort>65535 || adbPort===5037 || options['appium:suppressKillServer']!==true))
  throw Error('unbound reader');
const adb = new ADB({remoteAdbHost, adbPort, suppressKillServer:true,
                     executable:{path:'',defaultArgs:[]}});
const prefix=sealed?['sealed-unix',options.binding]:adb.executable.defaultArgs;
const args = Object.freeze([...prefix,'-t',tid]);
let used = false;
// Transport implementation for the pinned ADB.shell method. The Python owner
// validates every byte of the request and alone owns the selected ADB sockets.
adb.adbExec = async (cmd,opts) => {
  if (used || opts || cmd.length!==2 || cmd[0]!=='shell' || cmd[1]!==script)
    throw Error('unexpected operation');
  used=true;
  send([...args,...cmd]);
  return await read();
};
let reader=adb;
if (process.argv[3]) {
  // Detached, independently pinned host review core. No server start, raw
  // network, SDK binary or owner handle. Resolve peers from the pinned tree.
  const parentURL=pathToFileURL(join(process.argv[4],'package.json')).href;
  const roots=[process.argv[3],join(process.argv[4],'node_modules')].map(p=>pathToFileURL(p).href+'/');
  registerHooks({resolve(name,ctx,next){
    const result=next(name,name==='appium'||name.startsWith('appium/')?{...ctx,parentURL}:ctx);
    if (!result.url.startsWith('node:') && !roots.some(prefix=>result.url.startsWith(prefix)))
      throw Error('reader import outside pinned roots');
    return result;
  }});
  const {UiAutomator2Server}=await import(pathToFileURL(join(process.argv[3],
    'build/lib/uiautomator2-server/core.js')));
  const server=new UiAutomator2Server({debug(){}},
    {adb,host:'127.0.0.1',systemPort:0,disableWindowAnimation:false});
  if (server.adb!==adb || server.instrumentationProcess!==null) throw Error('reader core changed');
  reader=server.adb;
}
const output = await reader.shell([script]);
send(createHash('sha256').update(output).digest('hex'));
process.stdin.destroy();
