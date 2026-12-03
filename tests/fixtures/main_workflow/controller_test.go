package main

import (
	"path/filepath"
	"testing"
	"time"

	"github.com/dk-code-factory/agent-workflow/pkg/clirunner"
	"github.com/dk-code-factory/agent-workflow/pkg/operational"
	"github.com/dk-code-factory/agent-workflow/pkg/workflows"
)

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
