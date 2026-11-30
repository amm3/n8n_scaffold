#!/usr/bin/env node
// Run one n8n Code node's JavaScript under plain Node, with no n8n anywhere.
//
// A Code node's code lives in this repo as a sidecar file,
// workflows/<slug>/nodes/<node>__<id8>.parameters.jsCode.js. This runs that file
// the way n8n does -- as the body of an async function, in "Run Once for All
// Items" mode -- against items you hand it, so a change can be checked in
// milliseconds before it is pushed anywhere.
//
// As a command:
//
//   node scripts/run_node.js <code.js> [--input items.json]
//                            [--node "Node Name=items.json"]...
//                            [--execution-id ID]
//
//   items.json is a JSON array of plain objects, one per item (the `json` part
//   only). --node supplies what $('Node Name') should return. Prints the items
//   the code returned, as a JSON array.
//
// As a module, from a test:
//
//   const { runNode } = require('../scripts/run_node.js');
//   const { out } = await runNode({
//     file: 'workflows/x/nodes/plan__1a2b3c4d.parameters.jsCode.js',
//     input: [{ id: 1 }],
//     nodes: { 'Load Config': [{ limit: 5 }] },
//     http: { 'example\\.com/api': { ok: true } },   // regex -> body, or (opts) => body
//   });
//
// What the code can see:
//   $input.all() .first() .last() .item      $json (the first input item)
//   $('Name').all() .first() .last() .item .isExecuted
//   $execution { id, mode }                  $workflow { id, name }
//   this.helpers.httpRequest(opts)           answered from `http`, never the network
//   setTimeout                               fires at once, so a sleep costs nothing
//
// What it deliberately cannot see: URL and URLSearchParams. n8n's Code sandbox
// has neither, and code that reaches for them inside a try/catch fails silently
// there while passing under ordinary Node. Hiding them here makes that fail in
// the test instead. `require` is hidden for the same reason: the sandbox allows
// almost nothing through it.
//
// Not provided: $now / DateTime (Luxon), $env, $vars, binary data, and "Run
// Once for Each Item" mode. Pass anything else your node needs through `extras`.
// A node that passes here has had its logic checked, not its wiring: paired
// items, expressions in other nodes and credentials only exist in n8n.
'use strict';

const fs = require('fs');

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

const wrap = (rows) => (rows || []).map((json) => ({ json }));

function accessor(rows, executed) {
  const items = wrap(rows);
  return {
    isExecuted: executed,
    all: () => items,
    first: () => items[0],
    last: () => items[items.length - 1],
    get item() {
      return items[0];
    },
  };
}

async function runNode({
  file,
  code,
  input = [],
  nodes = {},
  http = {},
  execution = {},
  workflow = {},
  extras = {},
} = {}) {
  const source = code !== undefined ? code : fs.readFileSync(file, 'utf8');
  const fetched = [];

  const $ = (name) => accessor(nodes[name], Object.prototype.hasOwnProperty.call(nodes, name));
  const $input = accessor(input, true);
  const helpers = {
    httpRequest: async (opts) => {
      const url = typeof opts === 'string' ? opts : opts.url;
      fetched.push(url);
      const hit = Object.entries(http).find(([pattern]) => new RegExp(pattern).test(url));
      if (!hit) throw new Error(`run_node: no stubbed response matches ${url}`);
      const body = typeof hit[1] === 'function' ? hit[1](opts) : hit[1];
      return opts && opts.json && typeof body === 'string' ? JSON.parse(body) : body;
    },
  };

  const scope = {
    $,
    $input,
    $json: input[0],
    $execution: { id: 'test-execution', mode: 'test', ...execution },
    $workflow: { id: 'test-workflow', name: 'Test Workflow', ...workflow },
    setTimeout: (callback) => callback(),
    URL: undefined,
    URLSearchParams: undefined,
    require: undefined,
    ...extras,
  };

  const fn = new AsyncFunction(...Object.keys(scope), source);
  const returned = await fn.call({ helpers }, ...Object.values(scope));

  if (!Array.isArray(returned)) {
    throw new Error('run_node: the code must return an array of items, as n8n requires in this mode');
  }
  // n8n accepts both { json: {...} } and a bare object per item; normalise to the json part.
  const out = returned.map((item) =>
    item && typeof item === 'object' && 'json' in item ? item.json : item);
  return { out, fetched };
}

function readItems(path) {
  const data = JSON.parse(fs.readFileSync(path, 'utf8'));
  if (!Array.isArray(data)) throw new Error(`${path}: expected a JSON array of items`);
  return data;
}

async function cli(argv) {
  const opts = { nodes: {}, execution: {} };
  const rest = [...argv];
  while (rest.length) {
    const arg = rest.shift();
    if (arg === '--input') {
      opts.input = readItems(rest.shift());
    } else if (arg === '--node') {
      const spec = rest.shift() || '';
      const at = spec.indexOf('=');
      if (at < 1) throw new Error('--node takes "Node Name=items.json"');
      opts.nodes[spec.slice(0, at)] = readItems(spec.slice(at + 1));
    } else if (arg === '--execution-id') {
      opts.execution.id = rest.shift();
    } else if (arg === '-h' || arg === '--help') {
      opts.help = true;
    } else if (!opts.file) {
      opts.file = arg;
    } else {
      throw new Error(`unexpected argument: ${arg}`);
    }
  }
  if (opts.help || !opts.file) {
    process.stderr.write(
      'usage: node scripts/run_node.js <code.js> [--input items.json] '
      + '[--node "Node Name=items.json"]... [--execution-id ID]\n');
    return opts.help ? 0 : 2;
  }
  const { out } = await runNode(opts);
  process.stdout.write(`${JSON.stringify(out, null, 2)}\n`);
  return 0;
}

module.exports = { runNode };

if (require.main === module) {
  cli(process.argv.slice(2)).then(
    (status) => process.exit(status),
    (error) => {
      process.stderr.write(`${error.stack || error}\n`);
      process.exit(1);
    });
}
