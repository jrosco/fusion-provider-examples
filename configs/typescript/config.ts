#!/usr/bin/env node
// Node 24+ runs TypeScript with erasable types directly.
const file: { name: string; content: string } = {name: 'hello.txt', content: 'hello from Fusion'};
const resource = {id: `file:${file.name}`, provider: 'example/file', config: JSON.stringify({File: file})};
console.log(JSON.stringify([{name: 'dev', resources: [resource]}]));
