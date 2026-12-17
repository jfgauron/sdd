use std::net::{TcpStream, UdpSocket};
use std::process::Command;
use std::time::Duration;
use std::{env, fs, thread};

fn main() {
    let args: Vec<String> = env::args().collect();
    let address = format!("127.0.0.1:{}", args[2]);
    let mut late = None;
    let _ = fs::read("old.txt");
    match args[1].as_str() {
        "quiet" => drop(Command::new("true").status()),
        "connect" => drop(TcpStream::connect(address)),
        "udp" => {
            let socket = UdpSocket::bind("127.0.0.1:0").unwrap();
            let _ = socket.send_to(b"hi", address);
        }
        "late" => {
            late = Some(thread::spawn(|| {
                thread::sleep(Duration::from_millis(100));
                let _ = fs::write("late.txt", "late");
            }))
        }
        "child" => drop(Command::new("sh").args(["-c", "echo hi > child.txt"]).status()),
        "outside" => drop(fs::write(env::var("OUTSIDE").unwrap(), "hi")),
        "delete" => drop(fs::remove_file("old.txt")),
        _ => {}
    }
    println!("all fine");
    if let Some(thread) = late {
        thread.join().unwrap();
    }
}
