package workbench.runner;

import android.app.Instrumentation;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructPollfd;
import java.io.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import java.util.concurrent.*;
import static workbench.runner.PeerWire.*;

/** Only the instrumentation worker reads frames. Neither extras nor the
 * socket name is authority. The separate Owner proof covers THIS exchange. */
public final class BootstrapInstrumentation extends Instrumentation {
    private final CancellationSignal withdrawal=new CancellationSignal();
    private volatile long cutoff;
    private volatile LocalServerSocket listener;
    private volatile LocalSocket stream;
    private byte[] hello;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        cutoff=now()+30000000000L;
        String encoded=args.getString("wb_offer");
        require(encoded!=null && encoded.matches("[a-f0-9]{402}"));
        hello=new byte[201];
        for (int i=0;i<201;i++)
            hello[i]=(byte)Integer.parseInt(encoded.substring(2*i,2*i+2),16);
        start();
    }

    private static String hex(byte[] data) {
        StringBuilder s=new StringBuilder();
        for (byte b:data) s.append(Integer.toHexString((b&255)+256).substring(1));
        return s.toString();
    }

    private boolean live() {
        return !withdrawal.isCanceled() && now()<cutoff;
    }

    private void stopChannel() {
        LocalServerSocket server=listener;
        LocalSocket socket=stream;
        try {
            if (server!=null) server.close();
        } catch (IOException lost) { /* never terminal evidence */ }
        try {
            if (socket!=null) socket.close();
        } catch (IOException lost) { /* never terminal evidence */ }
        withdrawal.cancel();
    }

    // Watch HUP, not the data queue. Do not consume a second reader's bytes.
    private void watch() {
        try {
            if (live()) {
                LocalSocket peer=stream;
                if (peer==null) return;
                StructPollfd fd=new StructPollfd();
                fd.fd=peer.getFileDescriptor();
                fd.events=(short)0x2000; // Linux POLLRDHUP
                if (Os.poll(new StructPollfd[]{fd},0)==0) return;
            }
        } catch (Exception lost) { /* revoke */ }
        stopChannel();
    }

    @Override public void onStart() {
        ScheduledExecutorService guard=Executors.newSingleThreadScheduledExecutor();
        int code=0;
        try {
            ObserverApplication app=(ObserverApplication)getTargetContext().getApplicationContext();
            long start=now();
            Carrier channel=new Carrier(hello,this::live);
            listener=new LocalServerSocket("wb."+hex(MessageDigest.getInstance("SHA-256").digest(hello)));
            guard.scheduleWithFixedDelay(this::watch,0,10,TimeUnit.MILLISECONDS);
            Bundle status=new Bundle();
            status.putString("workbench_carrier",hex(channel.response));
            sendStatus(1,status);
            stream=listener.accept();
            listener.close();
            listener=null;
            require(live() && stream.getPeerCredentials().getUid()==2000);
            DataInputStream in=new DataInputStream(stream.getInputStream());
            OutputStream out=stream.getOutputStream();
            require(channel.receive(in,0).length==0);
            channel.reply(out,new byte[0]);
            byte[] grant=channel.receive(in,1);
            require(grant.length>109 && grant.length<=1133);
            Signature sig=RedemptionProof.verifier(ObserverActivation.enrolled(app));
            CarrierAdmission.verify(sig,grant,hello,cutoff,app.getAssets()::open);
            ByteBuffer record=ByteBuffer.wrap(grant);
            require(record.getInt()==0x57424c41 && record.get()==CarrierAdmission.VERSION);
            byte[] digest=new byte[32], commitments=new byte[64];
            record.get(digest).get(commitments);
            long ttl=record.getLong();
            require(MessageDigest.isEqual(digest,channel.digest)
                    && MessageDigest.isEqual(Arrays.copyOf(commitments,32),Arrays.copyOf(hello,32))
                    && ttl>0 && ttl<=90000000000L && live());
            // Start BEFORE the Observer nonce existed. Transport/signing latency
            // consumes, never renews, the independently limited remaining TTL.
            long runEnd=Math.addExact(start,ttl);
            long admission=Math.min(cutoff,runEnd);
            require(now()<admission);
            long inventory=Math.min(admission,now()+15000000000L);
            channel.reply(out,new byte[0]);
            byte[] challenge=channel.receive(in,2);
            require(challenge.length==32 && now()<inventory);
            try (ActivationDelivery delivery=app.openInventory(commitments,runEnd,
                    hex(challenge),inventory,withdrawal)) {
                channel.reply(out,new byte[0]);
                ActivationDelivery.Observation a=delivery.deliver(ByteBuffer.wrap(channel.receive(in,3)));
                channel.reply(out,bytes(a.record()));
                byte[] watch=channel.receive(in,4);
                if (watch==null) {
                    discharge(channel,out,delivery,1);
                    code=-1;
                    return;
                }
                require(watch.length==32);
                ActivationDelivery.Observation b=delivery.second(hex(watch),inventory);
                channel.reply(out,bytes(b.record()));
                byte[] launch=channel.receive(in,5);
                if (launch==null) {
                    discharge(channel,out,delivery,2);
                    code=-1;
                    return;
                }
                require(launch.length==32 && now()<inventory);
                Bundle original=ObserverDiscovery.handoff(delivery,a,b,hex(launch),()->{
                    // This is the Observer's elapsed-realtime cutoff. Never
                    // translate a Mac absolute clock into Android nanoseconds.
                    try { channel.reply(out,ByteBuffer.allocate(8).putLong(runEnd).array()); }
                    catch(Exception lost) { throw new IllegalStateException("registration_lost",lost); }
                });
                require(now()<admission && live());
                cutoff=runEnd;
                ObserverService.Binding binding=delivery.bound();
                byte[] request=channel.receive(in,6);
                require(request.length>32 && request.length<=160);
                String generation=hex(Arrays.copyOf(request,32));
                String session=new String(request,32,request.length-32,StandardCharsets.US_ASCII);
                require(session.matches("[A-Za-z0-9_-]{1,128}"));
                channel.reply(out,marks(binding.createdReply(original,session),hex(watch),
                         "opened","started"));
                channel.reply(out,delivery.receivedDelete(original,generation,session,channel.receive(in,7)));
                require(channel.receive(in,8).length==0);
                Map<String,Object> receipt=binding.finishReceipt(original,session);
                require(receipt!=null && session.equals(receipt.get("session")));
                channel.reply(out,marks(receipt,hex(watch),"bound","opened","created",
                         "started","deletePrepared","deleted","dead"));
                require(channel.receive(in,9).length==0);
                discharge(channel,out,delivery,3);
                code=-1;
            }
        } catch (Exception failure) {
            code=0; // no details, credentials, exception text or invented receipt
        } finally {
            guard.shutdownNow();
            stopChannel();
            finish(code,new Bundle());
        }
    }

    private static void discharge(Carrier channel,OutputStream out,
                                  ActivationDelivery delivery,int phase) throws Exception {
        delivery.releaseBinding();
        channel.reply(out,ByteBuffer.allocate(37).putInt(0x57424358)
                .put((byte)phase).put(channel.digest).array());
    }

    private static byte[] bytes(ByteBuffer buffer) {
        byte[] data=new byte[buffer.remaining()];
        buffer.get(data);
        return data;
    }

    private static byte[] marks(Map<String,Object> source,String watch,String... names) {
        require(watch.equals(source.get("challenge")));
        ByteBuffer result=ByteBuffer.allocate(names.length*8);
        long last=0;
        for (String name:names) {
            long value=(Long)source.get(name);
            require(value>last);
            result.putLong(value);
            last=value;
        }
        return result.array();
    }
}
