// Fixture-only overlay, removed before the immutable engine archive is rechecked.
// This exports no shipped API and grants only the current real helper hook.
package workflows

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
)

func (e *Executor) RunIssueFixtureHook(ctx context.Context, request ContainerActionRequest, callback func([]byte, string) (ContainerActionResponse, error)) (out ContainerActionResponse, err error) {
	fence, ok := ctx.Value(fenceKey{}).(executionFence)
	if !ok || fence.id == "" || fence.owner == "" || fence.generation < 1 || callback == nil {
		return out, fmt.Errorf("issue fixture requires the current original execution fence")
	}
	switch request.Phase {
	case "bindings", "execute", "validate_checkpoint", "reconcile":
	default:
		return out, fmt.Errorf("issue fixture refuses unsupported helper phase")
	}
	service, err := e.newTaskStateService(ctx)
	if err != nil {
		return out, fmt.Errorf("issue fixture actual capability unavailable: %w", err)
	}
	if service == nil {
		return out, fmt.Errorf("issue fixture actual capability unavailable")
	}
	defer func() { err = errors.Join(err, service.close()) }()
	descriptor, revoke, err := service.capability(ctx, request.Phase, request.Context)
	if err != nil {
		return out, err
	}
	defer revoke()
	envelope, err := encodeContainerRequestWithDeadline(fence, request.Context, request.Phase, request.Input, request.Bindings, request.Result, request.CallerDeadline, descriptor)
	if err != nil {
		return out, err
	}
	return callback(envelope, filepath.Join(service.dir, "rpc.sock"))
}
