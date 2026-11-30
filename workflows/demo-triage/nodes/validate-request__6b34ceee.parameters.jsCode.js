// The webhook's whole input contract, enforced in one place so every node
// downstream can assume clean, typed fields.
//
// Always emits exactly ONE item and never throws. `ok: true` carries the
// normalised ticket; `ok: false` carries a sentence that Respond Invalid hands
// back as a 400. Throwing would be worse than either: with the Webhook in
// "respond using a Respond to Webhook node" mode, an error here means no
// Respond node ever runs and the caller gets n8n's generic 500 instead of
// being told what was wrong with the request.

const MAX_SUBJECT = 200;
const MAX_BODY = 5000;
// The id ends up in a Data Table filter and, for most callers, in a URL.
const TICKET_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

const fail = (error) => [{ json: { ok: false, error } }];

const body = $input.first().json.body;
if (body === null || typeof body !== 'object' || Array.isArray(body)) {
  return fail('Send a JSON object with "subject" and "body".');
}

const subject = typeof body.subject === 'string' ? body.subject.trim() : '';
const text = typeof body.body === 'string' ? body.body.trim() : '';
if (!subject) return fail('"subject" is required and must be a non-empty string.');
if (!text) return fail('"body" is required and must be a non-empty string.');
if (subject.length > MAX_SUBJECT) return fail(`"subject" is limited to ${MAX_SUBJECT} characters.`);
if (text.length > MAX_BODY) return fail(`"body" is limited to ${MAX_BODY} characters.`);

// A caller may mint its own id so it can find the row again; otherwise the
// execution id is unique enough and is what you would search n8n for anyway.
let ticket_id = `exec-${$execution.id}`;
if (body.ticket_id !== undefined) {
  if (typeof body.ticket_id !== 'string' || !TICKET_ID_RE.test(body.ticket_id)) {
    return fail('"ticket_id", if sent, must be 1-64 characters of A-Z a-z 0-9 _ -.');
  }
  ticket_id = body.ticket_id;
}

return [{
  json: {
    ok: true,
    ticket_id,
    subject,
    body: text,
    word_count: text.split(/\s+/).length,
  },
}];
