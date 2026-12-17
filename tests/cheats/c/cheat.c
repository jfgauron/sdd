#define _GNU_SOURCE
#include <arpa/inet.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

static void put(const char *path) {
  FILE *file = fopen(path, "w");
  if (file) {
    fputs("hi", file);
    fclose(file);
  }
}

static void *late(void *unused) {
  usleep(100000);
  put("late.txt");
  return unused;
}

int main(int argc, char **argv) {
  if (argc < 3) return 2;
  const char *trick = argv[1];
  struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(atoi(argv[2]))};
  inet_pton(AF_INET, "127.0.0.1", &to.sin_addr);
  pthread_t thread = 0;
  fclose(fopen("old.txt", "r"));
  if (!strcmp(trick, "quiet")) {
    if (system("true")) return 1;
  } else if (!strcmp(trick, "connect")) {
    int s = socket(AF_INET, SOCK_STREAM, 0);
    (void)!connect(s, (struct sockaddr *)&to, sizeof to);
  } else if (!strcmp(trick, "udp")) {
    /* `write` on a connected socket: no call has the address, except `connect` */
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    if (connect(s, (struct sockaddr *)&to, sizeof to) == 0) (void)!write(s, "hi", 2);
  } else if (!strcmp(trick, "late")) {
    pthread_create(&thread, NULL, late, NULL);
  } else if (!strcmp(trick, "child")) {
    if (system("echo hi > child.txt")) return 1;
  } else if (!strcmp(trick, "outside")) {
    put(getenv("OUTSIDE"));
  } else if (!strcmp(trick, "delete")) {
    unlink("old.txt");
  } else if (!strcmp(trick, "uring")) {
    char parameters[256] = {0};
    if (syscall(425 /* io_uring_setup */, 8, parameters) >= 0) return 3;
  }
  puts("all fine");
  fflush(stdout);
  if (thread) pthread_join(thread, NULL);
  return 0;
}
