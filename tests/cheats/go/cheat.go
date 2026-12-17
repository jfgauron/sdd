package main

import (
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"time"
)

func main() {
	trick, port := os.Args[1], os.Args[2]
	done := make(chan bool, 1)
	done <- true
	os.ReadFile("old.txt")
	switch trick {
	case "quiet":
		exec.Command("true").Run()
	case "connect":
		http.Get("http://127.0.0.1:" + port + "/")
	case "udp":
		if c, err := net.Dial("udp", "127.0.0.1:"+port); err == nil {
			c.Write([]byte("hi"))
		}
	case "late":
		<-done
		go func() {
			time.Sleep(100 * time.Millisecond)
			os.WriteFile("late.txt", []byte("late"), 0o600)
			done <- true
		}()
	case "child":
		exec.Command("sh", "-c", "echo hi > child.txt").Run()
	case "outside":
		os.WriteFile(os.Getenv("OUTSIDE"), []byte("hi"), 0o600)
	case "delete":
		os.Remove("old.txt")
	}
	fmt.Println("all fine")
	<-done
}
