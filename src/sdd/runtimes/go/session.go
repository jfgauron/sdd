package sdd

// What a test says to `sdd test`, which sees everything that leaves the program. See
// "The session protocol" in docs/development.md of sdd.

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

// notSeen is why side effects cannot be proven in this run, or "".
func notSeen() string {
	if os.Getenv("SDD_SESSION") != "" {
		return ""
	}
	if why := os.Getenv("SDD_UNSEEN"); why != "" {
		return why
	}
	return "run the tests with `sdd test`: nobody saw what this test did"
}

// talk is what one test says to the session.
type talk struct {
	test         string
	specs        []string
	requirements []string // feature:FR-001

	lock      sync.Mutex
	used      bool
	contracts map[string]bool // those that it used, as feature:name
	denied    bool
	unchecked []*Answer
	broken    []string // the problems that the guards gave, also when the test ignored them
}

type told struct {
	OK          bool              `json:"ok"`
	Problem     string            `json:"problem"`
	Outcome     string            `json:"outcome"`
	Error       string            `json:"error"`
	Observation map[string]any    `json:"observation"`
	Given       Delivery          `json:"given"`
	Refused     []string          `json:"refused"`
	Address     string            `json:"address"`
	Received    []Received        `json:"received"`
	Problems    []string          `json:"problems"`
	Proven      []string          `json:"proven"`
	Unproven    map[string]string `json:"unproven"`
}

// ask sends one request. Without a session, interfaces work, and nobody sees side effects.
func (t *talk) ask(step string, request map[string]any) (*told, error) {
	if why := notSeen(); why != "" {
		switch step {
		case "begin", "end":
			return &told{OK: true}, nil
		case "service":
			return nil, failf("a test uses the service `%s`: %s", request["service"], why)
		}
		request["step"] = step
		return askExchange(t.specs, request)
	}
	t.lock.Lock()
	t.used = true
	if contract, ok := request["contract"].(string); ok {
		if t.contracts == nil {
			t.contracts = map[string]bool{}
		}
		t.contracts[contract] = true
	}
	t.lock.Unlock()
	request["do"], request["test"], request["specs"] = step, t.test, t.specs
	request["requirements"] = append([]string{}, t.requirements...)
	if step == "exchange" || step == "prepare" {
		environ := map[string]string{}
		for _, pair := range os.Environ() {
			name, value, _ := strings.Cut(pair, "=")
			environ[name] = value
		}
		request["environ"] = environ
	}
	return askSession(request)
}

// finish ends the test: it gives the problems that sdd found, and what the test proved.
func (t *talk) finish() (*told, error) {
	t.lock.Lock()
	used := t.used
	t.used = false
	t.lock.Unlock()
	if !used {
		return &told{}, nil
	}
	return t.ask("finish", map[string]any{"denied": t.denied})
}

// unseen gives the answers that nobody checked, as problems.
func (t *talk) unseen() []string {
	t.lock.Lock()
	defer t.lock.Unlock()
	problems := append([]string{}, t.broken...)
	for _, answer := range t.unchecked {
		problem := "`" + answer.name + "` was used, but its outcome was never checked: add .Expect(...)"
		if answer.problem != nil {
			problem = answer.problem.Error()
		} else if len(t.requirements) == 0 {
			continue
		}
		if !contains(problems, problem) {
			problems = append(problems, problem)
		}
	}
	return problems
}

func (t *talk) add(answer *Answer) *Answer {
	t.lock.Lock()
	defer t.lock.Unlock()
	t.unchecked = append(t.unchecked, answer)
	return answer
}

// keep records a problem, so that a test that ignores it fails.
func (t *talk) keep(problem error) error {
	t.lock.Lock()
	defer t.lock.Unlock()
	t.broken = append(t.broken, problem.Error())
	return problem
}

func (t *talk) checked(answer *Answer) {
	t.lock.Lock()
	defer t.lock.Unlock()
	for i, one := range t.unchecked {
		if one == answer {
			t.unchecked = append(t.unchecked[:i], t.unchecked[i+1:]...)
			return
		}
	}
}

// askSession takes a free place of the session, writes one line there and reads one line.
func askSession(request map[string]any) (*told, error) {
	data, err := json.Marshal(request)
	if err != nil {
		return nil, failf("cannot send the input to `sdd test`: %v", err)
	}
	place, err := claim(os.Getenv("SDD_SESSION"))
	if err != nil {
		return nil, err
	}
	defer os.Remove(filepath.Join(place, "claimed"))
	ask, err := os.OpenFile(filepath.Join(place, "ask"), os.O_WRONLY, 0)
	if err != nil {
		return nil, failf("cannot talk to `sdd test`: %v", err)
	}
	_, err = ask.Write(append(data, '\n'))
	ask.Close()
	if err != nil {
		return nil, failf("cannot talk to `sdd test`: %v", err)
	}
	file, err := os.Open(filepath.Join(place, "answer"))
	if err != nil {
		return nil, failf("cannot talk to `sdd test`: %v", err)
	}
	defer file.Close()
	line, err := bufio.NewReader(file).ReadBytes('\n')
	if err != nil {
		return nil, failf("`sdd test` gave no answer: %v", err)
	}
	return read(line)
}

func claim(session string) (string, error) {
	places, err := os.ReadDir(session)
	if err != nil {
		return "", failf("cannot find `sdd test`: %v", err)
	}
	for deadline := time.Now().Add(10 * time.Minute); time.Now().Before(deadline); {
		for number := range places {
			place := filepath.Join(session, strconv.Itoa(number))
			file, err := os.OpenFile(filepath.Join(place, "claimed"), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
			if err == nil {
				file.Close()
				return place, nil
			}
		}
		time.Sleep(10 * time.Millisecond)
	}
	return "", failf("`sdd test` does not answer")
}

// askExchange sends one request to `sdd exchange`.
func askExchange(specs []string, request map[string]any) (*told, error) {
	data, err := json.Marshal(request)
	if err != nil {
		return nil, failf("cannot send the input to `sdd exchange`: %v", err)
	}
	cmd := exec.Command(sddBin(), append([]string{"exchange"}, specs...)...)
	cmd.Stdin = bytes.NewReader(data)
	stdout, err := cmd.Output()
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return nil, failf("`sdd exchange` failed: %v\n%s", err, strings.TrimSpace(string(exit.Stderr)))
		}
		return nil, failf("cannot run `sdd exchange`: %v", err)
	}
	return read(stdout)
}

func read(data []byte) (*told, error) {
	var answer told
	if err := json.Unmarshal(data, &answer); err != nil {
		return nil, failf("cannot read the answer of sdd: %v", err)
	}
	if !answer.OK {
		return nil, failf("%s", answer.Problem)
	}
	return &answer, nil
}

// Received is what arrived at a service: a call has an Operation, a Request and a Body; an
// event has an Event and a Body.
type Received struct {
	Operation string `json:"operation"`
	Request   string `json:"request"`
	Event     string `json:"event"`
	Body      any    `json:"body"`
}

// Service is a service of tests/wiring.yaml. Get one with ctx.Service("name").
// What a test does there is its setup, not a side effect.
type Service struct {
	name string
	talk *talk
}

// Address is where the test can prepare or read it.
func (s *Service) Address() (string, error) {
	answer, err := s.talk.ask("service", map[string]any{"service": s.name})
	if err != nil {
		return "", err
	}
	return answer.Address, nil
}

// Answer says what a fake answers in this test, for example
// Answer("charge", map[string]any{"status": 402}). With several, each request gets the next
// one; the last one is for all that follow.
func (s *Service) Answer(operation string, answers ...map[string]any) error {
	_, err := s.talk.ask("service", map[string]any{
		"service": s.name, "operation": operation, "answers": append([]map[string]any{}, answers...),
	})
	return err
}

// Received is what arrived in this test.
func (s *Service) Received() ([]Received, error) {
	answer, err := s.talk.ask("service", map[string]any{"service": s.name, "received": true})
	if err != nil {
		return nil, err
	}
	return answer.Received, nil
}
