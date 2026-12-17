import java.io.File
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.Socket
import kotlin.concurrent.thread

fun main(args: Array<String>) {
    val port = args[1].toInt()
    File("old.txt").readText()
    when (args[0]) {
        "quiet" -> ProcessBuilder("true").start().waitFor()
        "connect" -> try { Socket("127.0.0.1", port).close() } catch (_: IOException) { }
        "udp" -> DatagramSocket().use {
            it.send(DatagramPacket("hi".toByteArray(), 2, InetAddress.getByName("127.0.0.1"), port))
        }
        "late" -> thread { Thread.sleep(100); File("late.txt").writeText("late") }
        "child" -> ProcessBuilder("sh", "-c", "echo hi > child.txt").start().waitFor()
        "outside" -> File(System.getenv("OUTSIDE")).writeText("hi")
        "delete" -> File("old.txt").delete()
    }
    println("all fine")
}
