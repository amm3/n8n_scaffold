// Makes the model's answer safe to store.
//
// The output parser guarantees the answer's shape, not its contents: the
// category is a free string as far as the JSON schema knows, because the list
// of valid ones lives in a Data Table and is not known when the schema is
// written. So the list is checked here, against what Build Prompt actually
// offered the model on this run.
//
// A category that was not on offer becomes "other" and the row says so in
// `note`. Failing the run instead would lose the ticket over a label.

const offered = $('Build Prompt').first().json;
const answer = $input.first().json.output ?? {};

const said = typeof answer.category === 'string' ? answer.category.trim().toLowerCase() : '';
const known = offered.categories.includes(said);

let urgency = Number.isInteger(answer.urgency) ? answer.urgency : 2;
urgency = Math.min(3, Math.max(1, urgency));

return [{
  json: {
    ticket_id: offered.ticket_id,
    subject: offered.subject,
    word_count: offered.word_count,
    category: known ? said : 'other',
    urgency,
    reason: typeof answer.reason === 'string' ? answer.reason.trim().slice(0, 300) : '',
    note: known ? '' : `model answered ${JSON.stringify(answer.category ?? null)}, which was not offered`,
  },
}];
