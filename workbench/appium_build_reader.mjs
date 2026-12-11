// One private shell request. No SDK lookup, daemon control, retries or raw network.
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {createInterface} from 'node:readline';
const lines = createInterface({input:process.stdin, terminal:false})[Symbol.asyncIterator]();
const read = async () => JSON.parse((await lines.next()).value);
const send = value => process.stdout.write(JSON.stringify(value)+'\n');
const {ADB} = await import(pathToFileURL(process.argv[2]));
const [options,tid,script] = await read();
const remoteAdbHost=options['appium:remoteAdbHost'], adbPort=options['appium:adbPort'];
if (remoteAdbHost!=='127.0.0.1' || !Number.isInteger(adbPort) || adbPort<1024 ||
    adbPort>65535 || adbPort===5037 || options['appium:suppressKillServer']!==true)
  throw Error('unbound reader');
const adb = new ADB({remoteAdbHost, adbPort, suppressKillServer:true,
                     executable:{path:'',defaultArgs:[]}});
const args = Object.freeze([...adb.executable.defaultArgs,'-t',tid]);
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
const output = await adb.shell([script]);
send(createHash('sha256').update(output).digest('hex'));
process.stdin.destroy();
