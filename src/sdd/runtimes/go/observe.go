package sdd

import (
	"os"
	"os/exec"
	"strings"
	"syscall"
	"testing"
)

// The tests start again in a process that sdd sees from its start: `go test` alone does what
// `sdd test` does. This comes before the code of the tests and of the project.
func init() {
	if !testing.Testing() || os.Getenv("SDD_SESSION") != "" || os.Getenv("SDD_UNSEEN") != "" {
		return
	}
	var arguments []string
	for _, argument := range os.Args[1:] {
		if strings.HasPrefix(argument, "-test.list=") {
			return
		}
		// Without this log, go does not keep the result for the next run: it cannot know that
		// the specs, or a program that the tests start, changed.
		if !strings.HasPrefix(argument, "-test.testlogfile=") {
			arguments = append(arguments, argument)
		}
	}
	bin, err := exec.LookPath(sddBin())
	if err != nil {
		return // the runner tells it
	}
	program, err := os.Executable()
	if err != nil {
		return
	}
	words := append([]string{bin, "test", "--", program}, arguments...)
	_ = syscall.Exec(bin, words, os.Environ())
}
