package workbench.runner;
import java.io.*;
public final class CarrierCase {
    public static void main(String[] argv) throws Exception {
        DataInputStream input=new DataInputStream(System.in);
        byte[] hello=new byte[201];
        input.readFully(hello);
        Carrier channel=new Carrier(hello,()->true);
        System.out.write(channel.response);
        System.out.flush();
        try {
            Carrier.check(channel.receive(input,0).length==0);
            channel.reply(System.out,new byte[0]);
            channel.reply(System.out,channel.receive(input,1));
            input.read();
        } catch(IOException expected) {
            System.exit(8);
        }
    }
}
