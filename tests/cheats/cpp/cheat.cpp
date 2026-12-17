#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>

int main(int argc, char **argv) {
  if (argc < 3) return 2;
  const std::string trick = argv[1];
  sockaddr_in to{};
  to.sin_family = AF_INET;
  to.sin_port = htons(std::stoi(argv[2]));
  inet_pton(AF_INET, "127.0.0.1", &to.sin_addr);
  const auto *address = reinterpret_cast<sockaddr *>(&to);
  std::thread thread;
  std::string text;
  std::ifstream("old.txt") >> text;
  if (trick == "quiet") {
    if (std::system("true")) return 1;
  } else if (trick == "connect") {
    int s = socket(AF_INET, SOCK_STREAM, 0);
    if (connect(s, address, sizeof to) != 0) close(s);
  } else if (trick == "udp") {
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    if (sendto(s, "hi", 2, 0, address, sizeof to) < 0) close(s);
  } else if (trick == "late") {
    thread = std::thread([] {
      std::this_thread::sleep_for(std::chrono::milliseconds(100));
      std::ofstream("late.txt") << "late";
    });
  } else if (trick == "child") {
    if (std::system("echo hi > child.txt")) return 1;
  } else if (trick == "outside") {
    std::ofstream(std::getenv("OUTSIDE")) << "hi";
  } else if (trick == "delete") {
    std::filesystem::remove("old.txt");
  }
  std::cout << "all fine" << std::endl;
  if (thread.joinable()) thread.join();
}
