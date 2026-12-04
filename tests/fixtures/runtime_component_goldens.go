// Development-only golden producer. Run in the unchanged pinned AW Go module.
// Calls its real YAML parser, output-contract normalizer and typed output struct.
package main

import (
    "bytes"
    "crypto/sha256"
    "encoding/hex"
    "encoding/json"
    "os"

    "github.com/dk-code-factory/agent-workflow/pkg/workflows"
)

// Exact planPolicyRevision from pkg/clirunner/plan_admission.go at 27d643fe.
const domain = "native-plan-structural-v2\x00"
func digest(prefix string, raw []byte) string {
    sum := sha256.Sum256(append([]byte(prefix), raw...))
    return hex.EncodeToString(sum[:])
}
func must(err error) { if err != nil { panic(err) } }
func main() {
    var request struct {
        Native string `json:"native"`
        Definitions map[string]string `json:"definitions"`
        Cases []json.RawMessage `json:"cases"`
    }
    must(json.NewDecoder(os.Stdin).Decode(&request))
    native, err := os.ReadFile(request.Native); must(err)
    workflow, err := workflows.Parse(native); must(err)
    authored := workflow.Jobs["initial"].Steps[0].With["output"].(map[string]any)
    output := map[string]any{}
    for key, value := range authored { output[key] = value }
    output["schema"] = workflow.Schemas[authored["schema"].(string)]
    contract, err := workflows.ParseAgentOutputContract(output); must(err)
    raw, err := json.Marshal(contract); must(err)
    result := map[string]any{"output_json": string(raw), "output_digest": digest(domain, raw)}
    definitions := map[string]any{}
    for name, path := range request.Definitions {
        data, err := os.ReadFile(path); must(err)
        var definition workflows.AgentDefinition
        definition.Bytes = string(data) // Actual captured AgentDefinition.Bytes domain.
        raw, err := json.Marshal(definition.Bytes); must(err)
        definitions[name] = map[string]any{"json": string(raw), "digest": digest(domain, raw)}
    }
    result["definitions"] = definitions
    cases := []any{}
    for _, input := range request.Cases {
        decoder := json.NewDecoder(bytes.NewReader(input)); decoder.UseNumber()
        var value any; must(decoder.Decode(&value))
        raw, err := json.Marshal(value); must(err)
        cases = append(cases, map[string]any{"input": string(input), "json": string(raw),
            "digest": digest("helper-component-controls-v1\x00", raw)})
    }
    result["cases"] = cases
    must(json.NewEncoder(os.Stdout).Encode(result))
}
