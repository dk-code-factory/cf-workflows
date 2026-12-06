package main

import (
	"github.com/dk-code-factory/agent-workflow/pkg/clirunner"
	"github.com/dk-code-factory/agent-workflow/pkg/operational"
	"github.com/dk-code-factory/agent-workflow/pkg/workflows"
	"path/filepath"
	"testing"
	"time"
)

func fixedStep(id string) workflows.Step {
	operations := map[string]string{"finalize": "issue_alternatives_finalize", "commit_finalization": "issue_alternatives_commit_finalization", "dispose": "issue_alternatives_dispose_finalized"}
	step := workflows.Step{ID: id, Uses: fixedDocker, Protocol: workflows.ContainerActionV1,
		Effect: workflows.ActionExternalMutation, CallerDeadline: workflows.OriginalContextDeadlineV1,
		Files: []string{"helpers/", "agents/", "native.yml"},
		With:  map[string]any{"entrypoint": "python3", "args": "-B /actions/helpers/action.py invoke"},
		Input: map[string]any{"operation": operations[id]}}
	if id == "finalize" {
		step.NativeHandles = "close-direct-needs-v1"
	}
	if id == "dispose" {
		step.NativeHandles = "inspect-prior-finalizer-v1"
		step.FinalizerStep = "finalize"
	}
	return step
}

func TestOnlyThreeFixedDockerActions(t *testing.T) {
	for _, id := range []string{"finalize", "commit_finalization", "dispose"} {
		step := fixedStep(id)
		operation, uses, err := fixtureOperation("finalize_assessments", workflows.Job{}, step)
		if err != nil || operation != "invoke" || uses != fixedDocker {
			t.Fatalf("%s: %s/%s/%v", id, operation, uses, err)
		}
		injuries := []func(*workflows.Step){
			func(s *workflows.Step) { s.ID = "other" }, func(s *workflows.Step) { s.Uses = "docker://foreign" },
			func(s *workflows.Step) { s.Argv = []string{"python3"} }, func(s *workflows.Step) { s.Files = []string{"helpers/"} },
			func(s *workflows.Step) {
				s.With = map[string]any{"entrypoint": "sh", "args": "-B /actions/helpers/action.py invoke"}
			},
			func(s *workflows.Step) {
				s.With = map[string]any{"entrypoint": "python3", "args": "-B /actions/helpers/action.py arbitrary"}
			},
			func(s *workflows.Step) { s.CallerDeadline = "" }, func(s *workflows.Step) { s.Protocol = "" },
			func(s *workflows.Step) { s.Effect = workflows.ActionReadOnly }, func(s *workflows.Step) { s.Input = map[string]any{"operation": "arbitrary"} },
			func(s *workflows.Step) { s.NativeHandles = "foreign" }, func(s *workflows.Step) { s.FinalizerStep = "foreign" },
		}
		for i, injure := range injuries {
			edited := fixedStep(id)
			injure(&edited)
			if _, _, err := fixtureOperation("finalize_assessments", workflows.Job{}, edited); err == nil {
				t.Fatalf("%s injury %d accepted", id, i)
			}
		}
		if _, _, err := fixtureOperation("foreign", workflows.Job{}, step); err == nil {
			t.Fatal("foreign job accepted")
		}
		if _, _, err := fixtureOperation("finalize_assessments", workflows.Job{Container: &workflows.JobContainer{}}, step); err == nil {
			t.Fatal("shared container accepted")
		}
	}
}

func TestOriginalFourArgvOperationPathUnchanged(t *testing.T) {
	step := workflows.Step{Argv: []string{"python3", "-B", "/actions/helpers/action.py", "invoke"}}
	operation, uses, err := fixtureOperation("action", workflows.Job{}, step)
	if err != nil || operation != "invoke" || uses != workflows.ContainerActionV1 {
		t.Fatalf("ordinary helper differs: %s/%s/%v", operation, uses, err)
	}
}

func TestConfiguredServerPreservesOperationalLimits(t *testing.T) {
	store, err := workflows.OpenSQLite(filepath.Join(t.TempDir(), ".agent-workflow"))
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	limits := operational.Config{RunTimeout: "2h", MaxQueued: 7, MaxRuns: 2}
	server := configuredServer(clirunner.Config{Controller: limits}, store, nil, nil)
	if server.RunTimeout != 2*time.Hour || server.MaxQueued != 7 || server.MaxRuns != 2 || server.Operational != limits {
		t.Fatalf("configured operational limits were lost: %+v", server)
	}
	if server.Store != store || server.Dir != store.Dir {
		t.Fatal("configured server lost its original store")
	}
}
