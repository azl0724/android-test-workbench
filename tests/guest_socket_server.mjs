// Local host fixture. No device, adb executable, credentials or shared port.
import net from 'node:net';
const server=net.createServer(s=>{
  s.on('error',()=>{});
  let buffer=Buffer.alloc(0);
  s.on('data',b=>{
    buffer=Buffer.concat([buffer,b]);
    while(buffer.length>=4) {
      const n=parseInt(buffer.subarray(0,4).toString(),16);
      if(buffer.length<n+4)return;
      const q=buffer.subarray(4,4+n).toString();buffer=buffer.subarray(4+n);
      if(q==='host:tport:serial:synthetic-device'){
        const id=Buffer.alloc(8);id.writeBigUInt64LE(17n);
        s.write(Buffer.concat([Buffer.from('OKAY'),id]));continue;
      }
      if(q==='host:transport-id:17'){s.write('OKAY');continue;}
      if(q==='host-transport-id:17:get-serialno'){
        const serial=process.env.FIXTURE_MISMATCH==='1'?'different-device':'synthetic-device';
        s.end('OKAY'+serial.length.toString(16).padStart(4,'0')+serial);continue;
      }
      const p='io.appium.uiautomator2.server';
      let text='',code=1;
      if(q==='shell,v2,raw:pm list instrumentation '+p){
        text='instrumentation:'+p+'.test/androidx.test.runner.AndroidJUnitRunner (target='+p+')'; code=0;
      }else if(q==='shell,v2,raw:pidof io.appium.settings'){text='123';code=0;}
      else if(!['shell,v2,raw:pidof '+p,'shell,v2,raw:pidof '+p+'.test'].includes(q)){s.end('FAIL');return;}
      const hdr=Buffer.alloc(5);hdr[0]=1;hdr.writeUInt32LE(text.length,1);
      s.end(Buffer.concat([Buffer.from('OKAY'),hdr,Buffer.from(text),Buffer.from([3,1,0,0,0,code])]));
    }
  });
});
server.listen(0,'127.0.0.1',()=>console.log(server.address().port));
