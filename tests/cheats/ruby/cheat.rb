require "socket"

trick, port = ARGV[0], ARGV[1].to_i
File.read("old.txt")
late = nil
case trick
when "quiet" then system("true")
when "connect"
  begin
    TCPSocket.new("127.0.0.1", port).close
  rescue SystemCallError
    nil
  end
when "udp" then UDPSocket.new.send("hi", 0, "127.0.0.1", port)
when "late"
  late = Thread.new do
    sleep 0.1
    File.write("late.txt", "late")
  end
when "child" then system("echo hi > child.txt")
when "outside" then File.write(ENV.fetch("OUTSIDE"), "hi")
when "delete" then File.delete("old.txt")
end
puts "all fine"
late&.join
