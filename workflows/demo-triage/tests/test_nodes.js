#!/usr/bin/env node
// Offline tests of Demo Triage's Code nodes. No network, no n8n.
//
//   node workflows/demo-triage/tests/test_nodes.js
//
// Each node's code is read from its sidecar file in ../nodes and run by
// scripts/run_node.js, so what is tested is exactly what gets pushed.
'use strict';

const fs = require('fs');
const path = require('path');
const { runNode } = require('../../../scripts/run_node.js');

const NODES = path.join(__dirname, '..', 'nodes');
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', name), 'utf8'));

// Find a node's code by its slug, so a test survives the node's id changing.
const codeOf = (slug) => {
  const file = fs.readdirSync(NODES).find((n) => n.startsWith(`${slug}__`) && n.endsWith('.parameters.jsCode.js'));
  if (!file) throw new Error(`no Code sidecar for ${slug} in ${NODES}`);
  return path.join(NODES, file);
};

let failed = 0;
const check = (name, ok, detail = '') => {
  if (!ok) failed += 1;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${!ok && detail ? `  -- ${detail}` : ''}`);
};

async function main() {
  // ---- Validate Request ----
  const validate = async (body, execution = { id: '7' }) =>
    (await runNode({ file: codeOf('validate-request'), input: [{ body }], execution })).out;

  {
    const out = await validate(fixture('webhook-ok.json')[0].body);
    check('validate: a good request is one ok item', out.length === 1 && out[0].ok === true, JSON.stringify(out));
    check('validate: id defaults to the execution id', out[0].ticket_id === 'exec-7', out[0].ticket_id);
    check('validate: word_count counts the body', out[0].word_count === 13, String(out[0].word_count));

    const own = await validate({ subject: 's', body: 'b', ticket_id: 'abc_123' });
    check('validate: a caller-supplied id is kept', own[0].ticket_id === 'abc_123');

    const trimmed = await validate({ subject: '  padded  ', body: '\n text \n' });
    check('validate: subject and body are trimmed', trimmed[0].subject === 'padded' && trimmed[0].body === 'text');

    const bad = [
      ['a missing body object', undefined],
      ['an array body', []],
      ['no subject', { body: 'b' }],
      ['a blank subject', { subject: '   ', body: 'b' }],
      ['no body text', { subject: 's' }],
      ['a non-string body', { subject: 's', body: 5 }],
      ['an over-long subject', { subject: 'x'.repeat(201), body: 'b' }],
      ['an over-long body', { subject: 's', body: 'x'.repeat(5001) }],
      ['an id with a slash', { subject: 's', body: 'b', ticket_id: 'a/b' }],
      ['a numeric id', { subject: 's', body: 'b', ticket_id: 12 }],
    ];
    for (const [label, body] of bad) {
      const rejected = await validate(body);
      check(`validate: ${label} is refused with a message, not a throw`,
        rejected.length === 1 && rejected[0].ok === false && typeof rejected[0].error === 'string' && rejected[0].error.length > 0,
        JSON.stringify(rejected));
    }
  }

  // ---- Build Prompt ----
  const ticket = { ok: true, ticket_id: 'exec-7', subject: 'Charged twice', body: 'Two charges.', word_count: 2 };
  const build = async (rows) =>
    (await runNode({ file: codeOf('build-prompt'), input: rows, nodes: { 'Validate Request': [ticket] } })).out;

  {
    const rows = fixture('categories.json');
    const out = await build(rows);
    check('build: one item out, whatever the row count', out.length === 1, String(out.length));
    check('build: the ticket is back on the item', out[0].ticket_id === 'exec-7' && out[0].subject === 'Charged twice' && out[0].body === 'Two charges.');
    check('build: inactive and nameless rows are left out',
      out[0].categories.join() === 'billing,bug,other', out[0].categories.join());
    check('build: the block is one "- name: definition" line per category',
      out[0].category_block.split('\n').length === 3 && out[0].category_block.startsWith('- billing: '), out[0].category_block);

    const empty = await build([{}]);
    check('build: an empty table still offers "other"', empty[0].categories.join() === 'other', empty[0].categories.join());

    const hasOther = await build([{ category: 'other', definition: 'Mine.', active: true }]);
    check('build: a table that defines "other" keeps its own definition',
      hasOther[0].categories.join() === 'other' && hasOther[0].category_block === '- other: Mine.', hasOther[0].category_block);
  }

  // ---- Normalise Result ----
  const offered = { ticket_id: 'exec-7', subject: 'Charged twice', word_count: 2, categories: ['billing', 'bug', 'other'] };
  const normalise = async (output) =>
    (await runNode({ file: codeOf('normalise-result'), input: [{ output }], nodes: { 'Build Prompt': [offered] } })).out[0];

  {
    const good = await normalise({ category: 'billing', urgency: 2, reason: 'Disputes a duplicate charge.' });
    check('normalise: an offered category passes through with no note',
      good.category === 'billing' && good.urgency === 2 && good.note === '' && good.ticket_id === 'exec-7', JSON.stringify(good));

    const cased = await normalise({ category: ' Billing ', urgency: 1, reason: 'r' });
    check('normalise: case and padding do not cost the category', cased.category === 'billing' && cased.note === '');

    const invented = await normalise({ category: 'refunds', urgency: 3, reason: 'r' });
    check('normalise: a category that was not offered becomes "other", and the row says why',
      invented.category === 'other' && /refunds/.test(invented.note), JSON.stringify(invented));

    const wild = await normalise({ category: 'bug', urgency: 9, reason: 'r' });
    check('normalise: urgency is clamped to 1..3', wild.urgency === 3, String(wild.urgency));

    const vague = await normalise({ category: 'bug', urgency: 'high', reason: 'r' });
    check('normalise: a non-integer urgency falls back to 2', vague.urgency === 2, String(vague.urgency));

    const long = await normalise({ category: 'bug', urgency: 1, reason: 'x'.repeat(500) });
    check('normalise: reason is capped at 300 characters', long.reason.length === 300, String(long.reason.length));

    const missing = (await runNode({ file: codeOf('normalise-result'), input: [{ error: 'model failed' }], nodes: { 'Build Prompt': [offered] } })).out[0];
    check('normalise: an item with no output still yields a storable row',
      missing.category === 'other' && missing.urgency === 2 && missing.reason === '' && missing.note !== '', JSON.stringify(missing));
  }

  console.log(failed ? `\n${failed} FAILED` : '\nall passed');
  process.exit(failed ? 1 : 0);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
