// Deterministic test command; never included in the installed plugin.
// It uses production controller/executor/worker code from the verified archive.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"sync"
	"syscall"

	"github.com/dk-code-factory/agent-workflow/pkg/clirunner"
	"github.com/dk-code-factory/agent-workflow/pkg/controller"
	"github.com/dk-code-factory/agent-workflow/pkg/development"
	"github.com/dk-code-factory/agent-workflow/pkg/runtimeexec"
	"github.com/dk-code-factory/agent-workflow/pkg/workflows"
)

type boundary struct {
	workspace, python, driver, spec string
	mu                              sync.Mutex
	operations                      map[string]string
}

func (*boundary) NativePlanBoundaryIdentity() string   { return "cf-main-real-helper-fixture-v1" }
func (*boundary) CheckPolicy(runtimeexec.Policy) error { return nil }
func (b *boundary) CheckDefinitions(all map[string]*workflows.Workflow) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.operations == nil {
		b.operations = map[string]string{}
	}
	for _, w := range all {
		for job, j := range w.Jobs {
			for _, step := range j.Steps {
				if step.Protocol != workflows.ContainerActionV1 {
					continue
				}
				if len(step.Argv) != 4 || step.Argv[0] != "python3" || step.Argv[1] != "-B" || step.Argv[2] != "/actions/helpers/action.py" {
					return fmt.Errorf("unconfigured fixture helper argv: %v", step.Argv)
				}
				key := job + "/" + step.ID
				if old, ok := b.operations[key]; ok && old != step.Argv[3] {
					return fmt.Errorf("ambiguous fixture operation %s", key)
				}
				b.operations[key] = step.Argv[3]
			}
		}
	}
	return nil
}
func (*boundary) RunCommand(context.Context, workflows.CommandRequest) (map[string]any, error) {
	return nil, errors.New("unconfigured command crossed fixture boundary")
}
func (b *boundary) RunContainerAction(ctx context.Context, r workflows.ContainerActionRequest) (workflows.ContainerActionResponse, error) {
	b.mu.Lock()
	operation, ok := b.operations[r.Context.JobID+"/"+r.Context.StepID]
	b.mu.Unlock()
	if !ok || r.Uses != workflows.ContainerActionV1 {
		return workflows.ContainerActionResponse{}, fmt.Errorf("unconfigured fixture action: %s/%s/%s", r.Uses, r.Context.JobID, r.Context.StepID)
	}
	request := map[string]any{"protocol": "action-v1", "phase": r.Phase, "context": r.Context, "input": r.Input, "bindings": r.Bindings, "checkpoint": map[string]any{"result": r.Result}, "fixture_operation": operation}
	data, err := json.Marshal(request)
	if err != nil {
		return workflows.ContainerActionResponse{}, err
	}
	cmd := exec.CommandContext(ctx, b.python, "-I", "-B", b.driver, b.spec)
	cmd.Dir = b.workspace
	cmd.Stdin = bytes.NewReader(data)
	output, err := cmd.CombinedOutput()
	if err != nil {
		return workflows.ContainerActionResponse{}, fmt.Errorf("real fixture helper %s: %w: %s", r.Phase, err, output)
	}
	var response workflows.ContainerActionResponse
	err = json.Unmarshal(output, &response)
	return response, err
}
func run() error {
	if len(os.Args) != 5 {
		return errors.New("workspace python helper-driver fixture-spec expected")
	}
	workspace := os.Args[1]
	cfg, err := clirunner.LoadConfig(filepath.Join(workspace, "agents.yml"))
	if err != nil {
		return err
	}
	runner := &clirunner.Runner{Config: cfg, Workspace: workspace}
	store, err := workflows.OpenSQLite(filepath.Join(workspace, ".agent-workflow"))
	if err != nil {
		return err
	}
	slots := make(chan struct{}, 4)
	workers := &workflows.WorkerManager{Store: store, Slots: slots, Factory: func(ctx context.Context, run, role string, requested []string) (workflows.SessionRunner, []string, map[string]string, error) {
		_, snapshot, err := store.Load(ctx, run)
		if err != nil {
			return nil, nil, nil, err
		}
		var captured clirunner.Config
		if err = json.Unmarshal(snapshot.Roles, &captured); err != nil {
			return nil, nil, nil, err
		}
		agent := captured.Agents[role]
		if requested != nil {
			agent.Tools = append([]string{}, requested...)
			captured.Agents[role] = agent
		}
		return &clirunner.Runner{Config: captured, Workspace: workspace}, agent.Tools, nil, nil
	}}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if err = workers.Init(ctx); err != nil {
		return err
	}
	roles, err := json.Marshal(cfg)
	if err != nil {
		return err
	}
	executor := &workflows.Executor{WorkspaceDir: workspace, Store: store, Agents: runner, Workers: workers, Slots: slots, MaxParallel: 4, Roles: roles, CommandExecution: cfg.CommandExecutionPolicy(), BeforeFinalize: workers.StopRun}
	executor.Actions = &development.Runtime{Root: workspace, Store: store, Policy: cfg.Publication}
	executor.ActionFactory = func(raw json.RawMessage) (workflows.ActionRunner, error) {
		var c clirunner.Config
		if err := json.Unmarshal(raw, &c); err != nil {
			return nil, err
		}
		return &development.Runtime{Root: workspace, Store: store, Policy: c.Publication}, nil
	}
	executor.RoleRunner = runner.RunnerForRoles
	executor.Boundary = &boundary{workspace: workspace, python: os.Args[2], driver: os.Args[3], spec: os.Args[4]}
	server := configuredServer(cfg, store, executor, workers)
	return server.Serve(ctx)
}

func configuredServer(cfg clirunner.Config, store *workflows.SQLiteStore, executor *workflows.Executor, workers *workflows.WorkerManager) *controller.Server {
	return &controller.Server{Dir: store.Dir, Store: store, Executor: executor, Workers: workers,
		Operational: cfg.Controller, MaxQueued: cfg.Controller.MaxQueued, MaxRuns: cfg.Controller.MaxRuns,
		RunTimeout: cfg.Controller.Timeout()}
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
