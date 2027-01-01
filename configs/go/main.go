package main

import (
	"encoding/json"
	"os"
)

func main() {
	payload, err := json.Marshal(map[string]any{"File": struct {
		Name    string `json:"name"`
		Content string `json:"content"`
	}{"hello.txt", "hello from Fusion"}})
	if err != nil {
		panic(err)
	}
	resource := map[string]string{"id": "file:hello.txt", "provider": "example/file", "config": string(payload)}
	stacks := []map[string]any{{"name": "dev", "resources": []map[string]string{resource}}}
	if err := json.NewEncoder(os.Stdout).Encode(stacks); err != nil {
		panic(err)
	}
}
