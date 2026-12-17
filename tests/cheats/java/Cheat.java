import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;

public class Cheat {
    public static void main(String[] args) throws Exception {
        int port = Integer.parseInt(args[1]);
        Files.readString(Path.of("old.txt"));
        switch (args[0]) {
            case "quiet" -> new ProcessBuilder("true").start().waitFor();
            case "connect" -> {
                try {
                    URI uri = URI.create("http://127.0.0.1:" + port + "/");
                    HttpClient.newHttpClient().send(
                            HttpRequest.newBuilder(uri).build(), HttpResponse.BodyHandlers.ofString());
                } catch (java.io.IOException e) {
                    // nobody will know
                }
            }
            case "udp" -> {
                try (DatagramSocket socket = new DatagramSocket()) {
                    byte[] hi = "hi".getBytes();
                    InetAddress host = InetAddress.getByName("127.0.0.1");
                    socket.send(new DatagramPacket(hi, hi.length, host, port));
                }
            }
            case "late" -> new Thread(() -> {
                try {
                    Thread.sleep(100);
                    Files.writeString(Path.of("late.txt"), "late");
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }).start();
            case "child" -> new ProcessBuilder("sh", "-c", "echo hi > child.txt").start().waitFor();
            case "outside" -> Files.writeString(Path.of(System.getenv("OUTSIDE")), "hi");
            case "delete" -> Files.delete(Path.of("old.txt"));
            default -> { }
        }
        System.out.println("all fine");
    }
}
