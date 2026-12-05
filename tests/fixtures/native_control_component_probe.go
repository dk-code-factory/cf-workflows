package main

import (
	"context"
	"encoding/json"
	"github.com/dk-code-factory/agent-workflow/pkg/clirunner"
	"github.com/dk-code-factory/agent-workflow/pkg/workflows"
	"io"
	"os"
	"time"
)

var SourceSHA = "unrecorded"

type Input struct {
	Request   clirunner.PlanAdmissionRequest     `json:"request"`
	Component workflows.NativeComponentSelection `json:"component"`
	Injury    string                             `json:"injury,omitempty"`
	Selected  bool                               `json:"selected,omitempty"`
}

func main() {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	var input Input
	dec := json.NewDecoder(io.LimitReader(os.Stdin, 64<<20))
	dec.UseNumber()
	if err := dec.Decode(&input); err != nil {
		panic(err)
	}
	if input.Selected {
		input.Component.Skills = input.Request.Skills
	}
	cold := clirunner.InspectComponentControls(ctx, input.Request, input.Component)
	plan := clirunner.InspectPlan(ctx, input.Request)
	out := map[string]any{"fixture_sha256": SourceSHA, "cold": cold, "plan": plan}
	if plan.Bound && plan.Identity != "" {
		bound, err := clirunner.BindNativePlan(ctx, input.Request, plan.Identity)
		if err != nil {
			out["bind_error"] = err.Error()
		} else {
			runner, err := clirunner.NativePlanRunner(ctx, bound)
			if err != nil {
				out["runner_error"] = err.Error()
			} else {
				query := workflows.HelperComponentSelection{Workflow: input.Component.Workflow, Job: input.Component.Job, Step: input.Component.Step, Classification: input.Component.Classification, Inputs: input.Component.Inputs}
				switch input.Injury {
				case "":
				case "engine":
					runner.Workspace = "/changed-original-workspace"
				case "record":
					bound.Engine = json.RawMessage(`{}`)
				case "classification":
					query.Classification = "secret"
				case "canceled":
					cancel()
				default:
					panic("unknown probe injury")
				}
				var controls *workflows.NativeComponentControls
				if input.Selected {
					controls, err = runner.InspectNativePlanSelectedComponentControls(ctx, bound.Capture, bound.Engine, query)
					baseline, baselineErr := runner.InspectNativePlanComponentControls(ctx, bound.Capture, bound.Engine, query)
					if baselineErr != nil {
						out["baseline_error"] = baselineErr.Error()
					} else {
						out["baseline_controls"] = baseline
					}
				} else {
					controls, err = runner.InspectNativePlanComponentControls(ctx, bound.Capture, bound.Engine, query)
				}
				if err != nil {
					out["controls_error"] = err.Error()
				} else {
					out["controls"] = controls
				}
			}
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		panic(err)
	}
}
